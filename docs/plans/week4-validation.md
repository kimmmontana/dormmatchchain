# Week 4 plan: validation, monitoring and the public guide (phase 6)

**Branch:** `feat/phase-6-validation`
**Window:** Dec 22 – 29, 2026 (end of the 30-day sprint)
**Goal (SOW week 4 + Deliverable 4):** prove the whole DormEscrow lifecycle with automated testnet tests and real testers, make every on-chain effect observable in the database, and publish the guide, demo video and transaction evidence.

## The targets we are measured on (SOW §6.3)

| Target | Needed | Today |
| --- | --- | --- |
| External testers completing booking + deposit | ≥ 20 | 0 |
| Unique tester wallets linked to accounts | ≥ 20 | 0 |
| Post-test survey responses | ≥ 20 | 0 |
| Average rating of booking + payment | ≥ 4.0 / 5 | — |
| Testnet transactions through the product | ≥ 60 | 8 (local run) |
| Escrow deposits | ≥ 40 | 3 |
| Shared pods filled to 4/4 and released | ≥ 5 | 0 (our run used 2-seat rooms) |
| Refund scenarios (expiry and cancellation) | ≥ 3 | 1 (expiry) |
| Paid bookings without a confirmed escrow tx | 0 | 0 |

The code below is done by us; the tester numbers need a cohort, which only you can recruit (Stellar Philippines chapter, student groups).

## A. Code to build

### A1. Transaction monitoring (SOW: "monitoring service … stores contract ID, tx hash, invoking wallet, token contract, pod ID, ledger sequence, event summary, verification timestamp")

- New **`ChainTransaction`** record per submitted hash (one row per hash, unique): contract ID, tx hash, function, invoking wallet, token contract, pod (chain ID + FK), status (`pending` → `success` / `failed` / `rejected`), ledger sequence, ledger close time, fee, decoded event summary (JSON), first seen, verified at, last checked, error reason.
- Every confirm endpoint writes the row **before** verifying, so a hash is tracked even if verification is pending or fails.
- `reconcile_escrow` becomes **`monitor_escrow`** (old name kept as an alias): polls RPC for every `pending` row, records final status and ledger metadata, captures events, and only then updates bookings/pods through the existing settlement code. `--loop` mode for running continuously; on Vercel it runs from a scheduled job (Vercel Cron hitting a protected endpoint) or by hand.
- Admin page for `ChainTransaction` (read-only) with filters by status, function and pod.
- **Invariant check** (`monitor_escrow --audit`): every `Paid` booking has a `success` deposit row with matching wallet, pod and amount; prints any exception. This proves the SOW's "zero bookings marked Paid without one".

### A2. Automated end-to-end tests against testnet

- A separate suite `dormmatch/tests_testnet/`, skipped unless `STELLAR_E2E=1` (so normal CI stays fast and offline).
- Setup: fresh keypairs funded by Friendbot; deploy a **fresh DormEscrow** from the built WASM; init with native XLM.
- Python signer helper that does what the browser does (build → simulate → assemble → sign → submit → poll), then posts the hash to the real Django endpoints.
- Happy paths: open pod, 4 deposits fill the pod, release; deadline expiry + refunds; cancel + refund; event decoding.
- Failure paths: unauthorized release/cancel/refund, duplicate deposit, wrong amount, deposit after deadline, release before full, refund before deadline, **duplicate reconciliation** (same hash twice, then `monitor_escrow` twice: nothing changes).
- A GitHub Actions workflow (manual trigger) runs it and uploads the output as an artifact; a saved run goes in `docs/evidence/`.

### A3. Tester-readiness in the app

- Underfunded wallet message gets a **Friendbot link** (SOW risk mitigation promises it).
- **Post-test survey**: after a verified deposit, the receipt asks for a 1–5 rating + optional comment (one per tester); admin CSV export. (Alternative: a Google Form linked from the receipt. In-app ties each answer to a real wallet and booking.)
- **Progress dashboard** for staff: the §6.3 targets with live counts (testers, linked wallets, deposits, pods filled 4/4, refunds, survey average, transactions).
- Production rooms for the cohort: enough 4-seat shared rooms and pods to reach 5 filled-and-released pods; a short-deadline pod and a cancelled pod for the refund scenarios.

### A4. Documentation

- **Technical guide** (`docs/guide.md`, public): environment variables, testnet config, RPC/Horizon setup, contract build and WASM deploy, Django migrations, running unit + testnet tests, monitor setup, reset and redeploy.
- **"How to Check a Dorm Match Deposit on Stellar"**: worked example with copyable steps, for testers and reviewers.
- **Tester onboarding sheet**: install Freighter, switch to Testnet, Friendbot, sign up, link wallet, pay, check the receipt.
- README updated.

## B. Evidence to produce

- **Curated tx-hash list** grouped by pod (deploy, pod creation, deposits, release, cancellation, refund), each linked to StellarExpert, generated from `ChainTransaction` (`monitor_escrow --export`).
- **Test output** for success and failure paths, plus the idempotency proof.
- **3–5 minute demo video**: deploy → deposit in Freighter → monitor picks it up → backend verification → release → refund → StellarExpert. This also covers the Freighter recording still open from week 3.
- **Survey export** (CSV) and the final §6.3 numbers.
- Week 4 Proof of Shipping, X post and the two weekly report answers.

## C. Order of work

| Day | Work |
| --- | --- |
| Dec 22–23 | A1 monitoring + A3 Friendbot link, survey, dashboard; deploy so testers can start |
| Dec 23 | Production pods opened; tester onboarding sheet out; cohort starts (you) |
| Dec 24–26 | A2 testnet test suite; A4 guides |
| Dec 26–28 | Cohort runs; operator releases full pods; refund scenarios |
| Dec 28–29 | Tx-hash list, survey export, demo video, Proof of Shipping |

## Decisions to confirm

1. **Survey:** in-app (recommended) or a Google Form.
2. **Monitoring on Vercel:** Vercel Cron calling a protected endpoint every few minutes (recommended), or run by hand.
3. **Cohort:** who recruits the 20 testers and when they start; the operator (you) must release full pods during the test window.
4. **Shared room size:** pods of 4 to meet "5 pods filled 4/4", which means 20 deposits in shared rooms alone.
