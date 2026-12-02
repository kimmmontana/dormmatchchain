// Stellar wallet integration through StellarWalletsKit (Freighter/Varial, LOBSTR, xBull…).
//
// Two widgets use it:
//   #wallet-connect  links a wallet to the account: the server issues a one-time
//                    challenge, the wallet signs it (SEP-53), the server verifies.
//   #stellar-pay     pays for a booking: the server builds the transaction, the
//                    linked wallet signs it, the server submits it.
// ?bundle: esm.sh's unbundled build of @stellar/freighter-api is missing named exports.
import { StellarWalletsKit, Networks } from "https://esm.sh/@creit.tech/stellar-wallets-kit@2.8.0?bundle";
import { defaultModules } from "https://esm.sh/@creit.tech/stellar-wallets-kit@2.8.0/modules/utils?bundle";

const NETWORKS = { [Networks.TESTNET]: Networks.TESTNET, [Networks.PUBLIC]: Networks.PUBLIC };

function initKit(passphrase) {
  if (window.__dormmatchKit) return;
  StellarWalletsKit.init({ modules: defaultModules(), network: NETWORKS[passphrase] || Networks.TESTNET });
  window.__dormmatchKit = true;
}

function short(address) {
  return address ? address.slice(0, 6) + "…" + address.slice(-4) : "";
}

function errorText(err) {
  if (!err) return "Something went wrong.";
  if (typeof err === "string") return err;
  return err.message || err.error || JSON.stringify(err);
}

async function postJSON(url, body, csrf) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
    credentials: "same-origin",
    body: JSON.stringify(body),
  });
  let data = {};
  try { data = await response.json(); } catch (e) { /* non-JSON error page */ }
  if (!response.ok) throw new Error(data.error || `Request failed (${response.status}).`);
  return data;
}

// Ask the wallet for its address, opening the wallet picker when none is selected yet.
async function connectWallet() {
  try {
    const { address } = await StellarWalletsKit.getAddress();
    if (address) return address;
  } catch (e) { /* no wallet selected yet */ }
  const { address } = await StellarWalletsKit.authModal();
  return address;
}

function statusSetter(el, baseClass) {
  return (message, kind) => {
    el.textContent = message;
    el.className = baseClass + " text-" + (kind || "muted");
  };
}

// ---- Link a wallet -------------------------------------------------------
function setupWalletConnect(card) {
  const button = card.querySelector("[data-wallet-connect]");
  const show = statusSetter(card.querySelector("[data-wallet-status]"), "small mt-2 mb-0");
  initKit(card.dataset.networkPassphrase);

  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      show("Choose your wallet…");
      const address = await connectWallet();

      show("Requesting a one-time challenge…");
      const challenge = await postJSON(card.dataset.challengeUrl, { address }, card.dataset.csrf);

      show("Approve the sign-in message in your wallet. It's free and doesn't move any XLM.");
      const signed = await StellarWalletsKit.signMessage(challenge.message, {
        address,
        networkPassphrase: challenge.network_passphrase,
      });
      if (signed.signerAddress && signed.signerAddress !== address) {
        throw new Error("The wallet signed with a different account. Switch back and try again.");
      }

      show("Verifying signature…");
      const result = await postJSON(card.dataset.verifyUrl,
        { nonce: challenge.nonce, signature: signed.signedMessage }, card.dataset.csrf);
      show(`Wallet ${short(result.address)} linked to your account.`, "success");
      setTimeout(() => window.location.reload(), 900);
    } catch (err) {
      show(errorText(err), "danger");
      button.disabled = false;
    }
  });
}

// ---- Pay for a booking ---------------------------------------------------
function setupStellarPay(panel) {
  const button = panel.querySelector("[data-stellar-pay]");
  const show = statusSetter(panel.querySelector("[data-stellar-status]"), "small mt-3");
  const linked = panel.dataset.linkedAddress;
  initKit(panel.dataset.networkPassphrase);

  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      show("Connecting to your wallet…", "light");
      const address = await connectWallet();
      if (linked && address !== linked) {
        throw new Error(`Your wallet is on ${short(address)}. Switch to your linked account ${short(linked)} and try again.`);
      }

      show("Preparing transaction…", "light");
      const prepared = await postJSON(panel.dataset.prepareUrl, { address }, panel.dataset.csrf);

      show("Approve the payment in your wallet…", "light");
      const signed = await StellarWalletsKit.signTransaction(prepared.xdr, {
        address,
        networkPassphrase: panel.dataset.networkPassphrase,
      });

      show("Submitting to the Stellar network…", "light");
      const result = await postJSON(panel.dataset.submitUrl,
        { address, signed_xdr: signed.signedTxXdr }, panel.dataset.csrf);
      show("Booking confirmed on-chain!", "success");
      window.location.href = result.redirect;
    } catch (err) {
      show(errorText(err), "warning");
      button.disabled = false;
    }
  });
}

const card = document.getElementById("wallet-connect");
if (card) setupWalletConnect(card);
const panel = document.getElementById("stellar-pay");
if (panel) setupStellarPay(panel);
