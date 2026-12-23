"""JSON endpoints for DormEscrow (phase 5).

The browser builds, simulates, signs and submits every transaction, then
posts its hash here. Each confirm endpoint verifies the hash on Stellar
(settlement -> escrow) before changing anything. Responses:

* 200 {"status": "ok", ...}       verified and recorded (or already was)
* 202 {"status": "pending", ...}  not final yet; post the same hash again
* 400 {"error": "..."}            rejected; nothing changed
"""
import logging

from django.conf import settings

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django import forms
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from . import escrow, settlement
from .models import BookingStatus, ChainTransaction, DormAccommodation, Pod, TesterFeedback
from .views import _bound_wallet, _gender, _read_json, survey_booking

logger = logging.getLogger(__name__)


def _error(message, status=400):
    return JsonResponse({'error': message}, status=status)


def _tx_hash(request):
    tx_hash = _read_json(request).get('tx_hash', '')
    return tx_hash.lower() if isinstance(tx_hash, str) else ''


def _settle(apply, describe):
    """Run a settlement step and map its outcome to a response."""
    try:
        result = apply()
    except escrow.VerificationPending as exc:
        return JsonResponse({'status': 'pending', 'message': str(exc)}, status=202)
    except (escrow.VerificationFailed, settlement.SettlementError) as exc:
        return _error(str(exc))
    except escrow.EscrowError as exc:
        logger.warning("Escrow settlement failed: %s", exc)
        return _error(str(exc))
    return JsonResponse({'status': 'ok', **describe(result)})


def _receipt(tx_hash):
    return {"tx_hash": tx_hash, "explorer_url": f"{settings.STELLAR_EXPLORER_URL}/tx/{tx_hash}"}


def escrow_required(view):
    def wrapped(request, *args, **kwargs):
        if not escrow.is_enabled():
            return _error('Escrow payments are not enabled.')
        return view(request, *args, **kwargs)
    wrapped.__name__ = view.__name__
    wrapped.__doc__ = view.__doc__
    return wrapped


def _staff_wallet(request):
    """The operator's bound wallet. Only staff may run pods."""
    if not request.user.is_staff:
        raise PermissionDenied
    return _bound_wallet(request.user)


# ----------------------------------------------------------------------
# Student
# ----------------------------------------------------------------------


@login_required
@require_POST
@escrow_required
def hold_seat(request, pk):
    """Reserve a seat for 10 minutes and return what the browser needs to pay."""
    pod = get_object_or_404(settlement.live_pods().select_related('dorm'), pk=pk)
    dorm = pod.dorm
    wallet = _bound_wallet(request.user)
    if not wallet:
        return _error('Link your Stellar wallet before booking.')
    if not dorm.is_active:
        return _error('This room is not available.')
    if not dorm.allows_gender(_gender(request.user)):
        return _error(f'This dorm is {dorm.get_gender_policy_display().lower()}.')
    try:
        booking = settlement.create_hold(pod=pod, user=request.user, wallet=wallet)
    except settlement.SettlementError as exc:
        return _error(str(exc))
    return JsonResponse({
        'status': 'ok',
        'booking_id': booking.pk,
        'call': {
            'function': 'deposit',
            'student': booking.wallet_address,
            'pod_id': pod.chain_pod_id,
            'amount_stroops': escrow.to_stroops(booking.amount_xlm),
        },
        'amount_xlm': str(booking.amount_xlm),
        'hold_expires_at': booking.quote_expires_at.isoformat(),
        'confirm_url': reverse('escrow_confirm_deposit', args=[booking.pk]),
        **settlement.browser_config(),
    })


def _own_booking(request, pk):
    return get_object_or_404(BookingStatus.objects.select_related('pod', 'dorm_id'), pk=pk, user_id=request.user)


@login_required
@require_POST
@escrow_required
def confirm_deposit(request, pk):
    booking = _own_booking(request, pk)
    tx_hash = _tx_hash(request)
    return _settle(
        lambda: settlement.confirm_deposit(booking, tx_hash),
        lambda b: {'booking_status': b.book_status, 'pod_status': b.pod.display_status,
                   'redirect': reverse('booking-status'), **_receipt(b.deposit_tx_hash)},
    )


@login_required
@require_POST
@escrow_required
def confirm_refund(request, pk):
    booking = _own_booking(request, pk)
    tx_hash = _tx_hash(request)
    return _settle(
        lambda: settlement.confirm_refund(booking, tx_hash),
        lambda b: {'booking_status': b.book_status, **_receipt(b.refund_tx_hash)},
    )


# ----------------------------------------------------------------------
# Operator (staff)
# ----------------------------------------------------------------------


