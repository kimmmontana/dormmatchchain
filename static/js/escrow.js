// DormEscrow in the browser (phase 5).
//
// Every escrow action runs the same pipeline, entirely in the browser:
//   1. balance pre-flight (Horizon)      4. sign in the wallet (Freighter via StellarWalletsKit)
//   2. build the contract call            5. submit (Soroban RPC sendTransaction)
//   3. simulate + assemble (Soroban RPC)  6. poll until final (getTransaction)
// then the transaction hash goes to Django, which verifies it on Stellar
// before changing anything (dormmatch/escrow.py). The browser is never trusted.
//
// Markup: one #escrow-config element with the network settings, and buttons
// with data-escrow-action="pay | refund | open-pod | release | cancel" inside
// a [data-escrow-panel] that has a [data-escrow-status] line.
import {
  Address, BASE_FEE, Contract, Horizon, NotFoundError, TransactionBuilder, nativeToScVal, rpc,
} from "https://esm.sh/@stellar/stellar-sdk@17.5.0?bundle";
import { StellarWalletsKit, Networks } from "https://esm.sh/@creit.tech/stellar-wallets-kit@2.8.0?bundle";
import { defaultModules } from "https://esm.sh/@creit.tech/stellar-wallets-kit@2.8.0/modules/utils?bundle";

const STROOPS_PER_XLM = 10_000_000n;
const BASE_RESERVE_STROOPS = 5_000_000n; // 0.5 XLM per ledger entry
const FEE_BUFFER_STROOPS = 3_000_000n; // room for network fees (a deposit costs ~0.15 XLM)
const POLL_TIMEOUT_MS = 60_000;
const CONFIRM_RETRIES = 6;

// DormEscrow's typed errors (blockchain/contracts/dorm-escrow/src/lib.rs).
const CONTRACT_ERRORS = {
  3: "The pod capacity must be between 1 and 4.",
  4: "The deposit must be more than 0 XLM.",
  5: "The deadline must be in the future.",
  6: "This pod doesn't exist on-chain.",
  7: "This pod is no longer taking deposits.",
  8: "This pod's deadline has passed.",
  9: "You have already paid for a seat in this pod.",
  10: "The amount doesn't match the pod's deposit.",
  11: "The pod isn't full yet, so it can't be released.",
  12: "This pod is already released or cancelled.",
  13: "There is no paid seat for this wallet in this pod.",
  14: "Refunds open only after the deadline passes or the pod is cancelled.",
  15: "This seat was already refunded.",
};

const config = document.getElementById("escrow-config")?.dataset;

function xlm(stroops) {
  const whole = stroops / STROOPS_PER_XLM;
  const frac = (stroops % STROOPS_PER_XLM).toString().padStart(7, "0").replace(/0+$/, "");
  return frac ? `${whole}.${frac}` : `${whole}`;
}

function short(address) {
  return address ? `${address.slice(0, 6)}…${address.slice(-4)}` : "";
}

function errorText(err) {
  if (!err) return "Something went wrong.";
  if (typeof err === "string") return err;
  return err.message || err.error || JSON.stringify(err);
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function postJSON(url, body) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRFToken": config.csrf },
    credentials: "same-origin",
    body: JSON.stringify(body),
  });
  let data = {};
  try { data = await response.json(); } catch (e) { /* non-JSON error page */ }
  if (!response.ok) throw new Error(data.error || `Request failed (${response.status}).`);
  return { status: response.status, data };
}

// ---- Wallet -------------------------------------------------------------

function initKit() {
  if (window.__dormmatchKit) return;
  const network = config.networkPassphrase === Networks.PUBLIC ? Networks.PUBLIC : Networks.TESTNET;
  StellarWalletsKit.init({ modules: defaultModules(), network });
  window.__dormmatchKit = true;
}

async function linkedWalletAddress() {
  initKit();
  let address;
  try { ({ address } = await StellarWalletsKit.getAddress()); } catch (e) { /* none selected yet */ }
  if (!address) ({ address } = await StellarWalletsKit.authModal());
  if (config.linkedAddress && address !== config.linkedAddress) {
    throw new Error(`Your wallet is on ${short(address)}. Switch to your linked account ${short(config.linkedAddress)} and try again.`);
  }
  return address;
}

// ---- The pipeline -------------------------------------------------------

// An error the status line shows with a link (e.g. to Friendbot).
function linkedError(message, link, linkText) {
  const err = new Error(message);
  err.link = link;
  err.linkText = linkText;
  return err;
}

