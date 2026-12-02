import json

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.contrib.messages.views import SuccessMessageMixin
from django.http import JsonResponse
from django.urls import reverse_lazy
from django.views.decorators.http import require_POST
from django.views.generic import CreateView

from . import wallet
from .forms import CustomAuthenticationForm, CustomUserCreationForm


class SignUpView(SuccessMessageMixin, CreateView):
    form_class = CustomUserCreationForm
    success_url = reverse_lazy('login')
    template_name = "registration/signup.html"
    success_message = "Your account is ready. Log in to start booking."


class CustomLoginView(LoginView):
    authentication_form = CustomAuthenticationForm
    redirect_authenticated_user = True


def _read_json(request):
    try:
        data = json.loads(request.body)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _json_login_required(view):
    """login_required, but answers fetch() calls with JSON instead of a redirect."""
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({'error': 'Log in first.'}, status=401)
        return view(request, *args, **kwargs)
    wrapper.__name__ = view.__name__
    return wrapper


@require_POST
@_json_login_required
def wallet_challenge(request):
    """Step 1: issue a one-time message for the wallet to sign."""
    try:
        challenge = wallet.issue_challenge(request.user, _read_json(request).get('address'))
    except wallet.WalletBindingError as exc:
        return JsonResponse({'error': str(exc)}, status=exc.status)
    return JsonResponse({
        'nonce': challenge.nonce,
        'message': wallet.build_message(challenge),
        'expires_at': challenge.expires_at.isoformat(),
        'network_passphrase': settings.STELLAR_NETWORK_PASSPHRASE,
    })


@require_POST
@_json_login_required
def wallet_verify(request):
    """Step 2: check the signature and link the wallet to this account."""
    data = _read_json(request)
    try:
        profile = wallet.verify_challenge(request.user, data.get('nonce'), data.get('signature'))
    except wallet.WalletBindingError as exc:
        return JsonResponse({'error': str(exc)}, status=exc.status)
    return JsonResponse({
        'address': profile.stellar_address,
        'verified_at': profile.wallet_verified_at.isoformat(),
    })
