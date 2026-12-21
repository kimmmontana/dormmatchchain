from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from dormmatch.models import (BookingStatus, ChainTransaction, DormAccommodation, DormitoryImage, LandOwner, Pod,
                              StellarTransaction, TesterFeedback)
from dormmatch.sample_listings import create_listings


class Command(BaseCommand):
    help = (
        "Fresh start: delete ALL dorms, owners, photos, bookings, pods, survey answers, monitoring and "
        "ledger rows, then create the "
        "sample Philippine listings. User accounts are kept. Pair it with a freshly deployed contract "
        "whose dorms are listed in the same order (see dormmatch/sample_listings.py)."
    )

    def add_arguments(self, parser):
        parser.add_argument("--yes", action="store_true", help="Confirm you want to delete the existing listings.")

    def handle(self, *args, **options):
        counts = {
            "monitoring rows": ChainTransaction.objects.count(),
            "survey answers": TesterFeedback.objects.count(),
            "ledger rows": StellarTransaction.objects.count(),
            "bookings": BookingStatus.objects.count(),
            "pods": Pod.objects.count(),
            "dorm photos": DormitoryImage.objects.count(),
            "dorms": DormAccommodation.objects.count(),
            "owners": LandOwner.objects.count(),
        }
        db = settings.DATABASES["default"]
        self.stdout.write(f"Database: {connection.vendor} {db.get('HOST') or db.get('NAME')}")
        self.stdout.write("Will delete: " + ", ".join(f"{n} {label}" for label, n in counts.items()))

        if connection.vendor == "postgresql" and not settings.STORAGES["default"]["BACKEND"].endswith("S3Storage"):
            raise CommandError(
                "This is a PostgreSQL database but S3 storage isn't configured, so photos would be saved "
                "on this computer instead of the bucket. Set the S3_* variables and run again."
            )
        if not options["yes"]:
            raise CommandError("Nothing deleted. Run again with --yes to confirm.")

        with transaction.atomic():
            # Monitoring, survey and ledger rows PROTECT bookings, pods and dorms, so they go first.
            ChainTransaction.objects.all().delete()
            TesterFeedback.objects.all().delete()
            StellarTransaction.objects.all().delete()
            BookingStatus.objects.all().delete()
            Pod.objects.all().delete()
            DormitoryImage.objects.all().delete()
            DormAccommodation.objects.all().delete()
            LandOwner.objects.all().delete()
            create_listings(stdout=self.stdout)

        self.stdout.write(self.style.SUCCESS("Fresh listings ready."))
