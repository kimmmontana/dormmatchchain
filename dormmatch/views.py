from django.views.generic import TemplateView, ListView, DetailView
from django.urls import reverse
from .models import DormAccommodation, BookingStatus
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_POST
from django.db import transaction
from accounts.models import profile_of
from django.utils.timezone import now
from . import escrow, ledger, settlement, stellar
import json
import logging

logger = logging.getLogger(__name__)

class HomePageView(TemplateView):
    template_name = "home.html"

class DormListMixin:
    """Live listings: every active dorm of one room type, full ones included."""
    model = DormAccommodation
    room_type = None

    def get_queryset(self):
        # Built per request so expired ForPayment holds are excluded at "now".
        return (
            DormAccommodation.objects.filter(room_type=self.room_type, is_active=True)
            .with_beds()
            .order_by('dorm_id')
        )


class DormDetailMixin:
    """Shared context for the dorm detail pages: availability and booking checks."""
    model = DormAccommodation
    context_object_name = 'dorm'

    def get_queryset(self):
        return DormAccommodation.objects.filter(is_active=True).with_beds()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        dorm = self.object
        context['gender_ok'] = dorm.allows_gender(_gender(self.request.user))
        # Booking is Stellar-only: same checks as the prepare endpoint.
        context['can_book'] = _booking_block_reason(dorm, self.request.user) is None
        if escrow.is_enabled():
            context.update(_escrow_context(dorm, self.request.user))
        return context


def _escrow_context(dorm, user):
    """The room's current DormEscrow pod, its live seats and this student's seat."""
    pod = settlement.current_pod(dorm)
    if pod is None:
        return {'pod': None}
    my_booking = (
        pod.bookings.filter(user_id=user, book_status__in=('Paid', 'Refunded', 'ForPayment'))
        .order_by('-pk').first()
    )
    if my_booking and my_booking.book_status == 'ForPayment' and my_booking.quote_expires_at <= now():
        my_booking = None
    return {
        'pod': pod,
        'pod_seats': settlement.pod_snapshot(pod),
        'pod_seats_open': settlement.seats_left(pod),
        'my_pod_booking': my_booking,
    }


class WaitlistPageView(DormListMixin, ListView):
    template_name = "waitlist.html"
    room_type = 'Shared'

class WaitlistDormDetailView(LoginRequiredMixin, DormDetailMixin, DetailView):
    template_name = 'details_waitlist.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['users_with_same_dorm'] = BookingStatus.objects.filter(
            dorm_id=self.object, book_status="Waitlisted"
        ).select_related('user_id__customer_profile')
        return context


class SolodormPageView(DormListMixin, ListView):
    template_name = 'solodorm.html'
    room_type = 'Solo'


class SoloDormDetailView(LoginRequiredMixin, DormDetailMixin, DetailView):
    template_name = 'details_solo.html'


class BookingStatusListView(LoginRequiredMixin, ListView):
    model = BookingStatus
    template_name = 'booking_status.html'
    context_object_name = 'booking_status'

    def get_queryset(self):
        # The logged-in user's bookings, newest first.
        return (
            BookingStatus.objects.filter(user_id=self.request.user)
            .select_related('dorm_id', 'pod')
            .order_by('-pk')
        )



class AboutusPageView(TemplateView):
    template_name = 'aboutus.html'


class SuccessPageView(TemplateView):
    template_name = 'success.html'


def _gender(user):
    profile = profile_of(user)
    return profile.gender if profile else ''


def _on_chain(dorm):
    return stellar.is_enabled() and dorm.is_active and dorm.is_on_stellar


def _booking_block_reason(dorm, user):
    """Why Django refuses to start a Stellar booking, or None if it may go ahead.

    Checked only before the wallet signs. Once a payment is on-chain, submit
    always records it: the contract has already enforced capacity.
    """
    if not _on_chain(dorm):
        return 'This dorm cannot be booked with Stellar.'
    if dorm.is_fully_booked:
        return 'This dorm is fully booked.'
    if not dorm.allows_gender(_gender(user)):
        return f'This dorm is {dorm.get_gender_policy_display().lower()}.'
    if not _bound_wallet(user):
        return 'Link your Stellar wallet before booking.'
    return None


