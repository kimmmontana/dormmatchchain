import json

from django.contrib.auth.mixins import LoginRequiredMixin
from django.utils.timezone import now
from django.views.generic import DetailView, ListView, TemplateView

from accounts.models import profile_of

from . import escrow, settlement
from .models import BookingStatus, DormAccommodation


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
        # Booking is DormEscrow-only: pay into the room's current pod.
        if escrow.is_enabled():
            context.update(_escrow_context(dorm, self.request.user))
        return context


def _escrow_context(dorm, user):
    """The room's current DormEscrow pod, its live seats and this student's seat."""
    pod = settlement.current_pod(dorm)
    if pod is None:
        # A released pod means the room is taken by its paid residents.
        latest = settlement.live_pods().filter(dorm=dorm).order_by('-chain_pod_id').first()
        return {'pod': None, 'released_pod': latest if latest and latest.status == 'Released' else None}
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
        # Students with a paid seat in the room's current (or released) pod.
        pod = context.get('pod') or context.get('released_pod')
        context['users_with_same_dorm'] = (
            pod.bookings.filter(book_status='Paid').select_related('user_id__customer_profile')
            if pod else BookingStatus.objects.none()
        )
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

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        from .escrow_views import FeedbackForm
        from .models import TesterFeedback
        user = self.request.user
        context['survey_booking'] = survey_booking(user)
        context['survey_done'] = TesterFeedback.objects.filter(user=user).exists()
        context['survey_form'] = FeedbackForm()
        return context



class AboutusPageView(TemplateView):
    template_name = 'aboutus.html'


class SuccessPageView(TemplateView):
    template_name = 'success.html'


def survey_booking(user):
    """The tester's latest verified escrow booking, or None. The survey opens after a verified deposit."""
    return (
        BookingStatus.objects.filter(user_id=user, pod__isnull=False, book_status__in=('Paid', 'Refunded'))
        .exclude(deposit_tx_hash=None).order_by('-pk').first()
    )


def _gender(user):
    profile = profile_of(user)
    return profile.gender if profile else ''


def _bound_wallet(user):
    """The verified Stellar address linked to this account, or None."""
    profile = profile_of(user)
    return profile.stellar_address if profile and profile.has_verified_wallet else None


def _read_json(request):
    try:
        return json.loads(request.body)
    except ValueError:
        return {}
