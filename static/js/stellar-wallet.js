// Stellar wallet linking through StellarWalletsKit (Freighter/Varial, LOBSTR, xBull…).
//
// #wallet-connect links a wallet to the account: the server issues a one-time
// challenge, the wallet signs it (SEP-53), the server verifies. Paying into
// DormEscrow lives in escrow.js.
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

const card = document.getElementById("wallet-connect");
if (card) setupWalletConnect(card);
