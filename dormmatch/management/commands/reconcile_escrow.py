"""Catch up the database with DormEscrow on Stellar (phase 5).

Normally the browser reports each transaction hash and Django verifies it at
once. This command handles everything that didn't make it, and is safe to run
any number of times (every hash is unique in the database):

1. Expire unpaid ForPayment holds past their 10 minutes.
2. Retry hashes the browser reported that weren't final yet.
3. Find transactions whose hash never reached Django (tab closed mid-payment)
   from the contract's recent events: deposits, refunds, releases and cancels.

Every hash, reported or found, goes through the same full verification as the
endpoints before anything changes. Run it by hand or on a schedule:

    python manage.py reconcile_escrow [--dry-run]
"""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.utils.timezone import now

from dormmatch import escrow, settlement
from dormmatch.models import BookingStatus, Pod

# A reported hash that still isn't on the ledger after this long never will be.
GIVE_UP_AFTER = timedelta(hours=1)


class Command(BaseCommand):
    help = "Verify DormEscrow transactions the browser didn't confirm, and expire old holds."

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Report what would change; change nothing.')

    def handle(self, *args, dry_run=False, **options):
        if not escrow.is_enabled():
            self.stdout.write('STELLAR_ESCROW_CONTRACT_ID is not set; nothing to do.')
            return
        self.dry_run = dry_run
        self.counts = {'verified': 0, 'pending': 0, 'rejected': 0}

        expired = self._expire_holds()
        self._retry_reported_hashes()
        events = self._recent_events()
        if events is not None:
            self._find_missed_deposits(events)
            self._find_missed_refunds(events)
            self._find_missed_pod_changes(events)

        prefix = 'Dry run: would have ' if dry_run else ''
        self.stdout.write(self.style.SUCCESS(
            f"{prefix}expired {expired} hold(s); verified {self.counts['verified']}, "
            f"still pending {self.counts['pending']}, rejected {self.counts['rejected']}."
        ))

    # --- helpers ----------------------------------------------------------

    def _apply(self, label, tx_hash, apply):
        """Verify one hash through settlement and report the outcome."""
        if self.dry_run:
            self.stdout.write(f"  would verify {label}: {tx_hash}")
            self.counts['verified'] += 1
            return 'dry-run'
        try:
            apply()
        except escrow.VerificationPending as exc:
            self.counts['pending'] += 1
            self.stdout.write(f"  pending   {label}: {exc}")
            return 'pending'
        except (escrow.VerificationFailed, settlement.SettlementError) as exc:
            self.counts['rejected'] += 1
            self.stdout.write(self.style.WARNING(f"  rejected  {label}: {exc}"))
            return 'rejected'
        self.counts['verified'] += 1
        self.stdout.write(self.style.SUCCESS(f"  verified  {label}: {tx_hash}"))
        return 'verified'

    def _expire_holds(self):
        stale = BookingStatus.objects.filter(
            book_status='ForPayment', quote_expires_at__lte=now(), submitted_tx_hash=''
        )
        if self.dry_run:
            return stale.count()
        return settlement.expire_holds()

    def _recent_events(self):
        try:
            return escrow.recent_event_hashes()
        except escrow.EscrowError as exc:
            self.stdout.write(self.style.WARNING(f"Skipped the event scan: {exc}"))
            return None

    # --- 2. hashes the browser reported -----------------------------------

    def _retry_reported_hashes(self):
        reported = BookingStatus.objects.filter(
            deposit_tx_hash__isnull=True, pod__isnull=False,
            book_status__in=settlement.DEPOSIT_OPEN_STATUSES,
        ).exclude(submitted_tx_hash='').select_related('pod')
        for booking in reported:
            tx_hash = booking.submitted_tx_hash
            outcome = self._apply(f"deposit for booking #{booking.pk}", tx_hash,
                                  lambda: settlement.confirm_deposit(booking, tx_hash))
            if self.dry_run or outcome == 'verified':
                continue
            lapsed = booking.quote_expires_at and booking.quote_expires_at + GIVE_UP_AFTER <= now()
            if outcome == 'rejected' or (outcome == 'pending' and lapsed):
                # Forget the hash so the hold can expire normally.
                BookingStatus.objects.filter(pk=booking.pk, deposit_tx_hash__isnull=True).update(submitted_tx_hash='')

    # --- 3. transactions Django never heard about --------------------------

    def _find_missed_deposits(self, events):
        unpaid = BookingStatus.objects.filter(
            deposit_tx_hash__isnull=True, pod__isnull=False,
            book_status__in=settlement.DEPOSIT_OPEN_STATUSES, submitted_tx_hash='',
        ).select_related('pod')
        for booking in unpaid:
            tx_hash = events.get(('deposited', booking.pod.chain_pod_id, booking.wallet_address))
            if tx_hash and not BookingStatus.objects.filter(deposit_tx_hash=tx_hash).exists():
                self._apply(f"missed deposit for booking #{booking.pk}", tx_hash,
                            lambda: settlement.confirm_deposit(booking, tx_hash))

    def _find_missed_refunds(self, events):
        paid = BookingStatus.objects.filter(book_status='Paid', pod__isnull=False).select_related('pod')
        for booking in paid:
            tx_hash = events.get(('refunded', booking.pod.chain_pod_id, booking.wallet_address))
            if tx_hash:
                self._apply(f"missed refund for booking #{booking.pk}", tx_hash,
                            lambda: settlement.confirm_refund(booking, tx_hash))

    def _find_missed_pod_changes(self, events):
        for pod in Pod.objects.filter(status__in=('Open', 'Full')):
            # Ledger rows need a user: the staff member who opened the pod.
            opener = pod.transactions.filter(action='open_pod').values_list('user', flat=True).first()
            if opener is None:
                continue
            user = get_user_model().objects.get(pk=opener)
            released = events.get(('released', pod.chain_pod_id))
            cancelled = events.get(('pod_cancelled', pod.chain_pod_id))
            if released:
                self._apply(f"missed release of pod #{pod.chain_pod_id}", released,
                            lambda: settlement.confirm_release(pod, user=user, tx_hash=released))
            elif cancelled:
                self._apply(f"missed cancel of pod #{pod.chain_pod_id}", cancelled,
                            lambda: settlement.confirm_cancel(pod, user=user, tx_hash=cancelled))
