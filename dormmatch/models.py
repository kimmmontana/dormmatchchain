from django.conf import settings
from django.db import models
from django.db.models import Count, Q
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.utils.timezone import now

from accounts.models import CustomUser
from accounts.validators import middle_initial_validator, ph_mobile_validator

# Booking statuses that occupy a bed. A ForPayment hold only counts while its
# quote has not expired (see taken_beds_q). Waitlisted and Approved come from
# the retired DormMatchBooking contract; Paid is a verified DormEscrow deposit.
BED_STATUSES = ('Waitlisted', 'Approved', 'Paid')

# Who may book a gendered dorm, by the gender chosen at signup.
GENDERS_BY_POLICY = {
    'Women': {'Cisgender Female', 'Transgender Female'},
    'Men': {'Cisgender Male', 'Transgender Male'},
}



def xlm_display(amount):
    """XLM without trailing zeros, e.g. 0.5 instead of 0.5000000."""
    if amount is None:
        return ""
    return f"{amount:f}".rstrip("0").rstrip(".")


def taken_beds_q(prefix=''):
    """Bookings that hold a bed: Waitlisted, Approved, or an unexpired ForPayment hold."""
    return Q(**{f'{prefix}book_status__in': BED_STATUSES}) | Q(
        **{f'{prefix}book_status': 'ForPayment', f'{prefix}quote_expires_at__gt': now()}
    )


class LandOwner(models.Model):
    """A dormitory owner. Admin-managed; owners don't log in for the showcase."""

    OWNER_TYPE_CHOICES = [('individual', 'Individual'), ('company', 'Company')]

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='landowner'
    )
    owner_type = models.CharField(max_length=10, choices=OWNER_TYPE_CHOICES, default='individual')
    first_name = models.CharField(max_length=50, help_text='Owner, or contact person for a company.')
    middle_initial = models.CharField(max_length=3, blank=True, validators=[middle_initial_validator])
    last_name = models.CharField(max_length=50)
    suffix = models.CharField(max_length=10, choices=CustomUser.SUFFIX_CHOICES, blank=True)
    business_name = models.CharField(max_length=150, blank=True, help_text='Shown on listings instead of the name when set.')
    email = models.EmailField(blank=True)
    contact_number = models.CharField(max_length=16, validators=[ph_mobile_validator])
    address = models.CharField(max_length=255, blank=True)
    is_verified = models.BooleanField(default=False)
    verified_at = models.DateTimeField(null=True, blank=True)
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='verified_owners'
    )
    business_permit_no = models.CharField(max_length=50, blank=True)
    display_photo = models.ImageField(upload_to='owners/', null=True, blank=True)
    bio = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['business_name', 'last_name', 'first_name']

    def __str__(self):
        return self.display_name

    def save(self, *args, **kwargs):
        self.middle_initial = self.middle_initial.upper()
        super().save(*args, **kwargs)

    @property
    def full_name(self):
        """e.g. "Juan D. Santos Jr."."""
        parts = [self.first_name]
        if self.middle_initial:
            parts.append(f"{self.middle_initial}.")
        parts.append(self.last_name)
        if self.suffix:
            parts.append(self.get_suffix_display())
        return " ".join(parts)

    @property
    def display_name(self):
        return self.business_name or self.full_name


class DormQuerySet(models.QuerySet):
    def with_beds(self):
        """Annotate beds_taken so beds_left needs no extra query per dorm."""
        return self.annotate(beds_taken=Count('bookingstatus', filter=taken_beds_q('bookingstatus__')))


