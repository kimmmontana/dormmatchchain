"""Monitor DormEscrow transactions and keep the database in step (phase 6).

Each run, safe to repeat any number of times:

1. Expire unpaid ForPayment holds past their 10 minutes.
2. Poll every `pending` ChainTransaction on Soroban RPC: record its final
   status, ledger sequence, fee and contract events, and apply it to the
   booking or pod only once verified. A hash still missing after an hour is
   marked failed.
3. Find transactions whose hash never reached Django (tab closed mid-payment)
   from the contract's recent events, and verify them the same way.

Options:
    --audit     check that every Paid/Refunded booking and Released/Cancelled
                pod has a verified (success) ChainTransaction behind it
    --backfill  create monitoring rows for settled bookings and pods that
                predate monitoring (re-verified on the network first)
    --loop N    run again every N seconds until stopped
    --dry-run   report what would change; change nothing
    --json      end with a one-line JSON summary (used by the cron endpoint)

    python manage.py monitor_escrow [--audit] [--loop 60]
"""
import json
import time
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.utils.timezone import now

from dormmatch import escrow, monitor, settlement
from dormmatch.models import BookingStatus, ChainTransaction, Pod

# A reported hash that still isn't on the ledger after this long never will be.
GIVE_UP_AFTER = timedelta(hours=1)


