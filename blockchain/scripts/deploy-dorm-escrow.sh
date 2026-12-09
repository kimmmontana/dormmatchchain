#!/usr/bin/env bash
# Build, deploy and initialize DormEscrow on Stellar testnet, then call every
# entry point once and record the fee each call was charged.
#
# Usage (from anywhere):
#   blockchain/scripts/deploy-dorm-escrow.sh
#
# Environment (all optional):
#   ADMIN_IDENTITY     Stellar CLI identity that deploys and calls init (default: dormmatch-admin)
#   OPERATOR_IDENTITY  identity used as the operator in the fee run (default: dormescrow-operator)
#   STUDENT_IDENTITY   identity used as the student in the fee run (default: dormescrow-student)
#   MEASURE_FEES=0     deploy and initialize only
#
# Missing identities are generated and funded with Friendbot. Secret keys stay
# in the Stellar CLI's key store; this script only ever prints public keys.
#
# Output: blockchain/deployments/dorm-escrow-testnet.json
set -euo pipefail

NETWORK=testnet
ADMIN_IDENTITY=${ADMIN_IDENTITY:-dormmatch-admin}
OPERATOR_IDENTITY=${OPERATOR_IDENTITY:-dormescrow-operator}
STUDENT_IDENTITY=${STUDENT_IDENTITY:-dormescrow-student}
MEASURE_FEES=${MEASURE_FEES:-1}
HORIZON=https://horizon-testnet.stellar.org

DEPOSIT=5000000          # 0.5 XLM per seat, in stroops
WEEK=$((7 * 24 * 60 * 60))
FEE_ROOM_SOLO=9001       # room IDs reserved for fee-measurement pods
FEE_ROOM_SHARED=9002

BLOCKCHAIN_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WASM="$BLOCKCHAIN_DIR/target/wasm32v1-none/release/dorm_escrow.wasm"
OUT="$BLOCKCHAIN_DIR/deployments/dorm-escrow-testnet.json"
WORK="$(mktemp -d)"
TXLOG="$WORK/txs.tsv"
trap 'rm -rf "$WORK"' EXIT
: >"$TXLOG"

log() { printf '\n==> %s\n' "$*" >&2; }

# Generate and fund an identity if it does not exist yet.
ensure_identity() {
  if ! stellar keys address "$1" >/dev/null 2>&1; then
    log "Creating and funding identity $1"
    stellar keys generate "$1" --network "$NETWORK" --fund >/dev/null
  fi
  stellar keys address "$1"
}

# Run a transaction-sending CLI command. Prints its stdout (the return value)
# and records "label<TAB>hash" for the fee report.
run_tx() {
  local label=$1
  shift
  local out="$WORK/out" err="$WORK/err"
  if ! "$@" >"$out" 2>"$err"; then
    cat "$err" >&2
    echo "Failed: $label" >&2
    exit 1
  fi
  local hash
  hash=$(grep -oE '(Signing transaction:|Transaction hash is) *[0-9a-f]{64}' "$err" | grep -oE '[0-9a-f]{64}' | tail -1 || true)
  if [[ -n "$hash" ]]; then
    printf '%s\t%s\n' "$label" "$hash" >>"$TXLOG"
    echo "    $label: $hash" >&2
  else
    echo "    $label: no transaction sent (already on the network)" >&2
  fi
  tr -d '"' <"$out"
}

invoke() {
  local source=$1
  shift
  stellar contract invoke --id "$CONTRACT_ID" --source "$source" --network "$NETWORK" -- "$@"
}

# ----------------------------------------------------------------------
log "Building and testing DormEscrow"
(cd "$BLOCKCHAIN_DIR" && cargo test -p dorm-escrow --quiet && stellar contract build --package dorm-escrow)

ADMIN=$(ensure_identity "$ADMIN_IDENTITY")
TOKEN=$(stellar contract id asset --asset native --network "$NETWORK")
echo "    admin: $ADMIN" >&2
echo "    token (native XLM SAC): $TOKEN" >&2

log "Uploading WASM"
WASM_HASH=$(run_tx upload stellar contract upload --wasm "$WASM" --source "$ADMIN_IDENTITY" --network "$NETWORK")

log "Deploying contract"
CONTRACT_ID=$(run_tx deploy stellar contract deploy --wasm-hash "$WASM_HASH" --source "$ADMIN_IDENTITY" --network "$NETWORK" --alias dorm-escrow)
echo "    contract: $CONTRACT_ID" >&2

