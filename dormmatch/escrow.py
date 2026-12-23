"""Independent verification of DormEscrow transactions (phase 5).

The browser builds, signs and submits every DormEscrow transaction itself and
then reports only its hash. Nothing the browser says is trusted: this module
fetches the finalized transaction from the network and checks that it is
exactly the call we expected before Django changes any booking or pod.

Sources, in order:

1. **Soroban RPC** `getTransaction`: the full record, including the contract
   events. RPC only keeps about 7 days of history, and every normal payment is
   verified seconds after it lands, so this is the usual path.
2. **Horizon**, for older transactions (only a late `reconcile_escrow` run):
   it still has the signed call and whether it succeeded, but not the events,
   so the result is checked against the contract's current state instead.

`VerificationPending` means "not final yet, ask again later";
`VerificationFailed` means the transaction is final and must never count.
"""
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone as dt_timezone
from decimal import Decimal

from django.conf import settings
from stellar_sdk import Address, Server, SorobanServer, TransactionEnvelope, scval
from stellar_sdk import xdr as stellar_xdr
from stellar_sdk.contract import ContractClient
from stellar_sdk.exceptions import NotFoundError
from stellar_sdk.soroban_rpc import GetTransactionStatus

STROOPS_PER_XLM = Decimal("10000000")
TX_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


class EscrowError(Exception):
    """Base class: the message is safe to show to the user."""


class VerificationPending(EscrowError):
    """The transaction is not final (or not visible) yet. Retry later."""


class VerificationFailed(EscrowError):
    """The transaction is final but is not the expected call. Never retry."""


class TransactionFailed(VerificationFailed):
    """The transaction reached the ledger and failed there (fee charged, nothing moved)."""


class ContractReadError(EscrowError):
    """A read-only contract call failed."""


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------


def is_enabled():
    return bool(settings.STELLAR_ESCROW_CONTRACT_ID)


def to_stroops(amount_xlm):
    return int(Decimal(amount_xlm) * STROOPS_PER_XLM)


def to_xlm(stroops):
    return Decimal(stroops) / STROOPS_PER_XLM


def explorer_tx_url(tx_hash):
    return f"{settings.STELLAR_EXPLORER_URL}/tx/{tx_hash}"


def is_tx_hash(value):
    return isinstance(value, str) and bool(TX_HASH_RE.match(value))


def _plain(value):
    """Native Python value with Addresses as G.../C... strings, for comparing."""
    if isinstance(value, Address):
        return value.address
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {_plain(k): _plain(v) for k, v in value.items()}
    return value


def _native(sc_val):
    return _plain(scval.to_native(sc_val))


# ----------------------------------------------------------------------
# Contract reads (simulated, free)
# ----------------------------------------------------------------------


def _client():
    return ContractClient(
        settings.STELLAR_ESCROW_CONTRACT_ID, settings.STELLAR_RPC_URL, settings.STELLAR_NETWORK_PASSPHRASE
    )


SEAT_NOT_FOUND = "Error(Contract, #13)"


def _read(function_name, parameters):
    try:
        result = _client().invoke(function_name, parameters, parse_result_xdr_fn=scval.to_native).result()
    except Exception as exc:
        error = ContractReadError(f"Could not read {function_name} from the escrow contract.")
        error.detail = str(exc)
        raise error from exc
    return _plain(result)


def get_pod(chain_pod_id):
    """The pod as the contract reports it now (status includes Expired)."""
    pod = _read("get_pod", [scval.to_uint64(chain_pod_id)])
    pod["status"] = pod["status"][0]
    return pod


def get_seat(chain_pod_id, student):
    """The student's seat in the pod, or None if they never deposited.

    Only the contract's SeatNotFound error means "no seat"; any other failure
    (network, RPC) raises ContractReadError so callers can retry.
    """
    try:
        seat = _read("get_seat", [scval.to_uint64(chain_pod_id), scval.to_address(student)])
    except ContractReadError as exc:
        if SEAT_NOT_FOUND in exc.detail:
            return None
        raise
    seat["status"] = seat["status"][0]
    return seat


def _current_state(read, *args):
    """A contract read for the Horizon fallback: a failed read means retry later."""
    try:
        return read(*args)
    except ContractReadError as exc:
        raise VerificationPending("Could not read the escrow contract. Try again shortly.") from exc


