"""Endpoint tests for the DormEscrow flow. The Stellar checks themselves are
tested in test_escrow.py; here escrow.verify_* are replaced by fakes."""
import json
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from stellar_sdk import Keypair

from . import escrow, settlement
from .models import BookingStatus, Pod, StellarTransaction
from .tests import make_dorm, make_pod, make_user

ESCROW_ID = "CAY6XZGIXJD4J7CFKYB4M5IHLFCUIKWWGF6I2IXLYCVPYWC7CNZE3XTN"
H1, H2, H3 = "a" * 64, "b" * 64, "c" * 64


def fake_call(tx_hash, function="deposit", events=None, source=None):
    """A verified call as escrow.verify_* returns it (fee 0.12 XLM, ledger 100)."""
    return escrow.FinalizedCall(
        tx_hash=tx_hash, ledger=100, closed_at=datetime(2026, 12, 22, tzinfo=dt_timezone.utc),
        source=source or Keypair.random().public_key, contract_id=ESCROW_ID, function=function, args=[],
        fee_charged_stroops=1_200_000, events=events if events is not None else [],
    )


def deposited(tx_hash, seats_taken=1, capacity=2, source=None):
    return escrow.Deposited(call=fake_call(tx_hash, source=source), seats_taken=seats_taken, capacity=capacity)


@override_settings(STELLAR_ESCROW_CONTRACT_ID=ESCROW_ID)
class EscrowEndpointTestCase(TestCase):
    def setUp(self):
        self.dorm = make_dorm(capacity=2, price_xlm=Decimal("0.5"))
        self.operator_wallet = Keypair.random().public_key
        self.pod = make_pod(self.dorm, chain_pod_id=16)
        Pod.objects.filter(pk=self.pod.pk).update(operator_address=self.operator_wallet)
        self.pod.refresh_from_db()
        self.wallet = Keypair.random().public_key
        self.student = make_user("ana", wallet=self.wallet)
        self.client.force_login(self.student)

    def post(self, name, pk, body=None):
        return self.client.post(reverse(name, args=[pk]), json.dumps(body or {}), content_type="application/json")

    def hold(self, user=None):
        if user:
            self.client.force_login(user)
        return self.post("escrow_hold_seat", self.pod.pk)

    def paid_booking(self, user=None, tx_hash=H1):
        user = user or self.student
        booking = settlement.create_hold(pod=self.pod, user=user, wallet=user.customer_profile.stellar_address)
        with patch.object(escrow, "verify_deposit", return_value=deposited(tx_hash, source=booking.wallet_address)):
            return settlement.confirm_deposit(booking, tx_hash)


class HoldTests(EscrowEndpointTestCase):
    def test_hold_locks_the_deposit_and_returns_the_call(self):
        response = self.hold()
        self.assertEqual(response.status_code, 200)
        data = response.json()
        booking = BookingStatus.objects.get(pk=data["booking_id"])
        self.assertEqual(booking.book_status, "ForPayment")
        self.assertEqual(booking.amount_xlm, Decimal("0.5"))
        self.assertEqual(booking.wallet_address, self.wallet)
        self.assertEqual(data["call"], {"function": "deposit", "student": self.wallet, "pod_id": 16,
                                        "amount_stroops": 5_000_000})
        self.assertEqual(data["contract_id"], ESCROW_ID)
        self.assertGreater(booking.quote_expires_at, timezone.now() + timedelta(minutes=9))

    def test_asking_again_returns_the_same_hold(self):
        first = self.hold().json()["booking_id"]
        self.assertEqual(self.hold().json()["booking_id"], first)
        self.assertEqual(BookingStatus.objects.count(), 1)

    def test_no_seat_when_paid_and_held_seats_fill_the_pod(self):
        self.paid_booking(make_user("ben", wallet=Keypair.random().public_key))
        self.hold(make_user("cara", wallet=Keypair.random().public_key))
        response = self.hold(self.student)
        self.assertEqual(response.status_code, 400)
        self.assertIn("taken", response.json()["error"])

    def test_expired_holds_free_their_seat(self):
        self.hold(make_user("ben", wallet=Keypair.random().public_key))
        self.hold(make_user("cara", wallet=Keypair.random().public_key))
        BookingStatus.objects.update(quote_expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.hold(self.student).status_code, 200)

    def test_one_seat_per_student(self):
        self.paid_booking()
        response = self.hold()
        self.assertEqual(response.status_code, 400)
        self.assertIn("already have a seat", response.json()["error"])

    def test_pod_past_deadline(self):
        Pod.objects.filter(pk=self.pod.pk).update(deadline=timezone.now() - timedelta(seconds=1))
        self.assertIn("no longer taking deposits", self.hold().json()["error"])

    def test_needs_a_linked_wallet(self):
        response = self.hold(make_user("nowallet"))
        self.assertIn("Link your Stellar wallet", response.json()["error"])

    def test_gender_policy(self):
        self.dorm.gender_policy = "Men"
        self.dorm.save()
        self.assertIn("men only", self.hold().json()["error"])

    def test_login_required(self):
        self.client.logout()
        self.assertEqual(self.hold().status_code, 302)

    @override_settings(STELLAR_ESCROW_CONTRACT_ID="")
    def test_disabled_without_contract(self):
        self.assertIn("not enabled", self.hold().json()["error"])


