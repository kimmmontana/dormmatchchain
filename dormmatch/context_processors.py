from django.conf import settings

from accounts.models import profile_of

from . import stellar


def stellar_settings(request):
    profile = profile_of(getattr(request, "user", None))
    return {
        "stellar_enabled": stellar.is_enabled(),
        "stellar_network_passphrase": settings.STELLAR_NETWORK_PASSPHRASE,
        "stellar_explorer_url": settings.STELLAR_EXPLORER_URL,
        # The verified wallet linked to this account, or "" (see accounts.wallet).
        "linked_wallet": profile.stellar_address if profile and profile.has_verified_wallet else "",
    }
