"""Tests for transaction monitoring (phase 6): ChainTransaction rows,
monitor_escrow, its audit and backfill, and the scheduled endpoint."""
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from stellar_sdk import Keypair

from . import escrow, monitor, settlement
from .models import BookingStatus, ChainTransaction, Pod, StellarTransaction
from .test_escrow import HASH, fake_network
from .test_escrow_views import ESCROW_ID, H1, H2, H3, EscrowEndpointTestCase, deposited, fake_call
from .tests import make_user

XLM_ID = "CDLZFC3SYJYDZT7K67VZ75HPJVIEUVNIXF47ZG2FB2RMQQVU2HHGCYSC"


@override_settings(STELLAR_ESCROW_CONTRACT_ID=ESCROW_ID, STELLAR_XLM_TOKEN_ID=XLM_ID)
class EventSummaryTests(EscrowEndpointTestCase):
    """Summaries decoded from real testnet transactions (recorded in test_data)."""

    @fake_network
    def test_deposit_summary_and_token(self, *mocks):
        call = escrow.fetch_call(HASH["deposit_last"])
        summary, events = monitor.summarize(call)
        self.assertEqual(summary, "seat paid in pod #16: 1 XLM (4/4)")
        self.assertEqual(monitor._token(call), XLM_ID)
        self.assertEqual({e["topics"][0] for e in events}, {"transfer", "deposited"})

    @fake_network
    def test_open_release_cancel_refund_summaries(self, *mocks):
        expected = {
            "open_pod": "pod #16 opened for room 101: 4 seats × 1 XLM",
            "release": "pod #16 released: 4 XLM to the operator",
            "cancel_pod": "pod #17 cancelled",
            "refund": "refund from pod #17: 1 XLM",
        }
        for name, text in expected.items():
            with self.subTest(name):
                self.assertEqual(monitor.summarize(escrow.fetch_call(HASH[name]))[0], text)


class MonitoringRowTests(EscrowEndpointTestCase):
    def setUp(self):
        super().setUp()
        self.booking = BookingStatus.objects.get(pk=self.hold().json()["booking_id"])

    def confirm(self, tx_hash=H1):
        return self.post("escrow_confirm_deposit", self.booking.pk, {"tx_hash": tx_hash})

    def test_verified_deposit_stores_ledger_metadata(self):
        call = fake_call(H1, events=[escrow.Event(ESCROW_ID, ["deposited", 16, self.wallet],
                                                  {"amount": 5_000_000, "seats_taken": 1, "capacity": 2})])
        with patch.object(escrow, "verify_deposit", return_value=escrow.Deposited(call=call, seats_taken=1, capacity=2)):
            self.confirm()
        row = ChainTransaction.objects.get(tx_hash=H1)
        self.assertEqual((row.status, row.function, row.chain_pod_id, row.booking_id, row.pod_id),
                         ("success", "deposit", 16, self.booking.pk, self.pod.pk))
        self.assertEqual((row.ledger, str(row.fee_xlm), row.contract_id, row.verified_via),
                         (100, "0.1200000", ESCROW_ID, "rpc"))
        self.assertEqual(row.event_summary, "seat paid in pod #16: 0.5 XLM (1/2)")
        self.assertIsNotNone(row.verified_at)
        self.assertEqual(row.submitted_by, self.student)

    @patch.object(escrow, "verify_deposit", side_effect=escrow.VerificationPending("not yet"))
    def test_pending_is_tracked_before_anything_changes(self, verify):
        self.confirm()
        row = ChainTransaction.objects.get(tx_hash=H1)
        self.assertEqual((row.status, row.checks, row.error), ("pending", 1, "not yet"))
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.book_status, "ForPayment")

    @patch.object(escrow, "verify_deposit", side_effect=escrow.TransactionFailed("The transaction failed on-chain."))
    def test_on_chain_failure_is_failed(self, verify):
        self.confirm()
        self.assertEqual(ChainTransaction.objects.get(tx_hash=H1).status, "failed")

    @patch.object(escrow, "verify_deposit", side_effect=escrow.VerificationFailed("details don't match"))
    def test_wrong_call_is_rejected(self, verify):
        self.confirm()
        row = ChainTransaction.objects.get(tx_hash=H1)
        self.assertEqual((row.status, row.error), ("rejected", "details don't match"))

    def test_invalid_hash_is_not_tracked(self):
        self.confirm("nope")
        self.assertFalse(ChainTransaction.objects.exists())

    def test_hash_tracked_for_another_action_is_refused(self):
        ChainTransaction.objects.create(tx_hash=H1, function="release", contract_id=ESCROW_ID, pod=self.pod)
        with patch.object(escrow, "verify_deposit") as verify:
            response = self.confirm(H1)
        self.assertIn("already submitted for something else", response.json()["error"])
        verify.assert_not_called()


