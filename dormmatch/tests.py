import json
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from datetime import timedelta

from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from stellar_sdk import Keypair, scval

from accounts.models import CustomerProfile

from . import stellar
from django.db import IntegrityError

from .models import BookingStatus, DormAccommodation, LandOwner, Pod, StellarTransaction


def make_dorm(room_type="Shared", capacity=2, **kwargs):
    return DormAccommodation.objects.create(
        dorm_name=kwargs.pop("dorm_name", f"{room_type} Dorm"),
        dorm_loc="Manila",
        room_type=room_type,
        resident_capacity=capacity,
        price=Decimal("5000.00"),
        **kwargs,
    )


def make_user(username, gender="Cisgender Female", wallet=None):
    """A student account with a CustomerProfile; `wallet` binds a verified address."""
    user = get_user_model().objects.create_user(username=username, email=f"{username}@example.com", password="pw")
    CustomerProfile.objects.create(
        user=user, gender=gender, contact_number="09171234567", school="UST", degree_program="BS",
        stellar_address=wallet, wallet_verified_at=timezone.now() if wallet else None,
    )
    return user


def make_booking(user, dorm, status="Verify"):
    return BookingStatus.objects.create(
        user_id=user, dorm_id=dorm, amount=dorm.price, book_status=status, reference_payment="ABC123"
    )


class DormAccommodationModelTests(TestCase):
    def test_solo_room_must_have_capacity_of_one(self):
        dorm = DormAccommodation(
            dorm_name="Solo", dorm_loc="Manila", room_type="Solo", resident_capacity=2, price=Decimal("1.00")
        )
        with self.assertRaises(ValidationError) as ctx:
            dorm.full_clean()
        self.assertIn("resident_capacity", ctx.exception.message_dict)

    def test_solo_room_cannot_be_waiting(self):
        dorm = DormAccommodation(
            dorm_name="Solo",
            dorm_loc="Manila",
            room_type="Solo",
            resident_capacity=1,
            price=Decimal("1.00"),
            occupied_status="Waiting",
        )
        with self.assertRaises(ValidationError) as ctx:
            dorm.full_clean()
        self.assertIn("occupied_status", ctx.exception.message_dict)

    def test_solo_room_waitlist_is_not_applicable(self):
        dorm = make_dorm("Solo", 1)
        self.assertEqual(dorm.num_waitlist, "NOT APPLICABLE")
        # SQLite ignores max_length, but PostgreSQL rejects longer values.
        max_length = DormAccommodation._meta.get_field("num_waitlist").max_length
        self.assertLessEqual(len(dorm.num_waitlist), max_length)

    def test_price_xlm_display_drops_trailing_zeros(self):
        for value, expected in (("0.5000000", "0.5"), ("50.0000000", "50"), ("12.3456789", "12.3456789")):
            with self.subTest(value=value):
                self.assertEqual(DormAccommodation(price_xlm=Decimal(value)).price_xlm_display, expected)

    def test_str(self):
        dorm = make_dorm("Shared", 2)
        self.assertEqual(str(dorm), f"{dorm.dorm_id}-DORM-SHARED")


class SoloBookingTests(TestCase):
    def setUp(self):
        self.dorm = make_dorm("Solo", 1)
        self.user = make_user("alice")

    def test_approving_marks_dorm_occupied(self):
        make_booking(self.user, self.dorm, "Approved")
        self.dorm.refresh_from_db()
        self.assertEqual(self.dorm.occupied_status, "Yes")

    def test_deleting_booking_frees_dorm(self):
        booking = make_booking(self.user, self.dorm, "Approved")
        booking.delete()
        self.dorm.refresh_from_db()
        self.assertEqual(self.dorm.occupied_status, "No")

    def test_solo_booking_cannot_be_waitlisted(self):
        booking = make_booking(self.user, self.dorm)
        booking.book_status = "Waitlisted"
        with self.assertRaises(ValidationError):
            booking.save()

    def test_cannot_approve_beyond_capacity(self):
        make_booking(self.user, self.dorm, "Approved")
        second = make_booking(make_user("bob"), self.dorm)
        second.book_status = "Approved"
        with self.assertRaises(ValidationError):
            second.save()