class DormAccommodation(models.Model):

    ROOM_TYPE_CHOICES = [
        ('Solo', 'Solo'),
        ('Shared', 'Shared'),
    ]

    OCCUPIED_STATUS_CHOICES = [
        ('No', 'No'),
        ('Yes', 'Yes'),
        ('Waiting', 'Waiting'),
        
    ]

    dorm_id = models.AutoField( primary_key=True, unique=True)
    dorm_name = models.CharField(max_length=20)
    dorm_loc = models.CharField(max_length=150)
    room_type = models.CharField(max_length=6, choices=ROOM_TYPE_CHOICES)
    resident_capacity = models.IntegerField()
    occupied_status = models.CharField(max_length=10, choices=OCCUPIED_STATUS_CHOICES, default="No")
    price = models.DecimalField(max_digits=8, decimal_places=2)
    description = models.TextField(blank=True, null=True)
    num_waitlist = models.CharField(max_length=20, editable= False, default="0")
    image = models.ImageField(upload_to='dorm_images/', blank=True, null=True)
    # Stellar escrow: the dorm's ID in the DormMatchBooking contract and its price in XLM.
    chain_dorm_id = models.PositiveIntegerField(unique=True, blank=True, null=True)
    price_xlm = models.DecimalField(max_digits=14, decimal_places=7, blank=True, null=True)

    GENDER_POLICY_CHOICES = [
        ('Women', 'Women only'),
        ('Men', 'Men only'),
        ('All', 'All genders'),
    ]
    owner = models.ForeignKey(
        LandOwner, null=True, blank=True, on_delete=models.PROTECT, related_name='dormitories'
    )
    gender_policy = models.CharField(max_length=10, choices=GENDER_POLICY_CHOICES, default='All')
    is_active = models.BooleanField(default=True, help_text='Hidden from listings when off.')

    objects = DormQuerySet.as_manager()

    def __str__(self):
        # Define the string representation for the admin panel
        return f"{self.dorm_id}-DORM-{self.room_type.upper()}"

    @property
    def beds_left(self):
        """Capacity minus Waitlisted, Approved and unexpired ForPayment bookings.

        Uses the beds_taken annotation from DormQuerySet.with_beds() when present.
        """
        taken = getattr(self, 'beds_taken', None)
        if taken is None:
            taken = self.bookingstatus_set.filter(taken_beds_q()).count()
        return max(self.resident_capacity - taken, 0)

    @property
    def is_fully_booked(self):
        return self.beds_left == 0

    @property
    def listing_status(self):
        return 'Fully booked' if self.is_fully_booked else 'Open'

    def allows_gender(self, gender):
        """Soft gender-policy check (the contract doesn't know genders)."""
        if self.gender_policy == 'All':
            return True
        return gender in GENDERS_BY_POLICY.get(self.gender_policy, set())

    @property
    def price_xlm_display(self):
        """XLM price without trailing zeros, e.g. 0.5 instead of 0.5000000."""
        return xlm_display(self.price_xlm)

    def get_waitlisted_count(self):
        #Calculate the number of waitlisted users for this dorm.
        return BookingStatus.objects.filter(dorm_id=self,book_status='Waitlisted').count()
    
    def update_occupied_status_solo(self,occupied_status_yes_no):
        #Check if the dorm should be marked as occupied and update the status.
        self.occupied_status = occupied_status_yes_no 
        self.save()

    def update_num_waitlist_occupied_status_shared(self):
        self.num_waitlist = str(self.get_waitlisted_count())
        if self.get_waitlisted_count() == self.resident_capacity:
            self.occupied_status = 'Yes'
        elif self.get_waitlisted_count() < self.resident_capacity and self.get_waitlisted_count() > 0:
            self.occupied_status = 'Waiting'
        else:
            self.occupied_status = 'No'
        self.save()
    
    def clean(self):
        """
        Custom validation to check if the combination of room_type and resident_capacity is valid.
        """
        if self.room_type == 'Solo' and self.resident_capacity != 1:
            raise ValidationError({'resident_capacity': 'Solo rooms can only have a capacity of 1.'})
        if self.room_type == 'Solo' and self.occupied_status == 'Waiting':
            raise ValidationError({'occupied_status': 'Waiting is not valid for Solo'})

            

    def save(self, *args, **kwargs):
        if self.room_type == 'Solo':
            self.num_waitlist = "NOT APPLICABLE"
        super().save(*args, **kwargs)
        

