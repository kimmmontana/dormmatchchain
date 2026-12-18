import base64
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone
from stellar_sdk import Keypair

from .models import CustomerProfile, WalletChallenge


def make_student(username):
    user = get_user_model().objects.create_user(username=username, email=f"{username}@example.com", password="x")
    CustomerProfile.objects.create(user=user, gender="Cisgender Female", contact_number="09171234567",
                                   school="UST", degree_program="BS")
    return user


class CustomerProfileModelTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="maria", email="maria@example.com", password="x", first_name="Maria", last_name="Reyes")

    def make_profile(self, **kwargs):
        data = {"user": self.user, "gender": "Cisgender Female", "contact_number": "09171234567",
                "school": "UST", "degree_program": "BS Nursing"}
        data.update(kwargs)
        return CustomerProfile.objects.create(**data)

    def test_full_name_with_middle_initial_and_suffix(self):
        profile = self.make_profile(middle_initial="s", suffix="Jr")
        self.assertEqual(profile.middle_initial, "S")
        self.assertEqual(profile.full_name, "Maria S. Reyes Jr.")

    def test_full_name_without_optional_parts(self):
        self.assertEqual(self.make_profile().full_name, "Maria Reyes")

    def test_age_from_birthday(self):
        self.assertIsNone(self.make_profile().age)
        profile = CustomerProfile.objects.get(user=self.user)
        profile.birthday = date(2000, 1, 1)
        today = date.today()
        self.assertEqual(profile.age, today.year - 2000 - ((today.month, today.day) < (1, 1)))

    def test_validators(self):
        profile = CustomerProfile(user=self.user, gender="Cisgender Female", contact_number="12345",
                                  school="UST", degree_program="BS", middle_initial="A.")
        with self.assertRaises(ValidationError) as ctx:
            profile.full_clean()
        self.assertIn("contact_number", ctx.exception.message_dict)
        self.assertIn("middle_initial", ctx.exception.message_dict)

    def test_no_wallet_by_default(self):
        profile = self.make_profile()
        self.assertIsNone(profile.stellar_address)
        self.assertFalse(profile.has_verified_wallet)

    def test_profiles_without_wallet_do_not_collide_on_unique(self):
        self.make_profile()
        other = get_user_model().objects.create_user(username="paolo", email="paolo@example.com", password="x")
        self.make_profile(user=other, gender="Cisgender Male")
        self.assertEqual(CustomerProfile.objects.filter(stellar_address__isnull=True).count(), 2)

    def test_one_wallet_cannot_be_bound_to_two_accounts(self):
        address = Keypair.random().public_key
        self.make_profile(stellar_address=address, wallet_verified_at=timezone.now())
        other = get_user_model().objects.create_user(username="paolo", email="paolo@example.com", password="x")
        with self.assertRaises(IntegrityError):
            self.make_profile(user=other, stellar_address=address)

    def test_stellar_address_is_not_editable_in_forms(self):
        field = CustomerProfile._meta.get_field("stellar_address")
        self.assertFalse(field.editable)
        self.assertFalse(CustomerProfile._meta.get_field("wallet_verified_at").editable)


class WalletChallengeModelTests(TestCase):
    def test_nonce_is_unique(self):
        user = get_user_model().objects.create_user(username="maria", email="maria@example.com", password="x")
        address = Keypair.random().public_key
        expires = timezone.now() + timedelta(minutes=5)
        WalletChallenge.objects.create(user=user, stellar_address=address, nonce="abc", expires_at=expires)
        with self.assertRaises(IntegrityError):
            WalletChallenge.objects.create(user=user, stellar_address=address, nonce="abc", expires_at=expires)

    def test_address_validator(self):
        user = get_user_model().objects.create_user(username="maria", email="maria@example.com", password="x")
        challenge = WalletChallenge(user=user, stellar_address="GNOTANADDRESS", nonce="n",
                                    expires_at=timezone.now())
        with self.assertRaises(ValidationError):
            challenge.full_clean()


