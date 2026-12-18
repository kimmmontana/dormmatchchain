from django.contrib import admin, messages
from django.utils import timezone
from django.utils.html import format_html

from .models import BookingStatus, DormAccommodation, DormitoryImage, LandOwner, Pod, StellarTransaction
from . import ledger, stellar

'''
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ('user_id', 'first_name', 'last_name', 'email', 'gender', 'school', 'degree_program')
'''


def explorer_link(tx_hash):
    if not tx_hash:
        return "—"
    return format_html('<a href="{}" target="_blank" rel="noopener">{}…</a>', stellar.explorer_tx_url(tx_hash), tx_hash[:10])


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
    actions = ['list_on_stellar']

    def get_queryset(self, request):
        return super().get_queryset(request).with_beds()

    @admin.display(description="Beds left")
    def beds_left(self, dorm):
        return dorm.beds_left

    @admin.action(description="List selected dorms on Stellar")
    def list_on_stellar(self, request, queryset):
        for dorm in queryset:
            if dorm.chain_dorm_id is not None:
                self.message_user(request, f"{dorm} is already on-chain (#{dorm.chain_dorm_id}).", messages.WARNING)
                continue
            if not dorm.price_xlm:
                self.message_user(request, f"Set a price in XLM for {dorm} first.", messages.ERROR)
                continue
            try:
                dorm.chain_dorm_id = stellar.list_dorm(dorm)
            except stellar.StellarError as exc:
                self.message_user(request, f"{dorm}: {exc}", messages.ERROR)
                continue
            dorm.save(update_fields=['chain_dorm_id'])
            self.message_user(request, f"{dorm} listed on-chain as dorm #{dorm.chain_dorm_id}.", messages.SUCCESS)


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
    list_display = ('book_id','booking_date', 'booking_time', 'user_id', 'dorm_id', 'amount', 'book_status', 'chain_booking_id', 'tx_link')
    list_filter = ('book_status',)
    readonly_fields = ('chain_booking_id', 'wallet_address', 'tx_hash', 'tx_link', 'quote_expires_at',
                       'pod', 'amount_xlm', 'submitted_tx_hash', 'deposit_tx_hash', 'refund_tx_hash', 'verified_at')
    inlines = [StellarTransactionInline]
    # Approving and waitlisting happen automatically in the contract when a
    # student books. Declining a Waitlisted booking is kept for moderation.
    actions = ['decline_on_stellar']

    @admin.display(description="Transaction")
    def tx_link(self, booking):
        return explorer_link(booking.tx_hash)

    def _run_on_chain(self, request, queryset, contract_call, new_status):
        """Call the contract for each on-chain booking, then mirror the status in the database."""
        for booking in queryset:
            if booking.chain_booking_id is None:
                self.message_user(request, f"{booking} was not paid on Stellar.", messages.WARNING)
                continue
            try:
                contract_call(booking.chain_booking_id)
            except stellar.StellarError as exc:
                self.message_user(request, f"{booking}: {exc}", messages.ERROR)
                continue

            was_waitlisted = booking.book_status == 'Waitlisted'
            booking.book_status = new_status
            booking.save()
            if new_status == 'Declined':
                ledger.record_decline(booking=booking, user=request.user)
            if was_waitlisted and new_status == 'Declined':
                booking.dorm_id.update_num_waitlist_occupied_status_shared()
            self.message_user(request, f"{booking} set to {new_status} on-chain.", messages.SUCCESS)

    @admin.action(description="Decline and refund on Stellar (waitlisted only)")
    def decline_on_stellar(self, request, queryset):
        skipped = queryset.exclude(book_status='Waitlisted')
        for booking in skipped:
            self.message_user(request, f"{booking} is {booking.book_status}; only Waitlisted bookings can be declined.", messages.WARNING)
        self._run_on_chain(request, queryset.filter(book_status='Waitlisted'), stellar.decline, 'Declined')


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
admin.site.register(LandOwner, LandOwnerAdmin)
admin.site.register(StellarTransaction, StellarTransactionAdmin)