// On testnet, an empty or low wallet gets a link to Friendbot's free test XLM.
function fundingError(message, address) {
  if (config.networkPassphrase !== "Test SDF Network ; September 2015") return new Error(message);
  return linkedError(`${message} Get free test XLM, then try again:`,
    `https://friendbot.stellar.org/?addr=${encodeURIComponent(address)}`, "Fund this wallet with Friendbot");
}

// 1. Enough XLM for `amountStroops` plus fees, above the account's reserve.
async function checkBalance(address, amountStroops) {
  let account;
  try {
    account = await new Horizon.Server(config.horizonUrl).loadAccount(address);
  } catch (err) {
    if (err instanceof NotFoundError || err?.response?.status === 404) throw fundingError("This wallet isn't funded on the Stellar network yet.", address);
    throw new Error("Couldn't check your balance. Try again.");
  }
  const native = account.balances.find((b) => b.asset_type === "native");
  const balance = BigInt(Math.round(Number(native.balance) * 1e7));
  const selling = BigInt(Math.round(Number(native.selling_liabilities || 0) * 1e7));
  const entries = 2n + BigInt(account.subentry_count) + BigInt(account.num_sponsoring || 0) - BigInt(account.num_sponsored || 0);
  const spendable = balance - selling - entries * BASE_RESERVE_STROOPS;
  const needed = amountStroops + FEE_BUFFER_STROOPS;
  if (spendable < needed) {
    throw fundingError(`Not enough XLM: you need about ${xlm(needed)} XLM (deposit plus network fees) and can spend ${xlm(spendable > 0n ? spendable : 0n)} XLM.`, address);
  }
}

