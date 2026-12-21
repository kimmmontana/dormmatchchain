"""Sprint validation progress against the SOW §6.3 success metrics (phase 6).

Counts come only from verified records: a deposit counts once its
ChainTransaction is `success`, a pod once the contract's release or a
refund is verified. Staff accounts are not counted as external testers.
"""
from django.contrib.auth import get_user_model
from django.db.models import Avg, Count, Exists, OuterRef, Q
from django.utils.timezone import now

from accounts.models import CustomerProfile

from .models import BookingStatus, ChainTransaction, Pod, TesterFeedback


def _metric(label, value, target, *, at_most=False, display=None):
    met = value <= target if at_most else value >= target
    return {
        'label': label,
        'value': value,
        'display': display if display is not None else value,
        'target': target,
        'target_display': f"{'≤' if at_most else '≥'} {target}",
        'met': met,
        'remaining': 0 if met else (value - target if at_most else target - value),
    }


def metrics():
    staff = get_user_model().objects.filter(Q(is_staff=True) | Q(is_superuser=True))
    tester_bookings = (
        BookingStatus.objects.filter(pod__isnull=False, book_status__in=('Paid', 'Refunded'))
        .exclude(deposit_tx_hash=None).exclude(user_id__in=staff)
    )
    testers = tester_bookings.values('user_id').distinct().count()
    wallets = (
        CustomerProfile.objects.exclude(stellar_address__isnull=True).exclude(stellar_address='')
        .exclude(wallet_verified_at=None).exclude(user__in=staff).count()
    )
    survey = TesterFeedback.objects.exclude(user__in=staff).aggregate(n=Count('id'), avg=Avg('rating'))
    verified = ChainTransaction.objects.filter(status='success')
    full_released = Pod.objects.filter(status='Released', capacity=4).count()
    refunded = BookingStatus.objects.filter(pod=OuterRef('pk'), book_status='Refunded')
    with_refund = Pod.objects.annotate(has_refund=Exists(refunded)).filter(has_refund=True)
    expiry_refunds = with_refund.filter(status='Open', deadline__lte=now()).count()
    cancel_refunds = with_refund.filter(status='Cancelled').count()
    verified_deposit = ChainTransaction.objects.filter(
        status='success', function='deposit', tx_hash=OuterRef('deposit_tx_hash'), booking=OuterRef('pk'))
    paid_unverified = (
        BookingStatus.objects.filter(book_status='Paid', pod__isnull=False)
        .annotate(ok=Exists(verified_deposit)).filter(ok=False).count()
    )
    average = round(survey['avg'], 2) if survey['avg'] is not None else 0

    return [
        _metric('External testers who booked and paid a deposit', testers, 20),
        _metric('Tester wallets linked to DormMatch accounts', wallets, 20),
        _metric('Post-test survey responses', survey['n'], 20),
        _metric('Average rating of booking and payment (out of 5)', average, 4.0,
                display=f"{average:.2f}" if survey['n'] else "—"),
        _metric('Verified testnet transactions through the product', verified.count(), 60),
        _metric('Verified escrow deposits', verified.filter(function='deposit').count(), 40),
        _metric('Shared pods filled to 4/4 and released', full_released, 5),
        _metric('Refund scenarios completed (expiry + cancellation)', expiry_refunds + cancel_refunds, 3,
                display=f"{expiry_refunds + cancel_refunds} ({expiry_refunds} expiry, {cancel_refunds} cancel)"),
        _metric('Paid bookings without a verified escrow transaction', paid_unverified, 0, at_most=True),
    ]