class SharedBookingTests(TestCase):
    def setUp(self):
        self.dorm = make_dorm("Shared", 2)
        self.alice = make_user("alice")
        self.bob = make_user("bob")

    def test_first_waitlisted_booking_sets_dorm_waiting(self):
        make_booking(self.alice, self.dorm, "Waitlisted")
        self.dorm.refresh_from_db()
        self.assertEqual(self.dorm.occupied_status, "Waiting")
        self.assertEqual(self.dorm.num_waitlist, "1")

    def test_reaching_capacity_approves_all_waitlisted(self):
        make_booking(self.alice, self.dorm, "Waitlisted")
        make_booking(self.bob, self.dorm, "Waitlisted")
        self.dorm.refresh_from_db()
        self.assertEqual(self.dorm.occupied_status, "Yes")
        self.assertEqual(
            list(BookingStatus.objects.filter(dorm_id=self.dorm).values_list("book_status", flat=True)),
            ["Approved", "Approved"],
        )

    def test_admin_cannot_approve_shared_booking_directly(self):
        booking = make_booking(self.alice, self.dorm)
        booking.book_status = "Approved"
        with self.assertRaises(ValidationError):
            booking.save()

    def test_deleting_booking_reverts_others_to_waitlisted(self):
        make_booking(self.alice, self.dorm, "Waitlisted")
        second = make_booking(self.bob, self.dorm, "Waitlisted")
        BookingStatus.objects.get(pk=second.pk).delete()

        self.dorm.refresh_from_db()
        self.assertEqual(self.dorm.occupied_status, "Waiting")
        self.assertEqual(BookingStatus.objects.get(user_id=self.alice).book_status, "Waitlisted")


