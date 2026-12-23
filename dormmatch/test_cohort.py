"""Tests for tester readiness (phase 6): the post-test survey, the staff
progress page against the SOW targets, and the survey CSV export."""
from datetime import timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone
from stellar_sdk import Keypair

from . import progress
from .models import BookingStatus, ChainTransaction, Pod, TesterFeedback
from .test_escrow_views import H1, H2, H3, EscrowEndpointTestCase
from .tests import make_dorm, make_pod, make_user


def by_label(start):
    return next(m for m in progress.metrics() if m['label'].startswith(start))


class SurveyTests(EscrowEndpointTestCase):
    def page(self):
        return self.client.get(reverse("booking-status")).content.decode()

    def answer(self, **data):
        return self.client.post(reverse("tester_feedback"), {"rating": 5, "wallet_setup": "easy",
                                                             "trust_escrow": "True", "comment": "Smooth", **data})

    def test_no_survey_before_a_verified_deposit(self):
        self.hold()
        self.assertNotIn("How did it go?", self.page())

    def test_survey_shows_after_a_verified_deposit(self):
        self.paid_booking()
        page = self.page()
        self.assertIn("How did it go?", page)
        self.assertIn(reverse("tester_feedback"), page)

    def test_answer_is_saved_against_the_booking_and_wallet(self):
        booking = self.paid_booking()
        self.answer()
        f = TesterFeedback.objects.get()
        self.assertEqual((f.rating, f.wallet_setup, f.trust_escrow, f.comment), (5, "easy", True, "Smooth"))
        self.assertEqual((f.booking_id, f.wallet_address), (booking.pk, self.wallet))
        self.assertNotIn("How did it go?", self.page())

    def test_one_answer_per_tester(self):
        self.paid_booking()
        self.answer()
        self.answer(rating=1)
        self.assertEqual(TesterFeedback.objects.get().rating, 5)

    def test_rating_is_required(self):
        self.paid_booking()
        self.answer(rating="")
        self.assertFalse(TesterFeedback.objects.exists())

    def test_cannot_answer_without_a_deposit(self):
        self.answer()
        self.assertFalse(TesterFeedback.objects.exists())


class ProgressTests(EscrowEndpointTestCase):
    def setUp(self):
        super().setUp()
        self.staff = make_user("operator", wallet=self.operator_wallet)
        self.staff.is_staff = True
        self.staff.save()

    def test_students_cannot_see_it(self):
        self.assertEqual(self.client.get(reverse("operator_progress")).status_code, 403)
        self.assertEqual(self.client.get(reverse("feedback_csv")).status_code, 403)

    def test_counts_come_from_verified_records(self):
        self.paid_booking(tx_hash=H1)
        self.paid_booking(make_user("ben", wallet=Keypair.random().public_key), tx_hash=H2)
        self.assertEqual(by_label("External testers")['value'], 2)
        self.assertEqual(by_label("Verified escrow deposits")['value'], 2)
        self.assertEqual(by_label("Verified testnet transactions")['value'], 2)
        self.assertEqual(by_label("Tester wallets")['value'], 2)  # staff wallet not counted
        self.assertTrue(by_label("Paid bookings without")['met'])

    def test_a_paid_booking_without_verification_is_flagged(self):
        self.paid_booking(tx_hash=H1)
        ChainTransaction.objects.all().delete()
        metric = by_label("Paid bookings without")
        self.assertEqual((metric['value'], metric['met']), (1, False))

    def test_full_released_pods_and_refund_scenarios(self):
        big = make_dorm(capacity=4, dorm_name="Four Beds")
        make_pod(big, chain_pod_id=40, status="Released", release_tx_hash=H3)
        self.paid_booking(tx_hash=H1)
        BookingStatus.objects.update(book_status="Refunded", refund_tx_hash=H2)
        Pod.objects.filter(pk=self.pod.pk).update(status="Cancelled")
        self.assertEqual(by_label("Shared pods filled")['value'], 1)
        self.assertEqual(by_label("Refund scenarios")['display'], "1 (0 expiry, 1 cancel)")

    def test_survey_average(self):
        self.paid_booking()
        self.client.post(reverse("tester_feedback"), {"rating": 4})
        metric = by_label("Average rating")
        self.assertEqual((metric['value'], metric['met']), (4.0, True))

    def test_page_and_csv_for_staff(self):
        self.paid_booking()
        self.client.post(reverse("tester_feedback"), {"rating": 5, "comment": "Great, a, b"})
        self.client.force_login(self.staff)
        page = self.client.get(reverse("operator_progress")).content.decode()
        self.assertIn("targets met", page)
        self.assertIn("External testers who booked and paid a deposit", page)
        csv = self.client.get(reverse("feedback_csv"))
        self.assertEqual(csv["Content-Type"], "text/csv")
        body = csv.content.decode()
        self.assertIn("rating", body.splitlines()[0])
        self.assertIn('"Great, a, b"', body)
        self.assertIn(self.wallet, body)


class TransactionExportTests(EscrowEndpointTestCase):
    def rows(self):
        import csv
        return list(csv.DictReader(self.client.get(reverse("transactions_csv")).content.decode("utf-8-sig").splitlines()))

    def staff(self):
        boss = make_user("boss")
        boss.is_staff = True
        boss.save()
        self.client.force_login(boss)

    def test_students_and_visitors_cannot_download_it(self):
        self.assertEqual(self.client.get(reverse("transactions_csv")).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("transactions_csv")).status_code, 302)

    def test_lists_only_verified_transactions_grouped_by_pod(self):
        def tx(char, pod, ledger, status="success"):
            ChainTransaction.objects.create(tx_hash=char * 64, function="deposit", status=status, contract_id="C1",
                                            chain_pod_id=pod, ledger=ledger, invoking_wallet=self.wallet)
        tx("a", 2, 10), tx("b", 1, 30), tx("c", 1, 20), tx("d", 1, 5, "pending"), tx("e", 1, 6, "rejected")
        self.staff()
        rows = self.rows()
        self.assertEqual([r["tx_hash"][0] for r in rows], ["c", "b", "a"])
        self.assertEqual([r["pod"] for r in rows], ["1", "1", "2"])
        self.assertTrue(rows[0]["explorer_url"].endswith("/tx/" + "c" * 64))
        self.assertIn("3 transactions", self.client.get(reverse("operator_progress")).content.decode())

    def test_says_who_made_it_without_naming_them(self):
        booking = self.paid_booking()
        ChainTransaction.objects.update(submitted_by=booking.user_id)
        self.staff()
        page = self.client.get(reverse("transactions_csv")).content.decode()
        self.assertEqual({r["made_by"] for r in self.rows()}, {"student"})
        self.assertNotIn(booking.user_id.get_username(), page)

    def test_survey_text_cannot_run_as_a_spreadsheet_formula(self):
        self.paid_booking()
        self.client.post(reverse("tester_feedback"), {"rating": 5, "wallet_setup": "easy", "trust_escrow": "True",
                                                      "comment": "=HYPERLINK(1)"})
        self.staff()
        self.assertIn("'=HYPERLINK(1)", self.client.get(reverse("feedback_csv")).content.decode())
