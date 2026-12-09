# Week 2 demo run sheet: DormEscrow on Stellar testnet

**Length:** about 10 minutes (live part about 5).
**Message in one line:** students' deposits sit in a smart contract that pays the operator only when the room is full, and refunds students otherwise. Nobody, not even DormMatch, can move the money any other way.

Week 2 is the contract only. There is no app screen yet (the checkout comes in week 3), so the demo is a live terminal plus StellarExpert, the public ledger explorer.

---

## Before you present (10 minutes earlier)

1. Open a terminal in the project folder and make the font large (Cmd + a few times). Dark background reads best on a projector.
2. Rehearse once without pauses. This also creates and funds the demo wallets the first time:
   ```bash
   DEMO_AUTO=1 blockchain/scripts/demo-dorm-escrow.sh
   ```
3. Open a browser tab on the contract page:
   https://stellar.expert/explorer/testnet/contract/CAY6XZGIXJD4J7CFKYB4M5IHLFCUIKWWGF6I2IXLYCVPYWC7CNZE3XTN
4. Have the backup ready (see the end): `docs/screenshots/week2/`.
5. Check the internet. Testnet needs it; each transaction takes about 5 seconds.

---

## 1. Opening (1 minute, no screen needed)

> "Today, students in Manila reserve shared dorms by sending deposits to strangers by GCash or cash, with a screenshot as their only proof. If the room never fills, getting the money back depends on the landlord's goodwill.
>
> This week we built the piece that fixes that: **DormEscrow**, a smart contract on Stellar. It holds every student's deposit for a room, called a *pod*, and follows three rules:
> 1. The operator gets paid only when every seat is paid.
> 2. If the deadline passes or the operator cancels, each student takes their own deposit back.
> 3. Nobody else can move the money, including us."

## 2. Show it is real (30 seconds)

Switch to the StellarExpert tab.

> "This is the contract, live on Stellar's public test network. Anyone can inspect it. Every call I make in a minute will appear here."

Point at: **Contract ID**, the **History** list, the **Interface** tab (its 8 functions).

## 3. Live demo (5 minutes)

Run:
```bash
blockchain/scripts/demo-dorm-escrow.sh
```
It pauses before every step: read the bold line aloud, then press **Enter**.

**How to read the screen:**
- `✓ accepted` is a real transaction with a StellarExpert link.
- `✗ rejected by the contract` means the contract refused it. It was caught before sending, so it cost nothing.
- `✗ refused by the network` means someone without the right wallet tried. Stellar itself rejected it, and the failed attempt is public.
- The yellow line shows the pod's status and how much it is holding.

### Scene 1: a shared room fills up (the happy path)
| Step on screen | What to say |
| --- | --- |
| Operator opens a pod | "The dorm operator opens room 101 for 4 students, 1 XLM each, with a 7-day deadline." |
| Ana pays the wrong amount: **WrongAmount** | "The contract only takes the exact price. No under-payment, no surprise charge." |
| Ana, Ben and Cara pay | "Their money goes into the contract, **not** to the operator." |
| Operator tries to collect at 3/4: **PodNotFull** | "The operator can't touch it until the room is full." |
| Dan pays: **Full** | "The last seat is taken." |
| Ana tries to release the money: **refused by the network** | "A student can't release it either. Only the operator's wallet can sign this, and Stellar itself refused it." |
| Operator releases | "One transaction pays all 4 deposits to the operator." Open the link and show **Successful**. |
| Ana asks for a refund: **RefundNotAllowed** | "Once released, it's final, like a completed purchase." |

### Scene 2: the room doesn't fill (refund by deadline)
| Step on screen | What to say |
| --- | --- |
| Pod with a 60-second deadline; Ana and Ben pay | "Real pods get days. This one gets 60 seconds so we can watch it expire." |
| Ana asks for a refund early: **RefundNotAllowed** | "Before the deadline, the others are counting on her seat, so no one can leave." |
| Countdown, then **Expired** | "The deadline passed with only 2 of 4 seats paid." |
| Cara tries to join: **DeadlinePassed** | "Too late to join an expired room." |
| Ana and Ben refund | "Each student takes their own deposit back. No landlord involved." |

### Scene 3: the operator cancels
| Step on screen | What to say |
| --- | --- |
| Pod opens; Cara pays | |
| Dan tries to cancel: **refused by the network** | "Only the operator can cancel." |
| Operator cancels | "The room is taken off the market." |
| Dan tries to claim Cara's refund: **refused by the network** | "A refund can only be claimed with the payer's own wallet." |
| Cara refunds | "Cara gets her deposit back." |

At the end the script lists every transaction. Switch to StellarExpert, refresh the contract page, and show the new entries at the top.

## 4. Proof it's tested (1 minute)

Show `docs/screenshots/week2/w2-01-unit-tests.png`:
> "31 automated tests cover every rule: full-pod release, deadline and cancellation refunds, duplicate and wrong-amount deposits, and every unauthorized caller."

Then the fee table in the README:
> "A full 4-person room costs about 0.69 XLM in network fees in total. Rejected attempts cost nothing."

## 5. What's next (30 seconds)

> "Next week this goes into the DormMatch app: students pay from their wallet in the checkout, our server checks the transaction on the ledger before marking a booking Paid, and receipts link straight to StellarExpert."

---

## Likely questions

| Question | Answer |
| --- | --- |
| Is this real money? | No. It's Stellar testnet, which uses free test XLM. The code and rules are the same as they would be on mainnet. |
| Can DormMatch take the money? | No. The admin key can only set up the contract. There's no override, and our server holds no key that can move deposits. |
| Why does the operator have to click Release? | It's the deliverable's rule: the operator authorizes payout of a full room. It also gives one simple rule for solo and shared rooms. |
| What if the operator never releases a full pod? | The money stays safe in the contract; the operator can only release it to themselves or cancel (which refunds everyone). For the testnet sprint, DormMatch is the operator. |
| Can a student leave early? | Not before the deadline. That's the promise the escrow makes to the other students. |
| What did it cost to set up? | About 32 XLM once (upload and initialization, mostly storage rent for 120 days). Each booking action costs a fraction of an XLM. |
| Why not just use GCash? | GCash moves money instantly to the landlord. Nothing holds it until the room is full, and nothing refunds automatically. |

## If something goes wrong

| Problem | Do this |
| --- | --- |
| A step is slow | Testnet sometimes takes 10 to 20 seconds. Talk through what's happening; it will continue. |
| The script stops with an error | Run the remaining scenes only, e.g. `SCENES="2 3" blockchain/scripts/demo-dorm-escrow.sh` |
| No internet or testnet is down | Switch to the screenshots in `docs/screenshots/week2/`: the demo run (w2-03 to w2-05), the visual frames (w2-06 to w2-10) and the ledger pages (w2-11 to w2-15). |
| Short on time | Run scene 1 only: `SCENES=1 blockchain/scripts/demo-dorm-escrow.sh` |
