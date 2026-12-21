from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from stellar_sdk import Keypair

from accounts.models import CustomerProfile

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

    @override_settings(STELLAR_ESCROW_CONTRACT_ID="")
    def test_rooms_cannot_be_booked_while_escrow_is_off(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("solo_detail", args=[self.dorm.pk]))
        self.assertContains(response, "Not open for booking yet")
        self.assertNotContains(response, "data-escrow-action")

    def test_booking_status_lists_only_own_bookings(self):
        mine = make_booking(self.user, self.dorm)
        make_booking(make_user("bob"), make_dorm("Shared", 2))

        self.client.force_login(self.user)
        response = self.client.get(reverse("booking-status"))
        self.assertEqual(list(response.context["booking_status"]), [mine])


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
        from .models import ChainTransaction, TesterFeedback
        pod = make_pod(old, chain_pod_id=3)
        paid = BookingStatus.objects.create(user_id=user, dorm_id=old, pod=pod, amount=1, book_status="Paid",
                                            reference_payment="ABCDEF", deposit_tx_hash="d" * 64)
        ChainTransaction.objects.create(tx_hash="d" * 64, function="deposit", contract_id="C", pod=pod,
                                        booking=paid, dorm=old, status="success")
        TesterFeedback.objects.create(user=user, booking=paid, wallet_address="G", rating=5)

        self.run_reset("--yes")
        self.assertFalse(Pod.objects.exists() or ChainTransaction.objects.exists() or TesterFeedback.objects.exists())

        dorms = list(DormAccommodation.objects.order_by("chain_dorm_id"))
        self.assertEqual([d.chain_dorm_id for d in dorms], [1, 2, 3, 4])
        self.assertEqual([d.dorm_name for d in dorms],
                         ["Casa Verde Studio", "Lumina Loft 5F", "Taft Hub Room 304", "Maginhawa Pods A"])
        self.assertTrue(all(d.price_xlm and d.owner and d.image for d in dorms))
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


def make_pod(dorm, chain_pod_id=1, deadline_in=timedelta(days=7), **kwargs):
    from django.conf import settings
    return Pod.objects.create(
        dorm=dorm,
        contract_id=kwargs.pop("contract_id", settings.STELLAR_ESCROW_CONTRACT_ID),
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
