from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from stellar_sdk import StrKey

middle_initial_validator = RegexValidator(r'^[A-Za-z]{0,3}$', 'Use up to 3 letters, without a period.')
ph_mobile_validator = RegexValidator(r'^(\+639|09)\d{9}$', 'Use a PH mobile number like 09171234567 or +639171234567.')


def validate_stellar_address(value):
    """A Stellar account public key (G..., 56 characters)."""
    if not StrKey.is_valid_ed25519_public_key(value or ''):
        raise ValidationError('Enter a valid Stellar public key (starts with G, 56 characters).')