class DepositTests(EscrowEndpointTestCase):
    def setUp(self):
        super().setUp()
        self.booking = BookingStatus.objects.get(pk=self.hold().json()["booking_id"])

    def confirm(self, tx_hash=H1, booking=None):
        return self.post("escrow_confirm_deposit", (booking or self.booking).pk, {"tx_hash": tx_hash})

    @patch.object(escrow, "verify_deposit", return_value=deposited(H1))
    def test_verified_deposit_marks_paid(self, verify):
        response = self.confirm()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["booking_status"], "Paid")
        self.assertIn(H1, response.json()["explorer_url"])
        verify.assert_called_once_with(H1, student=self.wallet, chain_pod_id=16, amount_stroops=5_000_000)
        self.booking.refresh_from_db()
        self.assertEqual((self.booking.book_status, self.booking.deposit_tx_hash), ("Paid", H1))
        self.assertIsNotNone(self.booking.verified_at)
        self.assertIsNone(self.booking.quote_expires_at)
        row = StellarTransaction.objects.get()
        self.assertEqual((row.action, row.transfer, row.amount_xlm, row.fee_xlm, row.pod_id),
                         ("deposit", "escrow", Decimal("0.5"), Decimal("0.12"), self.pod.pk))

    @patch.object(escrow, "verify_deposit", return_value=deposited(H1))
    def test_same_hash_twice_changes_nothing(self, verify):
        self.confirm()
        self.assertEqual(self.confirm().status_code, 200)
        verify.assert_called_once()
        self.assertEqual(StellarTransaction.objects.count(), 1)

    @patch.object(escrow, "verify_deposit", return_value=deposited(H1, seats_taken=2, capacity=2))
    def test_last_seat_marks_the_pod_full(self, verify):
        self.assertEqual(self.confirm().json()["pod_status"], "Full")

    def test_hash_already_used_by_another_booking(self):
        self.paid_booking(make_user("ben", wallet=Keypair.random().public_key), tx_hash=H1)
        with patch.object(escrow, "verify_deposit") as verify:
            response = self.confirm(H1)
        self.assertIn("already used", response.json()["error"])
        verify.assert_not_called()

    @patch.object(escrow, "verify_deposit", side_effect=escrow.VerificationPending("not on the ledger yet"))
    def test_pending_keeps_the_hash_for_retry(self, verify):
        response = self.confirm()
        self.assertEqual(response.status_code, 202)
        self.booking.refresh_from_db()
        self.assertEqual((self.booking.book_status, self.booking.submitted_tx_hash), ("ForPayment", H1))

    @patch.object(escrow, "verify_deposit", side_effect=escrow.VerificationFailed("details don't match"))
    def test_failed_verification_changes_nothing(self, verify):
        response = self.confirm()
        self.assertEqual(response.status_code, 400)
        self.assertIn("don't match", response.json()["error"])
        self.booking.refresh_from_db()
        self.assertEqual(self.booking.book_status, "ForPayment")
        self.assertFalse(StellarTransaction.objects.exists())

    @patch.object(escrow, "verify_deposit", return_value=deposited(H1))
    def test_deposit_after_the_hold_expired_still_counts(self, verify):
        BookingStatus.objects.filter(pk=self.booking.pk).update(book_status="Expired")
        self.assertEqual(self.confirm().json()["booking_status"], "Paid")

    def test_another_students_booking_is_not_found(self):
        self.client.force_login(make_user("ben", wallet=Keypair.random().public_key))
        self.assertEqual(self.confirm().status_code, 404)

    def test_invalid_hash(self):
        self.assertIn("not a valid transaction hash", self.confirm("nope").json()["error"])