class DormListViewTests(TestCase):
    def test_solo_list_shows_active_solo_dorms_including_full_ones(self):
        available = make_dorm("Solo", 1, dorm_name="Available")
        taken = make_dorm("Solo", 1, dorm_name="Taken")
        make_booking(make_user("alice"), taken, status="Approved")
        make_dorm("Solo", 1, dorm_name="Hidden", is_active=False)
        make_dorm("Shared", 2, dorm_name="Shared")

        response = self.client.get(reverse("solodorm"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context["object_list"]), [available, taken])
        self.assertContains(response, "Fully booked", count=1)
        self.assertNotContains(response, "Hidden")

    def test_waitlist_shows_beds_left_and_gender_policy(self):
        open_dorm = make_dorm("Shared", 2, dorm_name="Open", gender_policy="Women", price_xlm=Decimal("0.5"))
        make_booking(make_user("alice"), open_dorm, status="Waitlisted")
        make_dorm("Solo", 1, dorm_name="Solo")

        response = self.client.get(reverse("waitlist"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context["object_list"]), [open_dorm])
        self.assertContains(response, "1 of 2")
        self.assertContains(response, "Women only")
        self.assertContains(response, "0.5 XLM")
        self.assertContains(response, "PHP 5,000 / month")

    def test_dorm_without_xlm_price_says_not_on_stellar(self):
        make_dorm("Shared", 2, dorm_name="Offchain")
        response = self.client.get(reverse("waitlist"))
        self.assertContains(response, "Not on Stellar yet")

    def test_list_page_queries_do_not_grow_with_dorms(self):
        def count_queries():
            with CaptureQueriesContext(connection) as ctx:
                self.client.get(reverse("waitlist"))
            return len(ctx.captured_queries)

        make_booking(make_user("user0"), make_dorm("Shared", 2, dorm_name="Dorm 0"), status="Waitlisted")
        one_dorm = count_queries()
        for i in range(1, 4):
            make_booking(make_user(f"user{i}"), make_dorm("Shared", 2, dorm_name=f"Dorm {i}"), status="Waitlisted")
        self.assertEqual(count_queries(), one_dorm)

    def test_public_pages_render(self):
        for name in ("home", "aboutus", "success"):
            with self.subTest(page=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_pages_include_site_icons(self):
        response = self.client.get(reverse("home"))
        self.assertContains(response, "images/favicon.ico")
        self.assertContains(response, "images/apple-touch-icon.png")

    def test_about_page_invites_visitors_to_sign_up(self):
        response = self.client.get(reverse("aboutus"))
        self.assertContains(response, "Start your journey with DormMatch")
        self.assertNotContains(response, "Ready to find your next dorm?")

    def test_about_page_links_members_to_their_bookings(self):
        self.client.force_login(make_user("alice"))
        response = self.client.get(reverse("aboutus"))
        self.assertContains(response, "Ready to find your next dorm?")
        self.assertNotContains(response, "Start your journey with DormMatch")


class BookingViewTests(TestCase):
    def setUp(self):
        self.dorm = make_dorm("Solo", 1)
        self.user = make_user("alice")

    def test_detail_requires_login(self):
        url = reverse("solo_detail", args=[self.dorm.pk])
        response = self.client.get(url)
        self.assertRedirects(response, f"{reverse('login')}?next={url}")

    def test_qr_booking_is_gone_from_detail_pages(self):
        shared = make_dorm("Shared", 2, dorm_name="Shared")
        self.client.force_login(self.user)
        for url in (reverse("solo_detail", args=[self.dorm.pk]), reverse("waitlist_detail", args=[shared.pk])):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertNotContains(response, "Scan the QR code")
                self.assertNotContains(response, "reference_payment")
                self.assertNotContains(response, "Submit Booking")

    def test_posting_a_qr_reference_creates_no_booking(self):
        shared = make_dorm("Shared", 2, dorm_name="Shared")
        self.client.force_login(self.user)
        for url in (reverse("solo_detail", args=[self.dorm.pk]), reverse("waitlist_detail", args=[shared.pk])):
            with self.subTest(url=url):
                response = self.client.post(url, {"reference_payment": "XYZ789"})
                self.assertEqual(response.status_code, 405)
        self.assertFalse(BookingStatus.objects.exists())

    def test_dorm_not_on_stellar_cannot_be_booked(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("solo_detail", args=[self.dorm.pk]))
        self.assertContains(response, "Not open for booking yet")
        self.assertNotContains(response, 'id="stellar-pay"')

    def test_booking_status_lists_only_own_bookings(self):
        mine = make_booking(self.user, self.dorm)
        make_booking(make_user("bob"), make_dorm("Shared", 2))

        self.client.force_login(self.user)
        response = self.client.get(reverse("booking-status"))
        self.assertEqual(list(response.context["booking_status"]), [mine])


CONTRACT_ID = "CB3PBY7GGWEZFD35YSKUT65NSDYE3AVM7C5OCFXELOY6NJKHDUGMR2FQ"


@override_settings(STELLAR_CONTRACT_ID=CONTRACT_ID)
class StellarEnvelopeCheckTests(TestCase):
    """The server must only submit the exact `book` call it prepared."""

    def setUp(self):
        self.student = Keypair.random().public_key

    def build(self, source=None, contract=CONTRACT_ID, function="book", dorm_id=2, student=None):
        from stellar_sdk import Account, Network, TransactionBuilder

        tx = (
            TransactionBuilder(Account(source or self.student, 1), Network.TESTNET_NETWORK_PASSPHRASE, base_fee=100)
            .append_invoke_contract_function_op(
                contract, function, [scval.to_address(student or self.student), scval.to_uint32(dorm_id)]
            )
            .set_timeout(30)
            .build()
        )
        return tx

    def test_accepts_matching_transaction(self):
        stellar._check_booking_envelope(self.build(), self.student, 2)

    def test_rejects_tampered_transactions(self):
        other = Keypair.random().public_key
        cases = {
            "different dorm": self.build(dorm_id=1),
            "different function": self.build(function="cancel"),
            "different contract": self.build(contract="CDLZFC3SYJYDZT7K67VZ75HPJVIEUVNIXF47ZG2FB2RMQQVU2HHGCYSC"),
            "different student": self.build(student=other),
            "different source": self.build(source=other),
        }
        for name, envelope in cases.items():
            with self.subTest(name), self.assertRaises(stellar.StellarError):
                stellar._check_booking_envelope(envelope, self.student, 2)


@override_settings(STELLAR_CONTRACT_ID=CONTRACT_ID)
class StellarBookingViewTests(TestCase):
    def setUp(self):
        self.dorm = make_dorm("Shared", 2, chain_dorm_id=2, price_xlm=Decimal("0.5"))
        self.address = Keypair.random().public_key
        self.user = make_user("alice", wallet=self.address)
        self.client.force_login(self.user)

    def post(self, name, body):
        return self.client.post(reverse(name, args=[self.dorm.pk]), json.dumps(body), content_type="application/json")

    def test_detail_page_shows_wallet_payment(self):
        response = self.client.get(reverse("waitlist_detail", args=[self.dorm.pk]))
        self.assertContains(response, 'id="stellar-pay"')

    @override_settings(STELLAR_CONTRACT_ID="")
    def test_wallet_payment_hidden_when_disabled(self):
        response = self.client.get(reverse("waitlist_detail", args=[self.dorm.pk]))
        self.assertNotContains(response, 'id="stellar-pay"')

    @patch("dormmatch.stellar.build_booking_transaction", return_value="UNSIGNED_XDR")
    def test_prepare_returns_unsigned_transaction(self, build):
        response = self.post("stellar_prepare_booking", {"address": self.address})
        self.assertEqual(response.json(), {"xdr": "UNSIGNED_XDR"})
        build.assert_called_once_with(self.address, 2)

    def test_prepare_rejects_invalid_address(self):
        response = self.post("stellar_prepare_booking", {"address": "not-an-address"})
        self.assertEqual(response.status_code, 400)

    def test_prepare_rejects_dorm_not_on_chain(self):
        self.dorm.chain_dorm_id = None
        self.dorm.save()
        response = self.post("stellar_prepare_booking", {"address": self.address})
        self.assertEqual(response.status_code, 400)

    @patch("dormmatch.stellar.submit_booking_transaction", return_value=(7, "ab" * 32, "Waitlisted"))
    def test_submit_records_booking(self, submit):
        response = self.post("stellar_submit_booking", {"address": self.address, "signed_xdr": "SIGNED"})
        self.assertEqual(response.json()["redirect"], reverse("success"))
        submit.assert_called_once_with("SIGNED", self.address, 2)

        booking = BookingStatus.objects.get()
        self.assertEqual(booking.chain_booking_id, 7)
        self.assertEqual(booking.user_id, self.user)
        self.assertEqual(booking.amount, self.dorm.price)
        self.assertEqual(booking.wallet_address, self.address)
        self.assertEqual(booking.reference_payment, "ABABAB")
        self.assertEqual(booking.book_status, "Waitlisted")
        self.dorm.refresh_from_db()
        self.assertEqual(self.dorm.occupied_status, "Waiting")

    def test_submit_that_fills_shared_room_approves_everyone(self):
        # Bob is already waitlisted; Alice's booking fills the 2-bed room.
        bob_booking = make_booking(make_user("bob"), self.dorm, status="Waitlisted")
        with patch("dormmatch.stellar.submit_booking_transaction", return_value=(8, "cd" * 32, "Approved")):
            self.post("stellar_submit_booking", {"address": self.address, "signed_xdr": "SIGNED"})

        alice_booking = BookingStatus.objects.get(chain_booking_id=8)
        bob_booking.refresh_from_db()
        self.assertEqual(alice_booking.book_status, "Approved")
        self.assertEqual(bob_booking.book_status, "Approved")
        self.dorm.refresh_from_db()
        self.assertEqual(self.dorm.occupied_status, "Yes")

    def test_submit_for_solo_room_is_approved_immediately(self):
        solo = make_dorm("Solo", 1, chain_dorm_id=1, price_xlm=Decimal("0.5"))
        with patch("dormmatch.stellar.submit_booking_transaction", return_value=(9, "ef" * 32, "Approved")):
            self.client.post(
                reverse("stellar_submit_booking", args=[solo.pk]),
                json.dumps({"address": self.address, "signed_xdr": "SIGNED"}),
                content_type="application/json",
            )

        self.assertEqual(BookingStatus.objects.get(chain_booking_id=9).book_status, "Approved")
        solo.refresh_from_db()
        self.assertEqual(solo.occupied_status, "Yes")

    @patch("dormmatch.stellar.submit_booking_transaction", side_effect=stellar.StellarError("failed on-chain"))
    def test_submit_reports_failure(self, submit):
        response = self.post("stellar_submit_booking", {"address": self.address, "signed_xdr": "SIGNED"})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(BookingStatus.objects.exists())

    def test_endpoints_require_login(self):
        self.client.logout()
        response = self.post("stellar_prepare_booking", {"address": self.address})
        self.assertEqual(response.status_code, 302)


class BedsLeftTests(TestCase):
    def setUp(self):
        self.dorm = make_dorm("Shared", 4)

    def book(self, status, minutes=None):
        user = make_user(f"u{BookingStatus.objects.count()}")
        booking = make_booking(user, self.dorm, status=status)
        if minutes is not None:
            booking.quote_expires_at = timezone.now() + timedelta(minutes=minutes)
            booking.save()
        return booking

    def test_waitlisted_approved_and_active_holds_take_beds(self):
        self.book("Waitlisted")
        self.book("ForPayment", minutes=10)
        self.assertEqual(self.dorm.beds_left, 2)

    def test_expired_holds_and_finished_bookings_free_beds(self):
        self.book("ForPayment", minutes=-1)
        for status in ("Verify", "Declined", "Cancelled", "Expired"):
            self.book(status)
        self.assertEqual(self.dorm.beds_left, 4)
        self.assertFalse(self.dorm.is_fully_booked)

    def test_annotation_matches_property(self):
        self.book("Waitlisted")
        self.book("ForPayment", minutes=5)
        annotated = DormAccommodation.objects.with_beds().get(pk=self.dorm.pk)
        self.assertEqual(annotated.beds_left, self.dorm.beds_left)
        self.assertEqual(annotated.beds_left, 2)

    def test_never_negative(self):
        dorm = make_dorm("Solo", 1, dorm_name="Solo")
        make_booking(make_user("a"), dorm, status="Approved")
        BookingStatus.objects.create(user_id=make_user("b"), dorm_id=dorm, amount=1, book_status="ForPayment",
                                     reference_payment="X", quote_expires_at=timezone.now() + timedelta(minutes=5))
        self.assertEqual(dorm.beds_left, 0)
        self.assertEqual(dorm.listing_status, "Fully booked")


class GenderPolicyTests(TestCase):
    def test_policy_by_gender_identity(self):
        women = make_dorm(gender_policy="Women")
        men = make_dorm(gender_policy="Men", dorm_name="Men")
        everyone = make_dorm(dorm_name="All")
        cases = {
            "Cisgender Female": (True, False), "Transgender Female": (True, False),
            "Cisgender Male": (False, True), "Transgender Male": (False, True),
            "Non-Binary": (False, False), "": (False, False),
        }
        for gender, (in_women, in_men) in cases.items():
            with self.subTest(gender=gender):
                self.assertEqual(women.allows_gender(gender), in_women)
                self.assertEqual(men.allows_gender(gender), in_men)
                self.assertTrue(everyone.allows_gender(gender))


class LandOwnerTests(TestCase):
    def test_names(self):
        owner = LandOwner.objects.create(first_name="Juan", middle_initial="dc", last_name="Santos",
                                         suffix="Jr", contact_number="09171234567")
        self.assertEqual(owner.middle_initial, "DC")
        self.assertEqual(owner.full_name, "Juan DC. Santos Jr.")
        self.assertEqual(owner.display_name, "Juan DC. Santos Jr.")
        owner.business_name = "Santos Dorms"
        self.assertEqual(str(owner), "Santos Dorms")

    def test_validators(self):
        owner = LandOwner(first_name="A", last_name="B", middle_initial="A.", contact_number="12345")
        with self.assertRaises(ValidationError) as ctx:
            owner.full_clean()
        self.assertIn("middle_initial", ctx.exception.message_dict)
        self.assertIn("contact_number", ctx.exception.message_dict)

    def test_dorm_owner_shown_on_detail_page(self):
        owner = LandOwner.objects.create(first_name="Juan", last_name="Santos", contact_number="09171234567",
                                         business_name="Santos Dorms", is_verified=True)
        dorm = make_dorm("Solo", 1, owner=owner)
        self.client.force_login(make_user("alice"))
        response = self.client.get(reverse("solo_detail", args=[dorm.pk]))
        self.assertContains(response, "Santos Dorms")
        self.assertContains(response, "Verified owner")


@override_settings(STELLAR_CONTRACT_ID=CONTRACT_ID)
class BookingChecksTests(TestCase):
    def setUp(self):
        self.dorm = make_dorm("Shared", 2, chain_dorm_id=2, price_xlm=Decimal("0.5"))
        self.address = Keypair.random().public_key

    def login(self, gender="Cisgender Female"):
        self.address = Keypair.random().public_key
        user = make_user(f"student{get_user_model().objects.count()}", gender=gender, wallet=self.address)
        self.client.force_login(user)
        return user

    def prepare(self):
        return self.client.post(reverse("stellar_prepare_booking", args=[self.dorm.pk]),
                                json.dumps({"address": self.address}), content_type="application/json")

    def fill(self):
        for i in range(2):
            make_booking(make_user(f"full{i}"), self.dorm, status="Waitlisted")

    def test_full_room_hides_booking_options(self):
        self.fill()
        self.login()
        response = self.client.get(reverse("waitlist_detail", args=[self.dorm.pk]))
        self.assertContains(response, "This room is fully booked")
        self.assertNotContains(response, 'id="stellar-pay"')
        self.assertNotContains(response, "Submit Booking")

    @patch("dormmatch.stellar.build_booking_transaction")
    def test_prepare_refuses_full_room(self, build):
        self.fill()
        self.login()
        response = self.prepare()
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "This dorm is fully booked.")
        build.assert_not_called()

    @patch("dormmatch.stellar.build_booking_transaction")
    def test_prepare_refuses_wrong_gender(self, build):
        self.dorm.gender_policy = "Women"
        self.dorm.save()
        self.login(gender="Cisgender Male")
        response = self.prepare()
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "This dorm is women only.")
        build.assert_not_called()
        page = self.client.get(reverse("waitlist_detail", args=[self.dorm.pk]))
        self.assertContains(page, "This dorm is women only")

    @patch("dormmatch.stellar.build_booking_transaction", return_value="XDR")
    def test_prepare_allows_matching_gender(self, build):
        self.dorm.gender_policy = "Women"
        self.dorm.save()
        self.login(gender="Transgender Female")
        self.assertEqual(self.prepare().status_code, 200)

    def test_inactive_dorm_is_not_found(self):
        self.dorm.is_active = False
        self.dorm.save()
        self.login()
        self.assertEqual(self.client.get(reverse("waitlist_detail", args=[self.dorm.pk])).status_code, 404)

    def test_submit_still_records_a_payment_made_while_room_looked_full(self):
        # A hold made the room look full in Django, but the contract accepted
        # the payment: the on-chain result must always be recorded.
        self.login()
        BookingStatus.objects.create(user_id=make_user("holder"), dorm_id=self.dorm, amount=1,
                                     book_status="ForPayment", reference_payment="X",
                                     quote_expires_at=timezone.now() + timedelta(minutes=5))
        make_booking(make_user("other"), self.dorm, status="Waitlisted")
        with patch("dormmatch.stellar.submit_booking_transaction", return_value=(5, "aa" * 32, "Waitlisted")):
            response = self.client.post(reverse("stellar_submit_booking", args=[self.dorm.pk]),
                                        json.dumps({"address": self.address, "signed_xdr": "S"}),
                                        content_type="application/json")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(BookingStatus.objects.filter(chain_booking_id=5).exists())


