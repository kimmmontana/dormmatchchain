from django import forms
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm, UserChangeForm
from django.db import transaction

from .models import CustomerProfile, CustomUser

# Student details collected at signup and stored on CustomerProfile.
PROFILE_FIELDS = ('middle_initial', 'suffix', 'birthday', 'gender', 'contact_number', 'school', 'degree_program')


class BootstrapFormMixin:
    """Adds Bootstrap classes to every widget so templates can render fields directly."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            css = "form-select" if isinstance(field.widget, forms.Select) else "form-control"
            field.widget.attrs.setdefault("class", css)


class CustomerProfileForm(forms.ModelForm):
    class Meta:
        model = CustomerProfile
        fields = PROFILE_FIELDS
        widgets = {
            'birthday': forms.DateInput(attrs={'type': 'date'}),
            'contact_number': forms.TextInput(attrs={'placeholder': '09XXXXXXXXX', 'inputmode': 'tel'}),
            'middle_initial': forms.TextInput(attrs={'placeholder': 'S', 'maxlength': 3}),
        }


class CustomUserCreationForm(BootstrapFormMixin, UserCreationForm):
    """Creates the login account and the student's CustomerProfile together."""

    class Meta(UserCreationForm.Meta):
        model = CustomUser
        fields = ('username', 'first_name', 'last_name', 'email')
        widgets = {'email': forms.EmailInput(attrs={'placeholder': 'you@example.com'})}

    def __init__(self, *args, **kwargs):
        # Profile fields are validated by CustomerProfileForm and shown inline.
        self.profile_form = CustomerProfileForm(*args, **kwargs)
        super().__init__(*args, **kwargs)
        for name in PROFILE_FIELDS:
            self.fields[name] = self.profile_form.fields[name]
        self.fields['gender'].choices = [('', 'Select gender')] + CustomUser.GENDER_CHOICES
        self.fields['suffix'].choices = [('', 'None')] + CustomUser.SUFFIX_CHOICES
        for name in PROFILE_FIELDS:
            css = "form-select" if isinstance(self.fields[name].widget, forms.Select) else "form-control"
            self.fields[name].widget.attrs.setdefault("class", css)

    def _post_clean(self):
        super()._post_clean()
        # Run the profile's model validation (validators, choices) too.
        if not self.profile_form.is_valid():
            for name, errors in self.profile_form.errors.items():
                for error in errors:
                    if name in self.fields and name not in self._errors:
                        self.add_error(name, error)
                    elif name not in self.fields:
                        self.add_error(None, error)

    @transaction.atomic
    def save(self, commit=True):
        user = super().save(commit=commit)
        if commit:
            profile = self.profile_form.save(commit=False)
            profile.user = user
            profile.save()
        return user


class CustomAuthenticationForm(BootstrapFormMixin, AuthenticationForm):
    pass


class CustomUserChangeForm(UserChangeForm):
    class Meta:
        model = CustomUser
        fields = ('username', 'first_name', 'last_name', 'email')