class RefundTests(EscrowEndpointTestCase):
    def refund(self, booking, tx_hash=H2):
        return self.post("escrow_confirm_refund", booking.pk, {"tx_hash": tx_hash})

    def test_refund_of_a_paid_seat(self):
        booking = self.paid_booking()
        with patch.object(escrow, "verify_refund", return_value=fake_call(H2)) as verify:
            response = self.refund(booking)
        self.assertEqual(response.json()["booking_status"], "Refunded")
        verify.assert_called_once_with(H2, student=self.wallet, chain_pod_id=16, amount_stroops=5_000_000)
        self.assertTrue(StellarTransaction.objects.filter(action="refund", transfer="refund").exists())

    def test_unpaid_hold_cannot_be_refunded(self):
        booking = BookingStatus.objects.get(pk=self.hold().json()["booking_id"])
        self.assertIn("Only a paid seat", self.refund(booking).json()["error"])

    def test_deposit_hash_cannot_be_reused_as_refund(self):
        booking = self.paid_booking(tx_hash=H1)
        self.assertIn("already used", self.refund(booking, H1).json()["error"])


class OperatorTests(EscrowEndpointTestCase):
    def setUp(self):
        super().setUp()
        self.staff = make_user("operator", wallet=self.operator_wallet)
        self.staff.is_staff = True
        self.staff.save()

    def opened(self, tx_hash=H3, chain_pod_id=17):
        return escrow.PodOpened(call=fake_call(tx_hash), chain_pod_id=chain_pod_id, room_id=self.dorm.pk,
                                capacity=2, deposit_stroops=5_000_000,
                                deadline=datetime(2027, 1, 1, tzinfo=dt_timezone.utc))

    def test_students_cannot_run_pods(self):
        self.assertEqual(self.post("escrow_open_pod", self.dorm.pk, {"tx_hash": H3}).status_code, 403)
        self.assertEqual(self.post("escrow_release", self.pod.pk, {"tx_hash": H3}).status_code, 403)

    def test_open_pod_records_the_pod(self):
        self.client.force_login(self.staff)
        with patch.object(escrow, "verify_open_pod", return_value=self.opened()) as verify:
            response = self.post("escrow_open_pod", self.dorm.pk, {"tx_hash": H3})
            again = self.post("escrow_open_pod", self.dorm.pk, {"tx_hash": H3})
        self.assertEqual(response.json()["chain_pod_id"], 17)
        self.assertEqual(again.json()["chain_pod_id"], 17)
        verify.assert_called_once_with(H3, operator=self.operator_wallet, room_id=self.dorm.pk)
        pod = Pod.objects.get(chain_pod_id=17)
        self.assertEqual((pod.capacity, pod.deposit_xlm, pod.operator_address),
                         (2, Decimal("0.5"), self.operator_wallet))

    def test_release_pays_every_seat(self):
        self.paid_booking(tx_hash=H1)
        self.paid_booking(make_user("ben", wallet=Keypair.random().public_key), tx_hash=H2)
        self.client.force_login(self.staff)
        with patch.object(escrow, "verify_release", return_value=fake_call(H3)) as verify:
            response = self.post("escrow_release", self.pod.pk, {"tx_hash": H3})
        self.assertEqual(response.json()["pod_status"], "Released")
        verify.assert_called_once_with(H3, operator=self.operator_wallet, chain_pod_id=16)
        self.assertEqual(StellarTransaction.objects.filter(action="release").count(), 2)

    def test_only_the_pods_operator_can_release(self):
        other = make_user("other-staff", wallet=Keypair.random().public_key)
        other.is_staff = True
        other.save()
        self.client.force_login(other)
        self.assertEqual(self.post("escrow_release", self.pod.pk, {"tx_hash": H3}).status_code, 403)

    def test_cancel_ends_unpaid_holds(self):
        self.hold()
        self.client.force_login(self.staff)
        with patch.object(escrow, "verify_cancel", return_value=fake_call(H3)):
            response = self.post("escrow_cancel", self.pod.pk, {"tx_hash": H3})
        self.assertEqual(response.json()["pod_status"], "Cancelled")
        self.assertEqual(BookingStatus.objects.get().book_status, "Expired")
        self.pod.refresh_from_db()
        self.assertTrue(self.pod.allows_refunds)