class MonitorCommandTests(EscrowEndpointTestCase):
    def run_monitor(self, *args, events=None):
        out = StringIO()
        with patch.object(escrow, "recent_event_hashes", return_value=events or {}):
            call_command("monitor_escrow", *args, stdout=out)
        return out.getvalue()

    def pending_deposit(self, tx_hash=H1):
        booking = BookingStatus.objects.get(pk=self.hold().json()["booking_id"])
        with patch.object(escrow, "verify_deposit", side_effect=escrow.VerificationPending("not yet")):
            self.post("escrow_confirm_deposit", booking.pk, {"tx_hash": tx_hash})
        return booking

    def test_pending_row_is_verified_on_the_next_run(self):
        booking = self.pending_deposit()
        with patch.object(escrow, "verify_deposit", return_value=deposited(H1)):
            self.assertIn("verified 1", self.run_monitor())
        booking.refresh_from_db()
        self.assertEqual(booking.book_status, "Paid")
        self.assertEqual(ChainTransaction.objects.get(tx_hash=H1).status, "success")

    def test_hash_that_never_lands_is_given_up_after_an_hour(self):
        booking = self.pending_deposit()
        ChainTransaction.objects.update(first_seen_at=timezone.now() - timedelta(hours=2))
        with patch.object(escrow, "verify_deposit", side_effect=escrow.VerificationPending("not yet")):
            self.assertIn("gave up on 1", self.run_monitor())
        row = ChainTransaction.objects.get(tx_hash=H1)
        self.assertEqual((row.status, row.error), ("failed", "Never reached the ledger."))
        booking.refresh_from_db()
        self.assertEqual(booking.submitted_tx_hash, "")

    def test_running_twice_changes_nothing_more(self):
        self.pending_deposit()
        with patch.object(escrow, "verify_deposit", return_value=deposited(H1)):
            self.run_monitor()
            self.assertIn("verified 0", self.run_monitor())
        self.assertEqual(StellarTransaction.objects.filter(action="deposit").count(), 1)
        self.assertEqual(ChainTransaction.objects.count(), 1)

    def test_audit_passes_when_every_settlement_is_verified(self):
        self.paid_booking(tx_hash=H1)
        opened = fake_call(self.pod.open_tx_hash, "open_pod", source=self.operator_wallet)
        with patch.object(escrow, "fetch_call", return_value=opened):
            self.run_monitor("--backfill")
        self.assertIn("every Paid, Refunded, Released and Cancelled record matches", self.run_monitor("--audit"))

    def test_audit_flags_a_paid_booking_without_a_verified_transaction(self):
        booking = self.paid_booking(tx_hash=H1)
        ChainTransaction.objects.filter(tx_hash=H1).delete()
        output = self.run_monitor("--audit")
        self.assertIn("problem(s)", output)
        self.assertIn(f"deposit {H1[:10]}…: no verified transaction recorded", output)
        self.assertEqual(booking.book_status, "Paid")

    def test_backfill_records_settlements_from_before_monitoring(self):
        booking = self.paid_booking(tx_hash=H1)
        ChainTransaction.objects.all().delete()
        calls = {H1: fake_call(H1, "deposit", source=self.wallet),
                 self.pod.open_tx_hash: fake_call(self.pod.open_tx_hash, "open_pod", source=self.operator_wallet)}
        with patch.object(escrow, "fetch_call", side_effect=lambda h: calls[h]):
            output = self.run_monitor("--backfill")
        self.assertIn("backfilled deposit", output)
        row = ChainTransaction.objects.get(tx_hash=H1)
        self.assertEqual((row.status, row.booking_id, row.chain_pod_id), ("success", booking.pk, 16))

    def test_reconcile_escrow_still_works(self):
        out = StringIO()
        with patch.object(escrow, "recent_event_hashes", return_value={}):
            call_command("reconcile_escrow", stdout=out)
        self.assertIn("expired 0 hold(s)", out.getvalue())


class MonitorEndpointTests(EscrowEndpointTestCase):
    url = "/escrow/monitor/run/"

    def get(self, token=None):
        headers = {"HTTP_AUTHORIZATION": f"Bearer {token}"} if token else {}
        with patch.object(escrow, "recent_event_hashes", return_value={}):
            return self.client.get(self.url, **headers)

    @override_settings(CRON_SECRET="")
    def test_off_without_a_secret(self):
        self.assertEqual(self.get("anything").status_code, 404)

    @override_settings(CRON_SECRET="s3cret-value")
    def test_wrong_or_missing_token(self):
        self.client.logout()
        self.assertEqual(self.get().status_code, 401)
        self.assertEqual(self.get("wrong").status_code, 401)

    @override_settings(CRON_SECRET="s3cret-value")
    def test_runs_one_pass_with_the_audit(self):
        row = monitor.track("open_pod", self.pod.open_tx_hash, pod=self.pod, wallet=self.operator_wallet)
        monitor.mark_success(row, fake_call(self.pod.open_tx_hash, "open_pod", source=self.operator_wallet), pod=self.pod)
        self.client.logout()
        response = self.get("s3cret-value")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ok")
        self.assertEqual(response.json()["audit_problems"], 0)

    @override_settings(CRON_SECRET="s3cret-value")
    def test_reports_audit_problems(self):
        self.paid_booking(tx_hash=H1)
        ChainTransaction.objects.all().delete()
        self.client.logout()
        response = self.get("s3cret-value")
        self.assertEqual(response.status_code, 409)
        self.assertGreater(response.json()["audit_problems"], 0)


class RedeployTests(EscrowEndpointTestCase):
    """After a redeploy, the new contract's pods start at #1 again."""

    def test_same_pod_number_in_two_contracts(self):
        from .tests import make_pod
        old = make_pod(self.dorm, chain_pod_id=16, contract_id="C" + "O" * 55, open_tx_hash="e" * 64)
        self.assertEqual(Pod.objects.filter(chain_pod_id=16).count(), 2)
        self.assertEqual(settlement.current_pod(self.dorm), self.pod)
        self.assertNotIn(old, settlement.live_pods())

    def test_pods_of_an_old_contract_take_no_new_seats(self):
        Pod.objects.filter(pk=self.pod.pk).update(contract_id="C" + "O" * 55)
        self.assertEqual(self.hold().status_code, 404)