@override_settings(STELLAR_CONTRACT_ID=CONTRACT_ID)
class LedgerTests(TestCase):
    def setUp(self):
        self.shared = make_dorm("Shared", 2, chain_dorm_id=2, price_xlm=Decimal("0.5"))
        self.solo = make_dorm("Solo", 1, chain_dorm_id=1, price_xlm=Decimal("0.75"), dorm_name="Solo")
        self.address = Keypair.random().public_key

    def submit(self, dorm, user, chain_id, tx_hash, status):
        profile = user.customer_profile
        if not profile.stellar_address:
            profile.stellar_address, profile.wallet_verified_at = Keypair.random().public_key, timezone.now()
            profile.save()
        self.client.force_login(user)
        with patch("dormmatch.stellar.submit_booking_transaction", return_value=(chain_id, tx_hash, status)):
            return self.client.post(reverse("stellar_submit_booking", args=[dorm.pk]),
                                    json.dumps({"address": profile.stellar_address, "signed_xdr": "S"}),
                                    content_type="application/json")

    def rows(self):
        return list(StellarTransaction.objects.values_list("transfer", "amount_xlm", "booking__chain_booking_id",
                                                           "user__username", "tx_hash"))

    def test_waitlisted_booking_writes_one_escrow_row(self):
        alice = make_user("alice")
        self.submit(self.shared, alice, 1, "aa" * 32, "Waitlisted")
        self.assertEqual(self.rows(), [("escrow", Decimal("0.5"), 1, "alice", "aa" * 32)])

    def test_filling_shared_room_writes_escrow_and_a_release_per_resident(self):
        alice, bob = make_user("alice"), make_user("bob")
        self.submit(self.shared, alice, 1, "aa" * 32, "Waitlisted")
        self.submit(self.shared, bob, 2, "bb" * 32, "Approved")
        self.assertEqual(self.rows(), [
            ("escrow", Decimal("0.5"), 1, "alice", "aa" * 32),
            ("escrow", Decimal("0.5"), 2, "bob", "bb" * 32),
            ("release", Decimal("0.5"), 1, "bob", "bb" * 32),  # signed by Bob, releases Alice's escrow
            ("release", Decimal("0.5"), 2, "bob", "bb" * 32),
        ])

    def test_solo_booking_writes_escrow_and_release_in_one_tx(self):
        self.submit(self.solo, make_user("alice"), 3, "cc" * 32, "Approved")
        self.assertEqual(self.rows(), [
            ("escrow", Decimal("0.75"), 3, "alice", "cc" * 32),
            ("release", Decimal("0.75"), 3, "alice", "cc" * 32),
        ])

    def test_resubmitting_same_booking_adds_no_rows(self):
        alice = make_user("alice")
        self.submit(self.shared, alice, 1, "aa" * 32, "Waitlisted")
        self.submit(self.shared, alice, 1, "aa" * 32, "Waitlisted")
        self.assertEqual(StellarTransaction.objects.count(), 1)

    @patch("dormmatch.stellar.decline")
    def test_admin_decline_writes_refund_row(self, decline):
        alice = make_user("alice")
        self.submit(self.shared, alice, 1, "aa" * 32, "Waitlisted")
        admin = get_user_model().objects.create_superuser(username="boss", email="b@example.com", password="pw")
        self.client.force_login(admin)
        booking = BookingStatus.objects.get(chain_booking_id=1)
        self.client.post(reverse("admin:dormmatch_bookingstatus_changelist"),
                         {"action": "decline_on_stellar", "_selected_action": [booking.pk]})
        decline.assert_called_once_with(1)
        booking.refresh_from_db()
        self.assertEqual(booking.book_status, "Declined")
        refund = StellarTransaction.objects.get(transfer="refund")
        self.assertEqual((refund.action, refund.amount_xlm, refund.user.username), ("decline", Decimal("0.5"), "boss"))

    def test_ledger_admin_is_read_only_and_links_to_explorer(self):
        self.submit(self.shared, make_user("alice"), 1, "aa" * 32, "Waitlisted")
        admin = get_user_model().objects.create_superuser(username="boss", email="b@example.com", password="pw")
        self.client.force_login(admin)
        response = self.client.get(reverse("admin:dormmatch_stellartransaction_changelist"))
        self.assertContains(response, f"/tx/{'aa' * 32}")
        self.assertNotContains(response, "Add stellar transaction")
        self.assertEqual(self.client.get(reverse("admin:dormmatch_stellartransaction_add")).status_code, 403)


