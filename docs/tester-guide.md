# Test DormMatch on Stellar: tester guide

Thank you for testing DormMatch! You'll reserve a dorm seat and pay its deposit with a Stellar wallet on **testnet**, Stellar's practice network. Testnet XLM is free and has no real value, so nothing here costs you money.

**Time:** about 10 minutes. **You need:** a laptop with Chrome, Brave or Firefox.

> **Stay safe:** Your wallet's recovery phrase and secret key are yours alone. DormMatch will **never** ask for them, and nobody helping you should either. You only ever approve things inside the Freighter window.

---

## 1. Install Freighter and create a wallet (3 minutes)

1. Install the **Freighter** extension from [freighter.app](https://www.freighter.app/).
2. Open it and choose **Create new wallet**. Set a password.
3. Write down your recovery phrase on paper and keep it private.

## 2. Switch to Testnet and get free test XLM (1 minute)

1. In Freighter, open the network menu at the top and choose **Testnet**.
2. Click **Fund with Friendbot** (shown on testnet). Your balance becomes 10,000 test XLM.

Skipped this step? DormMatch shows a **Fund this wallet with Friendbot** link when your wallet is empty.

## 3. Sign up on DormMatch (2 minutes)

1. Go to **[www.dormmatch.xyz](https://www.dormmatch.xyz)** and click **Sign Up**.
2. Fill in your details and log in.

## 4. Link your wallet (1 minute)

1. Open **My Bookings** from the menu.
2. Click **Connect wallet**, choose Freighter (it may be listed as **Varial**, its new name), and approve the sign-in message.

This message is free and moves no XLM: it only proves the wallet is yours. Bookings can then only be paid from this wallet.

## 5. Reserve a seat and pay the deposit (2 minutes)

1. Open **Waitlist** (shared rooms) or **Solo**, and pick a room that shows a pod, for example "1 of 4 seats paid".
2. Click **Pay … XLM with your wallet**. Your seat is held for 10 minutes while you pay.
3. Freighter opens: check the amount and **approve**.
4. Wait a few seconds. The page shows **"Verified on the Stellar ledger"** and takes you to your receipt.

Your deposit now sits in the DormEscrow smart contract, not with a person. It's paid to the dorm operator only when every seat in the room is paid. If the room doesn't fill before the deadline, or the operator cancels, you take it back yourself.

## 6. Check your receipt (1 minute)

On **My Bookings**, your booking shows **Paid** with its deposit transaction hash. Click the hash to open your payment on StellarExpert, the public ledger explorer, with no login needed. The guide [How to Check a Dorm Match Deposit on Stellar](check-a-deposit.md) explains what to look for.

## 7. Answer the 4-question survey (30 seconds)

After your deposit is verified, a short survey appears at the top of **My Bookings**. Your answers decide what we fix before a real launch.

## 8. If your room expires or is cancelled

If the room doesn't fill in time, or the operator cancels it, a **Refund … XLM to my wallet** button appears on your booking. Click it and approve in Freighter: your deposit comes straight back to your wallet.

---

## If something goes wrong

| What you see | What to do |
| --- | --- |
| "This wallet isn't funded on the Stellar network yet" | Click **Fund this wallet with Friendbot** in the message, then try again |
| "Your wallet is on G…. Switch to your linked account" | Freighter is on another account: switch to the one you linked |
| Freighter shows the wrong network | Switch Freighter to **Testnet** and try again |
| "Every seat is paid or being paid for right now" | Someone is mid-payment; try again in 10 minutes or pick another room |
| The booking says "Verifying payment" | Your payment is on the ledger; it's confirmed automatically, usually within about 5 minutes |
| Anything else | Message the DormMatch team with a screenshot. Never send your recovery phrase |
