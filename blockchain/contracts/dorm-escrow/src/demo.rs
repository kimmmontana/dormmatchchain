//! A narrated walk-through of DormEscrow against the compiled WASM, with
//! balances, events and rejected calls. Real fees are measured on testnet by
//! `scripts/deploy-dorm-escrow.sh`.
//!
//! Run it from `blockchain/` (build the WASM first):
//!   stellar contract build --package dorm-escrow
//!   cargo test -p dorm-escrow demo -- --ignored --nocapture
#![cfg(test)]
extern crate std;

use super::*;
use soroban_sdk::{
    testutils::{Address as _, Events as _, Ledger as _, MockAuth, MockAuthInvoke},
    token::{StellarAssetClient, TokenClient},
    testutils::EnvTestConfig,
    xdr::{ContractEventBody, ScVal},
    Address, Env, IntoVal,
};
use std::{format, println, string::String, vec::Vec as StdVec};

const XLM: i128 = 10_000_000;
const DEPOSIT: i128 = XLM / 2;
const NOW: u64 = 1_765_324_800; // 2025-12-10 00:00 UTC
const WEEK: u64 = 7 * 24 * 60 * 60;

const ERRORS: [&str; 15] = [
    "AlreadyInitialized", "NotInitialized", "InvalidCapacity", "InvalidDeposit", "InvalidDeadline",
    "PodNotFound", "PodNotOpen", "DeadlinePassed", "AlreadyDeposited", "WrongAmount", "PodNotFull",
    "PodClosed", "SeatNotFound", "RefundNotAllowed", "AlreadyRefunded",
];

fn xlm(stroops: i128) -> String {
    let s = format!("{:.7}", stroops as f64 / XLM as f64);
    let s = s.trim_end_matches('0').trim_end_matches('.');
    format!("{s} XLM")
}

struct Demo<'a> {
    env: Env,
    id: Address,
    escrow: DormEscrowClient<'a>,
    token: TokenClient<'a>,
    people: StdVec<(&'static str, Address)>,
}

impl<'a> Demo<'a> {
    fn who(&self, name: &str) -> Address {
        self.people.iter().find(|(n, _)| *n == name).unwrap().1.clone()
    }

    /// Print the events of the last call. Must run straight after the call:
    /// any other invocation replaces them.
    fn done(&self) {
        let mut names = StdVec::new();
        for e in self.env.events().all().events() {
            let ContractEventBody::V0(body) = &e.body;
            if let Some(ScVal::Symbol(s)) = body.topics.first() {
                names.push(String::from_utf8_lossy(s.as_slice()).into_owned());
            }
        }
        let events = if names.is_empty() { String::from("none") } else { names.join(", ") };
        println!("      ✅ ok   events: {events}");
    }

    fn rejected<T, E: core::fmt::Debug>(&self, what: &str, r: Result<T, Result<soroban_sdk::Error, E>>) {
        let reason = match r {
            Ok(_) => panic!("{what} should have failed"),
            Err(Ok(e)) if e.is_type(soroban_sdk::xdr::ScErrorType::Contract) => {
                ERRORS[(e.get_code() - 1) as usize].into()
            }
            Err(_) => String::from("missing signature (auth failed)"),
        };
        println!("   ❌ {what}\n      rejected: {reason}");
    }

    fn pod(&self, pod_id: u64) {
        let p = self.escrow.get_pod(&pod_id);
        println!(
            "      pod #{pod_id}: {:?}, {}/{} seats, {} refunded, escrow holds {}",
            p.status, p.seats_taken, p.capacity, p.seats_refunded, xlm(self.token.balance(&self.id))
        );
    }

    fn balances(&self, names: &[&str]) {
        let line: StdVec<String> = names.iter().map(|n| format!("{n} {}", xlm(self.token.balance(&self.who(n))))).collect();
        println!("      balances: {}", line.join(" · "));
    }