class Pod(models.Model):
    """One round of filling a room in the DormEscrow contract.

    Mirrors the contract's Pod. The contract is the source of truth: `status`
    is only updated from verified transactions, and Expired is never stored
    (an Open pod past its deadline is Expired, as in the contract's get_pod).
    """

    STATUS_CHOICES = [
        ('Open', 'Open'),
        ('Full', 'Full'),
        ('Released', 'Released'),
        ('Cancelled', 'Cancelled'),
    ]

    dorm = models.ForeignKey(DormAccommodation, on_delete=models.PROTECT, related_name='pods')
    # Every deployment numbers its pods from 1, so a pod is unique per contract.
    contract_id = models.CharField(max_length=56, blank=True, help_text='The DormEscrow contract this pod lives in.')
    chain_pod_id = models.PositiveBigIntegerField(help_text="The pod's ID in its DormEscrow contract.")
    operator_address = models.CharField(max_length=56, help_text='Wallet that opened the pod and is paid on release.')
    capacity = models.PositiveSmallIntegerField()
    deposit_xlm = models.DecimalField(max_digits=20, decimal_places=7, help_text='Exact deposit per seat.')
    deadline = models.DateTimeField(help_text='Deposits are accepted strictly before this time.')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='Open')
    # Each pod-level transaction is verified once; unique hashes make it idempotent.
    open_tx_hash = models.CharField(max_length=64, unique=True)
    release_tx_hash = models.CharField(max_length=64, unique=True, null=True, blank=True)
    cancel_tx_hash = models.CharField(max_length=64, unique=True, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-chain_pod_id']
        constraints = [
            models.UniqueConstraint(fields=['contract_id', 'chain_pod_id'], name='pod_unique_per_contract'),
        ]

    def __str__(self):
        return f"Pod #{self.chain_pod_id} · {self.dorm.dorm_name}"

    @property
    def deposit_display(self):
        return xlm_display(self.deposit_xlm)

    @property
    def is_expired(self):
        return self.status == 'Open' and self.deadline <= now()

    @property
    def display_status(self):
        """The status as the contract reports it, Expired included."""
        return 'Expired' if self.is_expired else self.status

    @property
    def takes_deposits(self):
        return self.status == 'Open' and not self.is_expired

    @property
    def allows_refunds(self):
        return self.status == 'Cancelled' or self.is_expired


class BookingStatus(models.Model):
    # Verify belongs to the old QR flow. Waitlisted, Approved and Declined come
    # from the retired DormMatchBooking contract and stay for history.
    # DormEscrow bookings use ForPayment -> Paid -> Refunded, Cancelled, Expired.
    BOOKING_STATUS_CHOICES = [
        ('Verify', 'Verify'),
        ('ForPayment', 'For Payment'),
        ('Paid', 'Paid'),
        ('Refunded', 'Refunded'),
        ('Waitlisted', 'Waitlisted'),
        ('Approved', 'Approved'),
        ('Declined', 'Declined'),
        ('Cancelled', 'Cancelled'),
        ('Expired', 'Expired'),
    ]

    book_id = models.AutoField(primary_key=True, unique=True)
    booking_date = models.DateField(default=now)
    booking_time = models.TimeField(default=now)

    user_id = models.ForeignKey(get_user_model(), on_delete=models.CASCADE)
    dorm_id = models.ForeignKey(DormAccommodation, on_delete=models.CASCADE)
    amount = models.DecimalField(max_digits=8, decimal_places=2)  # Amount based on the price in DormAccommodation
    book_status = models.CharField(max_length=10, choices=BOOKING_STATUS_CHOICES, default='Verify')
    reference_payment =  models.CharField(max_length=6)
    # Set when the booking was paid through the Stellar contract.
    chain_booking_id = models.PositiveBigIntegerField(unique=True, blank=True, null=True)
    wallet_address = models.CharField(max_length=56, blank=True)
    tx_hash = models.CharField(max_length=64, blank=True)
    # End of a ForPayment hold (locked quote). Used from phase 4.
    quote_expires_at = models.DateTimeField(null=True, blank=True)
    # DormEscrow (phase 5): the pod this seat belongs to and the locked deposit.
    pod = models.ForeignKey(Pod, null=True, blank=True, on_delete=models.PROTECT, related_name='bookings')
    amount_xlm = models.DecimalField(max_digits=20, decimal_places=7, null=True, blank=True)
    # Hash the browser reported, kept until verified so reconcile_escrow can retry it.
    submitted_tx_hash = models.CharField(max_length=64, blank=True)
    # Verified settlement hashes. Unique, so one payment can never count twice.
    deposit_tx_hash = models.CharField(max_length=64, unique=True, null=True, blank=True)
    refund_tx_hash = models.CharField(max_length=64, unique=True, null=True, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=['dorm_id', 'book_status'], name='booking_dorm_status_idx')]

    def __str__(self):
        # Define the string representation for the admin panel
        return f"{self.book_id}-BOOK-{self.dorm_id.room_type.upper()}"

    @property
    def amount_xlm_display(self):
        return xlm_display(self.amount_xlm)

    @property
    def hold_lapsed(self):
        """A ForPayment hold whose 10 minutes ran out with no payment reported."""
        return (
            self.book_status == 'ForPayment' and not self.submitted_tx_hash
            and self.quote_expires_at is not None and self.quote_expires_at <= now()
        )

    @property
    def status_label(self):
        """What the student sees, without waiting for expire_holds to run."""
        if self.hold_lapsed:
            return 'Expired'
        if self.book_status == 'ForPayment':
            return 'Verifying payment' if self.submitted_tx_hash else 'Waiting for payment'
        return self.get_book_status_display()
    
 
    def clean(self):
        """
        Custom validation to check if the combination of room_type and resident_capacity is valid.
        """
        if self.pk:
            if self.dorm_id.room_type == 'Solo' and self.book_status == 'Waitlisted':
                raise ValidationError({'book_status': 'Solo room is not applicable for waitlisting.'})

            if self.dorm_id.room_type == 'Shared' and self.book_status == 'Approved':
                raise ValidationError({'book_status': 'Admin could only set this to Waitlisted when shared. Approved is automatically set when number of waitlisted reached Dorms Capacity.'})
 
            # Validate that the dormitory doesn't exceed its capacity
            if  self.book_status == 'Approved' or self.book_status == 'Waitlisted':
                current_bookings = BookingStatus.objects.filter(dorm_id=self.dorm_id, book_status= 'Approved').count()
                if current_bookings >= self.dorm_id.resident_capacity:
                    raise ValidationError({'dorm_id': 'The dormitory has reached its maximum booking capacity.'})

    
    def save(self, *args, **kwargs):
        """
        Override save method to update the dorm's occupied status after saving.
        """
        self.full_clean()
        super().save(*args, **kwargs)

        #update occupied_status and book_status when booked.
        if self.dorm_id.room_type == 'Shared' and self.book_status == 'Waitlisted':
            self.dorm_id.update_num_waitlist_occupied_status_shared()
            if self.dorm_id.occupied_status == 'Yes':
                BookingStatus.objects.filter(dorm_id=self.dorm_id, book_status='Waitlisted').update(book_status='Approved')

         #update occupied_status: No->Yes when approved.       
        if  self.dorm_id.room_type == 'Solo' and self.book_status == 'Approved':
            self.dorm_id.update_occupied_status_solo('Yes')

        
       
        
    def delete(self, *args, **kwargs):
        """
        Override delete to ensure the num_waitlist is updated when a booking is deleted.
        """
        super().delete(*args, **kwargs)
        # Revert from Approved to Waitlisted only for Shared room types
        if self.dorm_id.room_type == 'Shared':
            BookingStatus.objects.filter(dorm_id=self.dorm_id, book_status='Approved').update(book_status='Waitlisted')
            self.dorm_id.update_num_waitlist_occupied_status_shared()
        
        #Revert occupied_status (yes->no) when deleted
        if self.dorm_id.room_type == 'Solo':
            self.dorm_id.update_occupied_status_solo('No')


