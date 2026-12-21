# How to Check a Dorm Match Deposit on Stellar

Every DormMatch deposit is a public Stellar transaction into the **DormEscrow** contract. You don't need to trust DormMatch's word that a deposit is held, released or refunded: you can check it yourself on the ledger in a few minutes, with no account and no login.

**What you need:** the transaction hash from a DormMatch receipt (My Bookings shows it under "Deposit transaction"), and a browser. Steps 3 and 4 are optional and use a terminal.

**DormEscrow on Stellar testnet:** `CAY6XZGIXJD4J7CFKYB4M5IHLFCUIKWWGF6I2IXLYCVPYWC7CNZE3XTN`
**Native XLM token contract:** `CDLZFC3SYJYDZT7K67VZ75HPJVIEUVNIXF47ZG2FB2RMQQVU2HHGCYSC`

---

## Worked example

Ben paid 1 XLM for a seat in pod #19 (a 2-seat room) on Dec 18, 2026. His receipt shows:

- Deposit transaction: `3747da0d8f3129b43e5b55ca2e09b3bca3e6c3934150eaa2c1c0cb3315d53077`
- His wallet: `GA4TL2IQTNM3KOEINFLAZJFSNWUQY5GMGVVZVGXFZ4GHXEYS3GAUPMWG`

### 1. Open the transaction on StellarExpert

Click **View on StellarExpert** on the receipt, or open:

```
https://stellar.expert/explorer/testnet/tx/3747da0d8f3129b43e5b55ca2e09b3bca3e6c3934150eaa2c1c0cb3315d53077
```

Check four things:

| Check | What you should see |
| --- | --- |
| It succeeded | Status **Successful** |
| It went to DormEscrow | The invoked contract is `CAY6XZGI…E3XTN` and the function is **deposit** |
| It was the right seat | Arguments: Ben's wallet, pod `19`, amount `10000000` (1 XLM in stroops, 1 XLM = 10,000,000 stroops) |
| The money moved into escrow | A transfer of **1 XLM** of native XLM from Ben's wallet to the contract, and a **deposited** event for pod 19 |

### 2. Or check it on Horizon (the network's own API)

Open in a browser, or run:

```bash
curl https://horizon-testnet.stellar.org/transactions/3747da0d8f3129b43e5b55ca2e09b3bca3e6c3934150eaa2c1c0cb3315d53077
```

Look for:

```
"successful": true,
"ledger": 6313537,
"created_at": "2026-12-18T10:55:40Z",
"source_account": "GA4TL2IQTNM3KOEINFLAZJFSNWUQY5GMGVVZVGXFZ4GHXEYS3GAUPMWG",
"fee_charged": "3008441"
```

`fee_charged` is the network fee Ben paid, in stroops (0.3008441 XLM). The deposit itself is separate. To see where the XLM went:

```bash
curl https://horizon-testnet.stellar.org/transactions/3747da0d8f3129b43e5b55ca2e09b3bca3e6c3934150eaa2c1c0cb3315d53077/operations
```

```
"asset_balance_changes": [{
  "asset_type": "native", "type": "transfer",
  "from": "GA4TL2IQTNM3KOEINFLAZJFSNWUQY5GMGVVZVGXFZ4GHXEYS3GAUPMWG",
  "to":   "CAY6XZGIXJD4J7CFKYB4M5IHLFCUIKWWGF6I2IXLYCVPYWC7CNZE3XTN",
  "amount": "1.0000000"
}]
```

### 3. Ask the contract what it holds (optional, Stellar CLI)

Reading a contract is free and sends nothing. Any funded testnet identity can read; create one once:

```bash
stellar keys generate reviewer --network testnet --fund
```

Ben's seat:

```bash
stellar contract invoke --network testnet --source reviewer --send=no \
  --id CAY6XZGIXJD4J7CFKYB4M5IHLFCUIKWWGF6I2IXLYCVPYWC7CNZE3XTN \
  -- get_seat --pod_id 19 --student GA4TL2IQTNM3KOEINFLAZJFSNWUQY5GMGVVZVGXFZ4GHXEYS3GAUPMWG
```

```
{"amount":"10000000","status":"Deposited","student":"GA4TL2IQTNM3KOEINFLAZJFSNWUQY5GMGVVZVGXFZ4GHXEYS3GAUPMWG"}
```

The whole pod:

```bash
stellar contract invoke --network testnet --source reviewer --send=no \
  --id CAY6XZGIXJD4J7CFKYB4M5IHLFCUIKWWGF6I2IXLYCVPYWC7CNZE3XTN \
  -- get_pod --pod_id 19
```

```
{"capacity":2,"deposit":"10000000","seats_taken":2,"seats_refunded":0,"status":"Released",
 "operator":"GALO37ZQ5OZTTE2WCDVFJSJAR4U7CKFB4P6UGAOT3GOJ57BMHK6H5Y2L","room_id":5,
 "token":"CDLZFC3SYJYDZT7K67VZ75HPJVIEUVNIXF47ZG2FB2RMQQVU2HHGCYSC","deadline":1798195924}
```

Both seats were paid, so the operator released the pod and the deposits went to the operator's wallet. That is the only way money leaves a pod besides a refund.

### 4. Read the result

| Seat status | Pod status | What it means for the student |
| --- | --- | --- |
| Deposited | Open | Paid; the money is held in the contract while the room fills |
| Deposited | Full | Every seat is paid; waiting for the operator to release |
| Deposited | Released | Final: the deposits were paid to the operator, the booking is confirmed |
| Deposited | Expired or Cancelled | The student can take the deposit back from My Bookings (Refund button) |
| Refunded | Expired or Cancelled | The deposit went back to the student's wallet |

## Checking a release or a refund

The same steps work for every DormMatch receipt:

- **Release:** the function is **release**, signed by the pod's operator; the transfer goes from the contract to the operator for every paid seat, with a **released** event.
- **Refund:** the function is **refund**, signed by the student; the transfer goes from the contract back to the student's wallet, with a **refunded** event, and `get_seat` then reports `"status":"Refunded"`.

## The rules the contract enforces

- A deposit must be the pod's exact amount, before its deadline, one seat per wallet.
- Only the pod's operator can release it, and only when every seat is paid.
- Refunds open only after the deadline passes or the operator cancels, and each student can only claim their own deposit, once.
- Nobody else can move the money. The admin key has no powers after setup, and DormMatch's server holds no key at all.