class SeedDemoCommandTests(TestCase):
    def test_seed_demo_is_idempotent(self):
        from io import StringIO
        from tempfile import TemporaryDirectory

        from django.core.management import call_command

        with TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            call_command("seed_demo", stdout=StringIO())
            call_command("seed_demo", stdout=StringIO())

        self.assertEqual(DormAccommodation.objects.count(), 4)
        self.assertEqual(LandOwner.objects.count(), 4)
        self.assertFalse(BookingStatus.objects.exists())
        self.assertEqual(get_user_model().objects.filter(username__in=["maria", "paolo"]).count(), 2)


class ResetListingsCommandTests(TestCase):
    def run_reset(self, *args):
        from io import StringIO
        from tempfile import TemporaryDirectory

        from django.core.management import call_command

        out = StringIO()
        with TemporaryDirectory() as media, override_settings(MEDIA_ROOT=media):
            call_command("reset_listings", *args, stdout=out)
        return out.getvalue()

    def test_refuses_without_confirmation(self):
        from django.core.management.base import CommandError

        old = make_dorm(dorm_name="Old dorm")
        with self.assertRaises(CommandError):
            self.run_reset()
        self.assertTrue(DormAccommodation.objects.filter(pk=old.pk).exists())

    def test_replaces_everything_with_the_sample_listings(self):
        user = make_user("alice")
        old = make_dorm("Shared", 2, dorm_name="Old dorm", chain_dorm_id=9, price_xlm=Decimal("1"))
        booking = make_booking(user, old, status="Waitlisted")
        StellarTransaction.objects.create(action="book", transfer="escrow", amount_xlm=1, booking=booking,
                                          dorm=old, user=user)

        self.run_reset("--yes")

        dorms = list(DormAccommodation.objects.order_by("chain_dorm_id"))
        self.assertEqual([d.chain_dorm_id for d in dorms], [1, 2, 3, 4])
        self.assertEqual([d.dorm_name for d in dorms],
                         ["Casa Verde Studio", "Lumina Loft 5F", "Taft Hub Room 304", "Maginhawa Pods A"])
        self.assertTrue(all(d.is_on_stellar and d.owner and d.image for d in dorms))
        self.assertEqual([d.images.count() for d in dorms], [3, 3, 3, 3])
        self.assertEqual({d.gender_policy for d in dorms}, {"All", "Women", "Men"})
        owners = LandOwner.objects.all()
        self.assertTrue(all(o.verified_at for o in owners if o.is_verified))
        self.assertEqual(LandOwner.objects.get(last_name="Dela Cruz").full_name, "Ernesto B. Dela Cruz Sr.")
        self.assertFalse(BookingStatus.objects.exists())
        self.assertFalse(StellarTransaction.objects.exists())
        self.assertTrue(get_user_model().objects.filter(username="alice").exists())  # accounts are kept


