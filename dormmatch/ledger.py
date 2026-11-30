"""Write StellarTransaction ledger rows for on-chain booking effects.

Phase 2 records the basics: action, transfer direction, amount, tx hash and
who signed. Phase 4 adds network fees, wallet and escrow post-balances, the
ledger number, and failed attempts.
"""
from .models import StellarTransaction


def _escrowed_amount(booking, fallback):
    """The XLM a booking paid into escrow, taken from its escrow row."""
    row = booking.transactions.filter(transfer='escrow', result='success').first()
    return row.amount_xlm if row else fallback


def record_booking(*, booking, user, tx_hash, released_bookings):
    """Log a successful book() call.

    `booking` is the new booking. `released_bookings` are the bookings the same
    transaction approved and paid out to the treasury: the solo booking itself,
    or everyone in a shared room that just filled (including this booking).
    """
    dorm = booking.dorm_id
    price = dorm.price_xlm
    rows = [
        StellarTransaction(
            tx_hash=tx_hash, action='book', transfer='escrow', amount_xlm=price,
            booking=booking, dorm=dorm, user=user,
        )
    ]
    for released in released_bookings:
        amount = price if released.pk == booking.pk else _escrowed_amount(released, price)
        rows.append(
            StellarTransaction(
                tx_hash=tx_hash, action='book', transfer='release', amount_xlm=amount,
                booking=released, dorm=dorm, user=user,
            )
        )
    StellarTransaction.objects.bulk_create(rows)


def record_decline(*, booking, user, tx_hash=""):
    """Log an admin decline: the booking's escrow is refunded to the student."""
    dorm = booking.dorm_id
    StellarTransaction.objects.create(
        tx_hash=tx_hash, action='decline', transfer='refund',
        amount_xlm=_escrowed_amount(booking, dorm.price_xlm),
        booking=booking, dorm=dorm, user=user,
    )