function contractErrorText(simulationError) {
  const match = /Error\(Contract, #(\d+)\)/.exec(simulationError || "");
  if (match && CONTRACT_ERRORS[match[1]]) return CONTRACT_ERRORS[match[1]];
  if (/Auth|auth/.test(simulationError || "")) return "This wallet isn't allowed to do that.";
  return "The contract rejected this transaction.";
}

// 2–3. Build the call, simulate it and assemble the simulation's footprint,
// auth entries and resource fee into a transaction ready to sign.
async function prepareCall({ source, method, args, show = () => {} }) {
  const server = new rpc.Server(config.rpcUrl);
  show("Preparing the transaction…");
  const account = await server.getAccount(source);
  const raw = new TransactionBuilder(account, { fee: BASE_FEE, networkPassphrase: config.networkPassphrase })
    .addOperation(new Contract(config.contractId).call(method, ...args))
    .setTimeout(180)
    .build();

  show("Simulating on Stellar…");
  const simulation = await server.simulateTransaction(raw);
  if (rpc.Api.isSimulationError(simulation)) throw new Error(contractErrorText(simulation.error));
  return rpc.assembleTransaction(raw, simulation).build();
}

// 2–6. Prepare, sign, submit and wait until final. Returns the tx hash.
async function runContractCall({ source, method, args, show }) {
  const server = new rpc.Server(config.rpcUrl);
  const assembled = await prepareCall({ source, method, args, show });

  show("Approve the transaction in your wallet…");
  const { signedTxXdr } = await StellarWalletsKit.signTransaction(assembled.toXDR(), {
    address: source,
    networkPassphrase: config.networkPassphrase,
  });

  show("Submitting to Stellar…");
  const signed = TransactionBuilder.fromXDR(signedTxXdr, config.networkPassphrase);
  const sent = await server.sendTransaction(signed);
  if (sent.status === "ERROR" || sent.status === "TRY_AGAIN_LATER") {
    throw new Error("The Stellar network didn't accept the transaction. Try again.");
  }

  show("Waiting for the ledger to finalize it…");
  const deadline = Date.now() + POLL_TIMEOUT_MS;
  for (;;) {
    const result = await server.getTransaction(sent.hash);
    if (result.status === "SUCCESS") return sent.hash;
    if (result.status === "FAILED") throw new Error("The transaction failed on-chain. No XLM moved except the network fee.");
    if (Date.now() > deadline) {
      const err = new Error("Still waiting for Stellar. We'll keep checking; refresh this page in a minute.");
      err.txHash = sent.hash;
      throw err;
    }
    await sleep(1500);
  }
}

// 7. Hand the hash to Django, retrying while it reports "pending".
async function confirmWithServer(url, txHash, show) {
  show("Verifying on the ledger…");
  for (let attempt = 0; attempt < CONFIRM_RETRIES; attempt += 1) {
    const { status, data } = await postJSON(url, { tx_hash: txHash });
    if (status !== 202) return data;
    await sleep(2000);
  }
  throw new Error("Your transaction is on Stellar; we're still verifying it. Refresh this page in a minute.");
}

// ---- Actions ------------------------------------------------------------

const u64 = (n) => nativeToScVal(BigInt(n), { type: "u64" });
const u32 = (n) => nativeToScVal(Number(n), { type: "u32" });
const i128 = (n) => nativeToScVal(BigInt(n), { type: "i128" });
const addr = (a) => new Address(a).toScVal();

const ACTIONS = {
  // Student: reserve a seat, then pay exactly the locked deposit.
  async pay(button, show) {
    const wallet = await linkedWalletAddress();
    show("Reserving your seat…");
    const { data: hold } = await postJSON(button.dataset.holdUrl, {});
    const { student, pod_id: podId, amount_stroops: amount } = hold.call;
    if (student !== wallet) throw new Error("Your reservation is for a different wallet. Refresh and try again.");
    show("Checking your balance…");
    await checkBalance(wallet, BigInt(amount));
    const txHash = await runContractCall({ source: wallet, method: "deposit", args: [addr(student), u64(podId), i128(amount)], show });
    return confirmWithServer(hold.confirm_url, txHash, show);
  },

  // Student: take back their own deposit from an Expired or Cancelled pod.
  async refund(button, show) {
    const wallet = await linkedWalletAddress();
    await checkBalance(wallet, 0n);
    const txHash = await runContractCall({ source: wallet, method: "refund", args: [addr(wallet), u64(button.dataset.podId)], show });
    return confirmWithServer(button.dataset.confirmUrl, txHash, show);
  },

  // Operator: open a pod for a room. The deadline comes from a select in the panel.
  async "open-pod"(button, show) {
    const wallet = await linkedWalletAddress();
    const panel = button.closest("[data-escrow-panel]");
    const seconds = Number(panel.querySelector("[data-escrow-deadline]")?.value || 7 * 86400);
    const deadline = Math.floor(Date.now() / 1000) + seconds;
    await checkBalance(wallet, 0n);
    const { roomId, capacity, depositStroops } = button.dataset;
    const txHash = await runContractCall({
      source: wallet, method: "open_pod",
      args: [addr(wallet), u32(roomId), u32(capacity), i128(depositStroops), u64(deadline)], show,
    });
    return confirmWithServer(button.dataset.confirmUrl, txHash, show);
  },

  async release(button, show) {
    const wallet = await linkedWalletAddress();
    const txHash = await runContractCall({ source: wallet, method: "release", args: [u64(button.dataset.podId)], show });
    return confirmWithServer(button.dataset.confirmUrl, txHash, show);
  },

  async cancel(button, show) {
    if (!window.confirm("Cancel this pod? Every student who paid can then take their deposit back.")) return null;
    const wallet = await linkedWalletAddress();
    const txHash = await runContractCall({ source: wallet, method: "cancel_pod", args: [u64(button.dataset.podId)], show });
    return confirmWithServer(button.dataset.confirmUrl, txHash, show);
  },
};

function statusLine(panel) {
  const el = panel.querySelector("[data-escrow-status]");
  return (message, kind = "muted", link = null, linkText = "View on StellarExpert") => {
    el.className = `small mt-2 mb-0 text-${kind}`;
    el.textContent = message;
    if (link) {
      const a = document.createElement("a");
      a.href = link;
      a.target = "_blank";
      a.rel = "noopener";
      a.textContent = ` ${linkText}`;
      el.append(a);
    }
  };
}

function setup(button) {
  const action = ACTIONS[button.dataset.escrowAction];
  const panel = button.closest("[data-escrow-panel]") || button.parentElement;
  const show = statusLine(panel);
  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      const result = await action(button, (message) => show(message));
      if (!result) { button.disabled = false; return; }
      show("Done. Verified on the Stellar ledger.", "success", result.explorer_url);
      setTimeout(() => { window.location.href = result.redirect || window.location.href; }, 1800);
    } catch (err) {
      show(errorText(err), "danger", err?.link || null, err?.linkText);
      button.disabled = false;
    }
  });
}

if (config) document.querySelectorAll("[data-escrow-action]").forEach(setup);

// For the browser test page and debugging.
export { addr, checkBalance, confirmWithServer, i128, prepareCall, runContractCall, u32, u64, xlm };
