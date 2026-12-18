from django.conf import settings

from accounts.models import profile_of

from . import escrow, settlement


def stellar_settings(request):
    profile = profile_of(getattr(request, "user", None))
    return {
        # Wallet payments are on when the DormEscrow contract is configured.
        "stellar_enabled": escrow.is_enabled(),
        "stellar_network_passphrase": settings.STELLAR_NETWORK_PASSPHRASE,
        "stellar_explorer_url": settings.STELLAR_EXPLORER_URL,
        # The verified wallet linked to this account, or "" (see accounts.wallet).
        "linked_wallet": profile.stellar_address if profile and profile.has_verified_wallet else "",
        # DormEscrow (phase 5): network settings for static/js/escrow.js.
        "escrow_enabled": escrow.is_enabled(),
        "escrow": settlement.browser_config(),
    }
