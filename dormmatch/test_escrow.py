"""Offline tests for dormmatch/escrow.py.

They replay real DormEscrow transactions recorded from Stellar testnet on
2026-12-18 (test_data/escrow_testnet_transactions.json): pod #16 was opened,
filled by four students and released; pod #17 was cancelled and Cara refunded.
"""
import json
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, override_settings
from stellar_sdk.exceptions import NotFoundError
from stellar_sdk.soroban_rpc import GetTransactionResponse

from . import escrow

ESCROW_ID = "CAY6XZGIXJD4J7CFKYB4M5IHLFCUIKWWGF6I2IXLYCVPYWC7CNZE3XTN"
XLM_ID = "CDLZFC3SYJYDZT7K67VZ75HPJVIEUVNIXF47ZG2FB2RMQQVU2HHGCYSC"
RECORDED = json.loads((Path(__file__).parent / "test_data" / "escrow_testnet_transactions.json").read_text())
RPC = {tx["txHash"]: tx for tx in RECORDED["rpc"].values()}
HORIZON = {tx["hash"]: tx for tx in RECORDED["horizon"].values()}
HASH = {name: tx["txHash"] for name, tx in RECORDED["rpc"].items()}
WEEK2_DEPOSIT = RECORDED["horizon"]["week2_deposit"]["hash"]
AMOUNT = 10_000_000  # 1 XLM per seat in the recorded pods
UNKNOWN = "ab" * 32


class _HorizonNotFound(NotFoundError):
    def __init__(self):
        Exception.__init__(self, "not found")


def _rpc_get_transaction(tx_hash):
    if tx_hash in RPC:
        return GetTransactionResponse.model_validate(RPC[tx_hash])
    return GetTransactionResponse.model_validate(
        {"status": "NOT_FOUND", "txHash": tx_hash, "latestLedger": 1, "latestLedgerCloseTime": "0", "oldestLedger": 1,
         "oldestLedgerCloseTime": "0"}
    )


def _horizon_call(tx_hash):
    if tx_hash not in HORIZON:
        raise _HorizonNotFound()
    return HORIZON[tx_hash]


def fake_network(test_method):
    """Serve the recorded transactions instead of Soroban RPC and Horizon."""
    rpc = MagicMock()
    rpc.return_value.get_transaction.side_effect = _rpc_get_transaction
    horizon = MagicMock()
    horizon.return_value.transactions.return_value.transaction.side_effect = (
        lambda h: MagicMock(call=lambda: _horizon_call(h))
    )
    test_method = patch("dormmatch.escrow.Server", horizon)(test_method)
    return patch("dormmatch.escrow.SorobanServer", rpc)(test_method)