    fn deposit(&self, name: &str, pod_id: u64) {
        println!("   {name} deposits {} into pod #{pod_id}", xlm(DEPOSIT));
        self.escrow.deposit(&self.who(name), &pod_id, &DEPOSIT);
        self.done();
    }

    fn refund(&self, name: &str, pod_id: u64) {
        println!("   {name} refunds their seat in pod #{pod_id}");
        self.escrow.refund(&self.who(name), &pod_id);
        self.done();
    }

    fn open(&self, room: u32, capacity: u32, label: &str) -> u64 {
        let op = self.who("Operator");
        println!("   Operator opens a {label} pod for room {room}: {capacity} seat(s), {} each, deadline in 7 days", xlm(DEPOSIT));
        let pod_id = self.escrow.open_pod(&op, &room, &capacity, &DEPOSIT, &(self.env.ledger().timestamp() + WEEK));
        self.done();
        pod_id
    }

    /// Only `signer` signs the next call to `function`.
    fn sign_only(&self, signer: &str, function: &str, args: soroban_sdk::Vec<soroban_sdk::Val>) {
        let signer = self.who(signer);
        self.env.mock_auths(&[MockAuth {
            address: &signer,
            invoke: &MockAuthInvoke { contract: &self.id, fn_name: function, args, sub_invokes: &[] },
        }]);
    }
}

fn scene(title: &str) {
    println!("\n━━ {title} ━━");
}

