#!/usr/bin/env bash
# Live, guided demo of the deployed DormEscrow contract on Stellar testnet.
# Every accepted step is a real transaction with a StellarExpert link.
# Rejected steps fail in simulation, so nothing is sent and no fee is paid.
#
# Usage:
#   blockchain/scripts/demo-dorm-escrow.sh            # pauses before each step
#   DEMO_AUTO=1 blockchain/scripts/demo-dorm-escrow.sh  # no pauses (rehearsal)
#   SCENES="1 3" blockchain/scripts/demo-dorm-escrow.sh # only some scenes
#
# Demo wallets (demo-operator, demo-ana, demo-ben, demo-cara, demo-dan) are
# created and funded with Friendbot the first time. Secret keys stay in the
# Stellar CLI key store; only public keys are printed.
set -uo pipefail

NETWORK=testnet
DEPOSIT=10000000                 # 1 XLM per seat
DEADLINE_SECONDS=${DEADLINE_SECONDS:-60}
SCENES=${SCENES:-"1 2 3"}
AUTO=${DEMO_AUTO:-0}
EXPERT=https://stellar.expert/explorer/testnet

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONTRACT=$(jq -r .contractId "$DIR/deployments/dorm-escrow-testnet.json")
TOKEN=$(jq -r .token.contractId "$DIR/deployments/dorm-escrow-testnet.json")
ERRORS=(_ AlreadyInitialized NotInitialized InvalidCapacity InvalidDeposit InvalidDeadline PodNotFound PodNotOpen
  DeadlinePassed AlreadyDeposited WrongAmount PodNotFull PodClosed SeatNotFound RefundNotAllowed AlreadyRefunded)

B=$'\e[1m'; D=$'\e[2m'; G=$'\e[32m'; R=$'\e[31m'; C=$'\e[36m'; Y=$'\e[33m'; N=$'\e[0m'
TX_LIST=()

pause() { [[ "$AUTO" == "1" ]] && return; read -rp "${D}   ▶ press Enter${N}" _; }
scene() { printf '\n%s━━ %s ━━%s\n' "$B" "$1" "$N"; }
say() { printf '\n%s%s%s\n' "$B" "$1" "$N"; }
xlm() { awk -v s="$1" 'BEGIN { v = s / 10000000; s = sprintf("%.7f", v); sub(/0+$/, "", s); sub(/\.$/, "", s); print s " XLM" }'; }

wallet() {
  if ! stellar keys address "$1" >/dev/null 2>&1; then
    stellar keys generate "$1" --network "$NETWORK" --fund >/dev/null 2>&1
  fi
  stellar keys address "$1"
}

