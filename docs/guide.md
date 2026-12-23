# DormMatch technical guide

How to set up, run, test, deploy and reset DormMatch and its DormEscrow contract on Stellar testnet.

DormMatch is a Django 5.2 app. Room deposits are held by **DormEscrow**, a Soroban smart contract in `blockchain/contracts/dorm-escrow`. The browser builds, signs and submits every Stellar transaction from the user's own wallet; the server only verifies finalized transactions and holds **no Stellar secret key**.

| Piece | Where |
| --- | --- |
| Contract (Rust, soroban-sdk 27) | `blockchain/contracts/dorm-escrow/src/lib.rs` |
| Deploy + fee script | `blockchain/scripts/deploy-dorm-escrow.sh` |
| Current deployment record | `blockchain/deployments/dorm-escrow-testnet.json` |
| Browser pipeline (`@stellar/stellar-sdk` 17.5.0) | `static/js/escrow.js` |
| Server verification (Python `stellar-sdk`) | `dormmatch/escrow.py` |
| Applying verified results | `dormmatch/settlement.py` |
| Transaction monitoring | `dormmatch/monitor.py`, `python manage.py monitor_escrow` |

**Live testnet contract:** [`CAY6XZGIXJD4J7CFKYB4M5IHLFCUIKWWGF6I2IXLYCVPYWC7CNZE3XTN`](https://stellar.expert/explorer/testnet/contract/CAY6XZGIXJD4J7CFKYB4M5IHLFCUIKWWGF6I2IXLYCVPYWC7CNZE3XTN), holding native XLM through its Stellar Asset Contract `CDLZFC3SYJYDZT7K67VZ75HPJVIEUVNIXF47ZG2FB2RMQQVU2HHGCYSC`.

---

## 1. Prerequisites

- Python 3.12 (3.14 also runs in CI)
- Rust (stable) with the WASM target: `rustup target add wasm32v1-none`
- [Stellar CLI](https://developers.stellar.org/docs/tools/cli) 23 or later (`brew install stellar-cli` on macOS)
- For the app in a browser: [Freighter](https://www.freighter.app/) set to **Testnet**

## 2. Environment

```bash
git clone https://github.com/kimmmontana/dormmatchchain.git
cd dormmatchchain
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Variables (all read in `django_project/settings.py`):

| Variable | Needed | Purpose |
| --- | --- | --- |
| `DJANGO_SECRET_KEY` | yes | Django secret key |
| `DJANGO_DEBUG` | | `True` locally, `False` in production |
| `DJANGO_ALLOWED_HOSTS` | production | Comma-separated host names |
| `DATABASE_URL` | production | PostgreSQL URL; SQLite (`db.sqlite3`) when empty |
| `STELLAR_ESCROW_CONTRACT_ID` | for payments | The DormEscrow contract; wallet payments are off when empty |
| `STELLAR_RPC_URL` | | Soroban RPC, default `https://soroban-testnet.stellar.org` |
| `STELLAR_HORIZON_URL` | | Horizon, default `https://horizon-testnet.stellar.org` |
| `STELLAR_NETWORK_PASSPHRASE` | | Default `Test SDF Network ; September 2015` |
| `STELLAR_XLM_TOKEN_ID` | | Native XLM asset contract, default the testnet one above |
| `STELLAR_EXPLORER_URL` | | Receipt links, default `https://stellar.expert/explorer/testnet` |
| `CRON_SECRET` | for scheduled monitoring | Shared secret for `/escrow/monitor/run/` |
| `S3_*` | production media | See `.env.example` |

> Keep `DATABASE_URL` out of `.env` on your own machine unless you mean to run commands against that database: every `manage.py` command, including tests and seeds, uses it. For a one-off production command, export it in your terminal instead and `unset` it afterwards.

**RPC setup.** Nothing to run: the public SDF endpoints above serve testnet. To use another provider, set `STELLAR_RPC_URL` and `STELLAR_HORIZON_URL`. The server needs RPC `getTransaction` and `getEvents` (and `simulateTransaction` for contract reads); RPC keeps about 7 days of history, so older transactions are checked through Horizon plus the contract's current state.

## 3. Build and test the contract

```bash
cd blockchain
cargo test -p dorm-escrow                                   # 31 unit tests
cargo build --target wasm32v1-none --release -p dorm-escrow # → target/wasm32v1-none/release/dorm_escrow.wasm
cd ..
```

`stellar contract build` from `blockchain/` builds it too, with a smaller optimized output; either works for the deploy script and the testnet tests.

## 4. Deploy DormEscrow to testnet

```bash
blockchain/scripts/deploy-dorm-escrow.sh
```

The script tests and builds the contract, uploads the WASM, deploys it, runs `init(admin, native XLM)`, then calls every entry point once and records the fee each call was charged. It writes the new contract ID and every transaction hash to `blockchain/deployments/dorm-escrow-testnet.json`.

- `MEASURE_FEES=0` deploys and initializes only.
- Stellar CLI identities (`dormmatch-admin`, `dormescrow-operator`, `dormescrow-student` by default) are created and funded with Friendbot if missing. Secret keys stay in the CLI's key store; the script prints public keys only.
- The admin has no powers after `init`.

Check a deployment:

```bash
stellar contract invoke --network testnet --source dormmatch-admin --send=no \
  --id <CONTRACT_ID> -- get_pod --pod_id 1
```

## 5. Run the app

```bash
python manage.py migrate
python manage.py createsuperuser
python manage.py seed_demo            # optional: sample rooms and two students
python manage.py seed_escrow_demo     # optional, local only: an operator, two students, two 2-seat rooms
echo "STELLAR_ESCROW_CONTRACT_ID=CAY6XZGIXJD4J7CFKYB4M5IHLFCUIKWWGF6I2IXLYCVPYWC7CNZE3XTN" >> .env
python manage.py runserver
```

Demo accounts use the local-only password `demo-pass-123`.

**Operator setup** (opens, releases and cancels pods):

1. Mark the operator's account as staff in the Django admin.
2. Log in as them, open **My Bookings** and link the operator's Freighter wallet (one signed message, no fee).
3. Open **Operator: Pods** from the user menu and click **Open pod** for a room. Rooms need a price in XLM and 1–4 seats.

Students link a wallet the same way and pay from the room page. **Operator: Progress** shows the validation targets.

## 6. Tests

```bash
python manage.py test                                       # 202 tests, offline (4 testnet tests skipped)
STELLAR_E2E=1 python manage.py test dormmatch.test_testnet_e2e -v 2
```

The offline suite replays real testnet transactions recorded in `dormmatch/test_data/` and covers verification, endpoints, pages, monitoring and the survey.

The **testnet end-to-end suite** needs the WASM from step 3. It funds fresh wallets with Friendbot, deploys a **new** DormEscrow (the live contract is never touched) and drives the full lifecycle through the Django endpoints, signing each call the way the browser does:

- pod filled 4/4 and released; deadline expiry and refund; operator cancel and refund; `monitor_escrow` recovering a deposit Django never heard about;
- failure paths: duplicate deposit, wrong amount, early release, early refund, late deposit, deposit into a cancelled pod, double refund, refund after release, unauthorized release, cancel and refund, duplicate reconciliation and a reused hash.

It takes about 4 minutes. On GitHub, run **Actions → Testnet end-to-end → Run workflow**; the output is kept as an artifact. A passing run is saved in `docs/evidence/testnet-e2e-run.txt`.

## 7. Transaction monitoring

Every transaction hash Django hears about gets a `ChainTransaction` record (admin: **Chain transactions**) with its status, ledger sequence and close time, fee, invoking wallet, token contract, pod and decoded contract events. A booking or pod changes only when its record is verified.

```bash
python manage.py monitor_escrow            # one pass
python manage.py monitor_escrow --audit    # also check every Paid/Refunded/Released/Cancelled record
python manage.py monitor_escrow --backfill # record settlements made before monitoring existed
python manage.py monitor_escrow --loop 60  # keep running every 60 seconds
```

A pass expires unpaid 10-minute holds, polls pending hashes (giving up after an hour), and finds payments whose hash never reached the server from the contract's recent events. It is safe to run any number of times.

**Scheduled in production:**

1. Generate a secret: `openssl rand -hex 32`.
2. Set it as `CRON_SECRET` in Vercel's environment variables, then redeploy.
3. In Supabase, open **Integrations > Vault > Add new secret** and save the same value under the name `dormmatch_cron_secret`.
4. Run [`scripts/supabase-monitor-schedule.sql`](../scripts/supabase-monitor-schedule.sql) in the Supabase SQL editor. Supabase Cron then calls `GET /escrow/monitor/run/` every 5 minutes with `Authorization: Bearer <CRON_SECRET>`.
5. After 5 minutes, run the check at the bottom of that file. The latest answers should show `status_code` 200.

The endpoint runs one pass with the audit and answers 200, or 409 if the audit finds a problem. Backups: `vercel.json` also calls it once a day, and `.github/workflows/monitor.yml` runs it by hand (needs a `CRON_SECRET` repository secret). GitHub's own schedule isn't used because it ran only 3 to 4 times a day.

**Transaction list:** staff can download every verified transaction, grouped by pod, from **Operator: Progress** (`/operator/transactions.csv`). It has wallet addresses but no names.

## 8. Production deploy (Vercel + Supabase)

1. Apply migrations to Supabase **before** deploying code that needs them (migrations here only add tables and columns):
   ```bash
   read -s "DATABASE_URL?Supabase connection string: " && export DATABASE_URL && echo   # zsh
   python manage.py showmigrations dormmatch
   python manage.py migrate
   unset DATABASE_URL
   ```
2. Set the Vercel variables from section 2, then merge to `main`; Vercel deploys it.
3. Run `python manage.py monitor_escrow --backfill --audit` once against production.

## 9. Reset and redeploy

**Fresh listings** (local or a staging database): deletes all rooms, owners, photos, bookings, pods, survey answers, monitoring and ledger rows, keeps user accounts, and recreates the sample rooms.

```bash
python manage.py reset_listings --yes
```

**New DormEscrow deployment** (for example after a contract change):

1. In **Operator: Pods**, release every Full pod and cancel every Open pod of the old contract, so every student can still refund from the old contract.
2. Deploy: `blockchain/scripts/deploy-dorm-escrow.sh` and copy `contractId` from `blockchain/deployments/dorm-escrow-testnet.json`.
3. Set `STELLAR_ESCROW_CONTRACT_ID` to the new ID (`.env` locally, Vercel in production) and redeploy.
4. Open new pods. Pods are unique per contract (each deployment numbers them from 1), so old pods stay as history and the app acts only on the live contract's pods.
5. Run `python manage.py monitor_escrow --audit`.

## 10. Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| "This wallet isn't funded on the Stellar network yet" | Fund it on testnet with the Friendbot link shown in the message |
| "Your wallet is on G…. Switch to your linked account" | Freighter is on a different account than the one linked; switch accounts in Freighter |
| A deposit stays "Verifying payment" | The hash was reported before it was final; the next `monitor_escrow` pass verifies it |
| Friendbot answers 403 from a script | Send a plain `User-Agent` header (Friendbot blocks some default clients) |
| Contract error `#N` | See the `Error` enum in `blockchain/contracts/dorm-escrow/src/lib.rs` (for example #10 WrongAmount, #11 PodNotFull) |