class DormitoryImage(models.Model):
    """Extra photos for a listing. The cover photo stays on DormAccommodation.image."""

    dorm = models.ForeignKey(DormAccommodation, on_delete=models.CASCADE, related_name='images')
    image = models.ImageField(upload_to='dorm_images/gallery/')
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['sort_order', 'id']

    def __str__(self):
        return f"Photo {self.sort_order} of {self.dorm.dorm_name}"


class StellarTransaction(models.Model):
    """Ledger of on-chain effects: one row per XLM movement or failed attempt.

    One transaction can produce several rows (the booking that fills a shared
    room escrows its own payment and releases everyone's), so tx_hash is not
    unique. Rows are an audit trail: every foreign key uses PROTECT.
    """

    # book, cancel and decline are DormMatchBooking history; the rest are DormEscrow.
    ACTION_CHOICES = [
        ('book', 'Book'),
        ('cancel', 'Cancel'),
        ('decline', 'Decline'),
        ('open_pod', 'Open pod'),
        ('deposit', 'Deposit'),
        ('release', 'Release'),
        ('cancel_pod', 'Cancel pod'),
        ('refund', 'Refund'),
    ]
    TRANSFER_CHOICES = [
        ('escrow', 'Escrow (wallet → contract)'),
        ('release', 'Release (contract → operator)'),
        ('refund', 'Refund (contract → wallet)'),
        ('none', 'None'),
    ]
    RESULT_CHOICES = [('success', 'Success'), ('failed', 'Failed')]

    tx_hash = models.CharField(max_length=64, blank=True, db_index=True)
    action = models.CharField(max_length=10, choices=ACTION_CHOICES)
    transfer = models.CharField(max_length=10, choices=TRANSFER_CHOICES)
    amount_xlm = models.DecimalField(max_digits=20, decimal_places=7)
    fee_xlm = models.DecimalField(max_digits=20, decimal_places=7, default=0)
    # Balances are captured from the transaction result from phase 4.
    wallet_post_balance = models.DecimalField(max_digits=20, decimal_places=7, null=True, blank=True)
    escrow_post_balance = models.DecimalField(max_digits=20, decimal_places=7, null=True, blank=True)
    result = models.CharField(max_length=10, choices=RESULT_CHOICES, default='success')
    error_code = models.CharField(max_length=30, blank=True)
    booking = models.ForeignKey(
        BookingStatus, null=True, blank=True, on_delete=models.PROTECT, related_name='transactions'
    )
    dorm = models.ForeignKey(DormAccommodation, on_delete=models.PROTECT, related_name='transactions')
    pod = models.ForeignKey(Pod, null=True, blank=True, on_delete=models.PROTECT, related_name='transactions')
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='stellar_transactions',
        help_text='Who signed the transaction.',
    )
    ledger = models.PositiveIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['id']

    def __str__(self):
        return f"{self.action}/{self.transfer} {self.amount_xlm} XLM ({self.result})"

    @property
    def explorer_url(self):
        if not self.tx_hash:
            return ""
        return f"{settings.STELLAR_EXPLORER_URL}/tx/{self.tx_hash}"

     