@login_required
@require_POST
@escrow_required
def confirm_open_pod(request, pk):
    operator = _staff_wallet(request)
    if not operator:
        return _error('Link the operator wallet to your account first.')
    dorm = get_object_or_404(DormAccommodation, pk=pk)
    tx_hash = _tx_hash(request)
    return _settle(
        lambda: settlement.record_pod_opened(dorm=dorm, user=request.user, operator=operator, tx_hash=tx_hash),
        lambda pod: {'pod_id': pod.pk, 'chain_pod_id': pod.chain_pod_id, **_receipt(pod.open_tx_hash)},
    )


def _operator_pod(request, pk):
    operator = _staff_wallet(request)
    pod = get_object_or_404(settlement.live_pods().select_related('dorm'), pk=pk)
    if pod.operator_address != operator:
        raise PermissionDenied
    return pod


@login_required
@require_POST
@escrow_required
def confirm_release(request, pk):
    pod = _operator_pod(request, pk)
    tx_hash = _tx_hash(request)
    return _settle(
        lambda: settlement.confirm_release(pod, user=request.user, tx_hash=tx_hash),
        lambda p: {'pod_status': p.display_status, **_receipt(p.release_tx_hash)},
    )


@login_required
@require_POST
@escrow_required
def confirm_cancel(request, pk):
    pod = _operator_pod(request, pk)
    tx_hash = _tx_hash(request)
    return _settle(
        lambda: settlement.confirm_cancel(pod, user=request.user, tx_hash=tx_hash),
        lambda p: {'pod_status': p.display_status, **_receipt(p.cancel_tx_hash)},
    )


# ----------------------------------------------------------------------
# Operator page
# ----------------------------------------------------------------------

# Deadline choices for a new pod, in seconds. The short ones are for refund tests.
POD_DEADLINES = [
    (7 * 86400, '7 days (default)'),
    (3 * 86400, '3 days'),
    (86400, '1 day'),
    (3600, '1 hour (test)'),
    (600, '10 minutes (test)'),
    (120, '2 minutes (test)'),
]


@login_required
def operator_pods(request):
    """Staff page: open a pod per room, release full pods, cancel pods."""
    if not request.user.is_staff:
        raise PermissionDenied
    wallet = _bound_wallet(request.user)
    rooms = []
    for dorm in DormAccommodation.objects.filter(is_active=True).order_by('dorm_id'):
        pod = settlement.current_pod(dorm)
        rooms.append({
            'dorm': dorm,
            'pod': pod,
            'paid': pod.bookings.filter(book_status='Paid').count() if pod else 0,
            'can_open': settlement.room_can_open_pod(dorm) and dorm.price_xlm and 1 <= dorm.resident_capacity <= 4,
            'deposit_stroops': escrow.to_stroops(dorm.price_xlm) if dorm.price_xlm else None,
            'is_mine': bool(pod and wallet and pod.operator_address == wallet),
        })
    history = Pod.objects.exclude(status__in=('Open', 'Full')).select_related('dorm')[:20]
    return render(request, 'operator_pods.html', {
        'rooms': rooms,
        'history': history,
        'operator_wallet': wallet,
        'deadlines': POD_DEADLINES,
    })


# ----------------------------------------------------------------------
# Scheduled monitoring
# ----------------------------------------------------------------------


def monitor_run(request):
    """Run one monitor_escrow pass for a scheduler (Supabase Cron, Vercel Cron).

    Requires `Authorization: Bearer <CRON_SECRET>`, which Vercel Cron sends by
    itself when CRON_SECRET is set. Without the setting the endpoint does not exist.
    """
    import hmac
    from io import StringIO

    from django.http import Http404

    from .management.commands.monitor_escrow import Command as MonitorCommand

    secret = settings.CRON_SECRET
    if not secret:
        raise Http404
    given = request.headers.get('Authorization', '')
    if not hmac.compare_digest(given.encode(), f'Bearer {secret}'.encode()):
        return JsonResponse({'error': 'Unauthorized.'}, status=401)
    if not escrow.is_enabled():
        return JsonResponse({'status': 'off'})

    command = MonitorCommand(stdout=StringIO())
    command.dry_run = False
    summary = command.run_once(audit=True)
    status = 200 if not summary.get('audit_problems') else 409
    return JsonResponse({'status': 'ok' if status == 200 else 'audit_problems', **summary}, status=status)


# ----------------------------------------------------------------------
# Tester survey
# ----------------------------------------------------------------------


