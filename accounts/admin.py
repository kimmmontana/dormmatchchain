from django.conf import settings
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import Group
from django.utils.html import format_html

from .forms import CustomUserChangeForm
from .models import CustomerProfile, CustomUser, WalletChallenge


def _wallet_link(address):
    if not address:
        return "—"
    return format_html('<a href="{}/account/{}" target="_blank" rel="noopener">{}…{}</a>',
                       settings.STELLAR_EXPLORER_URL, address, address[:6], address[-4:])


class CustomerProfileInline(admin.StackedInline):
    model = CustomerProfile
    can_delete = False
    fields = ('middle_initial', 'suffix', 'birthday', 'gender', 'contact_number', 'school', 'degree_program',
              'year_level', 'profile_photo', 'wallet', 'wallet_verified_at')
    readonly_fields = ('wallet', 'wallet_verified_at')

    @admin.display(description='Stellar wallet')
    def wallet(self, obj):
        return _wallet_link(obj.stellar_address)


class AdminUserCreationForm(UserCreationForm):
    """Admin 'add user': login fields only; the profile is added on the edit page."""

    class Meta(UserCreationForm.Meta):
        model = CustomUser
        fields = ('username', 'first_name', 'last_name', 'email')


class CustomUserAdmin(UserAdmin):
    add_form = AdminUserCreationForm
    form = CustomUserChangeForm
    model = CustomUser
    inlines = [CustomerProfileInline]
    list_display = ['username', 'first_name', 'last_name', 'email', 'gender', 'school', 'wallet', 'is_staff']
    list_select_related = ['customer_profile']
    search_fields = ['username', 'first_name', 'last_name', 'email', 'customer_profile__stellar_address']
    add_fieldsets = (
        (None, {
            'classes': ('wide',),
            'fields': ('username', 'first_name', 'last_name', 'email', 'password1', 'password2'),
        }),
    )

    def get_inlines(self, request, obj):
        # The add form creates the profile itself; edit pages show it inline.
        return self.inlines if obj else []

    def _profile_value(self, obj, name):
        profile = getattr(obj, 'customer_profile', None)
        return getattr(profile, name, '') if profile else ''

    @admin.display(description='Gender')
    def gender(self, obj):
        return self._profile_value(obj, 'gender')

    @admin.display(description='School')
    def school(self, obj):
        return self._profile_value(obj, 'school')

    @admin.display(description='Wallet')
    def wallet(self, obj):
        return _wallet_link(self._profile_value(obj, 'stellar_address'))


@admin.register(WalletChallenge)
class WalletChallengeAdmin(admin.ModelAdmin):
    """Audit view only: challenges are created and spent by the binding flow."""
    list_display = ('user', 'stellar_address', 'created_at', 'expires_at', 'used_at')
    list_filter = ('used_at',)
    search_fields = ('user__username', 'stellar_address')
    readonly_fields = [f.name for f in WalletChallenge._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


admin.site.register(CustomUser, CustomUserAdmin)
admin.site.unregister(Group)