class BookingStatusBadgeTests(TestCase):
    def test_each_status_gets_a_visible_badge(self):
        dorm = make_dorm("Shared", 5)
        user = make_user("alice")
        expected = {"Verify": "bg-warning", "Waitlisted": "bg-info", "Declined": "bg-danger"}
        for status in expected:
            make_booking(user, dorm, status)

        self.client.force_login(user)
        response = self.client.get(reverse("booking-status"))
        for status, css in expected.items():
            self.assertContains(response, f'{css}{" text-dark" if css != "bg-danger" else ""}">{status}</span>')


@override_settings(STELLAR_CONTRACT_ID=CONTRACT_ID)
class BoundWalletBookingTests(TestCase):
    """Phase 3: only the verified wallet linked to the account can pay."""

    def setUp(self):
        self.dorm = make_dorm("Shared", 2, chain_dorm_id=2, price_xlm=Decimal("0.5"))
        self.bound = Keypair.random().public_key

    def post(self, name, address):
        body = {"address": address, "signed_xdr": "S"}
        return self.client.post(reverse(name, args=[self.dorm.pk]), json.dumps(body), content_type="application/json")

    @patch("dormmatch.stellar.build_booking_transaction")
    def test_prepare_requires_a_linked_wallet(self, build):
        self.client.force_login(make_user("nowallet"))
        response = self.post("stellar_prepare_booking", self.bound)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "Link your Stellar wallet before booking.")
        build.assert_not_called()

    @patch("dormmatch.stellar.build_booking_transaction")
    def test_prepare_rejects_a_different_wallet(self, build):
        self.client.force_login(make_user("maria", wallet=self.bound))
        response = self.post("stellar_prepare_booking", Keypair.random().public_key)
        self.assertEqual(response.status_code, 400)
        self.assertIn("Switch your wallet", response.json()["error"])
        build.assert_not_called()

    @patch("dormmatch.stellar.submit_booking_transaction")
    def test_submit_rejects_a_different_wallet(self, submit):
        self.client.force_login(make_user("maria", wallet=self.bound))
        response = self.post("stellar_submit_booking", Keypair.random().public_key)
        self.assertEqual(response.status_code, 400)
        submit.assert_not_called()
        self.assertFalse(BookingStatus.objects.exists())

    @patch("dormmatch.stellar.submit_booking_transaction")
    def test_submit_requires_a_linked_wallet(self, submit):
        self.client.force_login(make_user("nowallet"))
        self.assertEqual(self.post("stellar_submit_booking", self.bound).status_code, 400)
        submit.assert_not_called()

    @patch("dormmatch.stellar.build_booking_transaction", return_value="XDR")
    def test_prepare_accepts_the_linked_wallet(self, build):
        self.client.force_login(make_user("maria", wallet=self.bound))
        self.assertEqual(self.post("stellar_prepare_booking", self.bound).status_code, 200)
        build.assert_called_once_with(self.bound, 2)

    def test_detail_page_asks_to_link_a_wallet(self):
        self.client.force_login(make_user("nowallet"))
        response = self.client.get(reverse("waitlist_detail", args=[self.dorm.pk]))
        self.assertContains(response, "Link your wallet to book")
        self.assertContains(response, 'id="wallet-connect"')
        self.assertNotContains(response, 'id="stellar-pay"')

    def test_detail_page_shows_pay_panel_with_linked_wallet(self):
        self.client.force_login(make_user("maria", wallet=self.bound))
        response = self.client.get(reverse("waitlist_detail", args=[self.dorm.pk]))
        self.assertContains(response, 'id="stellar-pay"')
        self.assertContains(response, f'data-linked-address="{self.bound}"')
        self.assertNotContains(response, "freighter-api")

    def test_gender_check_reads_the_profile(self):
        self.dorm.gender_policy = "Men"
        self.dorm.save()
        self.client.force_login(make_user("maria", gender="Cisgender Female", wallet=self.bound))
        self.assertEqual(self.post("stellar_prepare_booking", self.bound).json()["error"], "This dorm is men only.")

    def test_waitlist_shows_resident_profile_details(self):
        resident = make_user("paolo", gender="Cisgender Male")
        make_booking(resident, self.dorm, status="Waitlisted")
        self.client.force_login(make_user("maria", wallet=self.bound))
        response = self.client.get(reverse("waitlist_detail", args=[self.dorm.pk]))
        self.assertContains(response, "Cisgender Male")
        self.assertContains(response, "UST")