class ExpireHoldsTests(EscrowEndpointTestCase):
    def test_only_stale_unsubmitted_holds_expire(self):
        stale = BookingStatus.objects.get(pk=self.hold().json()["booking_id"])
        submitted = settlement.create_hold(pod=self.pod, user=make_user("ben", wallet=Keypair.random().public_key),
                                           wallet=Keypair.random().public_key)
        BookingStatus.objects.update(quote_expires_at=timezone.now() - timedelta(seconds=1))
        BookingStatus.objects.filter(pk=submitted.pk).update(submitted_tx_hash=H1)
        self.assertEqual(settlement.expire_holds(), 1)
        stale.refresh_from_db()
        self.assertEqual(stale.book_status, "Expired")


CHAIN_POD = {"status": "Open", "seats_taken": 1, "seats_refunded": 0, "capacity": 2}


@patch.object(escrow, "get_pod", return_value=CHAIN_POD)
class StudentPageTests(EscrowEndpointTestCase):
    def room_page(self):
        return self.client.get(reverse("waitlist_detail", args=[self.dorm.pk]))

    def test_room_page_shows_live_seats_and_pay_button(self, get_pod):
        page = self.room_page().content.decode()
        get_pod.assert_called_with(16)
        self.assertIn("1 of 2 seats paid", page)
        self.assertIn("read live from the contract", page)
        self.assertIn('data-escrow-action="pay"', page)
        self.assertIn(reverse("escrow_hold_seat", args=[self.pod.pk]), page)
        self.assertIn("Pay 0.5 XLM", page)
        self.assertIn('id="escrow-config"', page)

    def test_room_page_falls_back_to_records_when_contract_is_unreachable(self, get_pod):
        get_pod.side_effect = escrow.ContractReadError("down")
        self.paid_booking(make_user("ben", wallet=Keypair.random().public_key))
        page = self.room_page().content.decode()
        self.assertIn("1 of 2 seats paid", page)
        self.assertIn("from our verified records", page)

    def test_room_without_a_pod(self, get_pod):
        Pod.objects.filter(pk=self.pod.pk).update(status="Cancelled")
        page = self.room_page().content.decode()
        self.assertIn("Not open for deposits yet", page)
        self.assertNotIn("data-escrow-action", page)

    def test_paid_student_sees_their_seat_not_the_button(self, get_pod):
        self.paid_booking()
        page = self.room_page().content.decode()
        self.assertIn("You have a paid seat", page)
        self.assertNotIn('data-escrow-action="pay"', page)

    def test_student_with_an_unfinished_hold_can_finish(self, get_pod):
        self.hold()
        self.assertIn("Finish paying 0.5 XLM", self.room_page().content.decode())

    def test_pod_with_no_free_seat(self, get_pod):
        self.paid_booking(make_user("ben", wallet=Keypair.random().public_key))
        self.hold(make_user("cara", wallet=Keypair.random().public_key))
        self.client.force_login(self.student)
        self.assertIn("Every seat is paid or being paid for", self.room_page().content.decode())

    def test_receipt_and_refund_button_on_booking_page(self, get_pod):
        booking = self.paid_booking(tx_hash=H1)
        Pod.objects.filter(pk=self.pod.pk).update(status="Cancelled")
        page = self.client.get(reverse("booking-status")).content.decode()
        self.assertIn(f"/tx/{H1}", page)
        self.assertIn("Verified on the ledger", page)
        self.assertIn('data-escrow-action="refund"', page)
        self.assertIn(reverse("escrow_confirm_refund", args=[booking.pk]), page)

    def test_no_refund_button_while_pod_is_open(self, get_pod):
        self.paid_booking()
        self.assertNotIn('data-escrow-action="refund"', self.client.get(reverse("booking-status")).content.decode())

    def test_lapsed_hold_reads_expired(self, get_pod):
        self.hold()
        BookingStatus.objects.update(quote_expires_at=timezone.now() - timedelta(seconds=1))
        page = self.client.get(reverse("booking-status")).content.decode()
        self.assertIn(">Expired<", page)
        self.assertNotIn("Finish paying", page)

    @override_settings(STELLAR_ESCROW_CONTRACT_ID="")
    def test_old_flow_when_escrow_is_off(self, get_pod):
        page = self.room_page().content.decode()
        self.assertNotIn("data-escrow-action", page)
        get_pod.assert_not_called()