# call <who-identity> <label> <function> [args...]  — expects success
call() {
  local who=$1 label=$2; shift 2
  local out err; err=$(mktemp)
  printf '   %s%s%s calls %s%s%s\n' "$C" "$label" "$N" "$B" "$*" "$N"
  if out=$(stellar contract invoke --id "$CONTRACT" --source "$who" --network "$NETWORK" -- "$@" 2>"$err"); then
    local hash; hash=$(grep -oE '(Signing transaction:|Transaction hash is) *[0-9a-f]{64}' "$err" | grep -oE '[0-9a-f]{64}' | tail -1)
    if [[ -n "${out//\"/}" ]]; then printf '   %s✓ accepted%s  returned %s\n' "$G" "$N" "${out//\"/}"; else printf '   %s✓ accepted%s\n' "$G" "$N"; fi
    if [[ -n "$hash" ]]; then
      printf '     %s%s/tx/%s%s\n' "$D" "$EXPERT" "$hash" "$N"
      TX_LIST+=("$1 $hash")
    fi
    RESULT=${out//\"/}
  else
    cat "$err" >&2; rm -f "$err"; echo "${R}Unexpected failure. Stopping.${N}"; exit 1
  fi
  rm -f "$err"
}

# deny <who-identity> <label> <function> [args...]  — expects a contract error
# Simulation only (--send=no): a rejected call is never sent and costs nothing.
deny() {
  local who=$1 label=$2; shift 2
  printf '   %s%s%s tries %s%s%s\n' "$C" "$label" "$N" "$B" "$*" "$N"
  reject "$who" "$@"
}

# deny_auth <who-identity> <label> <whose signature is needed> <function> [args...]
# Builds the call, signs it only with the caller's own key and sends it. The
# network refuses it for the missing signature, and the failed attempt is
# visible on StellarExpert. (A plain `contract invoke` would let the CLI sign
# with any other demo key stored on this machine, so it can't show this.)
deny_auth() {
  local who=$1 label=$2 needs=$3; shift 3
  printf '   %s%s%s tries %s%s%s\n' "$C" "$label" "$N" "$B" "$*" "$N"
  local xdr out hash
  xdr=$(stellar contract invoke --id "$CONTRACT" --source "$who" --network "$NETWORK" --build-only -- "$@" 2>/dev/null \
    | stellar tx simulate --network "$NETWORK" --source-account "$who" 2>/dev/null \
    | stellar tx sign --sign-with-key "$who" --network "$NETWORK" 2>/dev/null)
  if [[ -z "$xdr" ]]; then echo "   ${R}Could not build the transaction. Stopping.${N}"; exit 1; fi
  if out=$(stellar tx send --network "$NETWORK" <<<"$xdr" 2>&1); then
    echo "   ${R}Expected a rejection but the network accepted it. Stopping.${N}"; exit 1
  fi
  if ! grep -q 'failed account authentication' <<<"$out"; then
    echo "$out" >&2; echo "   ${R}Unexpected error. Stopping.${N}"; exit 1
  fi
  hash=$(grep -oE 'Transaction hash is [0-9a-f]{64}' <<<"$out" | grep -oE '[0-9a-f]{64}')
  printf '   %s✗ refused by the network: missing %s signature%s  %s(failed attempt is on the ledger)%s\n' "$R" "$needs" "$N" "$D" "$N"
  printf '     %s%s/tx/%s%s\n' "$D" "$EXPERT" "$hash" "$N"
  TX_LIST+=("refused:$1 $hash")
}

reject() {
  local who=$1; shift
  local err; err=$(mktemp)
  if stellar contract invoke --id "$CONTRACT" --source "$who" --network "$NETWORK" --send=no -- "$@" >/dev/null 2>"$err"; then
    rm -f "$err"; echo "   ${R}Expected a rejection but the call was allowed. Stopping.${N}"; exit 1
  fi
  local code reason
  code=$(grep -oE 'Error\(Contract, #[0-9]+\)' "$err" | head -1 | grep -oE '#[0-9]+' | tr -d '#' || true)
  if [[ -n "$code" ]]; then
    reason=${ERRORS[$code]}
  else
    cat "$err" >&2; rm -f "$err"; echo "   ${R}Unexpected error. Stopping.${N}"; exit 1
  fi
  printf '   %s✗ rejected by the contract: %s%s  %s(caught in simulation: nothing sent, no fee)%s\n' "$R" "$reason" "$N" "$D" "$N"
  rm -f "$err"
}

pod() {
  local j; j=$(stellar contract invoke --id "$CONTRACT" --source demo-operator --network "$NETWORK" -- get_pod --pod_id "$1" 2>/dev/null)
  local status taken refunded held
  status=$(jq -r .status <<<"$j"); taken=$(jq -r .seats_taken <<<"$j"); refunded=$(jq -r .seats_refunded <<<"$j")
  held=$(( (taken - refunded) * $(jq -r .deposit <<<"$j") )); [[ "$status" == "Released" ]] && held=0
  printf '   %spod #%s: %s, %s/%s seats paid, %s refunded · holding %s in escrow%s\n' "$Y" "$1" \
    "$status" "$taken" "$(jq -r .capacity <<<"$j")" "$refunded" "$(xlm "$held")" "$N"
}

balance_of() { stellar contract invoke --id "$TOKEN" --source demo-operator --network "$NETWORK" -- balance --id "$1" 2>/dev/null | tr -d '"'; }

# ----------------------------------------------------------------------
clear 2>/dev/null || true
printf '%sDormMatch · DormEscrow live demo on Stellar testnet%s\n' "$B" "$N"
printf 'Contract %s\n%s%s/contract/%s%s\n' "$CONTRACT" "$D" "$EXPERT" "$CONTRACT" "$N"
printf '\nPreparing demo wallets (Friendbot funds new ones)...\n'
OP=$(wallet demo-operator); ANA=$(wallet demo-ana); BEN=$(wallet demo-ben); CARA=$(wallet demo-cara); DAN=$(wallet demo-dan)
printf '   Operator %s\n   Ana      %s\n   Ben      %s\n   Cara     %s\n   Dan      %s\n' "$OP" "$ANA" "$BEN" "$CARA" "$DAN"
printf '   Seat deposit: %s\n' "$(xlm $DEPOSIT)"
pause

if [[ " $SCENES " == *" 1 "* ]]; then
  scene "Scene 1 · A shared room fills up and the operator gets paid"
  say "The operator opens a pod: room 101, 4 seats, 1 XLM each, 7-day deadline."
  pause
  call demo-operator Operator open_pod --operator "$OP" --room_id 101 --capacity 4 --deposit $DEPOSIT --deadline $(( $(date +%s) + 7*24*3600 ))
  P1=$RESULT; pod "$P1"

  say "Ana tries to pay the wrong amount. The contract only accepts the exact price."
  pause
  deny demo-ana Ana deposit --student "$ANA" --pod_id "$P1" --amount 5000000

  say "Ana, Ben and Cara each pay 1 XLM. The money goes into the contract, not to the operator."
  pause
  call demo-ana Ana deposit --student "$ANA" --pod_id "$P1" --amount $DEPOSIT
  call demo-ben Ben deposit --student "$BEN" --pod_id "$P1" --amount $DEPOSIT
  call demo-cara Cara deposit --student "$CARA" --pod_id "$P1" --amount $DEPOSIT
  pod "$P1"

  say "The operator tries to collect at 3 of 4. Not allowed until the room is full."
  pause
  deny demo-operator Operator release --pod_id "$P1"

  say "Dan takes the last seat. The pod becomes Full."
  pause
  call demo-dan Dan deposit --student "$DAN" --pod_id "$P1" --amount $DEPOSIT
  pod "$P1"

  say "Ana tries to release the money herself. Only the operator's wallet can."
  pause
  deny_auth demo-ana Ana "the operator's wallet" release --pod_id "$P1"

  say "The operator releases the full pod and receives all 4 deposits in one transaction."
  pause
  before=$(balance_of "$OP")
  call demo-operator Operator release --pod_id "$P1"
  after=$(balance_of "$OP")
  pod "$P1"
  printf '   %soperator received %s (net of the network fee)%s\n' "$G" "$(xlm $((after - before)))" "$N"

  say "Ana asks for a refund after the release. A released pod is final."
  pause
  deny demo-ana Ana refund --student "$ANA" --pod_id "$P1"
fi

if [[ " $SCENES " == *" 2 "* ]]; then
  scene "Scene 2 · The room does not fill before its deadline: students get refunds"
  say "The operator opens a pod with a short ${DEADLINE_SECONDS}-second deadline, just for this demo."
  pause
  call demo-operator Operator open_pod --operator "$OP" --room_id 102 --capacity 4 --deposit $DEPOSIT --deadline $(( $(date +%s) + DEADLINE_SECONDS ))
  P2=$RESULT
  call demo-ana Ana deposit --student "$ANA" --pod_id "$P2" --amount $DEPOSIT
  call demo-ben Ben deposit --student "$BEN" --pod_id "$P2" --amount $DEPOSIT
  pod "$P2"

  say "Ana wants her money back before the deadline. Not yet: other students are counting on the pod."
  pause
  deny demo-ana Ana refund --student "$ANA" --pod_id "$P2"

  say "Waiting for the deadline to pass on the ledger..."
  deadline=$(stellar contract invoke --id "$CONTRACT" --source demo-operator --network "$NETWORK" -- get_pod --pod_id "$P2" 2>/dev/null | jq -r .deadline)
  while (( $(date +%s) < deadline + 10 )); do
    printf '\r   %s%3ss left%s ' "$D" $(( deadline + 10 - $(date +%s) )) "$N"; sleep 1
  done
  printf '\r                \n'
  pod "$P2"

  say "Cara tries to join after the deadline. Too late."
  pause
  deny demo-cara Cara deposit --student "$CARA" --pod_id "$P2" --amount $DEPOSIT

  say "Ana and Ben each take their own deposit back."
  pause
  call demo-ana Ana refund --student "$ANA" --pod_id "$P2"
  call demo-ben Ben refund --student "$BEN" --pod_id "$P2"
  pod "$P2"
fi

if [[ " $SCENES " == *" 3 "* ]]; then
  scene "Scene 3 · The operator cancels: students get refunds"
  pause
  call demo-operator Operator open_pod --operator "$OP" --room_id 103 --capacity 4 --deposit $DEPOSIT --deadline $(( $(date +%s) + 7*24*3600 ))
  P3=$RESULT
  call demo-cara Cara deposit --student "$CARA" --pod_id "$P3" --amount $DEPOSIT
  pod "$P3"

  say "Dan (who has no seat) tries to cancel the pod. Only the operator can."
  pause
  deny_auth demo-dan Dan "the operator's wallet" cancel_pod --pod_id "$P3"

  say "The operator takes the room off the market."
  pause
  call demo-operator Operator cancel_pod --pod_id "$P3"

  say "Dan tries to claim Cara's refund. Refunds only go to the wallet that paid."
  pause
  deny_auth demo-dan Dan "Cara's wallet" refund --student "$CARA" --pod_id "$P3"

  say "Cara takes her deposit back."
  pause
  call demo-cara Cara refund --student "$CARA" --pod_id "$P3"
  pod "$P3"
fi

scene "Done"
printf 'Every accepted step above is a real Stellar testnet transaction:\n'
for t in "${TX_LIST[@]}"; do printf '   %-18s %s/tx/%s\n' "${t%% *}" "$EXPERT" "${t##* }"; done
printf '\nFull contract history: %s/contract/%s\n\n' "$EXPERT" "$CONTRACT"
