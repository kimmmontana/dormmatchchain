# Week 3 testnet run: DormEscrow checkout end to end

**Date:** 2026-12-18 · **Network:** Stellar testnet · **Contract:** [`CAY6XZGIXJD4J7CFKYB4M5IHLFCUIKWWGF6I2IXLYCVPYWC7CNZE3XTN`](https://stellar.expert/explorer/testnet/contract/CAY6XZGIXJD4J7CFKYB4M5IHLFCUIKWWGF6I2IXLYCVPYWC7CNZE3XTN)
**App:** branch `feat/phase-5-escrow-checkout`, local server with `STELLAR_ESCROW_CONTRACT_ID` set, data from `python manage.py seed_escrow_demo`.

Every action was started from the real app pages. The browser built the contract call, simulated and assembled it through Soroban RPC, submitted it and waited for finality; Django then verified the finalized transaction on Stellar before changing the booking or pod.

**How it was signed:** for this run the wallet step was done with the Stellar CLI demo keys (`demo-operator`, `demo-ana`, `demo-ben`) in place of the Freighter popup, because Freighter can only be operated by its owner. Each transaction was decoded and checked before signing. The Freighter recording for the SOW uses the same pages and steps.

## Scenes

1. **Pay → full → release (pod #19, Demo Duo Room, 2 seats × 1 XLM).** Ana paid, the room page showed "1 of 2 seats paid" live from the contract, Ben paid the last seat and the pod became Full, then the operator released both deposits.
2. **Refund (pod #20, Demo Refund Room, 10-minute deadline).** Ana paid one seat; nobody else joined; the pod expired and Ana took her deposit back from her booking page.

## Transactions

| # | Action | Signer | Pod | Amount | Network fee | Ledger | Transaction |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | open_pod | operator | #19 | — | 0.4438111 XLM | 6313500 | [21e8fbe6…](https://stellar.expert/explorer/testnet/tx/21e8fbe6f26b1b46b81cb72e361a87d5601f341f794748bf063f7570bb46706b) |
| 2 | open_pod | operator | #20 | — | 0.4438111 XLM | 6313509 | [18201759…](https://stellar.expert/explorer/testnet/tx/1820175953430ec20f63daaeee8e7309085b930545b963307f665d9984b445f8) |
| 3 | deposit | Ana | #20 | 1 XLM | 0.3006981 XLM | 6313520 | [5414b961…](https://stellar.expert/explorer/testnet/tx/5414b9615e353767a85ca7348fe602104000dd1b26e535856d4e6e1a85ea1508) |
| 4 | deposit | Ana | #19 | 1 XLM | 0.3006981 XLM | 6313527 | [c75e5282…](https://stellar.expert/explorer/testnet/tx/c75e52828b84f5eebde473d13bda29740c520dde8a42c0b75600247754cb1f3a) |
| 5 | deposit (fills pod) | Ben | #19 | 1 XLM | 0.3008441 XLM | 6313537 | [3747da0d…](https://stellar.expert/explorer/testnet/tx/3747da0d8f3129b43e5b55ca2e09b3bca3e6c3934150eaa2c1c0cb3315d53077) |
| 6 | release | operator | #19 | 2 XLM to operator | 0.0049451 XLM | 6313547 | [5a8e7214…](https://stellar.expert/explorer/testnet/tx/5a8e72142f5449d39f633a2c64a42b46bed5ce5c9b30fd634617f7623fcf3a82) |
| 7 | refund | Ana | #20 | 1 XLM back to Ana | 0.0010181 XLM | 6313635 | [c377d3bf…](https://stellar.expert/explorer/testnet/tx/c377d3bfb0acc9d4d5d2e215d24b7788784a1eed35d2a8998d4c04775ba6ba6f) |
| 8 | open_pod (for the screenshots) | operator | #21 | — | 0.4447471 XLM | 6313775 | [9598d08e…](https://stellar.expert/explorer/testnet/tx/9598d08eaa444196715ab473dce10aa087ad13293e5575ecfea538f46b8ea157) |

Every hash can also be checked on SDF's Horizon, for example `https://horizon-testnet.stellar.org/transactions/<hash>` shows `"successful": true`, the ledger and `fee_charged`.

## Final state: database vs contract

| Record | Database | Contract |
| --- | --- | --- |
| Pod #19 | Released | Released, 2 seats taken |
| Pod #20 | Expired | Expired, 1 taken, 1 refunded |
| Ana, pod #20 | Refunded | seat Refunded |
| Ana, pod #19 | Paid | seat Deposited |
| Ben, pod #19 | Paid | seat Deposited |

`python manage.py reconcile_escrow` afterwards: nothing to expire, verify or reject.

## Screenshots

In `docs/screenshots/week3/`:

| File | Shows |
| --- | --- |
| `w3-01-room-pay-button.jpg` | Room page with a pod read live from the contract and the Pay button (earlier rehearsal, pod #18) |
| `w3-02-room-1-of-2-seats-live.jpg` | Ben's view of pod #19 after Ana paid: 1 of 2 seats paid |
| `w3-03-receipt-paid-pod-full.jpg` | Ben's receipt: Paid, pod Full, deposit hash verified on the ledger |
| `w3-04-operator-release-button.jpg` | Operator page: pod #19 Full with "Release 2 deposits" |
| `w3-05-operator-pod-released.jpg` | Operator page: pod #19 under Closed pods, Released |
| `w3-06-refund-button-pod-expired.jpg` | Ana's bookings: pod #19 Released (confirmed), pod #20 Expired with the Refund button |
| `w3-07-receipt-refunded.jpg` | Ana's pod #20 seat Refunded, with deposit and refund hashes |
| `w3-08-operator-contract-id.jpg` | Operator page showing the escrow contract ID and the operator wallet |
| `w3-09-room-open-pod-contract-id.jpg` | Room page for open pod #21 with the contract ID, seat status and Pay button |
| `w3-10-receipt-contract-id.jpg` | Receipt showing the deposit "Held by" the DormEscrow contract ID, pod Released, verified deposit hash |
| `w3-11-horizon-release-tx-successful.png` | Transaction status of the release on SDF Horizon: `successful: true`, ledger 6313547, fee 49451 stroops |

StellarExpert's testnet pages were returning "not found" for every transaction and for the contract during this session (its API still answered), so the transaction-status screenshot uses Horizon. The StellarExpert links above are correct and can be re-captured when the site recovers.
