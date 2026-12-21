from django.contrib import admin, messages
from django.utils import timezone
from django.utils.html import format_html

from .models import (BookingStatus, ChainTransaction, DormAccommodation, DormitoryImage, LandOwner, Pod,
                     StellarTransaction, TesterFeedback)
from . import escrow

'''
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ('user_id', 'first_name', 'last_name', 'email', 'gender', 'school', 'degree_program')
'''


def explorer_link(tx_hash):
    if not tx_hash:
        return "—"
    return format_html('<a href="{}" target="_blank" rel="noopener">{}…</a>', escrow.explorer_tx_url(tx_hash), tx_hash[:10])


class DormitoryImageInline(admin.TabularInline):
    model = DormitoryImage
    extra = 1
    fields = ('image', 'sort_order')


class DormAccommodationAdmin(admin.ModelAdmin):
    list_display = ('dorm_id', 'dorm_name', 'dorm_loc', 'room_type', 'gender_policy', 'resident_capacity',
                    'beds_left', 'price_xlm', 'price', 'chain_dorm_id', 'owner', 'is_active')
    list_filter = ('room_type', 'gender_policy', 'is_active')
    list_select_related = ('owner',)
    readonly_fields = ('beds_left',)
    inlines = [DormitoryImageInline]

    def get_queryset(self, request):
        return super().get_queryset(request).with_beds()

    @admin.display(description="Beds left")
    def beds_left(self, dorm):
        return dorm.beds_left


class StellarTransactionInline(admin.TabularInline):
    model = StellarTransaction
    fields = ('created_at', 'action', 'transfer', 'amount_xlm', 'result', 'user', 'tx_link')
    readonly_fields = fields
    extra = 0
    can_delete = False
    show_change_link = True

    def has_add_permission(self, request, obj=None):
        return False

    @admin.display(description="Transaction")
    def tx_link(self, row):
        return explorer_link(row.tx_hash)


class BookingStatusAdmin(admin.ModelAdmin):
    list_display = ('book_id', 'booking_date', 'user_id', 'dorm_id', 'pod', 'amount_xlm', 'book_status', 'tx_link')
    list_filter = ('book_status',)
    readonly_fields = ('chain_booking_id', 'wallet_address', 'tx_hash', 'tx_link', 'quote_expires_at',
                       'pod', 'amount_xlm', 'submitted_tx_hash', 'deposit_tx_hash', 'refund_tx_hash', 'verified_at')
    inlines = [StellarTransactionInline]

    @admin.display(description="Transaction")
    def tx_link(self, booking):
        return explorer_link(booking.deposit_tx_hash or booking.tx_hash)


class PodAdmin(admin.ModelAdmin):
    """Read-only: pods are created and updated only from verified transactions."""
    list_display = ('chain_pod_id', 'dorm', 'capacity', 'deposit_xlm', 'deadline', 'pod_status', 'seats_paid', 'open_link')
    list_filter = ('status',)
    list_select_related = ('dorm',)
    inlines = [StellarTransactionInline]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description="Status")
    def pod_status(self, pod):
        return pod.display_status

    @admin.display(description="Seats paid")
    def seats_paid(self, pod):
        return f"{pod.bookings.filter(book_status='Paid').count()} of {pod.capacity}"

    @admin.display(description="Opened in")
    def open_link(self, pod):
        return explorer_link(pod.open_tx_hash)


class ChainTransactionAdmin(admin.ModelAdmin):
    """Read-only monitoring log: one row per DormEscrow transaction hash Django has seen."""
    list_display = ('first_seen_at', 'function', 'status', 'chain_pod_id', 'wallet', 'ledger', 'fee_xlm',
                    'event_summary', 'verified_at', 'tx_link')
    list_filter = ('status', 'function', 'verified_via')
    search_fields = ('tx_hash', 'invoking_wallet', 'event_summary')
    list_select_related = ('pod', 'booking')
    readonly_fields = [f.name for f in ChainTransaction._meta.fields] + ['tx_link']

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description="Wallet")
    def wallet(self, row):
        return f"{row.invoking_wallet[:6]}…{row.invoking_wallet[-4:]}" if row.invoking_wallet else "—"

    @admin.display(description="Transaction")
    def tx_link(self, row):
        return explorer_link(row.tx_hash)


class TesterFeedbackAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'user', 'rating', 'wallet_setup', 'trust_escrow', 'booking', 'comment')
    list_filter = ('rating', 'wallet_setup', 'trust_escrow')
    search_fields = ('user__username', 'wallet_address', 'comment')
    readonly_fields = ('user', 'booking', 'wallet_address', 'created_at')


class LandOwnerAdmin(admin.ModelAdmin):
    list_display = ('display_name', 'owner_type', 'contact_number', 'is_verified', 'is_active', 'dorm_count')
    list_filter = ('owner_type', 'is_verified', 'is_active')
    search_fields = ('business_name', 'first_name', 'last_name', 'email')
    readonly_fields = ('verified_at', 'verified_by', 'created_at', 'updated_at')
    actions = ['mark_verified']

    @admin.display(description="Dorms")
    def dorm_count(self, owner):
        return owner.dormitories.count()

    @admin.action(description="Mark selected owners as verified")
    def mark_verified(self, request, queryset):
        updated = queryset.filter(is_verified=False).update(
            is_verified=True, verified_at=timezone.now(), verified_by=request.user
        )
        self.message_user(request, f"{updated} owner(s) marked as verified.", messages.SUCCESS)


class StellarTransactionAdmin(admin.ModelAdmin):
    """Read-only ledger: rows are written by the booking flow, never by hand."""
    list_display = ('id', 'created_at', 'action', 'transfer', 'amount_xlm', 'result', 'dorm', 'booking', 'user', 'tx_link')
    list_filter = ('action', 'transfer', 'result')
    search_fields = ('tx_hash', 'user__username')
    list_select_related = ('dorm', 'booking', 'user')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description="Transaction")
    def tx_link(self, row):
        return explorer_link(row.tx_hash)


admin.site.register(DormAccommodation, DormAccommodationAdmin)
#admin.site.register(UserProfile, UserProfileAdmin)
admin.site.register(BookingStatus, BookingStatusAdmin)
admin.site.register(Pod, PodAdmin)
admin.site.register(ChainTransaction, ChainTransactionAdmin)
admin.site.register(TesterFeedback, TesterFeedbackAdmin)
admin.site.register(LandOwner, LandOwnerAdmin)
admin.site.register(StellarTransaction, StellarTransactionAdmin)
