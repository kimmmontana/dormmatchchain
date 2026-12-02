"""Wallet binding: prove a user controls a Stellar address before linking it.

1. issue_challenge() saves a one-time nonce and returns the message to sign.
2. The wallet signs that message (SEP-53, via StellarWalletsKit.signMessage).
3. verify_challenge() spends the nonce, checks the signature against the
   address, and only then sets CustomerProfile.stellar_address.

The message is always rebuilt from the database row, never taken from the
browser, so the user signs exactly what the server issued.
"""

import base64
import binascii
import secrets
from datetime import timedelta, timezone as dt_timezone

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from stellar_sdk import Keypair, StrKey
from stellar_sdk.exceptions import BadSignatureError

from .models import CustomerProfile, WalletChallenge, profile_of

CHALLENGE_TTL = timedelta(minutes=5)
RATE_LIMIT = 5                      # challenges per user...
RATE_WINDOW = timedelta(minutes=10)  # ...in this window


class WalletBindingError(Exception):
    """A user-facing reason the binding step was refused."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def build_message(challenge):
    return (
        "DormMatch wallet binding\n"
        f"Account: {challenge.user_id}\n"
        f"Address: {challenge.stellar_address}\n"
        f"Network: {settings.STELLAR_NETWORK_PASSPHRASE}\n"
        f"Nonce: {challenge.nonce}\n"
        f"Expires: {challenge.expires_at.astimezone(dt_timezone.utc).strftime('%Y-%m-%d %H:%M:%S')} UTC"
    )


def _bound_elsewhere(user, address):
    return CustomerProfile.objects.filter(stellar_address=address).exclude(user=user).exists()


def issue_challenge(user, address):
    """Create a WalletChallenge for `address` and return it."""
    if profile_of(user) is None:
        raise WalletBindingError("Only student accounts can link a wallet.", status=403)
    if not isinstance(address, str) or not StrKey.is_valid_ed25519_public_key(address):
        raise WalletBindingError("That is not a valid Stellar public key.")
    if _bound_elsewhere(user, address):
        raise WalletBindingError("This wallet is already linked to another account.")
    now = timezone.now()
    recent = WalletChallenge.objects.filter(user=user, created_at__gte=now - RATE_WINDOW).count()
    if recent >= RATE_LIMIT:
        raise WalletBindingError("Too many attempts. Wait a few minutes and try again.", status=429)
    return WalletChallenge.objects.create(
        user=user,
        stellar_address=address,
        nonce=secrets.token_urlsafe(32),
        expires_at=now + CHALLENGE_TTL,
    )


def _decode_signature(signature):
    if not isinstance(signature, str) or not signature:
        raise WalletBindingError("Missing signature.")
    try:
        return base64.b64decode(signature, validate=True)
    except (binascii.Error, ValueError):
        raise WalletBindingError("The signature is not valid base64.")


def verify_challenge(user, nonce, signature):
    """Spend the nonce, verify the signature, and bind the address. Returns the profile."""
    if not isinstance(nonce, str) or not nonce:
        raise WalletBindingError("Missing challenge.")
    now = timezone.now()
    # Claim the nonce atomically: only the first attempt (pass or fail) gets it.
    claimed = WalletChallenge.objects.filter(nonce=nonce, user=user, used_at__isnull=True).update(used_at=now)
    if claimed != 1:
        raise WalletBindingError("This challenge is invalid or was already used. Start again.")
    challenge = WalletChallenge.objects.get(nonce=nonce)
    if challenge.expires_at <= now:
        raise WalletBindingError("This challenge expired. Start again.")

    raw = _decode_signature(signature)
    try:
        Keypair.from_public_key(challenge.stellar_address).verify_message(build_message(challenge), raw)
    except (BadSignatureError, ValueError):
        raise WalletBindingError("The signature doesn't match this wallet.")

    profile = profile_of(user)
    if profile is None:
        raise WalletBindingError("Only student accounts can link a wallet.", status=403)
    if _bound_elsewhere(user, challenge.stellar_address):
        raise WalletBindingError("This wallet is already linked to another account.")
    profile.stellar_address = challenge.stellar_address
    profile.wallet_verified_at = now
    try:
        with transaction.atomic():
            profile.save(update_fields=['stellar_address', 'wallet_verified_at', 'updated_at'])
    except IntegrityError:
        # Lost a race with another account binding the same address.
        raise WalletBindingError("This wallet is already linked to another account.")
    return profile
