# Week 3 plan: DormEscrow checkout in the app (phase 5)

**Branch:** `feat/phase-5-escrow-checkout`
**Goal (SOW week 3):** a student pays a deposit from Freighter, and the booking turns **Paid** only after our server checks the finalized transaction on Stellar testnet. Every settlement (deposit, release, refund) is tied to a verified transaction hash, with a receipt and StellarExpert link.

## How a payment works after this week

```
Browser (student)                          Django                         Stellar testnet
1. Click "Pay"                 ───────▶  create ForPayment hold
                                          (pod, wallet, amount locked, 10 min)
2. Balance check (Horizon)
3. Build deposit(student, pod, amount)
4. Simulate + assemble (Soroban RPC) ─────────────────────────────────▶ simulateTransaction
5. Sign in Freighter
6. Send + poll until final   ────────────────────────────────────────▶ sendTransaction / getTransaction
7. Send tx hash             ───────▶  verify independently  ──────────▶ getTransaction
                                          booking → Paid, receipt saved
```

The browser does the Stellar work (SOW: `@stellar/stellar-sdk`, Soroban RPC, Freighter). The server never trusts the browser: it fetches the transaction itself and checks it.

## What the server checks before marking Paid

From the finalized transaction, fetched from Soroban RPC by hash:

1. Status is **SUCCESS** (finalized on the ledger).
2. Exactly one operation: an `invoke_contract` on **our DormEscrow contract ID**, function **`deposit`**.
3. Arguments match the hold: **student** = the booking's bound wallet, **pod ID** = the booking's pod, **amount** = the locked deposit.
4. The transaction emitted a **`deposited`** event with the same pod, student and amount.
5. The pod's **token** is the native XLM contract (`CDLZ…CYSC`), read from the pod.
6. The **tx hash** hasn't been used before (unique in the database), so the same payment can never count twice.

Release, cancel and refund go through the same steps with their own function, signer and event.

## Work, in order

| # | Piece | What it adds |
| --- | --- | --- |
| 1 | **Models + migration** | New `Pod` (room, contract pod ID, operator wallet, capacity, deposit, deadline). `Booking` gets a pod link, the new statuses **ForPayment → Paid → Refunded**, plus Cancelled and Expired, and unique **deposit / refund tx hashes**. Old Waitlisted/Approved bookings stay as history. `StellarTransaction` gets the new actions and a uniqueness rule so a hash is recorded once. |
| 2 | **Verifier** (`dormmatch/escrow.py`) | Contract reads (`get_pod`, `get_seat`) and the checks above, with clear error messages. |
| 3 | **Endpoints** | Create hold · confirm deposit · release · cancel · refund · open pod. Each confirm endpoint takes a tx hash and runs the verifier. |
| 4 | **Browser pipeline** (`static/js/escrow.js`) | Balance pre-flight, build, simulate and assemble, sign through StellarWalletsKit (Freighter), submit, poll, then hand the hash to Django. One function used by every button. |
| 5 | **Student pages** | Room pages show the pod live from the contract ("2 of 4 seats paid · closes Dec 27") and the Pay button. Booking status shows the **receipt**: tx hash, StellarExpert link, Paid/Refunded, plus a **Refund** button when the pod is Expired or Cancelled. |
| 6 | **Operator page** (staff only, "Pods") | Open a pod for a room, **Release** a full pod, **Cancel** a pod, all signed in the operator's wallet. |
| 7 | **Catch-up command** `reconcile_escrow` | Verifies any submitted hash the browser didn't confirm (tab closed mid-payment) and expires old holds. Safe to run twice. |
| 8 | **Tests** | Verifier tests with recorded RPC responses: wrong wallet, wrong pod, wrong amount, failed tx, other contract, reused hash. Plus view tests for every endpoint. |
| 9 | **Testnet run + evidence** | Full shared-room run locally on testnet with separate Freighter wallets, then the recording and screenshots the SOW asks for. |
| 10 | **Cleanup + cutover** | Remove the old `book` flow and `STELLAR_ADMIN_SECRET`. Point the site at DormEscrow (you set `STELLAR_ESCROW_CONTRACT_ID` in Vercel and can delete `STELLAR_CONTRACT_ID` and `STELLAR_ADMIN_SECRET`). |

## Checkpoints with you

- After step 1: review the migration before anything touches Supabase.
- After step 8: all tests pass; you try the flow locally on testnet.
- Before step 10: you approve the production cutover and change the Vercel variable yourself.
- Commit, push and PR only when you say so.

## Decisions to confirm

1. **Operator wallet:** a dedicated "DormMatch operator" testnet wallet in your Freighter, linked to a staff account. It opens, releases and cancels pods. (The CLI `demo-operator` key stays for the terminal demo.)
2. **Pod deadline:** 7 days by default, with a shorter option on the operator page for refund tests.
3. **Cutover:** the live site moves to DormEscrow at the end of the week. Old bookings stay visible as history.
4. **No background worker on Vercel:** verification runs right when the browser sends the hash, and `reconcile_escrow` catches the rest. Week 4 turns that command into the monitoring service the SOW describes.