class FeedbackForm(forms.ModelForm):
    rating = forms.TypedChoiceField(choices=TesterFeedback.RATING_CHOICES, coerce=int, widget=forms.RadioSelect)

    class Meta:
        model = TesterFeedback
        fields = ['rating', 'wallet_setup', 'trust_escrow', 'comment']
        widgets = {
            'wallet_setup': forms.RadioSelect,
            'trust_escrow': forms.RadioSelect(choices=[(True, 'Yes'), (False, 'No')]),
            'comment': forms.Textarea(attrs={'rows': 3, 'maxlength': 2000, 'class': 'form-control'}),
        }


@login_required
@require_POST
def submit_feedback(request):
    """Save the tester survey (one per tester) and go back to My Bookings."""
    booking = survey_booking(request.user)
    if booking is None:
        messages.error(request, 'The survey opens after your first verified deposit.')
        return redirect('booking-status')
    if TesterFeedback.objects.filter(user=request.user).exists():
        messages.info(request, 'Thanks, we already have your answers.')
        return redirect('booking-status')
    form = FeedbackForm(request.POST)
    if not form.is_valid():
        messages.error(request, 'Please pick a rating from 1 to 5.')
        return redirect('booking-status')
    feedback = form.save(commit=False)
    feedback.user = request.user
    feedback.booking = booking
    feedback.wallet_address = booking.wallet_address
    feedback.save()
    messages.success(request, 'Thank you! Your feedback helps us get DormMatch ready for real deposits.')
    return redirect('booking-status')


# ----------------------------------------------------------------------
# Staff: validation progress and survey export
# ----------------------------------------------------------------------


def _staff_only(request):
    if not request.user.is_staff:
        raise PermissionDenied


@login_required
def operator_progress(request):
    """The SOW §6.3 targets with live counts from verified records."""
    _staff_only(request)
    from . import progress
    rows = progress.metrics()
    return render(request, 'operator_progress.html', {
        'metrics': rows,
        'met': sum(r['met'] for r in rows),
        'verified_count': ChainTransaction.objects.filter(status='success').count(),
        'feedback': TesterFeedback.objects.select_related('user', 'booking__dorm_id')[:50],
    })


def _csv(filename, header, rows):
    """A CSV download. Text that a spreadsheet would run as a formula is quoted."""
    import csv

    from django.http import HttpResponse

    def safe(value):
        return f"'{value}" if isinstance(value, str) and value[:1] in ('=', '+', '-', '@', '\t', '\r') else value

    response = HttpResponse(content_type='text/csv')
    response.write('\ufeff')  # tells Excel the file is UTF-8
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    writer = csv.writer(response)
    writer.writerow(header)
    writer.writerows([safe(v) for v in row] for row in rows)
    return response


@login_required
def transactions_csv(request):
    """Every verified DormEscrow transaction, grouped by pod (SOW evidence list).

    Has no names or usernames, so it can be shared as it is.
    """
    _staff_only(request)
    rows = (
        ChainTransaction.objects.filter(status='success').select_related('pod', 'submitted_by')
        .order_by('contract_id', 'chain_pod_id', 'ledger', 'pk')
    )
    return _csv('dormmatch-transactions.csv', [
        'contract', 'pod', 'pod_status', 'call', 'tx_hash', 'ledger', 'ledger_closed_at', 'wallet', 'made_by',
        'event', 'verified_at', 'explorer_url',
    ], ([
        t.contract_id, t.chain_pod_id, t.pod.display_status if t.pod else '', t.function, t.tx_hash, t.ledger,
        t.ledger_closed_at.isoformat() if t.ledger_closed_at else '', t.invoking_wallet,
        '' if t.submitted_by is None else 'staff' if t.submitted_by.is_staff or t.submitted_by.is_superuser else 'student',
        t.event_summary, t.verified_at.isoformat() if t.verified_at else '', t.explorer_url,
    ] for t in rows))


@login_required
def feedback_csv(request):
    """All survey responses as CSV (the SOW's survey export)."""
    _staff_only(request)
    return _csv('dormmatch-tester-survey.csv', ['submitted_at', 'username', 'wallet', 'booking', 'pod', 'rating',
                     'wallet_setup', 'trust_escrow', 'comment', 'deposit_tx'], ([
            f.created_at.isoformat(), f.user.get_username(), f.wallet_address, f.booking_id,
            f.booking.pod.chain_pod_id if f.booking.pod else '', f.rating, f.wallet_setup,
            '' if f.trust_escrow is None else ('yes' if f.trust_escrow else 'no'), f.comment,
            f.booking.deposit_tx_hash or '',
        ] for f in TesterFeedback.objects.select_related('user', 'booking__pod').order_by('created_at')))