class CopyStudentFieldsMigrationTests(TransactionTestCase):
    before = [("accounts", "0002_customerprofile_walletchallenge")]
    after = [("accounts", "0003_copy_student_fields_to_profile")]

    def setUp(self):
        executor = MigrationExecutor(connection)
        executor.migrate(self.before)
        old_apps = executor.loader.project_state(self.before).apps
        User = old_apps.get_model("accounts", "CustomUser")
        User.objects.create(username="maria", email="maria@example.com", first_name="Maria", last_name="Reyes",
                            suffix="Jr", birthday=date(2004, 3, 14), gender="Cisgender Female",
                            contact_number="09171234567", school="U" * 200, degree_program="BS Nursing")
        User.objects.create(username="admin", email="admin@example.com", gender="", suffix=None,
                            contact_number="", school="", degree_program="")
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(self.after)
        self.apps = executor.loader.project_state(self.after).apps

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(executor.loader.graph.leaf_nodes())

    def test_every_user_gets_a_profile_with_copied_fields(self):
        Profile = self.apps.get_model("accounts", "CustomerProfile")
        self.assertEqual(Profile.objects.count(), 2)
        maria = Profile.objects.get(user_id="maria")
        self.assertEqual((maria.suffix, maria.birthday, maria.gender, maria.contact_number, maria.degree_program),
                         ("Jr", date(2004, 3, 14), "Cisgender Female", "09171234567", "BS Nursing"))
        self.assertEqual(len(maria.school), 150)
        self.assertIsNone(maria.stellar_address)
        admin = Profile.objects.get(user_id="admin")
        self.assertEqual(admin.suffix, "")


class CustomUserModelTests(TestCase):
    def test_age_is_computed_from_birthday(self):
        user = get_user_model()(username="kim", birthday=date(2000, 1, 1))
        today = date.today()
        expected = today.year - 2000 - ((today.month, today.day) < (1, 1))
        self.assertEqual(user.age, expected)

    def test_age_is_none_without_birthday(self):
        user = get_user_model()(username="kim")
        self.assertIsNone(user.age)


