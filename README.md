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

- Students browse **solo and shared rooms** with live prices and seat counts.
- They pay a room deposit **straight from their own Stellar wallet** (XLM on testnet) into **DormEscrow**, a Soroban smart contract.
- The operator is paid only when every seat in the room is paid. If the deadline passes or the operator cancels, each student **refunds their own deposit**.
- A booking turns Paid only after the server **verifies the transaction on the ledger**, and every deposit, release and refund comes with a receipt anyone can check on StellarExpert.

## Documentation

| Guide | For |
| --- | --- |
| [Technical guide](docs/guide.md) | Setup, environment, contract build and deploy, migrations, tests, monitoring, reset and redeploy |
| [How to Check a Dorm Match Deposit on Stellar](docs/check-a-deposit.md) | Anyone verifying a deposit, release or refund on the public ledger |
| [Tester guide](docs/tester-guide.md) | Testers: Freighter, testnet XLM, booking, paying and the survey |
| [Data model](docs/data-model.md) | Design decisions and the phase plan |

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
- [Documentation](#documentation)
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
- **Solo and shared dorms.** Browse rooms with live prices, seat counts and gender policies.
- **Booking status tracking.** Each booking shows *Waiting for payment → Paid*, then *Refunded* if the room didn't fill, with a receipt for every transaction.
- **Admin dashboard.** Built on the Django admin; pods and the transaction ledger are read-only there because they only change from verified transactions.
- **Verified wallets.** Students link a Stellar wallet once by signing a one-time challenge (SEP-53), so the server knows they really own it. Wallets connect through [StellarWalletsKit](https://github.com/Creit-Tech/Stellar-Wallets-Kit): Freighter (now Varial), xBull, Albedo and others.
- **Escrowed deposits (DormEscrow).** Students pay a room's deposit in XLM from their linked wallet into the DormEscrow Soroban contract. The operator is paid only when every seat is paid; if the deadline passes or the operator cancels, each student refunds their own deposit.
- **Independent verification.** The browser builds, simulates, signs and submits each transaction; Django then fetches the finalized transaction from Stellar and checks it (contract, function, wallet, pod, amount, XLM transfer and contract event) before a booking turns Paid. The transaction hash is unique, so a payment can never count twice.
- **Operator page.** Staff open a pod for a room, release a full pod and cancel pods from **Operator: Pods**, signing in their own wallet. No Stellar secret key is stored on the server.
- **Demo data.** One command loads sample dorms, students, and bookings.

## Tech Stack

| Layer          | Technology                                   |
| -------------- | -------------------------------------------- |
| Backend        | Python 3, Django 5.2 LTS                     |
| Frontend       | Django Templates, Bootstrap 5, custom CSS    |
| Database       | SQLite (development), PostgreSQL (production)|
| Media          | Pillow (dorm images)                         |
| Blockchain     | `@stellar/stellar-sdk` (browser), Python `stellar-sdk` (verification), StellarWalletsKit |
| Smart contract | Rust, `soroban-sdk`, Stellar CLI             |
| Deployment     | Vercel, Supabase (PostgreSQL + Storage), WhiteNoise |
| CI             | GitHub Actions                               |

## Project Structure

```
dormmatchchain/
├── .github/workflows/   # CI: Django tests and contract tests
├── accounts/            # Custom user model, sign-up and login
├── dormmatch/           # Dorms, bookings, views, and business rules
│   ├── escrow.py        # Verifies DormEscrow transactions on Stellar (RPC, Horizon fallback)
│   ├── settlement.py    # Applies verified transactions: holds, Paid, Refunded, pod status
│   ├── escrow_views.py  # JSON endpoints + the staff Operator: Pods page
│   └── management/commands/  # seed_demo, seed_escrow_demo, reconcile_escrow, reset_listings
├── django_project/      # Django settings, URLs, WSGI/ASGI
├── templates/           # HTML templates (home, listings, details, status)
├── static/              # CSS, JS (escrow.js, stellar-wallet.js), images, Bootstrap
├── blockchain/          # Stellar Soroban smart contract workspace
│   ├── contracts/dorm-booking/src/   # DormMatchBooking (retired in phase 5)
│   ├── contracts/dorm-escrow/src/    # DormEscrow: lib.rs, test.rs, demo.rs
│   ├── scripts/deploy-dorm-escrow.sh # Reproducible testnet deploy + fee run
│   └── deployments/     # testnet.json, dorm-escrow-testnet.json
├── docs/screenshots/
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
| `/operator/pods/`      | Staff: open, release and cancel pods     |
| `/escrow/...`          | JSON endpoints that verify a transaction hash (hold, deposit, refund, open pod, release, cancel) |

## Booking Workflow

```
 Operator opens a pod for a room (seats, deposit, deadline)
                  │
 Student: Pay ─▶ seat held 10 min (ForPayment) ─▶ deposit signed in wallet
                  │                                   │
                  │                    Django verifies the tx on Stellar
                  ▼                                   ▼
            hold expires                        Paid (receipt + StellarExpert link)
                                                      │
                    ┌─────────────────────────────────┴───────────────────┐
                    ▼                                                     ▼
     every seat paid → pod Full → operator releases       deadline passes or operator cancels
     deposits paid to the operator (Released, final)      each student refunds their own deposit → Refunded
```

There is no admin approval step: the contract enforces the rules, and Django only records what it has verified on the ledger.

- A pod is one round of filling a room: 1 seat for a solo room, up to 4 for a shared room.
- A student holds at most one seat per pod. A 10-minute hold reserves the seat while they pay, so two students can't pay for the last bed.
- `python manage.py reconcile_escrow` expires old holds and verifies any payment whose hash never reached the server (for example, a tab closed mid-payment), using the contract's recent events.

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

### Paying with a Stellar wallet

```
 Browser (wallet)                          Django server                       Stellar testnet
 ────────────────                          ─────────────                       ───────────────
 Link wallet (once): sign a one-time challenge ─▶ verify, save the address
 Pay ───────────────────────────────────────────▶ hold a seat (10 min), lock the deposit
 Balance check ───────────────────────────────────────────────────────────────▶ Horizon
 Build deposit(), simulate + assemble ─────────────────────────────────────────▶ Soroban RPC
 Sign in Freighter, submit, poll until final ──────────────────────────────────▶ Soroban RPC
 tx hash ───────────────────────────────────────▶ fetch the tx itself ─────────▶ Soroban RPC
                                                 check contract, function, wallet,
                                                 pod, amount, XLM transfer, event
 Receipt ◀──────────────────────────────────────── booking Paid, ledger row with fee
```

The browser side is `static/js/escrow.js` (`@stellar/stellar-sdk` 17.5.0 and StellarWalletsKit); verification is `dormmatch/escrow.py`, and `dormmatch/settlement.py` applies verified results. Release, cancel and refund use the same pipeline. Wallet binding lives in `accounts/wallet.py` and `static/js/stellar-wallet.js`.

**To enable it**, set the contract in `.env` (no secret key is needed):

```bash
STELLAR_ESCROW_CONTRACT_ID=CAY6XZGIXJD4J7CFKYB4M5IHLFCUIKWWGF6I2IXLYCVPYWC7CNZE3XTN
```

Then, as a staff user with a linked wallet, open a pod for a room from **Operator: Pods**. Students link their wallet from **My Bookings** and pay from the room page. They need a Stellar wallet such as [Freighter](https://www.freighter.app/) (Varial) set to *Testnet* and a funded account. For a local walkthrough, `python manage.py seed_escrow_demo` creates an operator, two students and two 2-seat rooms; a recorded run is in [`docs/demo/week3-testnet-run.md`](docs/demo/week3-testnet-run.md).

### DormMatchBooking (retired)

`blockchain/contracts/dorm-booking` holds **DormMatchBooking**, the contract the app used before phase 5 (deployed as [`CAL63BMZ…QOVIN`](https://stellar.expert/explorer/testnet/contract/CAL63BMZARZE3HLVBKFTKIB3MTP7TI5DMZXPFGLQDBIVBNTY4AMQOVIN), see `blockchain/deployments/testnet.json`). Bookings made with it stay in the database as history (Waitlisted, Approved, Declined); the app no longer calls it.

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
# Tests, builds, deploys and initializes DormEscrow, then calls every entry point once
blockchain/scripts/deploy-dorm-escrow.sh

# Guided live demo of the contract from the terminal
blockchain/scripts/demo-dorm-escrow.sh
```

## Data Model

**`CustomUser`** (`accounts`): username, name and suffix, birthday (with a computed age), gender, contact number, email, school, degree program.

**`DormAccommodation`** (`dormmatch`): name, location, room type (Solo/Shared), resident capacity, price, price in XLM, gender policy, owner, images.

**`Pod`** (`dormmatch`): one round of filling a room in DormEscrow: contract pod ID, operator wallet, capacity, deposit, deadline, status, and the unique open/release/cancel transaction hashes.

**`BookingStatus`** (`dormmatch`): student, dorm, pod, locked deposit, status (ForPayment/Paid/Refunded/Expired; older bookings keep Waitlisted/Approved/Declined), wallet address, and the unique deposit and refund transaction hashes with the verification time.

**`StellarTransaction`** (`dormmatch`): read-only ledger of every verified on-chain effect, with amount, network fee and ledger number.

The full design is in [`docs/data-model.md`](docs/data-model.md).

## Deployment

Production runs on **Vercel** (`vercel.json`) with **Supabase** for PostgreSQL and media storage. Apply migrations to the production database before deploying code that needs them:

```bash
python manage.py migrate   # with DATABASE_URL pointing at Supabase
```

Production settings come from environment variables:

| Variable                     | Purpose                                                   |
| ---------------------------- | --------------------------------------------------------- |
| `DJANGO_SECRET_KEY`          | Secret key                                                |
| `DJANGO_DEBUG`               | `False` in production                                     |
| `DJANGO_ALLOWED_HOSTS`       | Hostnames the site is served on                           |
| `DATABASE_URL`               | PostgreSQL connection string                              |
| `STELLAR_ESCROW_CONTRACT_ID` | DormEscrow contract; turns wallet payments on             |
| `S3_*`                       | Media storage (see `.env.example`)                        |

`STELLAR_CONTRACT_ID` and `STELLAR_ADMIN_SECRET` from before phase 5 are no longer read and can be deleted. Run `python manage.py reconcile_escrow` periodically (or by hand) to expire holds and catch payments whose confirmation never reached the server.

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
