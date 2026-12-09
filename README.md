<div align="center">

<img src="static/images/logo.png" alt="DormMatch logo" width="280">

### Find your dorm. Match your roommates. Book with confidence.

A student housing platform for booking solo dorms and filling shared rooms through a waitlist,<br>
with optional on-chain payment escrow on the **Stellar** network.

[![CI](https://github.com/kimmmontana/dormmatchchain/actions/workflows/ci.yml/badge.svg)](https://github.com/kimmmontana/dormmatchchain/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![Django](https://img.shields.io/badge/Django-5.2%20LTS-092E20?logo=django&logoColor=white)
![Bootstrap](https://img.shields.io/badge/Bootstrap-5-7952B3?logo=bootstrap&logoColor=white)
![Rust](https://img.shields.io/badge/Rust-Soroban-000000?logo=rust&logoColor=white)
![Stellar](https://img.shields.io/badge/Stellar-Smart%20Contract-7D00FF?logo=stellar&logoColor=white)

</div>

---

## Overview

Finding student housing and compatible roommates is often slow and uncertain. **DormMatch** puts it in one place:

- Students browse **solo rooms** and book them directly, or join the **waitlist for a shared room**.
- When a shared room's waitlist reaches capacity, every resident on it is **approved automatically**.
- Students pay **straight from a Stellar wallet** (XLM on testnet). The smart contract approves bookings automatically; **administrators** manage listings, owners and moderation from a dashboard.
- Wallet payments go into a **Stellar Soroban smart contract** that holds them in escrow, so students are refunded automatically if a booking is declined.

## Screenshots

| Home | Solo dorms |
| :---: | :---: |
| ![Home page](docs/screenshots/home.png) | ![Solo dorm listings](docs/screenshots/solo-dorms.png) |
| **Shared dorms (waitlist)** | **My bookings** |
| ![Shared dorm listings](docs/screenshots/shared-dorms.png) | ![Booking status page](docs/screenshots/booking-status.png) |

<p align="center">
  <img src="docs/screenshots/stellar-payment.png" alt="Booking with a Stellar wallet" width="640"><br>
  <em>Pay instantly from a Stellar wallet. (Screenshot predates the removal of the QR option.)</em>
</p>

---

## Table of Contents

- [Overview](#overview)
- [Screenshots](#screenshots)
- [Features](#features)
- [Tech Stack](#tech-stack)
- [Project Structure](#project-structure)
- [Getting Started](#getting-started)
- [Booking Workflow](#booking-workflow)
- [Smart Contract (Stellar / Soroban)](#smart-contract-stellar--soroban)
- [Data Model](#data-model)
- [Deployment](#deployment)
- [Running Tests](#running-tests)
- [Contributing](#contributing)
- [License](#license)
- [Author](#author)

---

## Features

- **Student accounts.** Custom user model with school, degree program, contact details, and gender identity.
- **Solo dorms.** Browse available single-occupancy rooms and book them directly.
- **Shared dorms with waitlisting.** Join a shared room's waitlist. When the waitlist reaches the room's capacity, every waitlisted booking is approved automatically.
- **Booking status tracking.** Students see each booking's state: *Waitlisted → Approved*, or *Cancelled / Declined* with a refund.
- **Admin dashboard.** Built on the Django admin, with validation rules that enforce room capacity and room-type constraints.
- **Verified wallets.** Students link a Stellar wallet once by signing a one-time challenge (SEP-53), so the server knows they really own it. Wallets connect through [StellarWalletsKit](https://github.com/Creit-Tech/Stellar-Wallets-Kit): Freighter (now Varial), xBull, Albedo and others.
- **Stellar wallet payments.** Students pay in XLM from their linked wallet. A Soroban smart contract approves the booking by itself: solo rooms instantly, shared rooms once they fill. Until then the payment is held in escrow.
- **On-chain admin actions.** Admins list dorms on-chain and can decline (refund) a waitlisted booking as moderation, right from the Django admin.
- **Demo data.** One command loads sample dorms, students, and bookings.

## Tech Stack

| Layer          | Technology                                   |
| -------------- | -------------------------------------------- |
| Backend        | Python 3, Django 5.2 LTS                     |
| Frontend       | Django Templates, Bootstrap 5, custom CSS    |
| Database       | SQLite (development), PostgreSQL (production)|
| Media          | Pillow (dorm images)                         |
| Blockchain     | Python `stellar-sdk`, StellarWalletsKit      |
| Smart contract | Rust, `soroban-sdk`, Stellar CLI             |
| Deployment     | gunicorn, WhiteNoise, Render                 |
| CI             | GitHub Actions                               |

## Project Structure

```
dormmatchchain/
├── .github/workflows/   # CI: Django tests and contract tests
├── accounts/            # Custom user model, sign-up and login
├── dormmatch/           # Dorms, bookings, views, and business rules
│   ├── stellar.py       # Smart contract integration (stellar-sdk)
│   └── management/commands/seed_demo.py
├── django_project/      # Django settings, URLs, WSGI/ASGI
├── templates/           # HTML templates (home, listings, details, status)
├── static/              # CSS, JS, images, Bootstrap vendor files
├── blockchain/          # Stellar Soroban smart contract workspace
│   ├── contracts/dorm-booking/src/   # DormMatchBooking (live app, frozen)
│   ├── contracts/dorm-escrow/src/    # DormEscrow: lib.rs, test.rs, demo.rs
│   ├── scripts/deploy-dorm-escrow.sh # Reproducible testnet deploy + fee run
│   └── deployments/     # testnet.json, dorm-escrow-testnet.json
├── docs/screenshots/
├── build.sh             # Render build script
├── render.yaml          # Render Blueprint
├── manage.py
├── requirements.txt
├── .env.example
└── LICENSE
```

## Getting Started

### Prerequisites

- Python 3.10+
- pip
- *(Optional, for the smart contract)* Rust via [rustup](https://rustup.rs) and the [Stellar CLI](https://developers.stellar.org/docs/tools/cli)

### 1. Clone the repository

```bash
git clone https://github.com/kimmmontana/dormmatchchain.git
cd dormmatchchain
```

### 2. Create a virtual environment

```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure environment variables

```bash
cp .env.example .env
```

Generate a secret key and paste it into `.env` as `DJANGO_SECRET_KEY`:

```bash
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

### 5. Set up the database

```bash
python manage.py migrate
python manage.py createsuperuser

# Optional: load sample dorms, students, and bookings
python manage.py seed_demo
```

The demo students are `maria` and `paolo`, with the password `demo-pass-123`.

### 6. Run the development server

```bash
python manage.py runserver
```

Open http://127.0.0.1:8000 for the site and http://127.0.0.1:8000/admin for the admin dashboard.

### Main routes

| Route                  | Description                              |
| ---------------------- | ---------------------------------------- |
| `/`                    | Home page                                |
| `/solodorm/`           | Available solo dorms                     |
| `/solodorm/<id>/`      | Solo dorm details and booking form       |
| `/waitlist/`           | Shared dorms open for waitlisting        |
| `/waitlist/<id>/`      | Shared dorm details, current residents   |
| `/booking-status/`     | The logged-in student's bookings         |
| `/aboutus/`            | About DormMatch                          |
| `/accounts/signup/`    | Student registration                     |
| `/stellar/book/<id>/prepare/` | Builds the wallet transaction (JSON) |
| `/stellar/book/<id>/submit/`  | Submits the signed transaction (JSON)|

## Booking Workflow

```
 Student pays with Stellar (book)
                  │
       ┌──────────┴───────────┐
       ▼                      ▼
  Solo room              Shared room
  Approved instantly     Waitlisted (payment in escrow)
  payment released            │            │
                              │            └─▶ student cancels → Cancelled, refunded
                              │                admin declines  → Declined, refunded
                              │ waitlist count == room capacity
                              ▼
               All waitlisted → Approved, payments released,
               dorm marked occupied
```

There is no admin approval step: the smart contract decides. Approved bookings are final.

- **Solo rooms** always have a capacity of 1. Booking one approves it and marks the dorm as occupied.
- **Shared rooms** cannot be approved one by one. They move to *Waiting* while the waitlist fills, then to *occupied* once it reaches capacity.
- Deleting a shared-room booking moves approved residents back to *Waitlisted* and recalculates availability.

## Smart Contract (Stellar / Soroban)

### DormEscrow (testnet)

**Contract ID: [`CAY6XZGIXJD4J7CFKYB4M5IHLFCUIKWWGF6I2IXLYCVPYWC7CNZE3XTN`](https://stellar.expert/explorer/testnet/contract/CAY6XZGIXJD4J7CFKYB4M5IHLFCUIKWWGF6I2IXLYCVPYWC7CNZE3XTN)**, initialized with the native XLM Stellar Asset Contract (`CDLZFC3SYJYDZT7K67VZ75HPJVIEUVNIXF47ZG2FB2RMQQVU2HHGCYSC`).

`DormEscrow` holds group deposits for a room. The operator opens a **pod** (1 seat for Solo, up to 4 for Shared) with a deposit amount and a deadline; each student deposits exactly that amount for one seat. The operator **releases** a full pod and receives every deposit. If the deadline passes first, or the operator **cancels**, each student **refunds** their own deposit. Nobody else can move a deposit: the admin has no powers after `init`.

| Function | Signed by | Rule |
| --- | --- | --- |
| `init(admin, token)` | admin | Once only |
| `open_pod(operator, room_id, capacity, deposit, deadline)` | operator | Returns the pod ID |
| `deposit(student, pod_id, amount)` | student | Exact amount, before the deadline, one seat each |
| `release(pod_id)` | operator | Full pods only |
| `cancel_pod(pod_id)` | operator | Any pod not released or cancelled |
| `refund(student, pod_id)` | depositor | Cancelled or expired pods only |
| `get_pod`, `get_seat` | anyone | Read-only |

Measured testnet fees (what the network charged, from `blockchain/deployments/dorm-escrow-testnet.json`):

| Call | Fee (XLM) | Transaction |
| --- | --- | --- |
| `upload` (WASM) | 1.8783213 | [fb4517b1…](https://stellar.expert/explorer/testnet/tx/fb4517b1680ef153a1349c2bd929d6d620ef25450a66a264da3043d1f41d6931) |
| `deploy` | 0.0029598 | [5b8306c0…](https://stellar.expert/explorer/testnet/tx/5b8306c09501025dcf43b468b102cdaff23aa0ebff44ec0ac62548683325a7c8) |
| `init` | 30.3814291 | [b556ac7f…](https://stellar.expert/explorer/testnet/tx/b556ac7f3f68108852397c975fdb1d7afc585b0e61966055a19a6632cae4f41a) |
| `open_pod` | 0.1776955 | [daa8984b…](https://stellar.expert/explorer/testnet/tx/daa8984b5dc1f229caa31388531f58b1bd71b342c28bbfcff198d553c301a388) |
| `deposit` | 0.1208225 | [7f27f704…](https://stellar.expert/explorer/testnet/tx/7f27f704172c9b9e79f70a8973b044338a5231f08082d3a00b8bea6aefd67780) |
| `deposit` (fills the pod) | 0.1438902 | [9386f1ea…](https://stellar.expert/explorer/testnet/tx/9386f1ea88d2b127a11bf84dbd3324e9227c9da5b298ed7c3e574879e8dddcc6) |
| `release` | 0.0024756 | [4f593eb8…](https://stellar.expert/explorer/testnet/tx/4f593eb807eea6892f6549e79aaedaf68705d962fc3a22c94f85b2bbf156e4ff) |
| `cancel_pod` | 0.0036536 | [67d51d18…](https://stellar.expert/explorer/testnet/tx/67d51d180cac5051f6102d71b2117b466f58bf00d6a97cea4f965a844e3b8e55) |
| `refund` | 0.0010149 | [7d9ce39e…](https://stellar.expert/explorer/testnet/tx/7d9ce39ec8f336484a2a9decbc9b768f02a1f76199e8709d2478d71795e81f5f) |
| `get_pod`, `get_seat` | free | read-only simulation |

`init` is a one-time cost: almost all of it is refundable-resource rent that keeps the contract code and instance alive for 120 days. `open_pod` and `deposit` include rent for the new pod and seat entries. A full shared room (one `open_pod`, four `deposit`, one `release`) costs about 0.69 XLM in fees.

Reproduce: `blockchain/scripts/deploy-dorm-escrow.sh` (tests, builds, deploys, initializes, then calls every entry point once). Narrated demo: `cd blockchain && cargo test -p dorm-escrow demo -- --ignored --nocapture`.

### DormMatchBooking (live app)

The `blockchain/` folder also contains **`DormMatchBooking`**, a Soroban smart contract for the Stellar network. It applies the same booking rules as the Django app and handles payments trustlessly.

### How it works

1. The **admin** lists dorms with a room type, capacity, and price.
2. A **student** calls `book`. The contract transfers the dorm price (native XLM) from the student into escrow, then settles it automatically:
   - **Solo room:** the booking is approved and the payment released to the treasury at once.
   - **Shared room:** the booking is waitlisted. The booking that fills the room approves every waitlisted booking and releases all their payments in the same transaction.
3. A student can `cancel` a **waitlisted** booking and get a full refund. Approved bookings are final.
4. The **admin** can `decline` a waitlisted booking as moderation, which also refunds the student. No normal flow depends on it.

### Contract interface

| Function                                                  | Caller  | Description                                  |
| --------------------------------------------------------- | ------- | -------------------------------------------- |
| `__constructor(admin, token, treasury)`                   | deploy  | Sets the admin, payment token, and treasury  |
| `list_dorm(name, location, room_type, capacity, price)`   | admin   | Adds a dorm and returns its ID               |
| `update_dorm(dorm_id, price, active)`                     | admin   | Changes the price or availability            |
| `book(student, dorm_id)`                                  | student | Pays, then approves (solo) or waitlists (shared); returns a booking ID |
| `cancel(student, booking_id)`                             | student | Refunds a waitlisted booking                 |
| `decline(booking_id)`                                     | admin   | Declines and refunds a waitlisted booking (moderation) |
| `set_admin(addr)` / `set_treasury(addr)`                  | admin   | Updates configuration                        |
| `get_dorm`, `get_booking`, `get_dorm_bookings`, `get_student_bookings`, `has_open_booking` | anyone | Read-only views |

The contract also emits events (`DormListed`, `BookingRequested`, `BookingStatusChanged`, `DormStatusChanged`) so off-chain services such as the Django backend can stay in sync.

### Paying with a Stellar wallet

The Django app is connected to the contract through `dormmatch/stellar.py`, which uses the Python [`stellar-sdk`](https://github.com/StellarCN/py-stellar-base).

```
 Browser (wallet)              Django server                 Stellar network
 ────────────────              ─────────────                 ───────────────
 Link wallet (once):
 Connect wallet ─────────────▶ issue one-time challenge
 Sign message (free) ────────▶ verify signature, save stellar_address
 Each booking:
 Pay ────────────────────────▶ check it's the linked wallet,
                               build `book` tx (simulated) ─▶ RPC
 Sign tx in wallet ◀────────── unsigned XDR
 Signed XDR ─────────────────▶ check it's the exact call ──▶ submit, wait for success
                               read booking on-chain ◀──────
 Redirect to success ◀──────── save BookingStatus (tx hash)
```

The server only accepts payment from the wallet linked to the account, and only submits the exact `book` call it prepared, for the same contract, student, and dorm. Any other signed transaction is rejected. Wallet binding lives in `accounts/wallet.py` and the browser side in `static/js/stellar-wallet.js`.

**To enable it**, set these in `.env`:

```bash
STELLAR_CONTRACT_ID=CAL63BMZARZE3HLVBKFTKIB3MTP7TI5DMZXPFGLQDBIVBNTY4AMQOVIN
STELLAR_ADMIN_SECRET=S...   # contract admin key, for the admin actions (listing, declining)
```

Then give a dorm a **price in XLM** and an **on-chain dorm ID** in the Django admin, or select it and run **List selected dorms on Stellar**. Students link their wallet from **My Bookings**, then the booking page shows a **Pay with your wallet** button. They need a Stellar wallet such as the [Freighter](https://www.freighter.app/) (Varial) extension set to *Testnet* and a funded account (use the Friendbot in the wallet).

**Admin actions** on bookings paid with Stellar:

| Action                                         | Contract call | Effect                                       |
| ---------------------------------------------- | ------------- | -------------------------------------------- |
| Decline and refund on Stellar (waitlisted only) | `decline`     | Refunds the student's XLM and frees the bed  |

Approving and waitlisting need no admin action: the contract does both when the student books.

### 🚀 Live Deployment (Stellar Testnet)

| Item              | Value |
| ----------------- | ----- |
| **Contract ID**   | [`CAL63BMZARZE3HLVBKFTKIB3MTP7TI5DMZXPFGLQDBIVBNTY4AMQOVIN`](https://stellar.expert/explorer/testnet/contract/CAL63BMZARZE3HLVBKFTKIB3MTP7TI5DMZXPFGLQDBIVBNTY4AMQOVIN) |
| Network           | Stellar Testnet (`Test SDF Network ; September 2015`) |
| Payment token     | Native XLM (`CDLZFC3SYJYDZT7K67VZ75HPJVIEUVNIXF47ZG2FB2RMQQVU2HHGCYSC`) |
| Admin / Treasury  | `GAMQ46K2HEBNQBUJFLPK7QKJM6B6ZCEVGQQPZFTMFIXPNRNKLPOJEFQG` |
| Deploy transaction| [`5805c092…2ddc3`](https://stellar.expert/explorer/testnet/tx/5805c092dfdaf9a5f58a184780830a0e5e9548ad953964f4f9edbd1c8f92ddc3) |
| Explore & invoke  | [Stellar Lab](https://lab.stellar.org/r/testnet/contract/CAL63BMZARZE3HLVBKFTKIB3MTP7TI5DMZXPFGLQDBIVBNTY4AMQOVIN) |

Four sample Philippine listings are on-chain: **#1 Casa Verde Studio** (Sampaloc, solo, 1.5 XLM), **#2 Lumina Loft 5F** (Katipunan, solo, women only, 2 XLM), **#3 Taft Hub Room 304** (Malate, 4 beds, men only, 0.75 XLM) and **#4 Maginhawa Pods A** (Teachers Village, 4 pods, 0.5 XLM). The matching Django data comes from `dormmatch/sample_listings.py`: `python manage.py seed_demo` loads it into an empty database, and `python manage.py reset_listings --yes` wipes all listings and bookings and recreates it (pair it with a freshly deployed contract). Full deployment details are in [`blockchain/deployments/testnet.json`](blockchain/deployments/testnet.json).

Read a dorm from the live contract:

```bash
stellar contract invoke --id CAL63BMZARZE3HLVBKFTKIB3MTP7TI5DMZXPFGLQDBIVBNTY4AMQOVIN \
  --network testnet --source <YOUR_IDENTITY> --send=no -- get_dorm --dorm_id 2
```

### Build and test

```bash
cd blockchain

# Run unit tests
cargo test

# Build the WASM (requires: rustup target add wasm32v1-none)
stellar contract build
```

### Deploy to Testnet

```bash
# Create and fund a testnet identity
stellar keys generate admin --network testnet --fund

# Address of the native XLM asset contract on testnet
stellar contract id asset --asset native --network testnet

# Deploy, passing constructor arguments after `--`
stellar contract deploy \
  --wasm target/wasm32v1-none/release/dorm_booking.wasm \
  --source admin \
  --network testnet \
  -- \
  --admin admin \
  --token <XLM_ASSET_CONTRACT_ID> \
  --treasury <TREASURY_ADDRESS>
```

Example invocation:

```bash
stellar contract invoke --id <CONTRACT_ID> --source admin --network testnet -- \
  list_dorm --name "Class A Solo" --location "Manila" --room_type Solo --capacity 1 --price 5000000
```

## Data Model

**`CustomUser`** (`accounts`): username, name and suffix, birthday (with a computed age), gender, contact number, email, school, degree program.

**`DormAccommodation`** (`dormmatch`): name, location, room type (Solo/Shared), resident capacity, occupied status (No/Yes/Waiting), price, description, waitlist count, image, price in XLM, on-chain dorm ID.

**`BookingStatus`** (`dormmatch`): student, dorm, booking date and time, amount, status (Verify/Waitlisted/Approved/Declined), payment reference, and, for wallet payments, the on-chain booking ID, wallet address, and transaction hash.

## Deployment

The repository includes a [Render Blueprint](https://render.com/docs/blueprint-spec) (`render.yaml`) that creates the web service and a PostgreSQL database.

1. On [Render](https://render.com), choose **New → Blueprint** and connect this repository.
2. Set `STELLAR_ADMIN_SECRET` when prompted, or leave it empty to disable the admin actions.
3. Deploy. `build.sh` installs dependencies, collects static files, and runs migrations.
4. Create an admin account from the service's **Shell** tab: `python manage.py createsuperuser`.

Production settings come from environment variables:

| Variable               | Purpose                                              |
| ---------------------- | ---------------------------------------------------- |
| `DJANGO_SECRET_KEY`    | Secret key (generated by Render)                     |
| `DJANGO_DEBUG`         | `False` in production                                |
| `DJANGO_ALLOWED_HOSTS` | Extra hostnames (Render's own is added automatically)|
| `DATABASE_URL`         | PostgreSQL connection string                         |
| `STELLAR_CONTRACT_ID`  | Enables Stellar wallet payments                      |
| `STELLAR_ADMIN_SECRET` | Contract admin key for the admin actions             |

> **Note:** Render's free web services have no persistent disk, so uploaded dorm images are lost on redeploy. Use a persistent disk or object storage for production media.

## Running Tests

```bash
# Django app
python manage.py test

# Smart contract
cd blockchain && cargo test
```

Both suites run automatically on every push and pull request through [GitHub Actions](.github/workflows/ci.yml). The Stellar integration tests use mocks, so they need no network access.

## Contributing

1. Fork the repository and create a feature branch: `git checkout -b feature/my-change`
2. Make your changes and run the tests (`python manage.py test` and `cargo test` in `blockchain/`).
3. Commit with a clear message and open a pull request against `main`.

Never commit `.env` files or secret keys. Use `.env.example` as the template.

## License

Released under the [MIT License](LICENSE).

## Author

**Kim M. Montana** · [@kimmmontana](https://github.com/kimmmontana)

<div align="center">

Made for students, by students. 🏠

</div>