class ChainTransaction(models.Model):
    """Monitoring record for one DormEscrow transaction hash (phase 6).

    Written the moment a hash is reported (status `pending`), then updated by
    the endpoint that verifies it or by `monitor_escrow`. Holds the ledger
    metadata the SOW asks to store: contract, hash, invoking wallet, token
    contract, pod, ledger sequence, event summary and verification time.
    Bookings and pods change only after a row here reaches `success`.
    """

    FUNCTION_CHOICES = [
        ('open_pod', 'Open pod'),
        ('deposit', 'Deposit'),
        ('release', 'Release'),
        ('cancel_pod', 'Cancel pod'),
        ('refund', 'Refund'),
    ]
    STATUS_CHOICES = [
        ('pending', 'Pending'),      # reported, not final or not visible yet
        ('success', 'Success'),      # final, verified, applied to the booking or pod
        ('failed', 'Failed'),        # final on-chain failure, or never reached the ledger
        ('rejected', 'Rejected'),    # final, but not the call we expected
    ]

    tx_hash = models.CharField(max_length=64, unique=True)
    function = models.CharField(max_length=10, choices=FUNCTION_CHOICES)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='pending', db_index=True)
    contract_id = models.CharField(max_length=56)
    invoking_wallet = models.CharField(max_length=56, blank=True, help_text='Source account that signed the call.')
    token_contract = models.CharField(max_length=56, blank=True)
    chain_pod_id = models.PositiveBigIntegerField(null=True, blank=True)
    pod = models.ForeignKey(Pod, null=True, blank=True, on_delete=models.PROTECT, related_name='chain_transactions')
    booking = models.ForeignKey(
        BookingStatus, null=True, blank=True, on_delete=models.PROTECT, related_name='chain_transactions'
    )
    dorm = models.ForeignKey(
        DormAccommodation, null=True, blank=True, on_delete=models.PROTECT, related_name='chain_transactions'
    )
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='chain_transactions'
    )
    ledger = models.PositiveIntegerField(null=True, blank=True)
    ledger_closed_at = models.DateTimeField(null=True, blank=True)
    fee_xlm = models.DecimalField(max_digits=20, decimal_places=7, null=True, blank=True)
    events = models.JSONField(default=list, blank=True, help_text='Contract events decoded from the transaction.')
    event_summary = models.CharField(max_length=255, blank=True)
    verified_via = models.CharField(max_length=10, blank=True, help_text='rpc, or horizon for older transactions.')
    error = models.CharField(max_length=255, blank=True)
    first_seen_at = models.DateTimeField(auto_now_add=True)
    last_checked_at = models.DateTimeField(null=True, blank=True)
    checks = models.PositiveIntegerField(default=0)
    verified_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-first_seen_at']

    def __str__(self):
        return f"{self.function} {self.tx_hash[:10]}… ({self.status})"

    @property
    def explorer_url(self):
        return f"{settings.STELLAR_EXPLORER_URL}/tx/{self.tx_hash}"


class TesterFeedback(models.Model):
    """Post-test survey (phase 6): one response per tester, tied to the booking
    they paid on testnet. Feeds the SOW target of 20 responses averaging 4.0+."""

    RATING_CHOICES = [(n, str(n)) for n in range(1, 6)]
    WALLET_SETUP_CHOICES = [('easy', 'Easy'), ('ok', 'Okay'), ('hard', 'Hard')]

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='tester_feedback')
    booking = models.ForeignKey(BookingStatus, on_delete=models.PROTECT, related_name='feedback')
    wallet_address = models.CharField(max_length=56)
    rating = models.PositiveSmallIntegerField(
        choices=RATING_CHOICES, help_text='How was booking and paying your deposit? 1 (poor) to 5 (great).'
    )
    wallet_setup = models.CharField(max_length=4, choices=WALLET_SETUP_CHOICES, blank=True)
    trust_escrow = models.BooleanField(
        null=True, blank=True, help_text='Would you trust this escrow with a real dorm deposit?'
    )
    comment = models.TextField(blank=True, max_length=2000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.user} rated {self.rating}/5"