# ----------------------------------------------------------------------
# Fetching and decoding a finalized transaction
# ----------------------------------------------------------------------


@dataclass
class Event:
    contract_id: str
    topics: list
    data: object


@dataclass
class FinalizedCall:
    """A successful single-operation contract call, as recorded on the ledger."""

    tx_hash: str
    ledger: int
    closed_at: datetime | None
    source: str
    contract_id: str
    function: str
    args: list
    fee_charged_stroops: int
    # None when the record came from Horizon, which doesn't return events.
    events: list[Event] | None = field(default=None)
    from_horizon: bool = False

    @property
    def fee_xlm(self):
        return to_xlm(self.fee_charged_stroops)

    def events_named(self, name, contract_id):
        return [e for e in self.events or [] if e.contract_id == contract_id and e.topics and e.topics[0] == name]


def _decode_call(envelope_xdr):
    """(source, contract_id, function, args) of the envelope's only operation."""
    envelope = TransactionEnvelope.from_xdr(envelope_xdr, settings.STELLAR_NETWORK_PASSPHRASE)
    tx = envelope.transaction
    if hasattr(tx, "inner_transaction_envelope"):  # fee bump
        tx = tx.inner_transaction_envelope.transaction
    if len(tx.operations) != 1:
        raise VerificationFailed("The transaction must contain exactly one operation.")
    host_function = getattr(tx.operations[0], "host_function", None)
    if host_function is None or host_function.type != stellar_xdr.HostFunctionType.HOST_FUNCTION_TYPE_INVOKE_CONTRACT:
        raise VerificationFailed("The transaction is not a contract call.")
    call = host_function.invoke_contract
    return (
        tx.source.account_id,
        Address.from_xdr_sc_address(call.contract_address).address,
        call.function_name.sc_symbol.decode(),
        [_native(arg) for arg in call.args],
    )


def _decode_events(events_by_operation):
    events = []
    for operation_events in events_by_operation or []:
        for event_xdr in operation_events:
            event = stellar_xdr.ContractEvent.from_xdr(event_xdr)
            if event.contract_id is None:
                continue
            body = event.body.v0
            events.append(Event(
                contract_id=Address.from_raw_contract(event.contract_id.contract_id.hash).address,
                topics=[_native(t) for t in body.topics],
                data=_native(body.data),
            ))
    return events


def _from_rpc(tx_hash):
    """The call from Soroban RPC, or None when RPC doesn't have it."""
    try:
        response = SorobanServer(settings.STELLAR_RPC_URL).get_transaction(tx_hash)
    except Exception as exc:
        raise VerificationPending("Could not reach Soroban RPC. Try again shortly.") from exc
    if response.status == GetTransactionStatus.NOT_FOUND:
        return None
    if response.status == GetTransactionStatus.FAILED:
        raise TransactionFailed("The transaction failed on-chain.")

    source, contract_id, function, args = _decode_call(response.envelope_xdr)
    result = stellar_xdr.TransactionResult.from_xdr(response.result_xdr)
    return FinalizedCall(
        tx_hash=tx_hash,
        ledger=response.ledger,
        closed_at=datetime.fromtimestamp(int(response.create_at), tz=dt_timezone.utc) if response.create_at else None,
        source=source,
        contract_id=contract_id,
        function=function,
        args=args,
        fee_charged_stroops=result.fee_charged.int64,
        events=_decode_events(response.events.contract_events_xdr if response.events else []),
    )


def _from_horizon(tx_hash):
    """The call from Horizon (no events), or None when it isn't there yet."""
    try:
        record = Server(settings.STELLAR_HORIZON_URL).transactions().transaction(tx_hash).call()
    except NotFoundError:
        return None
    except Exception as exc:
        raise VerificationPending("Could not reach Horizon. Try again shortly.") from exc
    if not record.get("successful"):
        raise TransactionFailed("The transaction failed on-chain.")

    source, contract_id, function, args = _decode_call(record["envelope_xdr"])
    return FinalizedCall(
        tx_hash=tx_hash,
        ledger=record["ledger"],
        closed_at=datetime.fromisoformat(record["created_at"].replace("Z", "+00:00")),
        source=source,
        contract_id=contract_id,
        function=function,
        args=args,
        fee_charged_stroops=int(record["fee_charged"]),
        events=None,
        from_horizon=True,
    )


