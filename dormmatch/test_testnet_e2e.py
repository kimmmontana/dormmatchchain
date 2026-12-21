"""End-to-end tests against the real Stellar testnet (phase 6, SOW week 4).

Skipped unless STELLAR_E2E=1, because they take a few minutes and need the
network. Each run:

1. funds fresh wallets with Friendbot (operator, four students, an intruder),
2. uploads the compiled DormEscrow WASM, deploys a NEW contract and runs
   `init` with the native XLM token, so the live contract is never touched,
3. signs every call the way the browser does (build, simulate and assemble
   through Soroban RPC, sign, submit, poll until final), and
4. posts each hash to the real Django endpoints, which verify it on the ledger.

Run:
    cd blockchain && cargo build --target wasm32v1-none --release -p dorm-escrow && cd ..
    STELLAR_E2E=1 python manage.py test dormmatch.test_testnet_e2e -v 2
"""
import json
import os
import time
import urllib.request
from datetime import datetime, timezone as dt_timezone
from io import StringIO
from pathlib import Path
from unittest import skipUnless

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from stellar_sdk import Keypair, SorobanServer, TransactionBuilder, scval
from stellar_sdk.contract import ContractClient
from stellar_sdk.exceptions import PrepareTransactionException
from stellar_sdk.soroban_rpc import GetTransactionStatus, SendTransactionStatus

from . import escrow
from .models import BookingStatus, ChainTransaction, DormAccommodation, Pod
from .tests import make_dorm, make_user

E2E = os.environ.get("STELLAR_E2E") == "1"
WASM = Path(settings.BASE_DIR) / "blockchain/target/wasm32v1-none/release/dorm_escrow.wasm"
RPC = "https://soroban-testnet.stellar.org"
PASSPHRASE = "Test SDF Network ; September 2015"
XLM = "CDLZFC3SYJYDZT7K67VZ75HPJVIEUVNIXF47ZG2FB2RMQQVU2HHGCYSC"
DEPOSIT = 10_000_000  # 1 XLM per seat


class ContractRejected(Exception):
    """Simulation refused the call; `code` is DormEscrow's error number."""

    def __init__(self, message):
        super().__init__(message)
        self.code = None
        marker = "Error(Contract, #"
        if marker in message:
            self.code = int(message.split(marker, 1)[1].split(")", 1)[0])


def log(line):
    print(f"    {line}", flush=True)


def fund(keypair):
    url = f"https://friendbot.stellar.org/?addr={keypair.public_key}"
    for attempt in range(3):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "dormescrow-e2e-tests"})
            with urllib.request.urlopen(request, timeout=60) as response:
                json.load(response)
            return
        except Exception:
            if attempt == 2:
                raise
            time.sleep(3)


def submit(keypair, contract_id, function, args):
    """Build, simulate + assemble, sign, send and poll: what escrow.js does.

    Returns (tx_hash, "SUCCESS" | "FAILED"). Raises ContractRejected when the
    simulation refuses the call (nothing is sent, no fee).
    """
    server = SorobanServer(RPC)
    account = server.load_account(keypair.public_key)
    tx = (
        TransactionBuilder(account, PASSPHRASE, base_fee=100)
        .append_invoke_contract_function_op(contract_id, function, args)
        .set_timeout(180)
        .build()
    )
    try:
        tx = server.prepare_transaction(tx)
    except PrepareTransactionException as exc:
        # The contract's error code is in the simulation response, not str(exc).
        raise ContractRejected(exc.simulate_transaction_response.error or str(exc)) from exc
    tx.sign(keypair)
    sent = server.send_transaction(tx)
    if sent.status == SendTransactionStatus.ERROR:
        return sent.hash, "FAILED"
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        result = server.get_transaction(sent.hash)
        if result.status == GetTransactionStatus.SUCCESS:
            return sent.hash, "SUCCESS"
        if result.status == GetTransactionStatus.FAILED:
            return sent.hash, "FAILED"
        time.sleep(1.5)
    raise AssertionError(f"{function} {sent.hash} did not finalize in 90 seconds")


def submit_with_foreign_auth(keypair, contract_id, function, args):
    """Send a call that needs someone ELSE's signature, signed only by `keypair`.

    Simulation records the other party's auth entry unsigned; the network then
    refuses the transaction, and the failed attempt lands on the ledger.
    """
    return submit(keypair, contract_id, function, args)