class OperatorPageTests(EscrowEndpointTestCase):
    def setUp(self):
        super().setUp()
        self.staff = make_user("operator", wallet=self.operator_wallet)
        self.staff.is_staff = True
        self.staff.save()
        self.empty_room = make_dorm(room_type="Solo", capacity=1, dorm_name="Empty Solo", price_xlm=Decimal("1.5"))

    def page(self):
        return self.client.get(reverse("operator_pods"))

    def test_students_are_refused(self):
        self.assertEqual(self.page().status_code, 403)

    def test_room_without_a_pod_offers_open_pod(self):
        self.client.force_login(self.staff)
        page = self.page().content.decode()
        self.assertIn(f'data-room-id="{self.empty_room.pk}" data-capacity="1"', page)
        self.assertIn('data-deposit-stroops="15000000"', page)
        self.assertIn(reverse("escrow_open_pod", args=[self.empty_room.pk]), page)
        self.assertIn("2 minutes (test)", page)

    def test_open_pod_offers_cancel_but_not_release(self):
        self.client.force_login(self.staff)
        page = self.page().content.decode()
        self.assertIn(reverse("escrow_cancel", args=[self.pod.pk]), page)
        self.assertNotIn(reverse("escrow_release", args=[self.pod.pk]), page)
        self.assertNotIn(f'data-room-id="{self.dorm.pk}"', page)  # room already has a live pod

    def test_full_pod_offers_release(self):
        self.paid_booking(tx_hash=H1)
        self.paid_booking(make_user("ben", wallet=Keypair.random().public_key), tx_hash=H2)
        Pod.objects.filter(pk=self.pod.pk).update(status="Full")
        self.client.force_login(self.staff)
        page = self.page().content.decode()
        self.assertIn(reverse("escrow_release", args=[self.pod.pk]), page)
        self.assertIn("Release 2 deposits", page)

    def test_expired_pod_lets_the_room_open_a_new_one(self):
        Pod.objects.filter(pk=self.pod.pk).update(deadline=timezone.now() - timedelta(seconds=1))
        self.client.force_login(self.staff)
        self.assertIn(f'data-room-id="{self.dorm.pk}"', self.page().content.decode())

    def test_another_operators_pod_has_no_buttons(self):
        other = make_user("other-staff", wallet=Keypair.random().public_key)
        other.is_staff = True
        other.save()
        self.client.force_login(other)
        page = self.page().content.decode()
        self.assertIn("Opened by another operator wallet", page)
        self.assertNotIn(reverse("escrow_cancel", args=[self.pod.pk]), page)

    def test_staff_without_a_wallet_is_asked_to_link_one(self):
        nowallet = make_user("staff-nowallet")
        nowallet.is_staff = True
        nowallet.save()
        self.client.force_login(nowallet)
        page = self.page().content.decode()
        self.assertIn("Link the operator wallet", page)
        self.assertNotIn("data-escrow-action", page)

    def test_closed_pods_are_listed(self):
        Pod.objects.filter(pk=self.pod.pk).update(status="Released", release_tx_hash=H3)
        self.client.force_login(self.staff)
        page = self.page().content.decode()
        self.assertIn(f"/tx/{H3}", page)
        self.assertIn("Released", page)


