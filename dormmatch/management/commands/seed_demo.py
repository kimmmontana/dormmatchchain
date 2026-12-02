from datetime import date

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

from accounts.models import CustomerProfile
from dormmatch.models import DormAccommodation
from dormmatch.sample_listings import create_listings

STUDENTS = [
    ({"username": "maria", "first_name": "Maria", "last_name": "Santos"},
     {"gender": "Cisgender Female", "birthday": date(2004, 3, 14), "school": "University of Santo Tomas",
      "degree_program": "BS Nursing"}),
    ({"username": "paolo", "first_name": "Paolo", "last_name": "Reyes"},
     {"gender": "Cisgender Male", "birthday": date(2003, 8, 2), "school": "Ateneo de Manila University",
      "degree_program": "BS Computer Science"}),
]


class Command(BaseCommand):
    help = (
        "Load the sample listings (only into an empty database) and demo student accounts. "
        "Bookings are made on-chain, so none are seeded. Use reset_listings for a fresh start."
    )

    def handle(self, *args, **options):
        if DormAccommodation.objects.exists():
            self.stdout.write("Dorms already exist; listings left as they are.")
        else:
            create_listings(stdout=self.stdout)

        User = get_user_model()
        for account, details in STUDENTS:
            user, created = User.objects.get_or_create(
                username=account["username"],
                defaults={**account, "email": f"{account['username']}@example.com"},
            )
            if created:
                user.set_password("demo-pass-123")
                user.save()
            CustomerProfile.objects.get_or_create(
                user=user, defaults={**details, "contact_number": "09170000000"})
            self.stdout.write(f"{'Created' if created else 'Exists '} student {user.username}")

        self.stdout.write(self.style.SUCCESS("Demo data ready. Student logins use the password demo-pass-123."))