def addr(keypair):
    return scval.to_address(keypair.public_key)


@skipUnless(E2E, "set STELLAR_E2E=1 to run the testnet end-to-end tests")
@skipUnless(WASM.exists(), "build the DormEscrow WASM first (see the module docstring)")
class TestnetLifecycleTests(TestCase):
    """The whole DormEscrow lifecycle on testnet, through Django's endpoints."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.operator = Keypair.random()
        cls.students = [Keypair.random() for _ in range(4)]
        cls.intruder = Keypair.random()
        log("funding 6 wallets with Friendbot…")
        for kp in [cls.operator, *cls.students, cls.intruder]:
            fund(kp)
        server = SorobanServer(RPC)
        log(f"uploading {WASM.name} ({WASM.stat().st_size} bytes)…")
        wasm_id = ContractClient.upload_contract_wasm(
            WASM.read_bytes(), cls.operator.public_key, cls.operator, server, network_passphrase=PASSPHRASE)
        cls.contract_id = ContractClient.create_contract(
            wasm_id, cls.operator.public_key, cls.operator, server, network_passphrase=PASSPHRASE)
        log(f"deployed fresh DormEscrow {cls.contract_id}")
        tx_hash, status = submit(cls.operator, cls.contract_id, "init",
                                 [addr(cls.operator), scval.to_address(XLM)])
        assert status == "SUCCESS", f"init failed: {tx_hash}"
        log(f"init with native XLM: {tx_hash}")
        cls.override = override_settings(STELLAR_ESCROW_CONTRACT_ID=cls.contract_id, STELLAR_XLM_TOKEN_ID=XLM,
                                         STELLAR_RPC_URL=RPC, STELLAR_NETWORK_PASSPHRASE=PASSPHRASE)
        cls.override.enable()

    @classmethod
    def tearDownClass(cls):
        cls.override.disable()
        log(f"contract used: https://stellar.expert/explorer/testnet/contract/{cls.contract_id}")
        super().tearDownClass()

    # --- helpers --------------------------------------------------------------

    def setUp(self):
        self.staff = make_user("operator", wallet=self.operator.public_key)
        self.staff.is_staff = True
        self.staff.save()
        self.users = [make_user(f"student{i}", wallet=kp.public_key) for i, kp in enumerate(self.students)]

    def post(self, user, name, pk, body=None):
        self.client.force_login(user)
        response = self.client.post(reverse(name, args=[pk]), json.dumps(body or {}),
                                    content_type="application/json")
        return response.status_code, response.json()

    def open_pod(self, dorm, capacity=4, seconds=900):
        deadline = int(time.time()) + seconds
        tx_hash, status = submit(self.operator, self.contract_id, "open_pod", [
            addr(self.operator), scval.to_uint32(dorm.pk), scval.to_uint32(capacity),
            scval.to_int128(DEPOSIT), scval.to_uint64(deadline)])
        self.assertEqual(status, "SUCCESS")
        code, data = self.post(self.staff, "escrow_open_pod", dorm.pk, {"tx_hash": tx_hash})
        self.assertEqual(code, 200, data)
        log(f"open_pod #{data['chain_pod_id']} for room {dorm.pk}: verified ({tx_hash[:10]}…)")
        return Pod.objects.get(chain_pod_id=data["chain_pod_id"])

    def pay(self, i, pod):
        """Student i holds a seat and pays it; returns (booking, tx_hash)."""
        code, hold = self.post(self.users[i], "escrow_hold_seat", pod.pk)
        self.assertEqual(code, 200, hold)
        call = hold["call"]
        tx_hash, status = submit(self.students[i], self.contract_id, "deposit", [
            addr(self.students[i]), scval.to_uint64(call["pod_id"]), scval.to_int128(call["amount_stroops"])])
        self.assertEqual(status, "SUCCESS")
        code, data = self.post(self.users[i], "escrow_confirm_deposit", hold["booking_id"], {"tx_hash": tx_hash})
        self.assertEqual(code, 200, data)
        self.assertEqual(data["booking_status"], "Paid")
        log(f"deposit by student{i} into pod #{pod.chain_pod_id}: Paid ({tx_hash[:10]}…), pod {data['pod_status']}")
        return BookingStatus.objects.get(pk=hold["booking_id"]), tx_hash

    def assertRejected(self, code, keypair, function, args):
        with self.assertRaises(ContractRejected) as ctx:
            submit(keypair, self.contract_id, function, args)
        self.assertEqual(ctx.exception.code, code)
        log(f"{function} refused by the contract: error #{code}")

    def assertRefusedOnChain(self, keypair, function, args):
        tx_hash, status = submit_with_foreign_auth(keypair, self.contract_id, function, args)
        self.assertEqual(status, "FAILED")
        log(f"{function} by the wrong wallet failed on-chain ({tx_hash[:10]}…)")
        return tx_hash

    def monitor(self, *args):
        out = StringIO()
        call_command("monitor_escrow", *args, stdout=out)
        return out.getvalue()

    # --- scenarios --------------------------------------------------------------

    def test_full_pod_release_with_failure_paths(self):
        dorm = make_dorm(capacity=4, dorm_name="E2E Four Seats", price_xlm=1)
        pod = self.open_pod(dorm)
        p = scval.to_uint64(pod.chain_pod_id)

        first, first_hash = self.pay(0, pod)
        self.assertRejected(9, self.students[0], "deposit",          # AlreadyDeposited
                            [addr(self.students[0]), p, scval.to_int128(DEPOSIT)])
        self.assertRejected(10, self.students[1], "deposit",         # WrongAmount
                            [addr(self.students[1]), p, scval.to_int128(DEPOSIT // 2)])
        self.pay(1, pod)
        self.pay(2, pod)
        self.assertRejected(11, self.operator, "release", [p])        # PodNotFull: early release
        self.pay(3, pod)
        pod.refresh_from_db()
        self.assertEqual(pod.status, "Full")

        failed = self.assertRefusedOnChain(self.students[0], "release", [p])   # unauthorized release
        code, data = self.post(self.staff, "escrow_release", pod.pk, {"tx_hash": failed})
        self.assertEqual(code, 400)
        self.assertEqual(ChainTransaction.objects.get(tx_hash=failed).status, "failed")

        tx_hash, status = submit(self.operator, self.contract_id, "release", [p])
        self.assertEqual(status, "SUCCESS")
        code, data = self.post(self.staff, "escrow_release", pod.pk, {"tx_hash": tx_hash})
        self.assertEqual((code, data["pod_status"]), (200, "Released"), data)
        log(f"release of pod #{pod.chain_pod_id}: Released ({tx_hash[:10]}…)")
        self.assertRejected(14, self.students[0], "refund", [addr(self.students[0]), p])  # RefundNotAllowed

        # Event decoding and ledger metadata.
        row = ChainTransaction.objects.get(tx_hash=tx_hash)
        self.assertEqual(row.event_summary, f"pod #{pod.chain_pod_id} released: 4 XLM to the operator")
        self.assertEqual((row.invoking_wallet, row.token_contract, row.verified_via),
                         (self.operator.public_key, XLM, "rpc"))
        self.assertGreater(row.ledger, 0)
        deposit_row = ChainTransaction.objects.get(tx_hash=first_hash)
        self.assertEqual(deposit_row.event_summary, f"seat paid in pod #{pod.chain_pod_id}: 1 XLM (1/4)")

        # Duplicate reconciliation: same hash again, then the monitor twice.
        code, data = self.post(self.users[0], "escrow_confirm_deposit", first.pk, {"tx_hash": first_hash})
        self.assertEqual(code, 200)
        self.assertIn("verified 0", self.monitor())
        self.assertIn("verified 0", self.monitor())
        self.assertEqual(ChainTransaction.objects.filter(tx_hash=first_hash).count(), 1)
        self.assertIn("every Paid, Refunded, Released and Cancelled record matches", self.monitor("--audit"))

        # A real hash reported for the wrong booking is refused.
        other = BookingStatus.objects.filter(pod=pod).exclude(pk=first.pk).first()
        code, data = self.post(other.user_id, "escrow_confirm_refund", other.pk, {"tx_hash": first_hash})
        self.assertEqual(code, 400, data)
        log("duplicate reconciliation and a reused hash changed nothing")

    def test_deadline_expiry_and_refund(self):
        dorm = make_dorm(capacity=4, dorm_name="E2E Expiry", price_xlm=1)
        pod = self.open_pod(dorm, seconds=60)
        p = scval.to_uint64(pod.chain_pod_id)
        booking, _ = self.pay(0, pod)
        self.assertRejected(14, self.students[0], "refund", [addr(self.students[0]), p])  # before the deadline

        log("waiting for the pod's deadline to pass on the ledger…")
        for _ in range(40):
            if escrow.get_pod(pod.chain_pod_id)["status"] == "Expired":
                break
            time.sleep(5)
        self.assertEqual(escrow.get_pod(pod.chain_pod_id)["status"], "Expired")
        self.assertRejected(8, self.students[1], "deposit",                     # DeadlinePassed
                            [addr(self.students[1]), p, scval.to_int128(DEPOSIT)])
        self.assertRefusedOnChain(self.students[1], "refund", [addr(self.students[0]), p])  # someone else's refund

        tx_hash, status = submit(self.students[0], self.contract_id, "refund", [addr(self.students[0]), p])
        self.assertEqual(status, "SUCCESS")
        code, data = self.post(self.users[0], "escrow_confirm_refund", booking.pk, {"tx_hash": tx_hash})
        self.assertEqual((code, data["booking_status"]), (200, "Refunded"), data)
        log(f"refund after expiry: Refunded ({tx_hash[:10]}…)")
        self.assertRejected(15, self.students[0], "refund", [addr(self.students[0]), p])  # AlreadyRefunded
        row = ChainTransaction.objects.get(tx_hash=tx_hash)
        self.assertEqual(row.event_summary, f"refund from pod #{pod.chain_pod_id}: 1 XLM")

    def test_cancel_and_refund(self):
        dorm = make_dorm(capacity=4, dorm_name="E2E Cancel", price_xlm=1)
        pod = self.open_pod(dorm)
        p = scval.to_uint64(pod.chain_pod_id)
        booking, _ = self.pay(1, pod)
        self.assertRefusedOnChain(self.intruder, "cancel_pod", [p])             # unauthorized cancel

        tx_hash, status = submit(self.operator, self.contract_id, "cancel_pod", [p])
        self.assertEqual(status, "SUCCESS")
        code, data = self.post(self.staff, "escrow_cancel", pod.pk, {"tx_hash": tx_hash})
        self.assertEqual((code, data["pod_status"]), (200, "Cancelled"), data)
        log(f"cancel of pod #{pod.chain_pod_id}: Cancelled ({tx_hash[:10]}…)")
        self.assertRejected(7, self.students[2], "deposit",                     # PodNotOpen
                            [addr(self.students[2]), p, scval.to_int128(DEPOSIT)])

        tx_hash, status = submit(self.students[1], self.contract_id, "refund", [addr(self.students[1]), p])
        self.assertEqual(status, "SUCCESS")
        code, data = self.post(self.users[1], "escrow_confirm_refund", booking.pk, {"tx_hash": tx_hash})
        self.assertEqual((code, data["booking_status"]), (200, "Refunded"), data)
        log(f"refund after cancel: Refunded ({tx_hash[:10]}…)")

    def test_monitor_recovers_a_deposit_django_never_heard_about(self):
        dorm = make_dorm(capacity=4, dorm_name="E2E Monitor", price_xlm=1)
        pod = self.open_pod(dorm)
        code, hold = self.post(self.users[2], "escrow_hold_seat", pod.pk)
        tx_hash, status = submit(self.students[2], self.contract_id, "deposit", [
            addr(self.students[2]), scval.to_uint64(pod.chain_pod_id), scval.to_int128(DEPOSIT)])
        self.assertEqual(status, "SUCCESS")
        log(f"deposit sent but never reported to Django ({tx_hash[:10]}…)")

        self.assertIn("verified 1", self.monitor())
        booking = BookingStatus.objects.get(pk=hold["booking_id"])
        self.assertEqual((booking.book_status, booking.deposit_tx_hash), ("Paid", tx_hash))
        self.assertEqual(ChainTransaction.objects.get(tx_hash=tx_hash).status, "success")
        self.assertIn("verified 0", self.monitor())
        log("monitor_escrow found and verified it; a second run changed nothing")