#[test]
#[ignore = "narrated demo; run with --ignored --nocapture after building the WASM"]
fn demo() {
    let wasm_path = concat!(env!("CARGO_MANIFEST_DIR"), "/../../target/wasm32v1-none/release/dorm_escrow.wasm");
    let wasm = std::fs::read(wasm_path).expect("build the WASM first: stellar contract build --package dorm-escrow");

    let env = Env::new_with_config(EnvTestConfig { capture_snapshot_at_drop: false });
    env.mock_all_auths();
    env.ledger().set_timestamp(NOW);

    let issuer = Address::generate(&env);
    let sac = env.register_stellar_asset_contract_v2(issuer);
    let minter = StellarAssetClient::new(&env, &sac.address());
    let id = env.register(wasm.as_slice(), ());

    let mut people = StdVec::new();
    for name in ["Admin", "Operator", "Ana", "Ben", "Cara", "Dan", "Eli"] {
        let a = Address::generate(&env);
        if !matches!(name, "Admin" | "Operator") {
            minter.mint(&a, &(10 * XLM));
        }
        people.push((name, a));
    }
    let d = Demo {
        escrow: DormEscrowClient::new(&env, &id),
        token: TokenClient::new(&env, &sac.address()),
        env: env.clone(),
        id,
        people,
    };
    let students = ["Ana", "Ben", "Cara", "Dan", "Eli"];

    println!("\nDormEscrow demo: compiled WASM ({} bytes), token = test XLM Stellar Asset Contract", wasm.len());
    println!("Each student starts with 10 XLM. Deposit per seat: {}.", xlm(DEPOSIT));

    // ------------------------------------------------------------------
    scene("1. Setup");
    println!("   Admin calls init(admin, token)");
    d.escrow.init(&d.who("Admin"), &d.token.address);
    d.done();
    d.rejected("Admin calls init again", d.escrow.try_init(&d.who("Admin"), &d.token.address));

    // ------------------------------------------------------------------
    scene("2. Shared room fills to 4/4 and is released");
    let shared = d.open(101, 4, "shared");
    for s in ["Ana", "Ben", "Cara"] {
        d.deposit(s, shared);
    }
    d.pod(shared);
    d.rejected("Ben deposits again", d.escrow.try_deposit(&d.who("Ben"), &shared, &DEPOSIT));
    d.rejected("Eli sends 0.4 XLM instead of 0.5", d.escrow.try_deposit(&d.who("Eli"), &shared, &(DEPOSIT - XLM / 10)));
    d.rejected("Operator releases at 3/4", d.escrow.try_release(&shared));
    d.deposit("Dan", shared);
    d.pod(shared);
    d.rejected("Eli deposits into the full pod", d.escrow.try_deposit(&d.who("Eli"), &shared, &DEPOSIT));
    d.sign_only("Ana", "release", (shared,).into_val(&d.env));
    d.rejected("Ana tries to release the pod herself", d.escrow.try_release(&shared));
    d.env.mock_all_auths();
    println!("   Operator releases pod #{shared}");
    d.escrow.release(&shared);
    d.done();
    d.pod(shared);
    d.balances(&["Operator", "Ana", "Dan"]);
    d.rejected("Operator releases again", d.escrow.try_release(&shared));
    d.rejected("Ana asks for a refund after release", d.escrow.try_refund(&d.who("Ana"), &shared));

    // ------------------------------------------------------------------
    scene("3. Solo room: one deposit, then release");
    let solo = d.open(102, 1, "solo");
    d.deposit("Eli", solo);
    d.pod(solo);
    println!("   Operator releases pod #{solo}");
    d.escrow.release(&solo);
    d.done();
    d.balances(&["Operator", "Eli"]);

    // ------------------------------------------------------------------
    scene("4. Shared room misses its deadline: refunds");
    let late = d.open(103, 4, "shared");
    d.deposit("Ana", late);
    d.deposit("Ben", late);
    d.rejected("Ana asks for a refund before the deadline", d.escrow.try_refund(&d.who("Ana"), &late));
    println!("   ⏩ 7 days pass");
    d.env.ledger().set_timestamp(NOW + WEEK);
    d.pod(late);
    d.rejected("Cara deposits after the deadline", d.escrow.try_deposit(&d.who("Cara"), &late, &DEPOSIT));
    d.rejected("Operator releases the expired pod", d.escrow.try_release(&late));
    d.refund("Ana", late);
    d.refund("Ben", late);
    d.rejected("Ben refunds a second time", d.escrow.try_refund(&d.who("Ben"), &late));
    d.pod(late);
    d.balances(&["Ana", "Ben"]);

    // ------------------------------------------------------------------
    scene("5. Operator cancels a pod: refunds");
    let cancelled = d.open(104, 4, "shared");
    d.deposit("Cara", cancelled);
    d.sign_only("Eli", "cancel_pod", (cancelled,).into_val(&d.env));
    d.rejected("Eli tries to cancel the pod", d.escrow.try_cancel_pod(&cancelled));
    d.env.mock_all_auths();
    println!("   Operator cancels pod #{cancelled}");
    d.escrow.cancel_pod(&cancelled);
    d.done();
    d.rejected("Dan (no seat) asks for a refund", d.escrow.try_refund(&d.who("Dan"), &cancelled));
    d.sign_only("Dan", "refund", (d.who("Cara"), cancelled).into_val(&d.env));
    d.rejected("Dan tries to claim Cara's refund", d.escrow.try_refund(&d.who("Cara"), &cancelled));
    d.env.mock_all_auths();
    d.refund("Cara", cancelled);
    d.pod(cancelled);
    let seat = d.escrow.get_seat(&cancelled, &d.who("Cara"));
    println!("      get_seat(#{cancelled}, Cara): {} {:?}", xlm(seat.amount), seat.status);

    // ------------------------------------------------------------------
    scene("Final balances");
    d.balances(&["Operator"]);
    d.balances(&students);
    println!("      escrow holds {}", xlm(d.token.balance(&d.id)));
    assert_eq!(d.token.balance(&d.id), 0);
    assert_eq!(d.token.balance(&d.who("Operator")), 5 * DEPOSIT);
    println!("      ✔ Operator got exactly 5 seats (4 shared + 1 solo); every refunded student is whole; escrow is empty.");

    println!("\nReal per-call fees are measured on testnet by scripts/deploy-dorm-escrow.sh.\n");
}