def make_pod(dorm, chain_pod_id=1, deadline_in=timedelta(days=7), **kwargs):
    return Pod.objects.create(
        dorm=dorm,
        chain_pod_id=chain_pod_id,
        operator_address=Keypair.random().public_key,
        capacity=kwargs.pop("capacity", dorm.resident_capacity),
        deposit_xlm=Decimal("0.5"),
        deadline=timezone.now() + deadline_in,
        open_tx_hash=kwargs.pop("open_tx_hash", f"{chain_pod_id:064x}"),
        **kwargs,
    )


class PodModelTests(TestCase):
    def setUp(self):
        self.dorm = make_dorm()

    def test_open_pod_before_deadline_takes_deposits(self):
        pod = make_pod(self.dorm)
        self.assertEqual(pod.display_status, "Open")
        self.assertTrue(pod.takes_deposits)
        self.assertFalse(pod.allows_refunds)

    def test_open_pod_past_deadline_is_expired_and_refundable(self):
        pod = make_pod(self.dorm, deadline_in=timedelta(seconds=-1))
        self.assertEqual(pod.display_status, "Expired")
        self.assertFalse(pod.takes_deposits)
        self.assertTrue(pod.allows_refunds)

    def test_cancelled_pod_allows_refunds(self):
        pod = make_pod(self.dorm, status="Cancelled")
        self.assertTrue(pod.allows_refunds)
        self.assertFalse(pod.takes_deposits)

    def test_full_and_released_pods_are_never_expired(self):
        for i, status in enumerate(("Full", "Released"), start=1):
            pod = make_pod(self.dorm, chain_pod_id=i, status=status, deadline_in=timedelta(seconds=-1))
            self.assertEqual(pod.display_status, status)
            self.assertFalse(pod.allows_refunds)

    def test_deposit_tx_hash_can_be_used_once(self):
        pod = make_pod(self.dorm)
        user_a, user_b = make_user("a"), make_user("b")
        common = dict(dorm_id=self.dorm, pod=pod, amount=1, book_status="Paid", reference_payment="ABCDEF")
        BookingStatus.objects.create(user_id=user_a, deposit_tx_hash="f" * 64, **common)
        # save() validates first; the database's unique rule backs it up.
        with self.assertRaises(ValidationError):
            BookingStatus.objects.create(user_id=user_b, deposit_tx_hash="f" * 64, **common)
        other = BookingStatus.objects.create(user_id=user_b, **common)
        with self.assertRaises(IntegrityError):
            BookingStatus.objects.filter(pk=other.pk).update(deposit_tx_hash="f" * 64)

    def test_unverified_bookings_share_an_empty_hash(self):
        pod = make_pod(self.dorm)
        for name in ("a", "b"):
            BookingStatus.objects.create(user_id=make_user(name), dorm_id=self.dorm, pod=pod, amount=1,
                                         book_status="ForPayment", reference_payment="ABCDEF")
        self.assertEqual(pod.bookings.filter(deposit_tx_hash__isnull=True).count(), 2)