def _bound_wallet(user):
    """The verified Stellar address linked to this account, or None."""
    profile = profile_of(user)
    return profile.stellar_address if profile and profile.has_verified_wallet else None


def _wallet_mismatch(user, address):
    """Why `address` may not pay for this user's booking, or None."""
    bound = _bound_wallet(user)
    if not bound:
        return 'Link your Stellar wallet before booking.'
    if address != bound:
        return f'Switch your wallet to the linked account {bound[:6]}…{bound[-4:]} and try again.'
    return None


def _read_json(request):
    try:
        return json.loads(request.body)
    except ValueError:
        return {}


@login_required
@require_POST
def stellar_prepare_booking(request, pk):
    """Build the unsigned `book` transaction for the student's wallet to sign."""
    dorm = get_object_or_404(DormAccommodation, pk=pk)
    address = _read_json(request).get('address')
    reason = _booking_block_reason(dorm, request.user)
    if reason:
        return JsonResponse({'error': reason}, status=400)
    mismatch = _wallet_mismatch(request.user, address)
    if mismatch:
        return JsonResponse({'error': mismatch}, status=400)

    try:
        xdr = stellar.build_booking_transaction(address, dorm.chain_dorm_id)
    except stellar.StellarError as exc:
        logger.warning("Preparing Stellar booking failed: %s", exc)
        return JsonResponse({'error': 'Could not prepare the transaction. Check that your wallet is funded and has no open booking for this dorm.'}, status=400)
    return JsonResponse({'xdr': xdr})


@login_required
@require_POST
def stellar_submit_booking(request, pk):
    """Submit the wallet-signed transaction and record the confirmed booking."""
    dorm = get_object_or_404(DormAccommodation, pk=pk)
    data = _read_json(request)
    address, signed_xdr = data.get('address'), data.get('signed_xdr')
    if not _on_chain(dorm):
        return JsonResponse({'error': 'This dorm cannot be booked with Stellar.'}, status=400)
    if not signed_xdr:
        return JsonResponse({'error': 'Missing signed transaction.'}, status=400)
    # Only the wallet bound to this account may pay; submit_booking_transaction
    # then checks the signed call is exactly `book` from that address.
    mismatch = _wallet_mismatch(request.user, address)
    if mismatch:
        return JsonResponse({'error': mismatch}, status=400)

    try:
        chain_booking_id, tx_hash, chain_status = stellar.submit_booking_transaction(
            signed_xdr, address, dorm.chain_dorm_id
        )
    except stellar.StellarError as exc:
        logger.warning("Submitting Stellar booking failed: %s", exc)
        return JsonResponse({'error': str(exc)}, status=400)

    # The contract decides the status. A shared booking is recorded as
    # Waitlisted even if it filled the room: BookingStatus.save() then
    # approves every waitlisted booking together, mirroring the contract.
    book_status = 'Waitlisted' if dorm.room_type == 'Shared' else chain_status
    with transaction.atomic():
        waitlisted_before = set(
            BookingStatus.objects.filter(dorm_id=dorm, book_status='Waitlisted').values_list('pk', flat=True)
        )
        booking, created = BookingStatus.objects.get_or_create(
            chain_booking_id=chain_booking_id,
            defaults={
                'user_id': request.user,
                'dorm_id': dorm,
                'amount': dorm.price,
                'book_status': book_status,
                'reference_payment': tx_hash[:6].upper(),
                'wallet_address': address,
                'tx_hash': tx_hash,
            },
        )
        booking.refresh_from_db()
        if created:
            # Bookings this transaction approved: the booking itself, plus
            # everyone who was waitlisted if it filled a shared room.
            released = []
            if booking.book_status == 'Approved':
                released = list(
                    BookingStatus.objects.filter(
                        pk__in=waitlisted_before | {booking.pk}, book_status='Approved'
                    ).order_by('pk')
                )
            ledger.record_booking(booking=booking, user=request.user, tx_hash=tx_hash, released_bookings=released)
    if booking.book_status == 'Approved':
        messages.success(request, "Payment received on Stellar! Your booking is approved.")
    else:
        messages.success(request, "Payment received on Stellar! You're on the waitlist until the room fills.")
    return JsonResponse({'redirect': reverse('success'), 'tx_hash': tx_hash})

