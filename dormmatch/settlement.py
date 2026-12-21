"""Turning verified DormEscrow transactions into database changes (phase 5).

Used by the escrow endpoints and by `monitor_escrow`. Every function:

* records the hash for monitoring before anything else (dormmatch/monitor.py),
* verifies the transaction on Stellar (dormmatch/escrow.py), and
* is idempotent: the transaction hash is a unique column, so reporting the
  same hash twice changes nothing, and one hash can never settle two things.

Rows are locked with select_for_update so two requests for the same booking
or pod can't both apply.
"""
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils.crypto import get_random_string
from django.utils.timezone import now

from . import escrow, monitor
from .models import BookingStatus, Pod, StellarTransaction

HOLD_MINUTES = 10
# Statuses in which a booking can still receive its deposit.
DEPOSIT_OPEN_STATUSES = ('ForPayment', 'Expired')


class SettlementError(Exception):
    """Django won't apply this change. The message is safe to show."""


def _ledger_row(call, *, action, transfer, amount_xlm, dorm, user, pod, booking=None):
    StellarTransaction.objects.create(
        tx_hash=call.tx_hash, action=action, transfer=transfer, amount_xlm=amount_xlm,
        fee_xlm=call.fee_xlm, ledger=call.ledger, result='success',
        booking=booking, dorm=dorm, pod=pod, user=user,
    )


def _verified(function, tx_hash, verify, *, user=None, pod=None, booking=None, dorm=None, wallet=''):
    """Track the hash, run `verify`, and record a pending or failed outcome.

    Returns (monitoring row, verify's result). On success the caller marks the
    row inside its own database transaction, together with the settlement.
    """
    if not escrow.is_tx_hash(tx_hash):
        raise escrow.VerificationFailed('That is not a valid transaction hash.')
    row = monitor.track(function, tx_hash, user=user, pod=pod, booking=booking, dorm=dorm, wallet=wallet)
    if row is None:
        raise SettlementError('That transaction was already submitted for something else.')
    try:
        result = verify()
    except escrow.VerificationPending as exc:
        monitor.mark_checked(row, str(exc))
        raise
    except escrow.VerificationFailed as exc:
        monitor.mark_failed(row, exc)
        raise
    return row, result


def _hash_already_used(tx_hash):
    """True if this hash already settled any booking or pod."""
    return (
        BookingStatus.objects.filter(deposit_tx_hash=tx_hash).exists()
        or BookingStatus.objects.filter(refund_tx_hash=tx_hash).exists()
        or Pod.objects.filter(open_tx_hash=tx_hash).exists()
        or Pod.objects.filter(release_tx_hash=tx_hash).exists()
        or Pod.objects.filter(cancel_tx_hash=tx_hash).exists()
    )


# ----------------------------------------------------------------------
# Seats and holds
# ----------------------------------------------------------------------


def active_holds(pod):
    return pod.bookings.filter(book_status='ForPayment', quote_expires_at__gt=now())


def seats_left(pod):
    """Capacity minus verified deposits and unexpired holds."""
    taken = pod.bookings.filter(book_status='Paid').count() + active_holds(pod).count()
    return max(pod.capacity - taken, 0)