class Command(BaseCommand):
    help = "Monitor DormEscrow transactions: poll pending hashes, find missed ones, audit settlements."

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Report what would change; change nothing.')
        parser.add_argument('--audit', action='store_true', help='Check every settlement has a verified transaction.')
        parser.add_argument('--backfill', action='store_true', help='Record settlements made before monitoring.')
        parser.add_argument('--loop', type=int, default=0, metavar='SECONDS', help='Repeat every SECONDS.')
        parser.add_argument('--json', action='store_true', help='Print a JSON summary line at the end.')

    def handle(self, *args, dry_run=False, audit=False, backfill=False, loop=0, json=False, **options):
        if not escrow.is_enabled():
            self.stdout.write('STELLAR_ESCROW_CONTRACT_ID is not set; nothing to do.')
            return
        self.dry_run = dry_run
        while True:
            summary = self.run_once(audit=audit, backfill=backfill)
            if json:
                self.stdout.write(_json_line(summary))
            if not loop:
                return
            time.sleep(loop)

    def run_once(self, *, audit=False, backfill=False):
        self.counts = {'verified': 0, 'pending': 0, 'rejected': 0, 'lost': 0}
        expired = self._expire_holds()
        self._poll_pending()
        self._retry_untracked_reports()
        events = self._recent_events()
        if events is not None:
            self._find_missed_deposits(events)
            self._find_missed_refunds(events)
            self._find_missed_pod_changes(events)
        backfilled = self._backfill() if backfill else None
        problems = self._audit() if audit else None

        prefix = 'Dry run: would have ' if self.dry_run else ''
        self.stdout.write(self.style.SUCCESS(
            f"{prefix}expired {expired} hold(s); verified {self.counts['verified']}, "
            f"still pending {self.counts['pending']}, rejected {self.counts['rejected']}, "
            f"gave up on {self.counts['lost']}."
        ))
        return {'expired_holds': expired, **self.counts,
                'backfilled': backfilled, 'audit_problems': problems, 'ran_at': now().isoformat()}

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

    @staticmethod
    def _pod_opener(pod):
        """Ledger rows need a user: the staff member who opened the pod."""
        opener = pod.transactions.filter(action='open_pod').values_list('user', flat=True).first()
        return get_user_model().objects.filter(pk=opener).first() if opener else None

    # --- 2. pending hashes ---------------------------------------------------

    def _settle_row(self, row):
        """The settlement call that verifies and applies this monitoring row."""
        if row.function == 'deposit' and row.booking:
            return lambda: settlement.confirm_deposit(row.booking, row.tx_hash)
        if row.function == 'refund' and row.booking:
            return lambda: settlement.confirm_refund(row.booking, row.tx_hash)
        if row.function in ('release', 'cancel_pod') and row.pod:
            user = row.submitted_by or self._pod_opener(row.pod)
            if user is None:
                return None
            confirm = settlement.confirm_release if row.function == 'release' else settlement.confirm_cancel
            return lambda: confirm(row.pod, user=user, tx_hash=row.tx_hash)
        if row.function == 'open_pod' and row.dorm and row.submitted_by and row.invoking_wallet:
            return lambda: settlement.record_pod_opened(
                dorm=row.dorm, user=row.submitted_by, operator=row.invoking_wallet, tx_hash=row.tx_hash)
        return None

    def _poll_pending(self):
        pending = ChainTransaction.objects.filter(status='pending').select_related('booking__pod', 'pod', 'dorm')
        for row in pending:
            apply = self._settle_row(row)
            label = f"{row.function} {row.tx_hash[:10]}…"
            if apply is None:
                self.stdout.write(self.style.WARNING(f"  skipped   {label}: not enough to verify it"))
                continue
            outcome = self._apply(label, row.tx_hash, apply)
            if self.dry_run or outcome == 'verified':
                continue
            if outcome == 'pending' and row.first_seen_at + GIVE_UP_AFTER <= now():
                monitor.mark_lost(row)
                self.counts['lost'] += 1
                self.stdout.write(self.style.WARNING(f"  gave up   {label}: never reached the ledger"))
                outcome = 'lost'
            if outcome in ('rejected', 'lost') and row.booking_id:
                self._forget_reported_hash(row.booking_id, row.tx_hash)

    @staticmethod
    def _forget_reported_hash(booking_id, tx_hash):
        """Drop a dead hash from the booking so its hold can expire normally."""
        BookingStatus.objects.filter(
            pk=booking_id, deposit_tx_hash__isnull=True, submitted_tx_hash=tx_hash
        ).update(submitted_tx_hash='')

    def _retry_untracked_reports(self):
        """Hashes reported before monitoring existed (no ChainTransaction row yet)."""
        reported = BookingStatus.objects.filter(
            deposit_tx_hash__isnull=True, pod__isnull=False,
            book_status__in=settlement.DEPOSIT_OPEN_STATUSES,
        ).exclude(submitted_tx_hash='').select_related('pod')
        for booking in reported:
            tx_hash = booking.submitted_tx_hash
            if ChainTransaction.objects.filter(tx_hash=tx_hash).exists():
                continue
            outcome = self._apply(f"deposit for booking #{booking.pk}", tx_hash,
                                  lambda: settlement.confirm_deposit(booking, tx_hash))
            lapsed = booking.quote_expires_at and booking.quote_expires_at + GIVE_UP_AFTER <= now()
            if not self.dry_run and (outcome == 'rejected' or (outcome == 'pending' and lapsed)):
                ChainTransaction.objects.filter(tx_hash=tx_hash, status='pending').update(
                    status='failed', error='Never reached the ledger.')
                self._forget_reported_hash(booking.pk, tx_hash)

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
        for pod in settlement.live_pods().filter(status__in=('Open', 'Full')):
            user = self._pod_opener(pod)
            if user is None:
                continue
            released = events.get(('released', pod.chain_pod_id))
            cancelled = events.get(('pod_cancelled', pod.chain_pod_id))
            if released:
                self._apply(f"missed release of pod #{pod.chain_pod_id}", released,
                            lambda: settlement.confirm_release(pod, user=user, tx_hash=released))
            elif cancelled:
                self._apply(f"missed cancel of pod #{pod.chain_pod_id}", cancelled,
                            lambda: settlement.confirm_cancel(pod, user=user, tx_hash=cancelled))

    # --- backfill and audit ----------------------------------------------------

    def _settled_hashes(self):
        """(function, hash, links) for every settlement Django has recorded."""
        live = settings.STELLAR_ESCROW_CONTRACT_ID
        for b in (BookingStatus.objects.filter(pod__contract_id=live).exclude(deposit_tx_hash=None)
                  .select_related('pod')):
            yield 'deposit', b.deposit_tx_hash, {'booking': b, 'pod': b.pod, 'user': b.user_id, 'wallet': b.wallet_address}
            if b.refund_tx_hash:
                yield 'refund', b.refund_tx_hash, {'booking': b, 'pod': b.pod, 'user': b.user_id, 'wallet': b.wallet_address}
        for pod in settlement.live_pods().select_related('dorm'):
            yield 'open_pod', pod.open_tx_hash, {'pod': pod, 'wallet': pod.operator_address}
            if pod.release_tx_hash:
                yield 'release', pod.release_tx_hash, {'pod': pod, 'wallet': pod.operator_address}
            if pod.cancel_tx_hash:
                yield 'cancel_pod', pod.cancel_tx_hash, {'pod': pod, 'wallet': pod.operator_address}

    def _backfill(self):
        """Record settlements from before monitoring; the bookings and pods stay as they are."""
        added = 0
        for function, tx_hash, links in self._settled_hashes():
            if ChainTransaction.objects.filter(tx_hash=tx_hash, status='success').exists():
                continue
            label = f"{function} {tx_hash[:10]}…"
            if self.dry_run:
                self.stdout.write(f"  would backfill {label}")
                added += 1
                continue
            try:
                call = escrow.fetch_call(tx_hash)
            except escrow.EscrowError as exc:
                self.stdout.write(self.style.WARNING(f"  backfill skipped {label}: {exc}"))
                continue
            if call.function != function or call.contract_id != settings.STELLAR_ESCROW_CONTRACT_ID:
                self.stdout.write(self.style.WARNING(f"  backfill skipped {label}: the call does not match"))
                continue
            row = monitor.track(function, tx_hash, user=links.get('user'), pod=links.get('pod'),
                                booking=links.get('booking'), wallet=links.get('wallet', ''))
            if row is None:
                continue
            monitor.mark_success(row, call, pod=links.get('pod'))
            added += 1
            self.stdout.write(self.style.SUCCESS(f"  backfilled {label}"))
        return added

    def _audit(self):
        """Every settlement must rest on a success row for the same hash, booking/pod and wallet."""
        problems = []
        for function, tx_hash, links in self._settled_hashes():
            row = ChainTransaction.objects.filter(tx_hash=tx_hash).first()
            what = f"{function} {tx_hash[:10]}…"
            if row is None or row.status != 'success':
                problems.append(f"{what}: no verified transaction recorded")
                continue
            if row.function != function:
                problems.append(f"{what}: recorded as {row.function}")
            if links.get('booking') and row.booking_id != links['booking'].pk:
                problems.append(f"{what}: recorded for another booking")
            pod = links.get('pod')
            if pod and row.chain_pod_id != pod.chain_pod_id:
                problems.append(f"{what}: recorded for another pod")
            if row.invoking_wallet and links.get('wallet') and row.invoking_wallet != links['wallet']:
                problems.append(f"{what}: signed by another wallet")
        paid_without = BookingStatus.objects.filter(book_status='Paid', pod__isnull=False, deposit_tx_hash=None)
        problems += [f"booking #{b.pk}: Paid without a deposit hash" for b in paid_without]

        if problems:
            self.stdout.write(self.style.ERROR(f"Audit: {len(problems)} problem(s)"))
            for p in problems:
                self.stdout.write(f"  - {p}")
        else:
            self.stdout.write(self.style.SUCCESS(
                "Audit: every Paid, Refunded, Released and Cancelled record matches a verified transaction."
            ))
        return len(problems)


def _json_line(summary):
    return json.dumps(summary, default=str)
