"""Local demo data for the DormEscrow walkthrough (week 3 evidence).

Creates an operator (staff) account and two students, plus two small shared
rooms so a full pod takes only two wallets:

* Demo Duo Room   — 2 seats, 1 XLM: the pay → full → release scene
* Demo Refund Room — 2 seats, 1 XLM: open with a short deadline for the refund scene

Wallets are not set here: each account links its own Freighter wallet in the
app by signing the one-time challenge. Refuses to run unless DEBUG is on.

    python manage.py seed_escrow_demo
"""
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from accounts.models import CustomerProfile
from dormmatch.models import DormAccommodation

PASSWORD = "demo-pass-123"
ACCOUNTS = [
    ("operator", "Olivia", "Operator", True),
    ("ana", "Ana", "Reyes", False),
    ("ben", "Ben", "Cruz", False),
]
ROOMS = [
    ("Demo Duo Room", "A 2-bed shared room for the DormEscrow walkthrough."),
    ("Demo Refund Room", "A 2-bed shared room for the refund walkthrough."),
]


class Command(BaseCommand):
    help = "Create local accounts and rooms for the DormEscrow walkthrough (DEBUG only)."

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("seed_escrow_demo only runs with DEBUG on (local development).")

        User = get_user_model()
        for username, first, last, is_staff in ACCOUNTS:
            user, created = User.objects.get_or_create(
                username=username,
                defaults={"first_name": first, "last_name": last, "email": f"{username}@example.com"},
            )
            user.is_staff = is_staff
            user.set_password(PASSWORD)
            user.save()
            CustomerProfile.objects.get_or_create(
                user=user,
                defaults={"gender": "Cisgender Female", "contact_number": "09171234567",
                          "school": "UST", "degree_program": "BS Computer Science"},
            )
            self.stdout.write(f"{'Created' if created else 'Updated'} {'staff' if is_staff else 'student'} {username}")

        for name, description in ROOMS:
            dorm, created = DormAccommodation.objects.get_or_create(
                dorm_name=name,
                defaults={"dorm_loc": "España Blvd, Sampaloc, Manila", "room_type": "Shared",
                          "resident_capacity": 2, "price": Decimal("3000.00"),
                          "price_xlm": Decimal("1"), "description": description},
            )
            self.stdout.write(f"{'Created' if created else 'Found'} room #{dorm.pk} {name}")

        self.stdout.write(self.style.SUCCESS(
            f"Ready. Every demo account uses the local password {PASSWORD}; link a Freighter wallet after logging in."
        ))
