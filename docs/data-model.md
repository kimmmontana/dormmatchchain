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
  - [LandOwner](#landowner)
  - [Dormitory](#dormitory)
  - [DormitoryImage](#dormitoryimage)
  - [Booking](#booking)
  - [StellarTransaction](#stellartransaction)
- [Booking and payment flow](#booking-and-payment-flow)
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
| 2 | **No admin step to verify bookings.** The contract decides every status. | With on-chain payment there is nothing left for an admin to verify. Automation is the core of the smart-contract story. |
| 3 | **The blockchain is the source of truth; Django is the mirror.** | The contract holds the escrow and booking state. Django adds what should not live on-chain: photos, descriptions, profiles, owners, matching. |
| 4 | **`CustomUser` is not renamed.** Student details move to a new `CustomerProfile`. | `CustomUser` is the `AUTH_USER_MODEL`; renaming it mid-project is the riskiest possible migration. The profile pattern gives the same separation safely. |
| 5 | **One `Dormitory` table** (no separate building/room tables). | Simpler. One row = one bookable listing. Owner and address may repeat across listings, which is acceptable at this scale. |
| 6 | **Booking and transaction log are separate tables.** | One booking has several on-chain effects (escrow, release, refund) and failed attempts have no booking at all. |
| 7 | **Counts are calculated, never stored.** `num_waitlist` and `occupied_status` are removed. | Stored counts drift out of sync. Beds left and room status are derived from `Booking` rows. |
| 8 | **Approved is final.** | Once a room fills, escrowed XLM is released to the treasury; the contract rejects later cancels/declines. |
| 9 | **Gender policy is a soft check in Django.** | The contract does not know a student's gender. Django blocks the booking before a transaction is built. |
| 10 | **Roommate matching is opt-in and calculated on the fly.** Scores are never stored. | Avoids stale scores and keeps personal lifestyle data minimal. |
| 11 | **No personal data on-chain.** Only wallet addresses go to Stellar. | Privacy. |
| 12 | **Money uses `DecimalField(max_digits=20, decimal_places=7)`.** | XLM has 7 decimal places (stroops). Never use floats for money. |

---

## Entity relationship diagram

The dotted line means the link is optional and unused for the showcase (see [LandOwner](#landowner)).

```mermaid
erDiagram
  CustomUser ||--o| CustomerProfile : "student details"
  CustomUser ||..o| LandOwner : "only if owners log in"
  CustomerProfile ||--o| RoommatePreference : "takes quiz"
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
| `middle_initial` | `CharField(max_length=3, blank=True)` + letters-only validator, saved uppercase | new | **Pending confirmation** (see [Open decisions](#open-decisions)). Stored without a period. |
| `suffix` | `CharField(max_length=10, choices=SUFFIX_CHOICES, blank=True)` | changed | Moved from `CustomUser`; `blank=True` instead of `null=True` (Django convention for text). |
| `birthday` | `DateField(null=True, blank=True)` | changed | Moved. `age` becomes a property here. |
| `gender` | `CharField(max_length=20, choices=GENDER_CHOICES)` | changed | Moved. Used for the soft `gender_policy` check. |
| `contact_number` | `CharField(max_length=16)` + PH validator (`+639XXXXXXXXX`) | changed | Moved; text, never a number (leading `+`/`0`). |
| `school` | `CharField(max_length=150)` | changed | Moved. |
| `degree_program` | `CharField(max_length=100)` | changed | Moved. |
| `year_level` | `PositiveSmallIntegerField(choices=1–6, null=True, blank=True)` | new | Useful for roommate matching. |
| `stellar_address` | `CharField(max_length=56, unique=True, null=True, blank=True)` + Stellar public-key validator | new | Links on-chain bookings and events to a person. `null=True` so users without a wallet don't collide on `unique`. |
| `wallet_verified_at` | `DateTimeField(null=True, blank=True)` | new | Set when the student proves wallet ownership by signing a message in Freighter. |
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
| `gender_policy` | `CharField(max_length=10, choices=[("Women","Women only"),("Men","Men only"),("All","All genders")], default="All")` | new | Default keeps existing dorms bookable by everyone. |
| `room_type` | `CharField(max_length=6, choices=[("Solo","Solo"),("Shared","Shared")])` | existing | |
| `resident_capacity` | `IntegerField()` | existing | Consider `PositiveSmallIntegerField`. |
| `price_xlm` | `DecimalField(max_digits=20, decimal_places=7)` | changed | Becomes the **only** price and required. Widened from `max_digits=14`. |
| `description` | `TextField(blank=True, null=True)` | existing | |
| `image` | `ImageField(upload_to="dorm_images/", blank=True, null=True)` | existing | Cover photo. More photos go in `DormitoryImage`. |
| `is_active` | `BooleanField(default=True)` | new | Mirrors the contract's `active` flag. |

**Calculated (not stored):**
- `beds_left` = `resident_capacity` − count of bookings with status Waitlisted or Approved.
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
| `chain_booking_id` | `PositiveBigIntegerField(unique=True, null=True, blank=True)` | existing | Links to the contract's booking ID. Empty only for historical QR-era bookings. |
| `user_id` | `ForeignKey(CustomUser, on_delete=CASCADE)` | existing | |
| `dorm_id` | `ForeignKey(Dormitory, on_delete=CASCADE)` | existing | |
| `wallet_address` | `CharField(max_length=56, blank=True)` | existing | Student's public key used for this booking. |
| `amount_xlm` | `DecimalField(max_digits=20, decimal_places=7)` | changed | Replaces the PHP `amount`. Price at booking time, so later price changes don't affect it. |
| `status` | `CharField(max_length=10, choices=[("Waitlisted",…),("Approved",…),("Declined",…),("Cancelled",…)])` | changed | Renamed from `book_status`. `Verify` removed, `Cancelled` added. |
| `created_at` | `DateTimeField(auto_now_add=True)` | changed | Replaces separate `booking_date` and `booking_time`. |

**Removed:** `reference_payment` (QR), `tx_hash` (moves to `StellarTransaction`), `amount` (PHP), `booking_date`, `booking_time`.

### StellarTransaction

The ledger: **every** successful and failed on-chain effect. One row per effect, so one transaction can produce several rows (for example, the booking that fills a shared room escrows its own payment and releases everyone's).

| Column | Django field | Status | Notes |
| --- | --- | --- | --- |
| `id` | `BigAutoField(primary_key=True)` | new | Row order within a transaction matters. |
| `tx_hash` | `CharField(max_length=64, blank=True, db_index=True)` | new | **Not unique.** Empty when the attempt failed before reaching the network. |
| `action` | `CharField(max_length=10, choices=[("book",…),("cancel",…),("decline",…)])` | new | The contract function called. |
| `transfer` | `CharField(max_length=10, choices=[("escrow",…),("release",…),("refund",…),("none",…)])` | new | Which way XLM moved. |
| `amount_xlm` | `DecimalField(max_digits=20, decimal_places=7)` | new | |
| `fee_xlm` | `DecimalField(max_digits=20, decimal_places=7, default=0)` | new | Network fee paid by the signer. Charged even when a submitted transaction fails. |
| `wallet_post_balance` | `DecimalField(max_digits=20, decimal_places=7, null=True, blank=True)` | new | Signer's XLM balance **after** the transaction; empty on rows that don't touch a wallet (release). Captured from the transaction result at submit time. |
| `escrow_post_balance` | `DecimalField(max_digits=20, decimal_places=7)` | new | XLM held by the contract after this row. |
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
| Blocked by Django (e.g. gender policy) | No | 0 | — | No row |
| Failed simulation (e.g. empty wallet) | No | 0 | — | Row, `failed` |
| Rejected by the contract (e.g. `DormFull`) | Yes | charged | yes | Row, `failed` |
| Success | Yes | charged | yes | Row(s), `success` |

---

## Booking and payment flow

All steps are triggered by the student's own transaction. There is no admin step.

| Room type | Student calls `book()` | Result |
| --- | --- | --- |
| Shared | XLM moves to contract escrow | Booking is **Waitlisted** immediately. When the waitlist reaches capacity, every waitlisted booking becomes **Approved** and all escrows are released to the treasury, in the same transaction. |
| Solo | XLM moves to contract escrow | Booking is **Approved** and the escrow released immediately. |

| Student calls `cancel()` | Allowed when | Result |
| --- | --- | --- |
| | Status is Waitlisted | **Cancelled**, full refund (minus network fees). |
| | Status is Approved | Rejected with `InvalidStatus`. Approved is final. |

`decline()` remains available to the admin as an optional **moderation** tool (Waitlisted → Declined, with a refund). No normal flow depends on it.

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

Payout still goes to the single `treasury` address. Paying landowners directly would need an owner address per dorm and a change to `release()`.

---

## Migration plan

Each phase is its own branch and pull request with tests. Production (Supabase) data is migrated in place; data migrations are tested on a copy of production first.

| Phase | Change | Risk |
| --- | --- | --- |
| 1 | **Contract:** automated `book`, `cancel` from Waitlisted, remove `Verify` and admin approvals, update tests, redeploy to testnet | Medium (contract redeploy) |
| 2 | **Core models:** add `StellarTransaction`, `gender_policy`, `is_active`, `DormitoryImage`, `LandOwner` and `Dormitory.owner`; calculate beds left | Low (additive) |
| 3 | **`CustomerProfile` split:** create the table, copy student fields from `CustomUser`, switch forms/admin/templates | Medium (data migration) |
| 4 | **Renames and cleanup:** `DormAccommodation` → `Dormitory`, `BookingStatus` → `Booking`, `book_status` → `status`; drop `num_waitlist`, `occupied_status`, QR fields, PHP `price`/`amount`; remove old `CustomUser` profile columns | Medium (only after 1–3 are verified) |
| 5 | **Roommate matching:** `RoommatePreference`, quiz, scores on waitlist pages | Low (additive) |
| 6 | **UI redesign:** approved design system applied page by page | Low |

Historical QR-era bookings are kept as records with an empty `chain_booking_id`.

---

## Open decisions

| Decision | Current assumption |
| --- | --- |
| Add `middle_initial` to `CustomerProfile` (to match `LandOwner`)? | Included, pending confirmation. |
| Will landowners ever log in? | No for the showcase; `LandOwner.user` stays empty. |
| Should the contract pay landowners directly instead of one treasury? | No (would need a contract change). |
| Roommate quiz questions: swap any for Filipino dorm life (curfew, cooking in the room)? | Current six questions. |

---

## Known limitations

- **Gender policy is a soft check.** It is enforced by Django before a transaction is built. A technical user calling the contract directly could bypass it.
- **Testnet griefing.** Testnet XLM is free, so someone could fill a room with many wallets. On mainnet this costs real XLM.
- **Django can drift from the chain.** If a transaction succeeds on-chain but saving to Django fails, they disagree. A sync command that reads contract events (`BookingRequested`, `BookingStatusChanged`, `DormStatusChanged`) repairs Django and fills the ledger reliably.
- **`wallet_post_balance` is a snapshot.** XLM sent to a wallet outside DormMatch shows up as a jump in the next row; it is not a full wallet history.
