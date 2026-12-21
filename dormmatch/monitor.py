"""Transaction monitoring for DormEscrow (phase 6).

Every hash Django hears about gets a `ChainTransaction` row the moment it is
reported, before any check runs. The row then records what the network says:
final status, ledger sequence and close time, fee, invoking wallet, token
contract, pod and the decoded contract events. Settlement (bookings and pods)
only changes in the same database transaction that marks a row `success`.

The endpoints and `monitor_escrow` both go through here, so a payment is
tracked the same way whether the browser confirmed it or the monitor found it.
"""
from django.conf import settings
from django.utils.timezone import now

from . import escrow
from .models import ChainTransaction


def _json_safe(value):
    """Event values as JSON: big ints stay ints, bytes become hex."""
    if isinstance(value, (bytes, bytearray)):
        return value.hex()
    if isinstance(value, list):
        return [_json_safe(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _xlm(stroops):
    return f"{escrow.to_xlm(stroops):f}".rstrip("0").rstrip(".")


def _describe(event):
    """One line for a DormEscrow event, e.g. 'seat paid in pod #19: 1 XLM (2/2)'."""
    name, topics, data = event.topics[0], event.topics[1:], event.data
    pod = topics[0] if topics else "?"
    if name == "pod_opened":
        return f"pod #{pod} opened for room {topics[1]}: {data['capacity']} seats × {_xlm(data['deposit'])} XLM"
    if name == "deposited":
        return f"seat paid in pod #{pod}: {_xlm(data['amount'])} XLM ({data['seats_taken']}/{data['capacity']})"
    if name == "released":
        return f"pod #{pod} released: {_xlm(data['amount'])} XLM to the operator"
    if name == "pod_cancelled":
        return f"pod #{pod} cancelled"
    if name == "refunded":
        return f"refund from pod #{pod}: {_xlm(data['amount'])} XLM"
    return name


def summarize(call):
    """Event summary and JSON events for a FinalizedCall."""
    if call.events is None:
        return "verified via Horizon and the contract's current state", []
    ours = [e for e in call.events if e.contract_id == settings.STELLAR_ESCROW_CONTRACT_ID]
    events = [{"contract": e.contract_id, "topics": _json_safe(e.topics), "data": _json_safe(e.data)}
              for e in call.events]
    return "; ".join(_describe(e) for e in ours)[:255], events


def _token(call):
    """The token contract this call moved, from its transfer or pod_opened event."""
    for event in call.events or []:
        if event.topics and event.topics[0] == "transfer":
            return event.contract_id
        if event.topics and event.topics[0] == "pod_opened":
            return event.data.get("token", "")
    return settings.STELLAR_XLM_TOKEN_ID if call.function in ("deposit", "refund", "release") else ""


def track(function, tx_hash, *, user=None, pod=None, booking=None, dorm=None, wallet=""):
    """The monitoring row for this hash, created as `pending` if new.

    Returns None when the hash is already tracked for a different action,
    booking or pod: one transaction can only ever settle one thing.
    """
    row, created = ChainTransaction.objects.get_or_create(
        tx_hash=tx_hash,
        defaults=dict(
            function=function,
            contract_id=settings.STELLAR_ESCROW_CONTRACT_ID,
            invoking_wallet=wallet,
            chain_pod_id=pod.chain_pod_id if pod else None,
            pod=pod,
            booking=booking,
            dorm=dorm or (pod.dorm if pod else None),
            submitted_by=user,
        ),
    )
    if created:
        return row
    if row.function != function:
        return None
    if booking is not None and row.booking_id not in (None, booking.pk):
        return None
    if pod is not None and row.pod_id not in (None, pod.pk):
        return None
    return row


def mark_checked(row, note=""):
    """Still pending: count the check and keep why."""
    ChainTransaction.objects.filter(pk=row.pk, status="pending").update(
        last_checked_at=now(), checks=row.checks + 1, error=note[:255]
    )


def mark_failed(row, exc):
    """Final and never counted: failed on-chain, or not the call we expected."""
    status = "failed" if isinstance(exc, escrow.TransactionFailed) else "rejected"
    ChainTransaction.objects.filter(pk=row.pk).exclude(status="success").update(
        status=status, error=str(exc)[:255], last_checked_at=now(), checks=row.checks + 1
    )


def mark_lost(row, reason="Never reached the ledger."):
    """A pending hash that never showed up: give up on it."""
    ChainTransaction.objects.filter(pk=row.pk, status="pending").update(
        status="failed", error=reason, last_checked_at=now()
    )


def mark_success(row, call, *, pod=None):
    """Store the verified call's ledger metadata. Call inside the settlement transaction."""
    summary, events = summarize(call)
    row.status = "success"
    row.contract_id = call.contract_id
    row.invoking_wallet = call.source
    row.token_contract = _token(call)
    row.ledger = call.ledger
    row.ledger_closed_at = call.closed_at
    row.fee_xlm = call.fee_xlm
    row.events = events
    row.event_summary = summary
    row.verified_via = "horizon" if call.from_horizon else "rpc"
    row.error = ""
    row.last_checked_at = row.verified_at = now()
    row.checks += 1
    if pod is not None:
        row.pod = pod
        row.chain_pod_id = pod.chain_pod_id
        row.dorm = pod.dorm
    row.save()
    return row