def create_hold(*, pod, user, wallet):
    """Reserve one seat for 10 minutes at the pod's deposit, or return the
    student's existing hold. Raises SettlementError when there's no seat."""
    with transaction.atomic():
        pod = Pod.objects.select_for_update().get(pk=pod.pk)
        mine = pod.bookings.filter(user_id=user)
        if mine.filter(book_status__in=('Paid', 'Refunded')).exists():
            raise SettlementError('You already have a seat in this pod.')
        existing = active_holds(pod).filter(user_id=user).first()
        if existing:
            return existing
        if not pod.takes_deposits:
            raise SettlementError('This pod is no longer taking deposits.')
        if seats_left(pod) == 0:
            raise SettlementError('Every seat in this pod is taken or being paid for right now.')
        return BookingStatus.objects.create(
            user_id=user,
            dorm_id=pod.dorm,
            pod=pod,
            amount=pod.dorm.price,
            amount_xlm=pod.deposit_xlm,
            book_status='ForPayment',
            reference_payment=get_random_string(6, 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'),
            wallet_address=wallet,
            quote_expires_at=now() + timedelta(minutes=HOLD_MINUTES),
        )


def expire_holds():
    """Mark ForPayment holds past their time as Expired. Returns how many."""
    return BookingStatus.objects.filter(
        book_status='ForPayment', quote_expires_at__lte=now(), submitted_tx_hash=''
    ).update(book_status='Expired')


# ----------------------------------------------------------------------
# Student: deposit and refund
# ----------------------------------------------------------------------


def confirm_deposit(booking, tx_hash):
    """Verify the booking's deposit and mark it Paid.

    The hold's expiry doesn't matter here: a deposit the contract accepted is
    real money in escrow and is always recorded.
    """
    if booking.deposit_tx_hash:
        if booking.deposit_tx_hash == tx_hash:
            return booking  # already done: idempotent
        raise SettlementError('This booking is already paid by another transaction.')
    if booking.book_status not in DEPOSIT_OPEN_STATUSES or booking.pod is None:
        raise SettlementError('This booking is not waiting for a deposit.')
    if _hash_already_used(tx_hash):
        raise SettlementError('That transaction was already used for another payment.')

    if escrow.is_tx_hash(tx_hash):
        BookingStatus.objects.filter(pk=booking.pk, deposit_tx_hash__isnull=True).update(submitted_tx_hash=tx_hash)
    row, result = _verified(
        'deposit', tx_hash,
        lambda: escrow.verify_deposit(
            tx_hash,
            student=booking.wallet_address,
            chain_pod_id=booking.pod.chain_pod_id,
            amount_stroops=escrow.to_stroops(booking.amount_xlm),
        ),
        user=booking.user_id, pod=booking.pod, booking=booking, wallet=booking.wallet_address,
    )
    try:
        with transaction.atomic():
            booking = BookingStatus.objects.select_for_update().get(pk=booking.pk)
            if booking.deposit_tx_hash == tx_hash:
                return booking
            booking.book_status = 'Paid'
            booking.deposit_tx_hash = tx_hash
            booking.tx_hash = tx_hash
            booking.reference_payment = tx_hash[:6].upper()
            booking.submitted_tx_hash = ''
            booking.quote_expires_at = None
            booking.verified_at = now()
            booking.save()
            pod = booking.pod
            if result.fills_pod and Pod.objects.filter(pk=pod.pk, status='Open').update(status='Full'):
                pod.status = 'Full'
            _ledger_row(result.call, action='deposit', transfer='escrow', amount_xlm=booking.amount_xlm,
                        dorm=booking.dorm_id, user=booking.user_id, pod=pod, booking=booking)
            monitor.mark_success(row, result.call)
    except IntegrityError as exc:
        raise SettlementError('That transaction was already used for another payment.') from exc
    return booking


def confirm_refund(booking, tx_hash):
    """Verify the student's refund and mark the booking Refunded."""
    if booking.refund_tx_hash:
        if booking.refund_tx_hash == tx_hash:
            return booking
        raise SettlementError('This booking is already refunded.')
    if booking.book_status != 'Paid' or booking.pod is None:
        raise SettlementError('Only a paid seat can be refunded.')
    if _hash_already_used(tx_hash):
        raise SettlementError('That transaction was already used.')

    row, call = _verified(
        'refund', tx_hash,
        lambda: escrow.verify_refund(
            tx_hash,
            student=booking.wallet_address,
            chain_pod_id=booking.pod.chain_pod_id,
            amount_stroops=escrow.to_stroops(booking.amount_xlm),
        ),
        user=booking.user_id, pod=booking.pod, booking=booking, wallet=booking.wallet_address,
    )
    try:
        with transaction.atomic():
            booking = BookingStatus.objects.select_for_update().get(pk=booking.pk)
            if booking.refund_tx_hash == tx_hash:
                return booking
            booking.book_status = 'Refunded'
            booking.refund_tx_hash = tx_hash
            booking.save()
            _ledger_row(call, action='refund', transfer='refund', amount_xlm=booking.amount_xlm,
                        dorm=booking.dorm_id, user=booking.user_id, pod=booking.pod, booking=booking)
            monitor.mark_success(row, call)
    except IntegrityError as exc:
        raise SettlementError('That transaction was already used.') from exc
    return booking


# ----------------------------------------------------------------------
# Operator: open, release, cancel
# ----------------------------------------------------------------------


def live_pods():
    """Pods in the configured DormEscrow contract (older deployments stay as history)."""
    return Pod.objects.filter(contract_id=settings.STELLAR_ESCROW_CONTRACT_ID)


def current_pod(dorm):
    """The room's newest pod in the live contract that is still Open or Full, or None."""
    return live_pods().filter(dorm=dorm, status__in=('Open', 'Full')).order_by('-chain_pod_id').first()


def room_can_open_pod(dorm):
    """A room gets a new pod when it has none taking deposits or waiting to be released."""
    pod = current_pod(dorm)
    return pod is None or pod.is_expired


def record_pod_opened(*, dorm, user, operator, tx_hash):
    """Verify an open_pod for this room and create the Pod."""
    existing = Pod.objects.filter(open_tx_hash=tx_hash).first()
    if existing:
        if existing.dorm_id != dorm.pk:
            raise SettlementError('That transaction opened a pod for another room.')
        return existing
    if _hash_already_used(tx_hash):
        raise SettlementError('That transaction was already used.')

    row, opened = _verified(
        'open_pod', tx_hash,
        lambda: escrow.verify_open_pod(tx_hash, operator=operator, room_id=dorm.pk),
        user=user, dorm=dorm, wallet=operator,
    )
    try:
        with transaction.atomic():
            pod = Pod.objects.create(
                dorm=dorm,
                contract_id=settings.STELLAR_ESCROW_CONTRACT_ID,
                chain_pod_id=opened.chain_pod_id,
                operator_address=operator,
                capacity=opened.capacity,
                deposit_xlm=escrow.to_xlm(opened.deposit_stroops),
                deadline=opened.deadline,
                open_tx_hash=tx_hash,
            )
            _ledger_row(opened.call, action='open_pod', transfer='none', amount_xlm=0,
                        dorm=dorm, user=user, pod=pod)
            monitor.mark_success(row, opened.call, pod=pod)
    except IntegrityError as exc:
        raise SettlementError('That pod is already recorded.') from exc
    return pod


def confirm_release(pod, *, user, tx_hash):
    """Verify the operator's release and mark the pod Released."""
    if pod.release_tx_hash:
        if pod.release_tx_hash == tx_hash:
            return pod
        raise SettlementError('This pod is already released.')
    if _hash_already_used(tx_hash):
        raise SettlementError('That transaction was already used.')

    row, call = _verified(
        'release', tx_hash,
        lambda: escrow.verify_release(tx_hash, operator=pod.operator_address, chain_pod_id=pod.chain_pod_id),
        user=user, pod=pod, wallet=pod.operator_address,
    )
    try:
        with transaction.atomic():
            pod = Pod.objects.select_for_update().get(pk=pod.pk)
            if pod.release_tx_hash == tx_hash:
                return pod
            pod.status = 'Released'
            pod.release_tx_hash = tx_hash
            pod.save()
            for booking in pod.bookings.filter(book_status='Paid').order_by('pk'):
                _ledger_row(call, action='release', transfer='release', amount_xlm=booking.amount_xlm,
                            dorm=pod.dorm, user=user, pod=pod, booking=booking)
            monitor.mark_success(row, call)
    except IntegrityError as exc:
        raise SettlementError('That transaction was already used.') from exc
    return pod


def confirm_cancel(pod, *, user, tx_hash):
    """Verify the operator's cancel and mark the pod Cancelled."""
    if pod.cancel_tx_hash:
        if pod.cancel_tx_hash == tx_hash:
            return pod
        raise SettlementError('This pod is already cancelled.')
    if _hash_already_used(tx_hash):
        raise SettlementError('That transaction was already used.')

    row, call = _verified(
        'cancel_pod', tx_hash,
        lambda: escrow.verify_cancel(tx_hash, operator=pod.operator_address, chain_pod_id=pod.chain_pod_id),
        user=user, pod=pod, wallet=pod.operator_address,
    )
    try:
        with transaction.atomic():
            pod = Pod.objects.select_for_update().get(pk=pod.pk)
            if pod.cancel_tx_hash == tx_hash:
                return pod
            pod.status = 'Cancelled'
            pod.cancel_tx_hash = tx_hash
            pod.save()
            # Holds that never paid end now; paid seats wait for their refund.
            pod.bookings.filter(book_status='ForPayment', submitted_tx_hash='').update(book_status='Expired')
            _ledger_row(call, action='cancel_pod', transfer='none', amount_xlm=0,
                        dorm=pod.dorm, user=user, pod=pod)
            monitor.mark_success(row, call)
    except IntegrityError as exc:
        raise SettlementError('That transaction was already used.') from exc
    return pod


def pod_snapshot(pod):
    """Seat status for display, read live from the contract.

    Falls back to our verified records if the contract can't be read, and
    says which one it used. `slots` is one True/False per seat (paid or not).
    """
    snapshot = _pod_counts(pod)
    snapshot['slots'] = [i < snapshot['seats_paid'] for i in range(snapshot['capacity'])]
    return snapshot


def _pod_counts(pod):
    try:
        chain = escrow.get_pod(pod.chain_pod_id)
        return {
            'from_contract': True,
            'status': chain['status'],
            'seats_paid': chain['seats_taken'] - chain['seats_refunded'],
            'seats_taken': chain['seats_taken'],
            'seats_refunded': chain['seats_refunded'],
            'capacity': chain['capacity'],
        }
    except escrow.ContractReadError:
        paid = pod.bookings.filter(book_status='Paid').count()
        refunded = pod.bookings.filter(book_status='Refunded').count()
        return {
            'from_contract': False,
            'status': pod.display_status,
            'seats_paid': paid,
            'seats_taken': paid + refunded,
            'seats_refunded': refunded,
            'capacity': pod.capacity,
        }


def browser_config():
    """What the browser needs to build DormEscrow transactions."""
    return {
        'contract_id': settings.STELLAR_ESCROW_CONTRACT_ID,
        'rpc_url': settings.STELLAR_RPC_URL,
        'horizon_url': settings.STELLAR_HORIZON_URL,
        'network_passphrase': settings.STELLAR_NETWORK_PASSPHRASE,
        'explorer_url': settings.STELLAR_EXPLORER_URL,
    }