def fetch_call(tx_hash):
    """The finalized, successful call for `tx_hash`, from RPC or else Horizon."""
    if not is_tx_hash(tx_hash):
        raise VerificationFailed("That is not a valid transaction hash.")
    call = _from_rpc(tx_hash) or _from_horizon(tx_hash)
    if call is None:
        raise VerificationPending("The transaction is not on the ledger yet.")
    return call


def _expect_call(call, function, args, signer):
    """The call must be `function(args)` on our escrow contract, sent by `signer`."""
    if call.contract_id != settings.STELLAR_ESCROW_CONTRACT_ID:
        raise VerificationFailed("The transaction called a different contract.")
    if call.function != function:
        raise VerificationFailed(f"The transaction called {call.function}, not {function}.")
    if call.args != args:
        raise VerificationFailed("The transaction's details don't match this booking.")
    if call.source != signer:
        raise VerificationFailed("The transaction was sent from a different wallet.")


def _one_event(call, name, topics):
    """The single `name` event our contract emitted with these topics."""
    matches = [e for e in call.events_named(name, settings.STELLAR_ESCROW_CONTRACT_ID) if e.topics[1:] == topics]
    if len(matches) != 1:
        raise VerificationFailed(f"The transaction has no matching {name} event.")
    return matches[0]


def _expect_xlm_transfer(call, sender, receiver, amount):
    """The native XLM token contract moved `amount` from sender to receiver."""
    for event in call.events_named("transfer", settings.STELLAR_XLM_TOKEN_ID):
        if event.topics[1:3] == [sender, receiver] and event.data == amount:
            return
    raise VerificationFailed("The transaction did not move the expected XLM.")


# ----------------------------------------------------------------------
# Finding transactions by their events (for reconcile_escrow)
# ----------------------------------------------------------------------


def _cursor_ledger(cursor):
    return int(cursor.split("-")[0]) >> 32


# Ledgers to stay inside RPC's moving history window (about 2 minutes).
EVENT_SCAN_MARGIN = 24


def recent_event_hashes(page_size=1000):
    """Every DormEscrow event Soroban RPC still holds (about 7 days), as
    {(event name, *topics): tx_hash}. Used to find a transaction whose hash
    never reached Django, such as a deposit made just before the tab closed.
    A hash found here is still fully verified before it counts.
    """
    from stellar_sdk.soroban_rpc import EventFilter, EventFilterType

    server = SorobanServer(settings.STELLAR_RPC_URL)
    filters = [EventFilter(event_type=EventFilterType.CONTRACT, contract_ids=[settings.STELLAR_ESCROW_CONTRACT_ID])]
    found = {}
    try:
        # A one-event probe near the newest ledger tells us the oldest ledger RPC keeps.
        # Both ends move every ~5 seconds, so stay EVENT_SCAN_MARGIN inside them:
        # starting exactly at the oldest ledger fails once RPC drops it.
        latest = server.get_latest_ledger().sequence
        oldest = server.get_events(
            start_ledger=max(latest - EVENT_SCAN_MARGIN, 1), filters=filters, limit=1).oldest_ledger
        response = server.get_events(
            start_ledger=min(oldest + EVENT_SCAN_MARGIN, latest), filters=filters, limit=page_size)
        while True:
            for event in response.events:
                topics = tuple(_native(stellar_xdr.SCVal.from_xdr(t)) for t in event.topic)
                found[topics] = event.transaction_hash
            # RPC scans a limited ledger range per call, so a short page isn't
            # the end. The cursor's TOID holds the ledger it reached (top 32 bits).
            if not response.cursor or _cursor_ledger(response.cursor) >= response.latest_ledger:
                return found
            response = server.get_events(filters=filters, cursor=response.cursor, limit=page_size)
    except Exception as exc:
        raise VerificationPending("Could not read contract events from Soroban RPC.") from exc


# ----------------------------------------------------------------------
# What each DormEscrow call must look like
# ----------------------------------------------------------------------


@dataclass
class PodOpened:
    call: FinalizedCall
    chain_pod_id: int
    room_id: int
    capacity: int
    deposit_stroops: int
    deadline: datetime


@dataclass
class Deposited:
    call: FinalizedCall
    seats_taken: int
    capacity: int

    @property
    def fills_pod(self):
        return self.seats_taken >= self.capacity