@override_settings(STELLAR_ESCROW_CONTRACT_ID=ESCROW_ID, STELLAR_XLM_TOKEN_ID=XLM_ID)
class EscrowVerificationTests(SimpleTestCase):
    @classmethod
    @fake_network
    def setUpClass(cls, *mocks):
        super().setUpClass()
        with override_settings(STELLAR_ESCROW_CONTRACT_ID=ESCROW_ID):
            cls.operator = escrow.fetch_call(HASH["open_pod"]).source
            cls.ana = escrow.fetch_call(HASH["deposit_first"]).source
            cls.dan = escrow.fetch_call(HASH["deposit_last"]).source
            cls.cara = escrow.fetch_call(HASH["refund"]).source

    # --- genuine calls ---------------------------------------------------

    @fake_network
    def test_open_pod(self, *mocks):
        opened = escrow.verify_open_pod(HASH["open_pod"], operator=self.operator, room_id=101)
        self.assertEqual((opened.chain_pod_id, opened.capacity, opened.deposit_stroops), (16, 4, AMOUNT))
        self.assertEqual(opened.deadline.tzinfo, timezone.utc)
        self.assertGreater(opened.call.fee_charged_stroops, 0)

    @fake_network
    def test_first_deposit_leaves_pod_open(self, *mocks):
        result = escrow.verify_deposit(HASH["deposit_first"], student=self.ana, chain_pod_id=16, amount_stroops=AMOUNT)
        self.assertEqual((result.seats_taken, result.capacity), (1, 4))
        self.assertFalse(result.fills_pod)
        self.assertFalse(result.call.from_horizon)

    @fake_network
    def test_last_deposit_fills_pod(self, *mocks):
        result = escrow.verify_deposit(HASH["deposit_last"], student=self.dan, chain_pod_id=16, amount_stroops=AMOUNT)
        self.assertTrue(result.fills_pod)

    @fake_network
    def test_release(self, *mocks):
        call = escrow.verify_release(HASH["release"], operator=self.operator, chain_pod_id=16)
        self.assertIsInstance(call.closed_at, datetime)

    @fake_network
    def test_cancel(self, *mocks):
        escrow.verify_cancel(HASH["cancel_pod"], operator=self.operator, chain_pod_id=17)

    @fake_network
    def test_refund(self, *mocks):
        escrow.verify_refund(HASH["refund"], student=self.cara, chain_pod_id=17, amount_stroops=AMOUNT)

    # --- rejected --------------------------------------------------------

    def assertFails(self, message, verify, tx_hash, **expected):
        with self.assertRaisesMessage(escrow.VerificationFailed, message):
            verify(tx_hash, **expected)

    @fake_network
    def test_deposit_claimed_by_another_student(self, *mocks):
        self.assertFails("don't match", escrow.verify_deposit, HASH["deposit_first"],
                         student=self.dan, chain_pod_id=16, amount_stroops=AMOUNT)

    @fake_network
    def test_deposit_reused_for_another_pod(self, *mocks):
        self.assertFails("don't match", escrow.verify_deposit, HASH["deposit_first"],
                         student=self.ana, chain_pod_id=17, amount_stroops=AMOUNT)

    @fake_network
    def test_deposit_of_the_wrong_amount(self, *mocks):
        self.assertFails("don't match", escrow.verify_deposit, HASH["deposit_first"],
                         student=self.ana, chain_pod_id=16, amount_stroops=AMOUNT * 2)

    @fake_network
    def test_other_function_passed_as_deposit(self, *mocks):
        self.assertFails("called release, not deposit", escrow.verify_deposit, HASH["release"],
                         student=self.ana, chain_pod_id=16, amount_stroops=AMOUNT)

    @fake_network
    def test_failed_transaction(self, *mocks):
        self.assertFails("failed on-chain", escrow.verify_refund, HASH["refund_failed"],
                         student=self.dan, chain_pod_id=17, amount_stroops=AMOUNT)

    @fake_network
    def test_release_by_another_wallet(self, *mocks):
        self.assertFails("different wallet", escrow.verify_release, HASH["release"],
                         operator=self.ana, chain_pod_id=16)

    @fake_network
    def test_pod_opened_for_another_room(self, *mocks):
        self.assertFails("don't match", escrow.verify_open_pod, HASH["open_pod"], operator=self.operator, room_id=102)

    @fake_network
    def test_another_contract(self, *mocks):
        with override_settings(STELLAR_ESCROW_CONTRACT_ID="C" + "A" * 55):
            self.assertFails("different contract", escrow.verify_deposit, HASH["deposit_first"],
                             student=self.ana, chain_pod_id=16, amount_stroops=AMOUNT)

    @fake_network
    def test_deposit_in_another_token(self, *mocks):
        with override_settings(STELLAR_XLM_TOKEN_ID="C" + "B" * 55):
            self.assertFails("expected XLM", escrow.verify_deposit, HASH["deposit_first"],
                             student=self.ana, chain_pod_id=16, amount_stroops=AMOUNT)

    def test_invalid_hash(self):
        self.assertFails("not a valid transaction hash", escrow.verify_deposit, "hello",
                         student="G", chain_pod_id=1, amount_stroops=1)

    @fake_network
    def test_unknown_hash_is_pending_not_failed(self, *mocks):
        with self.assertRaises(escrow.VerificationPending):
            escrow.verify_deposit(UNKNOWN, student=self.ana, chain_pod_id=16, amount_stroops=AMOUNT)

    @patch("dormmatch.escrow.SorobanServer")
    def test_rpc_outage_is_pending_not_failed(self, rpc):
        rpc.return_value.get_transaction.side_effect = ConnectionError("down")
        with self.assertRaises(escrow.VerificationPending):
            escrow.fetch_call(HASH["deposit_first"])

    # --- Horizon fallback (older than RPC's history) ----------------------

    @fake_network
    def test_old_deposit_checked_against_contract_state(self, *mocks):
        call = escrow.fetch_call(WEEK2_DEPOSIT)
        self.assertTrue(call.from_horizon)
        student, pod_id, amount = call.args
        pod = {"token": XLM_ID, "seats_taken": 1, "capacity": 4, "status": "Cancelled"}
        seat = {"amount": amount, "status": "Refunded", "student": student}
        with patch.object(escrow, "get_pod", return_value=pod), patch.object(escrow, "get_seat", return_value=seat):
            result = escrow.verify_deposit(WEEK2_DEPOSIT, student=student, chain_pod_id=pod_id, amount_stroops=amount)
        self.assertEqual(result.seats_taken, 1)

    @fake_network
    def test_old_deposit_without_a_seat_fails(self, *mocks):
        student, pod_id, amount = escrow.fetch_call(WEEK2_DEPOSIT).args
        pod = {"token": XLM_ID, "seats_taken": 0, "capacity": 4, "status": "Open"}
        with patch.object(escrow, "get_pod", return_value=pod), patch.object(escrow, "get_seat", return_value=None):
            self.assertFails("no matching deposit", escrow.verify_deposit, WEEK2_DEPOSIT,
                             student=student, chain_pod_id=pod_id, amount_stroops=amount)

    @fake_network
    def test_old_deposit_with_unreadable_contract_is_pending(self, *mocks):
        student, pod_id, amount = escrow.fetch_call(WEEK2_DEPOSIT).args
        with patch.object(escrow, "get_pod", side_effect=escrow.ContractReadError("down")):
            with self.assertRaises(escrow.VerificationPending):
                escrow.verify_deposit(WEEK2_DEPOSIT, student=student, chain_pod_id=pod_id, amount_stroops=amount)

    @fake_network
    def test_old_pod_cannot_be_opened(self, *mocks):
        student, *_ = escrow.fetch_call(WEEK2_DEPOSIT).args
        self.assertFails("too long ago", escrow.verify_open_pod, WEEK2_DEPOSIT, operator=student, room_id=1)


@override_settings(STELLAR_ESCROW_CONTRACT_ID=ESCROW_ID)
class EventScanWindowTests(SimpleTestCase):
    """RPC drops its oldest ledger every few seconds, even in the middle of a scan."""

    @patch("dormmatch.escrow.SorobanServer")
    def test_scan_survives_the_window_moving(self, server_class):
        window = {"oldest": 1_000, "latest": 121_000}

        def get_events(start_ledger=None, filters=None, cursor=None, limit=None):
            if start_ledger is not None and not window["oldest"] <= start_ledger <= window["latest"]:
                raise ValueError("startLedger must be within the ledger range")
            response = MagicMock(events=[], cursor=None, oldest_ledger=window["oldest"], latest_ledger=window["latest"])
            window["oldest"] += 1
            window["latest"] += 1
            return response

        server_class.return_value.get_latest_ledger.return_value.sequence = window["latest"]
        server_class.return_value.get_events.side_effect = get_events
        self.assertEqual(escrow.recent_event_hashes(), {})
