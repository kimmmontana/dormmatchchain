# DormMatch data model (proposed)

> **Status:** design approved for planning, not implemented yet.
> **Last updated:** 2026-11-30
>
> This document describes the target data model for DormMatch as a **Stellar-only blockchain showcase**.
> Each column is marked as one of:
>
> | Marker | Meaning |
> | --- | --- |
> | **existing** | Already in the code today, unchanged |
> | **changed** | Exists today but is renamed, retyped or moved |
> | **new** | Does not exist yet |
> | **removed** | Exists today and will be dropped (listed at the end of each model) |

## Contents

- [Key decisions](#key-decisions)
- [Entity relationship diagram](#entity-relationship-diagram)
- [Models](#models)
  - [CustomUser](#customuser)
  - [CustomerProfile](#customerprofile)
  - [RoommatePreference](#roommatepreference)
  - [WalletChallenge](#walletchallenge)
  - [LandOwner](#landowner)
  - [Dormitory](#dormitory)
  - [DormitoryImage](#dormitoryimage)
  - [Booking](#booking)
  - [StellarTransaction](#stellartransaction)
- [Booking and payment flow](#booking-and-payment-flow)
  - [How XLM moves: escrow, release and refund](#how-xlm-moves-escrow-release-and-refund)
- [Wallet binding](#wallet-binding)
- [Roommate matching](#roommate-matching)
- [Smart contract changes](#smart-contract-changes)
- [Migration plan](#migration-plan)
- [Open decisions](#open-decisions)
- [Known limitations](#known-limitations)

---

## Key decisions

| # | Decision | Reason |
| --- | --- | --- |
| 1 | **Stellar (XLM) is the only payment method.** QR/GCash payments are removed. | DormMatch is a blockchain showcase. The contract verifies payment, so no manual reference checking is needed. |
| 2 | **No admin step to verify bookings.** The contract decides every status; the only manual on-chain steps are the operator's `open_pod`, `release` and `cancel_pod` (decision 18). | With on-chain payment there is nothing left for an admin to verify. Automation is the core of the smart-contract story. |
| 3 | **The blockchain is the source of truth; Django is the mirror.** | The contract holds the escrow and booking state. Django adds what should not live on-chain: photos, descriptions, profiles, owners, matching. |
| 4 | **`CustomUser` is not renamed.** Student details move to a new `CustomerProfile`. | `CustomUser` is the `AUTH_USER_MODEL`; renaming it mid-project is the riskiest possible migration. The profile pattern gives the same separation safely. |
| 5 | **One `Dormitory` table** (no separate building/room tables). | Simpler. One row = one bookable listing. Owner and address may repeat across listings, which is acceptable at this scale. |
| 6 | **Booking and transaction log are separate tables.** | One booking has several on-chain effects (escrow, release, refund) and failed attempts have no booking at all. |
| 7 | **Counts are calculated, never stored.** `num_waitlist` and `occupied_status` are removed. | Stored counts drift out of sync. Beds left and room status are derived from `Booking` rows. |
| 8 | **Released is final.** *(Revised for `DormEscrow`.)* | Once the operator releases a full pod, the deposits are paid out; the contract rejects later cancels and refunds. |
| 9 | **Gender policy is a soft check in Django, by gender identity.** "Women only" admits Cisgender and Transgender Female; "Men only" admits Cisgender and Transgender Male; Non-Binary students book "All genders" dorms. | The contract does not know a student's gender. Django blocks the booking before a transaction is built. |
| 10 | **Roommate matching is opt-in and calculated on the fly.** Scores are never stored. | Avoids stale scores and keeps personal lifestyle data minimal. |
| 11 | **No personal data on-chain.** Only wallet addresses go to Stellar. | Privacy. |
| 12 | **Money uses `DecimalField(max_digits=20, decimal_places=7)`.** | XLM has 7 decimal places (stroops). Never use floats for money. |
| 13 | **A `ForPayment` hold with a locked quote** comes before the on-chain payment: 10 minutes, bed reserved, XLM price fixed. | Stops two students racing for the last bed in the UI, and gives the student a clear, fixed price while they sign. |
| 14 | **`Refunded` is a booking status.** *(Reversed for the 30-day plan.)* A booking moves to `Refunded` once its refund transaction is verified; the refund is also a `StellarTransaction` row. | The 30-day plan requires `Cancelled` and `Refunded` states. With pods, a refund has only two causes (deadline passed, pod cancelled), and the pod status shows which. |
| 15 | **Wallets are bound by a signed one-time challenge** before any booking, using SEP-53 message signing. Booking only accepts the bound wallet. | A public key from the browser proves nothing; the signature proves the student controls the wallet. |
| 16 | **StellarWalletsKit replaces the direct Freighter API.** | One integration for Freighter (now branded Varial) and other Stellar wallets. |
| 17 | **A pod is one round of filling a room** in the `DormEscrow` contract: capacity 1 (Solo) or 4 (Shared), a deposit amount and a deadline. A room has at most one open pod; after release or cancel the operator opens a new pod for the same room. | One simple, contract-enforced rule set. Reusing rooms is how the validation reaches five full pods with few rooms. |
| 18 | **The operator signs `open_pod`, `release` and `cancel_pod`.** Release needs a full pod; the deposits go to the operator address stored on the pod. For the sprint the operator is the DormMatch team, with one operator wallet, using a staff "My pods" page. | Same rule for solo and shared rooms. Storing the operator per pod lets each landowner get their own wallet later without changing the contract. |
| 19 | **Refunds only after the deadline or a cancellation**, claimed by each depositor for their own seat. Students cannot leave a pod early. | One rule, enforced by the contract; it is what the escrow promises the other students. |
| 20 | **No admin powers after `init`; no signing key on the server.** The deploy key lives only in the deploy script on the developer's machine. Every deposit, release, refund and pod action is signed in a wallet. | Nobody, including DormMatch, can move a deposit outside the rules. Nothing secret is stored on Vercel. |
| 21 | **Booking statuses: `Pending` → `ForPayment` → `Paid` → `Refunded`, plus `Cancelled` and `Expired`.** `Waitlisted`, `Approved` and `Declined` are retired. "Waiting for roommates" and "Confirmed" are labels read from the pod's status. | Exactly the 30-day plan's states plus the hold's expiry. Released is a pod status, so the booking table stays small. |
| 22 | **Prices stay in PHP, converted at one fixed demonstration rate** (PHP per XLM, a setting). The quote saves the XLM amount and the rate used. The token is **native XLM** through its Stellar Asset Contract. | Matches the 30-day plan. Native XLM means no trustlines; testers fund wallets with Friendbot. |
| 23 | **`DormMatchBooking` is frozen.** Its bookings stay as history; new bookings use `DormEscrow` only. | No migration of on-chain state. |

---

## Entity relationship diagram

The dotted line means the link is optional and unused for the showcase (see [LandOwner](#landowner)).

```mermaid
erDiagram
  CustomUser ||--o| CustomerProfile : "student details"
  CustomUser ||..o| LandOwner : "only if owners log in"
  CustomerProfile ||--o| RoommatePreference : "takes quiz"
  CustomUser ||--o{ WalletChallenge : "requests"
  LandOwner ||--o{ Dormitory : "owns"
  Dormitory ||--o{ DormitoryImage : "shows"
  CustomUser ||--o{ Booking : "makes"
  Dormitory ||--o{ Booking : "receives"
  Booking ||--o{ StellarTransaction : "logged in"
  Dormitory ||--o{ StellarTransaction : "logged in"
  CustomUser ||--o{ StellarTransaction : "signed by"

  CustomUser {
    varchar username PK
    varchar email UK
    varchar first_name
    varchar last_name
  }
  CustomerProfile {
    bigint id PK
    varchar user_id FK
    varchar middle_initial
    varchar suffix
    date birthday
    varchar gender
    varchar contact_number
    varchar school
    varchar degree_program
    smallint year_level
    varchar stellar_address UK
    datetime wallet_verified_at
    image profile_photo
  }
  RoommatePreference {
    bigint id PK
    bigint profile_id FK
    smallint sleep_schedule
    smallint tidiness
    smallint noise_level
    smallint guests
    smallint smoking
    smallint social_style
    smallint importance_x6
    bool is_visible
  }
  WalletChallenge {
    bigint id PK
    varchar user_id FK
    varchar stellar_address
    varchar nonce UK
    datetime expires_at
    datetime used_at
  }
  LandOwner {
    bigint id PK
    varchar user_id FK
    varchar owner_type
    varchar first_name
    varchar middle_initial
    varchar last_name
    varchar suffix
    varchar business_name
    bool is_verified
  }
  Dormitory {
    int dorm_id PK
    int chain_dorm_id UK
    bigint owner_id FK
    varchar dorm_name
    varchar dorm_loc
    varchar gender_policy
    varchar room_type
    int resident_capacity
    decimal price_xlm
    bool is_active
  }
  DormitoryImage {
    bigint id PK
    int dorm_id FK
    image image
    smallint sort_order
  }
  Booking {
    int book_id PK
    bigint chain_booking_id UK
    varchar user_id FK
    int dorm_id FK
    varchar wallet_address
    decimal amount_xlm
    datetime quote_expires_at
    varchar status
  }
  StellarTransaction {
    bigint id PK
    varchar tx_hash
    varchar action
    varchar transfer
    decimal amount_xlm
    decimal fee_xlm
    decimal wallet_post_balance
    decimal escrow_post_balance
    varchar result
    varchar error_code
  }
```

---

## Models

### CustomUser

Login identity only (`AUTH_USER_MODEL = "accounts.CustomUser"`). Student-specific fields move to `CustomerProfile`.

| Column | Django field | Status | Notes |
| --- | --- | --- | --- |
| `username` | `CharField(max_length=255, primary_key=True)` | existing | Kept as the primary key; changing a PK on live data is very risky. |
| `email` | `EmailField(unique=True)` | existing | |
| `first_name` | `CharField(max_length=30)` | existing | Kept here because the Django admin expects it. |
| `last_name` | `CharField(max_length=30)` | existing | |
| `password`, `is_active`, `is_staff`, `is_superuser`, `last_login`, `date_joined` | Django built-ins | existing | |

**Moved to `CustomerProfile`:** `suffix`, `birthday`, `gender`, `contact_number`, `school`, `degree_program`, and the `age` property.

### CustomerProfile

Student details. One-to-one with `CustomUser`; only students have a row.

| Column | Django field | Status | Notes |
| --- | --- | --- | --- |
| `id` | `BigAutoField(primary_key=True)` | new | |
| `user` | `OneToOneField(CustomUser, on_delete=CASCADE, related_name="customer_profile")` | new | |
| `middle_initial` | `CharField(max_length=3, blank=True)` + letters-only validator, saved uppercase | new | Stored without a period; up to 3 letters, matching `LandOwner`. |
| `suffix` | `CharField(max_length=10, choices=SUFFIX_CHOICES, blank=True)` | changed | Moved from `CustomUser`; `blank=True` instead of `null=True` (Django convention for text). |
| `birthday` | `DateField(null=True, blank=True)` | changed | Moved. `age` becomes a property here. |
| `gender` | `CharField(max_length=20, choices=GENDER_CHOICES)` | changed | Moved. Used for the soft `gender_policy` check. |
| `contact_number` | `CharField(max_length=16)` + PH validator (`+639XXXXXXXXX`) | changed | Moved; text, never a number (leading `+`/`0`). |
| `school` | `CharField(max_length=150)` | changed | Moved. |
| `degree_program` | `CharField(max_length=100)` | changed | Moved. |
| `year_level` | `PositiveSmallIntegerField(choices=1–6, null=True, blank=True)` | new | Useful for roommate matching. |
| `stellar_address` | `CharField(max_length=56, unique=True, null=True, blank=True)` + Stellar public-key validator | new | Links on-chain bookings and events to a person. **Only ever set by the wallet-binding flow**, after the signature is verified; never from a form. `null=True` so users without a wallet don't collide on `unique`. `unique` means one wallet can't be bound to two accounts. |
| `wallet_verified_at` | `DateTimeField(null=True, blank=True)` | new | Set together with `stellar_address` when the signed challenge is verified. Booking requires it. |
| `profile_photo` | `ImageField(upload_to="profiles/", null=True, blank=True)` | new | |
| `created_at` | `DateTimeField(auto_now_add=True)` | new | |
| `updated_at` | `DateTimeField(auto_now=True)` | new | |

Display property: `full_name` → "Maria S. Reyes Jr." (calculated, not stored).

### RoommatePreference

Lifestyle quiz answers for roommate matching. One-to-one with `CustomerProfile`; **opt-in** (no row = has not taken the quiz).

| Column | Django field | Status | Notes |
| --- | --- | --- | --- |
| `id` | `BigAutoField(primary_key=True)` | new | |
| `profile` | `OneToOneField(CustomerProfile, on_delete=CASCADE, related_name="roommate_pref")` | new | |
| `sleep_schedule` | `PositiveSmallIntegerField(choices=[(0,"Early bird"),(1,"Flexible"),(2,"Night owl")])` | new | Answers are ordered 0–2 so distance = subtraction. |
| `tidiness` | `PositiveSmallIntegerField(choices=[(0,"Relaxed"),(1,"Average"),(2,"Very tidy")])` | new | |
| `noise_level` | `PositiveSmallIntegerField(choices=[(0,"Quiet"),(1,"Some noise"),(2,"Lively")])` | new | |
| `guests` | `PositiveSmallIntegerField(choices=[(0,"Rarely"),(1,"Sometimes"),(2,"Often")])` | new | |
| `smoking` | `PositiveSmallIntegerField(choices=[(0,"Non-smoker"),(1,"Outside only"),(2,"Smoker")])` | new | |
| `social_style` | `PositiveSmallIntegerField(choices=[(0,"Keep to myself"),(1,"Friendly"),(2,"Hang out a lot")])` | new | |
| `sleep_importance`, `tidiness_importance`, `noise_importance`, `guests_importance`, `smoking_importance`, `social_importance` | `PositiveSmallIntegerField(choices=[(0,"Doesn't matter"),(1,"Somewhat"),(2,"Very important"),(3,"Dealbreaker")], default=1)` | new | 6 columns. |
| `is_visible` | `BooleanField(default=True)` | new | Hide from match scores without deleting answers. |
| `updated_at` | `DateTimeField(auto_now=True)` | new | |

### WalletChallenge

One-time challenges for binding a Stellar wallet to an account (see [Wallet binding](#wallet-binding)). Short-lived; rows can be purged after expiry.

| Column | Django field | Status | Notes |
| --- | --- | --- | --- |
| `id` | `BigAutoField(primary_key=True)` | new | |
| `user` | `ForeignKey(CustomUser, on_delete=CASCADE, related_name="wallet_challenges")` | new | The **logged-in** user who requested it. |
| `stellar_address` | `CharField(max_length=56)` + Stellar public-key validator | new | The address the wallet claims to own. |
| `nonce` | `CharField(max_length=64, unique=True)` | new | Generated with `secrets.token_urlsafe(32)`. Never reused. |
| `created_at` | `DateTimeField(auto_now_add=True)` | new | |
| `expires_at` | `DateTimeField()` | new | `created_at` + 5 minutes. |
| `used_at` | `DateTimeField(null=True, blank=True)` | new | Set on the **first** verification attempt, whether it passes or fails, so a nonce can never be tried twice. |

### LandOwner

Dormitory owners. For the showcase, owners **do not log in**: admins manage them and `user` stays empty.

| Column | Django field | Status | Notes |
| --- | --- | --- | --- |
| `id` | `BigAutoField(primary_key=True)` | new | |
| `user` | `OneToOneField(CustomUser, null=True, blank=True, on_delete=SET_NULL, related_name="landowner")` | new | Empty for the showcase; filled only if owners ever log in. |
| `owner_type` | `CharField(max_length=10, choices=[("individual","Individual"),("company","Company")], default="individual")` | new | |
| `first_name` | `CharField(max_length=50)` | new | Owner, or contact person for a company. |
| `middle_initial` | `CharField(max_length=3, blank=True)` + letters-only validator, saved uppercase | new | Stored without a period; up to 3 letters for compound middle names (e.g. "DC"). |
| `last_name` | `CharField(max_length=50)` | new | |
| `suffix` | `CharField(max_length=10, choices=SUFFIX_CHOICES, blank=True)` | new | Same choices as `CustomerProfile`. |
| `business_name` | `CharField(max_length=150, blank=True)` | new | Shown on listings instead of the person's name when set. |
| `email` | `EmailField(blank=True)` | new | Admin-only. |
| `contact_number` | `CharField(max_length=16)` + PH validator | new | Admin-only. |
| `address` | `CharField(max_length=255, blank=True)` | new | Business/mailing address. Admin-only. |
| `is_verified` | `BooleanField(default=False)` | new | Drives the "Verified owner" badge. |
| `verified_at` | `DateTimeField(null=True, blank=True)` | new | |
| `verified_by` | `ForeignKey(CustomUser, null=True, blank=True, on_delete=SET_NULL, related_name="verified_owners")` | new | Audit trail. |
| `business_permit_no` | `CharField(max_length=50, blank=True)` | new | Reference only; documents are checked offline and not stored. |
| `display_photo` | `ImageField(upload_to="owners/", null=True, blank=True)` | new | |
| `bio` | `TextField(blank=True)` | new | "About the landlord". |
| `is_active` | `BooleanField(default=True)` | new | Hide listings without deleting history. |
| `created_at` | `DateTimeField(auto_now_add=True)` | new | |
| `updated_at` | `DateTimeField(auto_now=True)` | new | |

Display property: `full_name` → "Juan D. Santos Jr.". Listings show `business_name` if set, otherwise `full_name`.

**Shown to students:** name/business name, photo, bio, verified badge.
**Admin-only:** email, contact number, address, permit number.

**Deliberately excluded:** payout wallet (the contract pays one treasury), TIN and government IDs (sensitive and unnecessary for a demo), ratings (would need a separate `Review` table).

### Dormitory

One bookable listing. Mirrors the contract's `Dorm`. Renamed from `DormAccommodation` in phase 4.

| Column | Django field | Status | Notes |
| --- | --- | --- | --- |
| `dorm_id` | `AutoField(primary_key=True)` | existing | IDs kept through the rename. |
| `chain_dorm_id` | `PositiveIntegerField(unique=True, null=True, blank=True)` | existing | Links to the contract's dorm ID. Required in practice: a dorm can't be booked until it's listed on-chain. |
| `owner` | `ForeignKey(LandOwner, null=True, blank=True, on_delete=PROTECT, related_name="dormitories")` | new | Nullable at first so existing dorms keep working. `PROTECT` prevents deleting an owner who still has dorms. |
| `dorm_name` | `CharField(max_length=20)` | existing | Consider widening to 100. |
| `dorm_loc` | `CharField(max_length=150)` | existing | |
| `gender_policy` | `CharField(max_length=10, choices=[("Women","Women only"),("Men","Men only"),("All","All genders")], default="All")` | new | Default keeps existing dorms bookable by everyone. Who qualifies: see key decision 9. |
| `room_type` | `CharField(max_length=6, choices=[("Solo","Solo"),("Shared","Shared")])` | existing | |
| `resident_capacity` | `IntegerField()` | existing | Consider `PositiveSmallIntegerField`. |
| `price_xlm` | `DecimalField(max_digits=20, decimal_places=7)` | changed | Becomes the **only** price and required. Widened from `max_digits=14`. |
| `description` | `TextField(blank=True, null=True)` | existing | |
| `image` | `ImageField(upload_to="dorm_images/", blank=True, null=True)` | existing | Cover photo. More photos go in `DormitoryImage`. |
| `is_active` | `BooleanField(default=True)` | new | Mirrors the contract's `active` flag. |

**Calculated (not stored):**
- `beds_left` = `resident_capacity` − count of bookings that are Waitlisted, Approved, or **ForPayment with `quote_expires_at` still in the future** (an active hold reserves the bed).
- `status` = "Fully booked" when `beds_left == 0`, otherwise "Open".

**Removed:** `price` (PHP), `num_waitlist`, `occupied_status`.

### DormitoryImage

Photo gallery for a listing.

| Column | Django field | Status | Notes |
| --- | --- | --- | --- |
| `id` | `BigAutoField(primary_key=True)` | new | |
| `dorm` | `ForeignKey(Dormitory, on_delete=CASCADE, related_name="images")` | new | |
| `image` | `ImageField(upload_to="dorm_images/gallery/")` | new | |
| `sort_order` | `PositiveSmallIntegerField(default=0)` | new | Display order. |

Managed inline on the Dormitory admin page.

### Booking

A student's booking. Mirrors the contract's `Booking`. Renamed from `BookingStatus` in phase 4.

| Column | Django field | Status | Notes |
| --- | --- | --- | --- |
| `book_id` | `AutoField(primary_key=True)` | existing | IDs kept through the rename. |
| `chain_booking_id` | `PositiveBigIntegerField(unique=True, null=True, blank=True)` | existing | Links to the contract's booking ID. **Empty while `ForPayment`** (nothing is on-chain yet), when the hold `Expired`, and for historical QR-era bookings. |
| `user_id` | `ForeignKey(CustomUser, on_delete=CASCADE)` | existing | Ownership is already direct to `CustomUser`; no refactor needed. |
| `dorm_id` | `ForeignKey(Dormitory, on_delete=CASCADE)` | existing | |
| `wallet_address` | `CharField(max_length=56, blank=True)` | existing | Copied from the student's **bound** `CustomerProfile.stellar_address` when the hold is created. The signed transaction must come from this address. |
| `amount_xlm` | `DecimalField(max_digits=20, decimal_places=7)` | changed | Replaces the PHP `amount`. **The locked quote:** set from `Dormitory.price_xlm` when the hold is created and never recalculated. |
| `quote_expires_at` | `DateTimeField(null=True, blank=True)` | new | End of the `ForPayment` hold (created time + 10 minutes). Cleared once the booking is confirmed on-chain. |
| `status` | `CharField(max_length=10, choices=[("ForPayment","For Payment"),("Waitlisted",…),("Approved",…),("Declined",…),("Cancelled",…),("Expired",…)], default="ForPayment")` | changed | Renamed from `book_status`. `Verify` removed; `ForPayment`, `Cancelled` and `Expired` added through Django migrations. **No `Refunded` status** (see below). |
| `created_at` | `DateTimeField(auto_now_add=True)` | changed | Replaces separate `booking_date` and `booking_time`. |

**Removed:** `reference_payment` (QR), `tx_hash` (moves to `StellarTransaction`), `amount` (PHP), `booking_date`, `booking_time`.

**Statuses:**

| Status | Meaning | On-chain? | Holds a bed? |
| --- | --- | --- | --- |
| `ForPayment` | Room selected, XLM price locked, waiting for the wallet signature (max 10 minutes) | No | Yes, until `quote_expires_at` |
| `Waitlisted` | Paid into escrow; shared room not full yet | Yes | Yes |
| `Approved` | Room full (or solo); escrow released. Final | Yes | Yes |
| `Cancelled` | Student left the waitlist; escrow refunded | Yes | No |
| `Declined` | Removed by an admin (moderation only); escrow refunded | Yes | No |
| `Expired` | Hold ran out before payment. No money moved | No | No |

**Why there is no `Refunded` status:** a refund is a money movement, so it is recorded in `StellarTransaction` (`transfer = "refund"`). The booking status says **why** it ended (`Cancelled` or `Declined`). The UI shows both together, for example "Cancelled · refunded 0.5 XLM".

**Index:** `models.Index(fields=["dorm_id", "status"])`, because `beds_left` counts bookings by dorm and status on every listing page.

### StellarTransaction

The ledger: **every** successful and failed on-chain effect. One row per effect, so one transaction can produce several rows (for example, the booking that fills a shared room escrows its own payment and releases everyone's).

| Column | Django field | Status | Notes |
| --- | --- | --- | --- |
| `id` | `BigAutoField(primary_key=True)` | new | Row order within a transaction matters. |
| `tx_hash` | `CharField(max_length=64, blank=True, db_index=True)` | new | **Not unique.** Empty when the attempt failed before reaching the network. |
| `action` | `CharField(max_length=10, choices=[("book",…),("cancel",…),("decline",…)])` | new | The contract function called. |
| `transfer` | `CharField(max_length=10, choices=[("escrow",…),("release",…),("refund",…),("none",…)])` | new | Which way XLM moved. See [How XLM moves](#how-xlm-moves-escrow-release-and-refund). |
| `amount_xlm` | `DecimalField(max_digits=20, decimal_places=7)` | new | |
| `fee_xlm` | `DecimalField(max_digits=20, decimal_places=7, default=0)` | new | Network fee paid by the signer. Charged even when a submitted transaction fails. |
| `wallet_post_balance` | `DecimalField(max_digits=20, decimal_places=7, null=True, blank=True)` | new | Signer's XLM balance **after** the transaction; empty on rows that don't touch a wallet (release). Captured from the transaction result at submit time. |
| `escrow_post_balance` | `DecimalField(max_digits=20, decimal_places=7, null=True, blank=True)` | new | XLM held by the contract after this row. Nullable: phase 2 writes basic rows without balances; phase 4 fills them from the transaction result. |
| `result` | `CharField(max_length=10, choices=[("success",…),("failed",…)])` | new | |
| `error_code` | `CharField(max_length=30, blank=True)` | new | e.g. `DormFull`, `InvalidStatus`, `InsufficientBalance`. |
| `booking` | `ForeignKey(Booking, null=True, blank=True, on_delete=PROTECT, related_name="transactions")` | new | Empty when a `book` attempt failed. |
| `dorm` | `ForeignKey(Dormitory, on_delete=PROTECT, related_name="transactions")` | new | |
| `user` | `ForeignKey(CustomUser, on_delete=PROTECT, related_name="stellar_transactions")` | new | Who signed. |
| `ledger` | `PositiveIntegerField(null=True, blank=True)` | new | Stellar ledger number. |
| `created_at` | `DateTimeField(auto_now_add=True)` | new | |

`PROTECT` on all foreign keys: the ledger is an audit trail and must never be deleted by cascade.

**Balance check:** for an escrow row, `wallet_post_balance = previous balance − amount_xlm − fee_xlm`.

**What gets logged:**

| Situation | Reached Stellar? | Fee | `tx_hash` | Ledger row |
| --- | --- | --- | --- | --- |
| Blocked by Django (e.g. gender policy, no bound wallet, room full) | No | 0 | — | No row |
| Hold created or expired (`ForPayment`, `Expired`) | No | 0 | — | No row (nothing moved on-chain) |
| Failed simulation (e.g. empty wallet) | No | 0 | — | Row, `failed` |
| Rejected by the contract (e.g. `DormFull`) | Yes | charged | yes | Row, `failed` |
| Success | Yes | charged | yes | Row(s), `success` |

---

## Booking and payment flow

All steps are triggered by the student. There is no admin step.

### From room selection to payment

| # | Step | Where | Booking status |
| --- | --- | --- | --- |
| 1 | Student picks a room on the listing or details page | Django | — |
| 2 | **Pre-checks:** logged in, wallet bound (`CustomerProfile.wallet_verified_at` set), `gender_policy` matches, `beds_left > 0`, no other open booking for this room | Django | — |
| 3 | **Locked quote:** a `Booking` is created inside `transaction.atomic()` with `select_for_update()` on the dorm row, so two students can't take the last bed at once. `amount_xlm` = current `price_xlm`; `quote_expires_at` = now + 10 minutes | Django | `ForPayment` |
| 4 | Quote page shows the locked price, a countdown, the roommate match and the refund rule | Django | `ForPayment` |
| 5 | Server builds the unsigned `book()` transaction for the bound wallet address | Django → Stellar RPC | `ForPayment` |
| 6 | Student signs in their wallet through **StellarWalletsKit** (Freighter/Varial or another Stellar wallet) | Browser | `ForPayment` |
| 7 | Server checks the hold hasn't expired and the signer is the bound address, then submits | Django → Stellar | `ForPayment` |
| 8 | Contract result is mirrored, and `StellarTransaction` rows are written | Django | `Waitlisted` or `Approved` |

**If the hold runs out** before step 7, the booking becomes `Expired` and the bed is released. The student can request a new quote. A periodic management command (`expire_holds`) marks old holds; `beds_left` already ignores expired holds, so nothing depends on the command running exactly on time.

**The hold is off-chain.** The contract doesn't know about it. If two holds somehow race on-chain, the contract still settles it (one `book()` succeeds; the other fails with `DormFull` and is logged).

### What the contract does

| Room type | Student calls `book()` | Result |
| --- | --- | --- |
| Shared | XLM moves to contract escrow | Booking is **Waitlisted** immediately. When the waitlist reaches capacity, every waitlisted booking becomes **Approved** and all escrows are released to the treasury, in the same transaction. |
| Solo | XLM moves to contract escrow | Booking is **Approved** and the escrow released immediately. |

| Student calls `cancel()` | Allowed when | Result |
| --- | --- | --- |
| | Status is Waitlisted | **Cancelled**, full refund (minus network fees). |
| | Status is Approved | Rejected with `InvalidStatus`. Approved is final. |

`decline()` remains available to the admin as an optional **moderation** tool (Waitlisted → Declined, with a refund). No normal flow depends on it.

### How XLM moves: escrow, release and refund

`StellarTransaction.transfer` records which way the XLM moved in each row. There are three possible moves, each with a fixed sender and receiver:

| `transfer` | From → to | When it happens | What it means for the student |
| --- | --- | --- | --- |
| `escrow` | Student's wallet → contract | Every successful `book()` | The money has left the wallet but is **held**, not paid yet. It can still come back. |
| `release` | Contract → treasury | The booking becomes Approved (solo at once; shared when the room fills) | The payment is **final**. DormMatch now has the money. |
| `refund` | Contract → student's wallet | `cancel()` or `decline()` from Waitlisted | The held money goes **back** to the student. |
| `none` | — | A failed call (e.g. `DormFull`, `InvalidStatus`) | No XLM moved; only the network fee was charged. |

The contract works like a locked box in the middle:

```
            escrow                  release
 Student ──────────▶ [ contract ] ──────────▶ Treasury
    ▲                     │
    └─────────────────────┘
            refund
```

- `escrow` puts money **into** the box; `release` and `refund` take it **out**, forward to the treasury or back to the student.
- Each escrowed payment leaves the box exactly once: by one release **or** one refund, never both. That's why the contract sets the booking's `amount` to 0 after either one, and why Django keeps the paid amount in `Booking.amount_xlm` instead of copying it from the chain.
- `escrow_post_balance` always equals the XLM the contract actually holds, so it can be checked against the chain at any time.

**Examples:**

| Situation | Ledger rows | Escrow after |
| --- | --- | --- |
| Alice books a shared room (not full) | `book` · `escrow` 0.5 (Alice) | 0.5 |
| Bob books the last bed, filling the room | `book` · `escrow` 0.5 (Bob) → `release` 0.5 (Alice) → `release` 0.5 (Bob), all with the same `tx_hash` | 1.0 → 0.5 → 0 |
| A student books a solo room | `book` · `escrow` 0.5 → `release` 0.5, same `tx_hash` | 0.5 → 0 |
| Alice cancels while Waitlisted | `cancel` · `refund` 0.5 (Alice) | 0 |

**Why escrow and release are separate rows** instead of one "payment" row: for a shared room, paying and being charged for good happen at different times, possibly days apart. The escrow row proves the student paid; the release row proves when the money actually became DormMatch's.

---

## Wallet binding

Links a Stellar public key to the logged-in account by proving the student controls the wallet. Wallets connect through **StellarWalletsKit** 2.8.0 (loaded from esm.sh as an ES module), which replaced the direct `@stellar/freighter-api` calls and lets other Stellar wallets work without code changes. Freighter appears in the kit as **Varial**, its new name.

| # | Step | Where |
| --- | --- | --- |
| 1 | Student clicks "Connect wallet"; StellarWalletsKit opens the wallet picker and returns the public key | Browser |
| 2 | Browser asks for a challenge for that address | `POST /accounts/wallet/challenge/` (login required) |
| 3 | Server creates a `WalletChallenge` (random nonce, 5-minute expiry) and returns the message to sign: account, address, network passphrase, nonce and expiry | Django |
| 4 | Student signs the message in their wallet (`signMessage`); free, no transaction | Browser (StellarWalletsKit) |
| 5 | Browser sends the nonce and signature back | `POST /accounts/wallet/verify/` (login required) |
| 6 | Server checks: challenge belongs to this user, not expired, not used; marks it used; **verifies the signature against the claimed public key** | Django |
| 7 | Only if every check passes: set `CustomerProfile.stellar_address` and `wallet_verified_at` | Django |

**Signature method:** **SEP-53 message signing.** The wallet signs the plain-text message with `signMessage` (supported by StellarWalletsKit 2.8.0 and `@stellar/freighter-api` 6.0); the server checks it with `stellar_sdk` `Keypair.verify_message()`. The server rebuilds the message from the `WalletChallenge` row rather than trusting text from the browser. Code: `accounts/wallet.py`, `static/js/stellar-wallet.js`. A SEP-10-style challenge transaction remains the fallback for any wallet that can't sign messages.

**After binding:** the booking prepare and submit endpoints reject any address other than the bound `stellar_address`, and the booking pages ask students without a bound wallet to link one first.

**Security rules:**
- Nonces are single-use, expire after 5 minutes, and are tied to the logged-in user.
- The challenge must be for the current network (testnet passphrase), so a signature can't be replayed elsewhere.
- Changing a bound wallet requires a fresh challenge; an address already bound to another account is rejected (`unique`).
- Rate-limit `/accounts/wallet/challenge/` per user: at most 5 challenges in 10 minutes, counted in the database (an in-memory cache doesn't work on Vercel's serverless functions).
- Never trust a public key sent from the browser without a verified signature.

---

## Roommate matching

1. Students take a 6-question lifestyle quiz (opt-in) and set how important each answer is.
2. **Per question:** same answer = 100%, one step apart = 50%, opposite = 0%.
3. **Weighting:** "Very important" counts 3×, "Somewhat" 1×, "Doesn't matter" is ignored.
4. **Mutual score:** geometric mean of A's view of B and B's view of A.
5. **Dealbreakers:** a mismatch on a dealbreaker shows a clash warning instead of a percentage.
6. **Room fit:** average mutual score with everyone currently Waitlisted.

Scores are calculated when the page loads, never stored.

**Shown in the UI:** room fit badge and "Sort by best fit" on shared listings; per-resident score, shared traits and clash warnings on room details; the match score next to the escrow/refund message before paying.

**Privacy:** scores and shared traits only, never raw answers; first names only; opt-in with `is_visible`; nothing on-chain.

---

## Smart contract changes

File: `blockchain/contracts/dorm-booking/src/lib.rs`

1. `book()`: Shared rooms go straight to **Waitlisted**. When the waitlist fills, approve all and release (logic moved from `waitlist()`). Solo rooms are approved and released immediately.
2. `cancel()`: also accepts **Waitlisted** bookings and decrements the waitlist counter.
3. Remove `approve_solo()` and `waitlist()`.
4. Remove `Verify` from `BookingStatus`.
5. Update `test.rs` and redeploy to testnet (new contract ID; dorms re-listed; update `blockchain/deployments/testnet.json` and `STELLAR_CONTRACT_ID`).

**Status: done (phase 1).** 18 contract tests passing. With phase 2's fresh start the contract was redeployed as `CAL63BMZARZE3HLVBKFTKIB3MTP7TI5DMZXPFGLQDBIVBNTY4AMQOVIN`, listing the four sample dorms from `dormmatch/sample_listings.py` as #1 to #4 (see `blockchain/deployments/testnet.json`). Production uses whichever ID is set as `STELLAR_CONTRACT_ID` in Vercel.

Payout still goes to the single `treasury` address. `DormMatchBooking` is frozen (decision 23); `DormEscrow` below replaces it.

### `DormEscrow` (phase 4)

**Status: deployed to testnet** as `CAY6XZGIXJD4J7CFKYB4M5IHLFCUIKWWGF6I2IXLYCVPYWC7CNZE3XTN` (see `blockchain/deployments/dorm-escrow-testnet.json` and the README fee table). 31 contract tests passing. **Phase 5 (week 3): the app now books through DormEscrow** (see below); `DormMatchBooking` is no longer called.

File: `blockchain/contracts/dorm-escrow/src/lib.rs`. Deposits are held in the token set by `init` (the native XLM Stellar Asset Contract on testnet).

| Entry point | Signed by | Rule |
| --- | --- | --- |
| `init(admin, token)` | admin | Once only (`AlreadyInitialized`). The admin has no powers afterwards. |
| `open_pod(operator, room_id, capacity, deposit, deadline) -> pod_id` | operator | Capacity 1–4, deposit > 0, deadline in the future. `room_id` is the database room ID. |
| `deposit(student, pod_id, amount)` | student | Pod Open and before the deadline; `amount` must equal the pod's deposit; one seat per student. The last seat marks the pod Full. |
| `release(pod_id)` | the pod's operator | Pod Full. Every deposit goes to the operator; the pod becomes Released (final). |
| `cancel_pod(pod_id)` | the pod's operator | Any pod not yet Released or Cancelled. |
| `refund(student, pod_id)` | the depositor | Pod Cancelled, or Expired (Open past its deadline). Returns only that student's deposit, once. |
| `get_pod(pod_id)`, `get_seat(pod_id, student)` | — | Read-only. `get_pod` reports `Expired` for an Open pod past its deadline. |

Pod statuses: `Open`, `Full`, `Released`, `Cancelled`, and `Expired` (derived, never stored). Seat statuses: `Deposited`, `Refunded`. Events: `pod_opened`, `deposited`, `released`, `pod_cancelled`, `refunded`. Pods and seats are persistent entries extended to 120 days on every write. Typed errors are listed in the `Error` enum.

Deploy with `blockchain/scripts/deploy-dorm-escrow.sh`: it tests, builds, uploads, deploys and initializes the contract, then calls every entry point once and writes the contract ID and the charged fee per call to `blockchain/deployments/dorm-escrow-testnet.json`.

**Known limitation:** a Full pod can only be released or cancelled by its operator. If the operator never acts, the deposits stay in the contract. Acceptable for the testnet sprint, where the operator is the DormMatch team.

---

## Migration plan

Each phase is its own branch and pull request with tests. Production (Supabase) data is migrated in place; data migrations are tested on a copy of production first.

| Phase | Change | Risk |
| --- | --- | --- |
| 1 | **Contract:** automated `book`, `cancel` from Waitlisted, remove `Verify` and admin approvals, update tests, redeploy to testnet | Medium (contract redeploy) |
| 2 | **Core models and live listings:** add `StellarTransaction`, `gender_policy`, `is_active`, `DormitoryImage`, `LandOwner` and `Dormitory.owner`; add `ForPayment`, `Cancelled` and `Expired` statuses and `quote_expires_at` by migration; listing, solo and waitlist pages show live price, occupancy, `beds_left` and gender policy, show full rooms as "Fully booked", and the unused `dev_*` templates are deleted. **Also:** bookings write basic ledger rows (escrow, release, refund; no fees or balances yet); prices show XLM with PHP as a reference line; the **QR payment option is removed from the site** (booking is Stellar-only; the QR columns are dropped in phase 5); sample Philippine listings via `reset_listings` | Low (additive) |
| 3 | **`CustomerProfile` split and wallet binding:** create the profile and copy student fields from `CustomUser`; add `WalletChallenge`; replace the direct Freighter API with **StellarWalletsKit**; build the challenge/verify endpoints | Medium (data migration, security-sensitive) |
| 4 | **`DormEscrow` contract (week 2):** new Soroban contract with `init`, `open_pod`, `deposit`, `release`, `refund`, `cancel_pod`, `get_pod`, `get_seat`; unit tests for valid and invalid transitions; reproducible deploy script; measured fee per entry point. No production change | Low (new contract only) |
| 5 | **Booking flow on `DormEscrow` (week 3):** `Pending` → `ForPayment` hold with locked PHP/XLM quote → balance pre-flight → build, simulate, sign and submit `deposit` in the browser → Django verifies the finalized transaction (unique tx hash) → `Paid`; operator Release/Cancel and student Refund through the same pipeline; receipts and pod seats read from the contract; remove `STELLAR_ADMIN_SECRET`; `expire_holds` command | Medium (core flow, production cutover) |
| 6 | **Validation (week 4):** testnet end-to-end tests, transaction-monitoring command with ledger metadata, technical and deposit-check guides, demo video, tester cohort | Low |
| 7 | **Renames and cleanup:** `DormAccommodation` → `Dormitory`, `BookingStatus` → `Booking`, `book_status` → `status`; drop `num_waitlist`, `occupied_status`, `Verify`, QR fields, retired statuses and `DormMatchBooking` fields; remove old `CustomUser` profile columns. The PHP `price` stays (decision 22) | Medium (only after 1–6 are verified) |
| 8 | **Roommate matching:** `RoommatePreference`, quiz, scores on waitlist pages (after the sprint) | Low (additive) |
| 9 | **UI redesign:** approved design system applied page by page (after the sprint) | Low |

**Status: phase 5 done (week 3).** Booking runs on `DormEscrow`: `Pod` model, `ForPayment → Paid → Refunded` (plus `Expired`), unique deposit/refund/pod transaction hashes (`dormmatch` migration 0012, additive only). The browser builds, simulates, signs and submits every call (`static/js/escrow.js`); Django verifies the finalized transaction on Soroban RPC, with a Horizon fallback for history older than ~7 days, before changing anything (`dormmatch/escrow.py`, `dormmatch/settlement.py`). Receipts link to StellarExpert; pod seats are read live from the contract; staff run pods from **Operator: Pods**; `reconcile_escrow` expires holds and recovers payments whose hash never reached the server. The old `book` flow, `dormmatch/stellar.py`, `dormmatch/ledger.py` and `STELLAR_ADMIN_SECRET` are removed: the server holds no Stellar key. End-to-end run: `docs/demo/week3-testnet-run.md`. The renames and column drops stay in phase 7.

**Status: phase 3 done.** `CustomerProfile` and `WalletChallenge` added (`accounts` migrations 0002 and 0003, which copy every user's student fields into a profile); signup, the gender check, the waitlist resident details and the admin read the profile; the old `CustomUser` columns stay until phase 5. Wallet binding is live, and booking requires the bound wallet.

**Already done today:** bookings are linked directly to `CustomUser` (`BookingStatus.user_id`), so no ownership refactor is needed.

Historical QR-era bookings are kept as records with an empty `chain_booking_id`.

---

## Open decisions

| Decision | Current assumption |
| --- | --- |
| Will landowners ever log in? | No for the sprint; the DormMatch team acts as operator (decision 18). |
| Should landowners get their own operator wallets? | Later. `DormEscrow` already pays the operator stored on each pod, so no contract change is needed. |
| Default pod deadline? | 7 days; short deadlines for refund tests. |
| Roommate quiz questions: swap any for Filipino dorm life (curfew, cooking in the room)? | Current six questions. |
| How long should a `ForPayment` hold last? | 10 minutes. |

---

## Known limitations

- **Gender policy is a soft check.** It is enforced by Django before a transaction is built. A technical user calling the contract directly could bypass it.
- **Testnet griefing.** Testnet XLM is free, so someone could fill a room with many wallets. On mainnet this costs real XLM.
- **Django can drift from the chain.** If a transaction succeeds on-chain but saving to Django fails, they disagree. A sync command that reads contract events (`BookingRequested`, `BookingStatusChanged`, `DormStatusChanged`) repairs Django and fills the ledger reliably.
- **`wallet_post_balance` is a snapshot.** XLM sent to a wallet outside DormMatch shows up as a jump in the next row; it is not a full wallet history.