class SignUpViewTests(TestCase):
    def test_signup_page_renders(self):
        response = self.client.get(reverse("signup"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "registration/signup.html")

    def test_signup_fields_use_bootstrap_widgets(self):
        response = self.client.get(reverse("signup"))
        self.assertContains(response, 'type="date"')
        self.assertContains(response, 'class="form-select"')
        self.assertContains(response, 'class="form-control"')

    def test_signup_creates_user_and_redirects_to_login(self):
        response = self.client.post(
            reverse("signup"),
            {
                "username": "student1",
                "first_name": "Juan",
                "last_name": "Dela Cruz",
                "gender": "Cisgender Male",
                "contact_number": "09171234567",
                "email": "juan@example.com",
                "school": "University of the Philippines",
                "degree_program": "BS Computer Science",
                "password1": "a-Strong-pass-123",
                "password2": "a-Strong-pass-123",
            },
            follow=True,
        )
        self.assertRedirects(response, reverse("login"))
        self.assertContains(response, "Your account is ready.")
        self.assertTrue(get_user_model().objects.filter(username="student1").exists())

    def test_signup_rejects_duplicate_email(self):
        get_user_model().objects.create_user(username="existing", email="juan@example.com", password="x")
        response = self.client.post(
            reverse("signup"),
            {
                "username": "student1",
                "email": "juan@example.com",
                "password1": "a-Strong-pass-123",
                "password2": "a-Strong-pass-123",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Please fix the highlighted fields below.")
        self.assertFalse(get_user_model().objects.filter(username="student1").exists())


class LoginViewTests(TestCase):
    def setUp(self):
        get_user_model().objects.create_user(username="student1", email="juan@example.com", password="a-Strong-pass-123")

    def test_login_page_renders_styled_form(self):
        response = self.client.get(reverse("login"))
        self.assertTemplateUsed(response, "registration/login.html")
        self.assertContains(response, 'class="form-control"')

    def test_login_with_wrong_password_shows_error(self):
        response = self.client.post(reverse("login"), {"username": "student1", "password": "wrong"})
        self.assertContains(response, "alert-danger")

    def test_logged_in_user_is_redirected_away_from_login(self):
        self.client.login(username="student1", password="a-Strong-pass-123")
        response = self.client.get(reverse("login"))
        self.assertRedirects(response, reverse("home"))


class SignUpCreatesProfileTests(TestCase):
    def test_signup_saves_student_details_on_profile(self):
        self.client.post(reverse("signup"), {
            "username": "student1", "first_name": "Juan", "middle_initial": "p", "last_name": "Dela Cruz",
            "suffix": "Jr", "gender": "Cisgender Male", "contact_number": "09171234567",
            "email": "juan@example.com", "school": "UP Diliman", "degree_program": "BS CS",
            "password1": "a-Strong-pass-123", "password2": "a-Strong-pass-123",
        })
        profile = CustomerProfile.objects.get(user_id="student1")
        self.assertEqual((profile.gender, profile.school, profile.middle_initial, profile.suffix),
                         ("Cisgender Male", "UP Diliman", "P", "Jr"))
        self.assertEqual(profile.full_name, "Juan P. Dela Cruz Jr.")
        self.assertIsNone(profile.stellar_address)

    def test_signup_validates_profile_fields(self):
        response = self.client.post(reverse("signup"), {
            "username": "student1", "first_name": "Juan", "last_name": "Dela Cruz", "gender": "Cisgender Male",
            "contact_number": "12345", "email": "juan@example.com", "school": "UP", "degree_program": "BS",
            "password1": "a-Strong-pass-123", "password2": "a-Strong-pass-123",
        })
        self.assertEqual(response.status_code, 200)
        self.assertIn("contact_number", response.context["form"].errors)
        self.assertFalse(get_user_model().objects.filter(username="student1").exists())


class WalletBindingTests(TestCase):
    """POST /accounts/wallet/challenge/ then /accounts/wallet/verify/ with a real SEP-53 signature."""

    def setUp(self):
        self.user = make_student("maria")
        self.client.force_login(self.user)
        self.keypair = Keypair.random()

    def challenge(self, address=None):
        return self.client.post(reverse("wallet_challenge"), {"address": address or self.keypair.public_key},
                                content_type="application/json")

    def verify(self, nonce, signature):
        return self.client.post(reverse("wallet_verify"), {"nonce": nonce, "signature": signature},
                                content_type="application/json")

    def sign(self, message, keypair=None):
        return base64.b64encode((keypair or self.keypair).sign_message(message)).decode()

    def profile(self):
        return CustomerProfile.objects.get(user=self.user)

    def test_happy_path_binds_wallet(self):
        data = self.challenge().json()
        self.assertIn(f"Address: {self.keypair.public_key}", data["message"])
        self.assertIn("Account: maria", data["message"])
        self.assertIn("Test SDF Network ; September 2015", data["message"])
        response = self.verify(data["nonce"], self.sign(data["message"]))
        self.assertEqual(response.status_code, 200)
        profile = self.profile()
        self.assertEqual(profile.stellar_address, self.keypair.public_key)
        self.assertIsNotNone(profile.wallet_verified_at)
        self.assertIsNotNone(WalletChallenge.objects.get(nonce=data["nonce"]).used_at)

    def test_signature_from_another_wallet_is_rejected(self):
        data = self.challenge().json()
        response = self.verify(data["nonce"], self.sign(data["message"], Keypair.random()))
        self.assertEqual(response.status_code, 400)
        self.assertIsNone(self.profile().stellar_address)

    def test_signing_an_edited_message_is_rejected(self):
        data = self.challenge().json()
        edited = data["message"].replace("Account: maria", "Account: paolo")
        self.assertEqual(self.verify(data["nonce"], self.sign(edited)).status_code, 400)
        self.assertIsNone(self.profile().stellar_address)

    def test_nonce_cannot_be_reused(self):
        data = self.challenge().json()
        signature = self.sign(data["message"])
        self.assertEqual(self.verify(data["nonce"], signature).status_code, 200)
        self.assertEqual(self.verify(data["nonce"], signature).status_code, 400)

    def test_failed_attempt_spends_the_nonce(self):
        data = self.challenge().json()
        self.verify(data["nonce"], self.sign(data["message"], Keypair.random()))
        response = self.verify(data["nonce"], self.sign(data["message"]))
        self.assertEqual(response.status_code, 400)
        self.assertIsNone(self.profile().stellar_address)

    def test_expired_challenge_is_rejected(self):
        data = self.challenge().json()
        WalletChallenge.objects.filter(nonce=data["nonce"]).update(expires_at=timezone.now() - timedelta(seconds=1))
        response = self.verify(data["nonce"], self.sign(data["message"]))
        self.assertEqual(response.status_code, 400)
        self.assertIn("expired", response.json()["error"])

    def test_another_users_nonce_is_rejected(self):
        data = self.challenge().json()
        signature = self.sign(data["message"])
        self.client.force_login(make_student("paolo"))
        self.assertEqual(self.verify(data["nonce"], signature).status_code, 400)
        self.assertFalse(CustomerProfile.objects.filter(stellar_address=self.keypair.public_key).exists())

    def test_wallet_bound_to_another_account_is_refused(self):
        other = make_student("paolo")
        CustomerProfile.objects.filter(user=other).update(stellar_address=self.keypair.public_key,
                                                          wallet_verified_at=timezone.now())
        response = self.challenge()
        self.assertEqual(response.status_code, 400)
        self.assertIn("another account", response.json()["error"])

    def test_invalid_address_is_refused(self):
        self.assertEqual(self.challenge("GNOTAREALKEY").status_code, 400)
        self.assertFalse(WalletChallenge.objects.exists())

    def test_rate_limit(self):
        for _ in range(5):
            self.assertEqual(self.challenge().status_code, 200)
        self.assertEqual(self.challenge().status_code, 429)

    def test_bad_base64_signature(self):
        data = self.challenge().json()
        self.assertEqual(self.verify(data["nonce"], "not base64!!").status_code, 400)

    def test_rebinding_to_a_new_wallet(self):
        data = self.challenge().json()
        self.verify(data["nonce"], self.sign(data["message"]))
        new = Keypair.random()
        data = self.challenge(new.public_key).json()
        self.assertEqual(self.verify(data["nonce"], self.sign(data["message"], new)).status_code, 200)
        self.assertEqual(self.profile().stellar_address, new.public_key)

    def test_requires_login_and_post(self):
        self.assertEqual(self.client.get(reverse("wallet_challenge")).status_code, 405)
        self.client.logout()
        self.assertEqual(self.challenge().status_code, 401)
        self.assertEqual(self.verify("x", "y").status_code, 401)

    def test_account_without_profile_cannot_bind(self):
        staff = get_user_model().objects.create_user(username="staff", email="s@example.com", password="x")
        self.client.force_login(staff)
        self.assertEqual(self.challenge().status_code, 403)

    def test_booking_status_page_shows_connect_card(self):
        with self.settings(STELLAR_ESCROW_CONTRACT_ID="C" * 56):
            response = self.client.get(reverse("booking-status"))
        self.assertContains(response, 'id="wallet-connect"')
        self.assertContains(response, "Connect wallet")
        self.assertContains(response, "stellar-wallets-kit@2.8.0", count=0)  # loaded by the module, not inline
        self.assertContains(response, "js/stellar-wallet.js")
