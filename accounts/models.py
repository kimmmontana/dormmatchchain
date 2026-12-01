from datetime import date

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models

from .validators import middle_initial_validator, ph_mobile_validator, validate_stellar_address


def _age(birthday):
    if not birthday:
        return None
    today = date.today()
    return today.year - birthday.year - ((today.month, today.day) < (birthday.month, birthday.day))


class CustomUser(AbstractUser):
    """Login identity. Student details live on CustomerProfile.

    The student columns below were copied to CustomerProfile in phase 3 and are
    no longer read or written by the app; they are dropped in phase 5.
    """

    SUFFIX_CHOICES = [
        ('Jr', 'Jr.'),
        ('Sr', 'Sr.'),
        ('II', 'II'),
        ('III', 'III'),
    ]

    GENDER_CHOICES = [
        ('Cisgender Female', 'Cisgender Female'),
        ('Cisgender Male', 'Cisgender Male'),
        ('Transgender Male', 'Transgender Male'),
        ('Transgender Female', 'Transgender Female'),
        ('Non-Binary', 'Non-Binary'),
    ]

    username = models.CharField(max_length=255, primary_key=True)
    first_name = models.CharField(max_length=30)
    last_name = models.CharField(max_length=30)
    suffix = models.CharField(max_length=10, choices=SUFFIX_CHOICES, blank=True, null=True)
    birthday = models.DateField(null=True, blank=True)
    gender = models.CharField(max_length=20, choices=GENDER_CHOICES)
    contact_number = models.CharField(max_length=15)
    email = models.EmailField(unique=True)
    school = models.CharField(max_length=255)
    degree_program = models.CharField(max_length=100)

    @property
    def age(self):
        return _age(self.birthday)


class CustomerProfile(models.Model):
    """Student details, one per student account."""

    YEAR_LEVEL_CHOICES = [(n, f'Year {n}') for n in range(1, 7)]

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='customer_profile')
    middle_initial = models.CharField(max_length=3, blank=True, validators=[middle_initial_validator])
    suffix = models.CharField(max_length=10, choices=CustomUser.SUFFIX_CHOICES, blank=True)
    birthday = models.DateField(null=True, blank=True)
    gender = models.CharField(max_length=20, choices=CustomUser.GENDER_CHOICES)
    contact_number = models.CharField(max_length=16, validators=[ph_mobile_validator])
    school = models.CharField(max_length=150)
    degree_program = models.CharField(max_length=100)
    year_level = models.PositiveSmallIntegerField(choices=YEAR_LEVEL_CHOICES, null=True, blank=True)
    # Only ever set by the wallet-binding flow, after the signature is verified.
    stellar_address = models.CharField(
        max_length=56, unique=True, null=True, blank=True, editable=False,
        validators=[validate_stellar_address],
    )
    wallet_verified_at = models.DateTimeField(null=True, blank=True, editable=False)
    profile_photo = models.ImageField(upload_to='profiles/', null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.full_name or self.user.username

    def save(self, *args, **kwargs):
        self.middle_initial = (self.middle_initial or '').upper()
        super().save(*args, **kwargs)

    @property
    def age(self):
        return _age(self.birthday)

    @property
    def full_name(self):
        """'Maria S. Reyes Jr.'"""
        parts = [self.user.first_name]
        if self.middle_initial:
            parts.append(f'{self.middle_initial}.')
        parts.append(self.user.last_name)
        if self.suffix:
            parts.append(self.get_suffix_display())
        return ' '.join(p for p in parts if p)

    @property
    def has_verified_wallet(self):
        return bool(self.stellar_address and self.wallet_verified_at)


def profile_of(user):
    """The user's CustomerProfile, or None (anonymous users, staff without one)."""
    if not getattr(user, 'is_authenticated', False):
        return None
    try:
        return user.customer_profile
    except CustomerProfile.DoesNotExist:
        return None


class WalletChallenge(models.Model):
    """A one-time nonce the user's wallet signs to prove it owns a Stellar address."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='wallet_challenges')
    stellar_address = models.CharField(max_length=56, validators=[validate_stellar_address])
    nonce = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    # Set on the first verification attempt, pass or fail, so a nonce is tried once.
    used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=['user', 'created_at'], name='challenge_user_created_idx')]

    def __str__(self):
        return f'{self.user_id} → {self.stellar_address[:6]}…'