class ReconcileCommandTests(EscrowEndpointTestCase):
    def run_command(self, events=None, *args):
        from io import StringIO
        from django.core.management import call_command
        out = StringIO()
        with patch.object(escrow, "recent_event_hashes", return_value=events or {}):
            call_command("reconcile_escrow", *args, stdout=out)
        return out.getvalue()

    def held(self):
        return BookingStatus.objects.get(pk=self.hold().json()["booking_id"])

    def test_expires_lapsed_holds(self):
        booking = self.held()
        BookingStatus.objects.update(quote_expires_at=timezone.now() - timedelta(seconds=1))
        self.assertIn("expired 1 hold", self.run_command())
        booking.refresh_from_db()
        self.assertEqual(booking.book_status, "Expired")

    def test_retries_a_reported_hash(self):
        booking = self.held()
        BookingStatus.objects.filter(pk=booking.pk).update(submitted_tx_hash=H1)
        with patch.object(escrow, "verify_deposit", return_value=deposited(H1)):
            output = self.run_command()
        self.assertIn("verified 1", output)
        booking.refresh_from_db()
        self.assertEqual((booking.book_status, booking.deposit_tx_hash), ("Paid", H1))

    def test_reported_hash_still_pending_is_kept(self):
        booking = self.held()
        BookingStatus.objects.filter(pk=booking.pk).update(submitted_tx_hash=H1)
        with patch.object(escrow, "verify_deposit", side_effect=escrow.VerificationPending("not yet")):
            self.assertIn("still pending 1", self.run_command())
        booking.refresh_from_db()
        self.assertEqual(booking.submitted_tx_hash, H1)

    def test_reported_hash_never_landing_is_dropped_after_an_hour(self):
        booking = self.held()
        BookingStatus.objects.filter(pk=booking.pk).update(
            submitted_tx_hash=H1, quote_expires_at=timezone.now() - timedelta(hours=2))
        with patch.object(escrow, "verify_deposit", side_effect=escrow.VerificationPending("not yet")):
            self.run_command()
        booking.refresh_from_db()
        self.assertEqual(booking.submitted_tx_hash, "")

    def test_rejected_reported_hash_is_dropped(self):
        booking = self.held()
        BookingStatus.objects.filter(pk=booking.pk).update(submitted_tx_hash=H1)
        with patch.object(escrow, "verify_deposit", side_effect=escrow.VerificationFailed("wrong pod")):
            self.assertIn("rejected 1", self.run_command())
        booking.refresh_from_db()
        self.assertEqual((booking.book_status, booking.submitted_tx_hash), ("ForPayment", ""))

    def test_finds_a_deposit_whose_hash_never_arrived(self):
        booking = self.held()
        events = {("deposited", 16, self.wallet): H2}
        with patch.object(escrow, "verify_deposit", return_value=deposited(H2)) as verify:
            self.assertIn("missed deposit", self.run_command(events))
        verify.assert_called_once_with(H2, student=self.wallet, chain_pod_id=16, amount_stroops=5_000_000)
        booking.refresh_from_db()
        self.assertEqual(booking.deposit_tx_hash, H2)

    def test_finds_a_missed_refund(self):
        booking = self.paid_booking(tx_hash=H1)
        with patch.object(escrow, "verify_refund", return_value=fake_call(H2)):
            self.run_command({("refunded", 16, self.wallet): H2})
        booking.refresh_from_db()
        self.assertEqual(booking.book_status, "Refunded")

    def test_finds_a_missed_release(self):
        staff = make_user("operator", wallet=self.operator_wallet)
        StellarTransaction.objects.create(tx_hash="d" * 64, action="open_pod", transfer="none", amount_xlm=0,
                                          dorm=self.dorm, pod=self.pod, user=staff)
        self.paid_booking(tx_hash=H1)
        with patch.object(escrow, "verify_release", return_value=fake_call(H3)) as verify:
            self.run_command({("released", 16): H3})
        verify.assert_called_once_with(H3, operator=self.operator_wallet, chain_pod_id=16)
        self.pod.refresh_from_db()
        self.assertEqual(self.pod.status, "Released")

    def test_dry_run_changes_nothing(self):
        booking = self.held()
        BookingStatus.objects.update(quote_expires_at=timezone.now() - timedelta(seconds=1))
        with patch.object(escrow, "verify_deposit") as verify:
            output = self.run_command({("deposited", 16, self.wallet): H2}, "--dry-run")
        verify.assert_not_called()
        self.assertIn("Dry run", output)
        booking.refresh_from_db()
        self.assertEqual(booking.book_status, "ForPayment")

    def test_running_twice_is_harmless(self):
        booking = self.held()
        events = {("deposited", 16, self.wallet): H2}
        with patch.object(escrow, "verify_deposit", return_value=deposited(H2)):
            self.run_command(events)
            self.assertIn("verified 0", self.run_command(events))
        self.assertEqual(StellarTransaction.objects.filter(action="deposit").count(), 1)