def verify_open_pod(tx_hash, *, operator, room_id):
    """An `open_pod` by `operator` for our room, holding native XLM."""
    call = fetch_call(tx_hash)
    if call.events is None:
        raise VerificationFailed("This pod was opened too long ago to verify. Open a new pod.")
    if len(call.args) != 5:
        raise VerificationFailed("The transaction's details don't match this pod.")
    _expect_call(call, "open_pod", [operator, room_id, *call.args[2:]], operator)
    opened = [e for e in call.events_named("pod_opened", settings.STELLAR_ESCROW_CONTRACT_ID) if e.topics[2:] == [room_id]]
    if len(opened) != 1:
        raise VerificationFailed("The transaction has no matching pod_opened event.")
    event = opened[0]
    if event.data["operator"] != operator or event.data["token"] != settings.STELLAR_XLM_TOKEN_ID:
        raise VerificationFailed("The pod does not hold native XLM for this operator.")
    return PodOpened(
        call=call,
        chain_pod_id=event.topics[1],
        room_id=room_id,
        capacity=event.data["capacity"],
        deposit_stroops=event.data["deposit"],
        deadline=datetime.fromtimestamp(event.data["deadline"], tz=dt_timezone.utc),
    )


def verify_deposit(tx_hash, *, student, chain_pod_id, amount_stroops):
    """A `deposit` of exactly `amount_stroops` by `student` into the pod."""
    call = fetch_call(tx_hash)
    _expect_call(call, "deposit", [student, chain_pod_id, amount_stroops], student)
    if call.events is not None:
        _expect_xlm_transfer(call, student, settings.STELLAR_ESCROW_CONTRACT_ID, amount_stroops)
        event = _one_event(call, "deposited", [chain_pod_id, student])
        if event.data["amount"] != amount_stroops:
            raise VerificationFailed("The deposited amount doesn't match this booking.")
        return Deposited(call=call, seats_taken=event.data["seats_taken"], capacity=event.data["capacity"])

    # Horizon fallback: the seat and pod as the contract stores them now.
    pod = _current_state(get_pod, chain_pod_id)
    seat = _current_state(get_seat, chain_pod_id, student)
    if pod["token"] != settings.STELLAR_XLM_TOKEN_ID or not seat or seat["amount"] != amount_stroops:
        raise VerificationFailed("The contract has no matching deposit for this booking.")
    return Deposited(call=call, seats_taken=pod["seats_taken"], capacity=pod["capacity"])


def verify_release(tx_hash, *, operator, chain_pod_id):
    """A `release` of the pod, signed by its operator."""
    call = fetch_call(tx_hash)
    _expect_call(call, "release", [chain_pod_id], operator)
    if call.events is not None:
        event = _one_event(call, "released", [chain_pod_id])
        if event.data["operator"] != operator:
            raise VerificationFailed("The deposits were released to a different wallet.")
    elif _current_state(get_pod, chain_pod_id)["status"] != "Released":
        raise VerificationFailed("The contract does not show this pod as released.")
    return call


def verify_cancel(tx_hash, *, operator, chain_pod_id):
    """A `cancel_pod`, signed by the pod's operator."""
    call = fetch_call(tx_hash)
    _expect_call(call, "cancel_pod", [chain_pod_id], operator)
    if call.events is not None:
        _one_event(call, "pod_cancelled", [chain_pod_id])
    elif _current_state(get_pod, chain_pod_id)["status"] != "Cancelled":
        raise VerificationFailed("The contract does not show this pod as cancelled.")
    return call


def verify_refund(tx_hash, *, student, chain_pod_id, amount_stroops):
    """A `refund` of the student's own deposit back to their wallet."""
    call = fetch_call(tx_hash)
    _expect_call(call, "refund", [student, chain_pod_id], student)
    if call.events is not None:
        _expect_xlm_transfer(call, settings.STELLAR_ESCROW_CONTRACT_ID, student, amount_stroops)
        event = _one_event(call, "refunded", [chain_pod_id, student])
        if event.data["amount"] != amount_stroops:
            raise VerificationFailed("The refunded amount doesn't match this booking.")
    else:
        seat = _current_state(get_seat, chain_pod_id, student)
        if not seat or seat["status"] != "Refunded" or seat["amount"] != amount_stroops:
            raise VerificationFailed("The contract does not show this seat as refunded.")
    return call