log "Initializing with the native XLM token"
run_tx init invoke "$ADMIN_IDENTITY" init --admin "$ADMIN" --token "$TOKEN" >/dev/null

# ----------------------------------------------------------------------
if [[ "$MEASURE_FEES" == "1" ]]; then
  OPERATOR=$(ensure_identity "$OPERATOR_IDENTITY")
  STUDENT=$(ensure_identity "$STUDENT_IDENTITY")
  DEADLINE=$(($(date +%s) + WEEK))

  log "Fee run: solo pod (open, deposit that fills it, release)"
  SOLO=$(run_tx open_pod invoke "$OPERATOR_IDENTITY" open_pod --operator "$OPERATOR" --room_id $FEE_ROOM_SOLO --capacity 1 --deposit $DEPOSIT --deadline "$DEADLINE")
  run_tx deposit_filling invoke "$STUDENT_IDENTITY" deposit --student "$STUDENT" --pod_id "$SOLO" --amount $DEPOSIT >/dev/null
  run_tx release invoke "$OPERATOR_IDENTITY" release --pod_id "$SOLO" >/dev/null

  log "Fee run: shared pod (open, deposit, cancel, refund)"
  SHARED=$(run_tx open_pod_shared invoke "$OPERATOR_IDENTITY" open_pod --operator "$OPERATOR" --room_id $FEE_ROOM_SHARED --capacity 4 --deposit $DEPOSIT --deadline "$DEADLINE")
  run_tx deposit invoke "$STUDENT_IDENTITY" deposit --student "$STUDENT" --pod_id "$SHARED" --amount $DEPOSIT >/dev/null
  run_tx cancel_pod invoke "$OPERATOR_IDENTITY" cancel_pod --pod_id "$SHARED" >/dev/null
  run_tx refund invoke "$STUDENT_IDENTITY" refund --student "$STUDENT" --pod_id "$SHARED" >/dev/null

  log "Read-only calls (simulated, no fee)"
  invoke "$STUDENT_IDENTITY" get_pod --pod_id "$SHARED" >&2
  invoke "$STUDENT_IDENTITY" get_seat --pod_id "$SHARED" --student "$STUDENT" >&2
fi

# ----------------------------------------------------------------------
log "Fetching charged fees from Horizon"
FEES="$WORK/fees.tsv"
: >"$FEES"
while IFS=$'\t' read -r label hash; do
  for _ in $(seq 1 20); do
    body=$(curl -sf "$HORIZON/transactions/$hash" || true)
    [[ -n "$body" ]] && break
    sleep 2
  done
  [[ -n "$body" ]] || { echo "Horizon has no record of $hash" >&2; exit 1; }
  printf '%s\t%s\t%s\t%s\n' "$label" "$hash" "$(jq -r .fee_charged <<<"$body")" "$(jq -r .ledger <<<"$body")" >>"$FEES"
done <"$TXLOG"

python3 - "$OUT" "$FEES" <<PY
import json, sys, datetime
out, fees = sys.argv[1], sys.argv[2]
rows = [line.rstrip("\n").split("\t") for line in open(fees) if line.strip()]
txs = [
    {"call": c, "txHash": h, "feeChargedStroops": int(f), "feeChargedXlm": f"{int(f) / 10_000_000:.7f}", "ledger": int(l)}
    for c, h, f, l in rows
]
json.dump({
    "network": "$NETWORK",
    "networkPassphrase": "Test SDF Network ; September 2015",
    "rpcUrl": "https://soroban-testnet.stellar.org",
    "contract": "DormEscrow",
    "contractId": "$CONTRACT_ID",
    "wasmHash": "$WASM_HASH",
    "admin": "$ADMIN",
    "token": {"asset": "native (XLM)", "contractId": "$TOKEN"},
    "depositPerSeatStroops": $DEPOSIT,
    "deployedAt": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "note": "Fees are what the network charged (fee_charged). Fee-run pods use room IDs $FEE_ROOM_SOLO and $FEE_ROOM_SHARED. get_pod and get_seat are read-only and free.",
    "transactions": txs,
}, open(out, "w"), indent=2)
open(out, "a").write("\n")
PY

log "Done. Contract $CONTRACT_ID"
printf '\n| Call | Fee (XLM) | Transaction |\n| --- | --- | --- |\n'
jq -r '.transactions[] | "| `\(.call)` | \(.feeChargedXlm) | [\(.txHash[0:10])…](https://stellar.expert/explorer/testnet/tx/\(.txHash)) |"' "$OUT"
echo "Saved $OUT" >&2