class CleanupTests(EscrowEndpointTestCase):
    """Phase 5 cutover: DormEscrow is the only booking flow."""

    def test_old_booking_endpoints_are_gone(self):
        from django.urls import NoReverseMatch
        for name in ("stellar_prepare_booking", "stellar_submit_booking"):
            with self.assertRaises(NoReverseMatch):
                reverse(name, args=[1])

    def test_no_stellar_secret_setting(self):
        from django.conf import settings
        self.assertFalse(hasattr(settings, "STELLAR_ADMIN_SECRET"))

    @patch.object(escrow, "get_pod", return_value={"status": "Open", "seats_taken": 1, "seats_refunded": 0, "capacity": 2})
    def test_waitlist_lists_students_with_a_paid_seat(self, get_pod):
        resident = make_user("paolo", gender="Cisgender Male", wallet=Keypair.random().public_key)
        self.paid_booking(resident)
        page = self.client.get(reverse("waitlist_detail", args=[self.dorm.pk])).content.decode()
        self.assertIn("Cisgender Male", page)
        self.assertIn("UST", page)

    def test_ledger_admin_is_read_only_and_links_to_explorer(self):
        from django.contrib.auth import get_user_model
        self.paid_booking(tx_hash=H1)
        boss = get_user_model().objects.create_superuser(username="boss", email="b@example.com", password="pw")
        self.client.force_login(boss)
        page = self.client.get(reverse("admin:dormmatch_stellartransaction_changelist"))
        self.assertContains(page, f"/tx/{H1}")
        self.assertNotContains(page, "Add stellar transaction")
        self.assertEqual(self.client.get(reverse("admin:dormmatch_stellartransaction_add")).status_code, 403)
        self.assertEqual(self.client.get(reverse("admin:dormmatch_pod_changelist")).status_code, 200)


class ReleasedRoomTests(EscrowEndpointTestCase):
    def test_room_with_a_released_pod_reads_fully_booked_and_lists_residents(self):
        resident = make_user("paolo", gender="Cisgender Male", wallet=Keypair.random().public_key)
        self.paid_booking(resident)
        Pod.objects.filter(pk=self.pod.pk).update(status="Released", release_tx_hash=H3)
        page = self.client.get(reverse("waitlist_detail", args=[self.dorm.pk])).content.decode()
        self.assertIn("Fully booked", page)
        self.assertIn(f"/tx/{H3}", page)
        self.assertIn("Cisgender Male", page)
        self.assertNotIn("data-escrow-action", page)


class ContractIdShownTests(EscrowEndpointTestCase):
    @patch.object(escrow, "get_pod", return_value={"status": "Open", "seats_taken": 0, "seats_refunded": 0, "capacity": 2})
    def test_contract_id_links_to_stellarexpert_on_room_and_receipt(self, get_pod):
        link = f"/contract/{ESCROW_ID}"
        self.assertIn(link, self.client.get(reverse("waitlist_detail", args=[self.dorm.pk])).content.decode())
        self.paid_booking()
        self.assertIn(link, self.client.get(reverse("booking-status")).content.decode())
