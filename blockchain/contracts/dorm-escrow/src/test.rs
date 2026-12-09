#![cfg(test)]
extern crate std;

use super::*;
use soroban_sdk::{
    testutils::{Address as _, Events as _, Ledger as _, MockAuth, MockAuthInvoke},
    token::{StellarAssetClient, TokenClient},
    Address, Env, Event, IntoVal,
};

const DEPOSIT: i128 = 5_000_000; // 0.5 XLM in stroops
const START: u64 = 1_000_000;
const WEEK: u64 = 7 * 24 * 60 * 60;

fn err(e: Error) -> soroban_sdk::Error {
    soroban_sdk::Error::from_contract_error(e as u32)
}

struct Setup<'a> {
    env: Env,
    id: Address,
    client: DormEscrowClient<'a>,
    token: TokenClient<'a>,
    operator: Address,
    students: [Address; 5],
}

/// An initialized contract, a funded operator and five funded students.
fn setup<'a>() -> Setup<'a> {
    let env = Env::default();
    env.mock_all_auths();
    env.ledger().set_timestamp(START);

    let admin = Address::generate(&env);
    let operator = Address::generate(&env);
    let students = [
        Address::generate(&env),
        Address::generate(&env),
        Address::generate(&env),
        Address::generate(&env),
        Address::generate(&env),
    ];

    let sac = env.register_stellar_asset_contract_v2(admin.clone());
    let token = TokenClient::new(&env, &sac.address());
    let minter = StellarAssetClient::new(&env, &sac.address());
    for s in students.iter() {
        minter.mint(s, &(DEPOSIT * 10));
    }

    let id = env.register(DormEscrow, ());
    let client = DormEscrowClient::new(&env, &id);
    client.init(&admin, &sac.address());

    Setup { env, id, client, token, operator, students }
}

impl Setup<'_> {
    fn open(&self, capacity: u32) -> u64 {
        self.client.open_pod(&self.operator, &7, &capacity, &DEPOSIT, &(START + WEEK))
    }

    fn fill(&self, pod_id: u64, count: usize) {
        for s in self.students.iter().take(count) {
            self.client.deposit(s, &pod_id, &DEPOSIT);
        }
    }

    fn balance(&self, who: &Address) -> i128 {
        self.token.balance(who)
    }

    fn pass_deadline(&self) {
        self.env.ledger().set_timestamp(START + WEEK);
    }

    /// Only `signer` signs the next call to `function`; everything else is unsigned.
    fn sign_as(&self, signer: &Address, function: &str, args: soroban_sdk::Vec<soroban_sdk::Val>) {
        self.env.mock_auths(&[MockAuth {
            address: signer,
            invoke: &MockAuthInvoke { contract: &self.id, fn_name: function, args, sub_invokes: &[] },
        }]);
    }
}

// ----------------------------------------------------------------------
// init
// ----------------------------------------------------------------------

#[test]
fn init_twice_fails() {
    let s = setup();
    let other = Address::generate(&s.env);
    assert_eq!(s.client.try_init(&other, &s.token.address), Err(Ok(err(Error::AlreadyInitialized))));
}

#[test]
fn calls_before_init_fail() {
    let env = Env::default();
    env.mock_all_auths();
    let client = DormEscrowClient::new(&env, &env.register(DormEscrow, ()));
    let operator = Address::generate(&env);
    assert_eq!(
        client.try_open_pod(&operator, &1, &4, &DEPOSIT, &100),
        Err(Ok(err(Error::NotInitialized)))
    );
}

// ----------------------------------------------------------------------
// open_pod
// ----------------------------------------------------------------------

#[test]
fn open_pod_stores_pod_and_emits_event() {
    let s = setup();
    let pod_id = s.open(4);
    assert_eq!(pod_id, 1);
    assert_eq!(
        s.env.events().all(),
        std::vec![PodOpened {
            pod_id,
            room_id: 7,
            operator: s.operator.clone(),
            token: s.token.address.clone(),
            capacity: 4,
            deposit: DEPOSIT,
            deadline: START + WEEK,
        }
        .to_xdr(&s.env, &s.id)]
    );

    let pod = s.client.get_pod(&pod_id);
    assert_eq!(pod.operator, s.operator);
    assert_eq!(pod.status, PodStatus::Open);
    assert_eq!(pod.seats_taken, 0);
    assert_eq!(s.open(1), 2);
}

#[test]
fn open_pod_rejects_bad_arguments() {
    let s = setup();
    let op = &s.operator;
    let deadline = START + WEEK;
    assert_eq!(s.client.try_open_pod(op, &1, &0, &DEPOSIT, &deadline), Err(Ok(err(Error::InvalidCapacity))));
    assert_eq!(s.client.try_open_pod(op, &1, &5, &DEPOSIT, &deadline), Err(Ok(err(Error::InvalidCapacity))));
    assert_eq!(s.client.try_open_pod(op, &1, &4, &0, &deadline), Err(Ok(err(Error::InvalidDeposit))));
    assert_eq!(s.client.try_open_pod(op, &1, &4, &-1, &deadline), Err(Ok(err(Error::InvalidDeposit))));
    assert_eq!(s.client.try_open_pod(op, &1, &4, &DEPOSIT, &START), Err(Ok(err(Error::InvalidDeadline))));
}

#[test]
fn open_pod_needs_the_operator_signature() {
    let s = setup();
    let stranger = Address::generate(&s.env);
    let args = (s.operator.clone(), 7u32, 4u32, DEPOSIT, START + WEEK).into_val(&s.env);
    s.sign_as(&stranger, "open_pod", args);
    assert!(s.client.try_open_pod(&s.operator, &7, &4, &DEPOSIT, &(START + WEEK)).is_err());
}

// ----------------------------------------------------------------------
// deposit
// ----------------------------------------------------------------------

#[test]
fn deposit_moves_tokens_into_escrow_and_takes_a_seat() {
    let s = setup();
    let pod_id = s.open(4);
    let alice = &s.students[0];
    s.client.deposit(alice, &pod_id, &DEPOSIT);

    assert_eq!(s.balance(alice), DEPOSIT * 9);
    assert_eq!(s.balance(&s.id), DEPOSIT);
    assert_eq!(s.client.get_seat(&pod_id, alice), Seat { student: alice.clone(), amount: DEPOSIT, status: SeatStatus::Deposited });
    let pod = s.client.get_pod(&pod_id);
    assert_eq!(pod.seats_taken, 1);
    assert_eq!(pod.status, PodStatus::Open);
}

#[test]
fn deposit_emits_event() {
    let s = setup();
    let pod_id = s.open(4);
    let alice = &s.students[0];
    s.client.deposit(alice, &pod_id, &DEPOSIT);
    let expected = Deposited { pod_id, student: alice.clone(), amount: DEPOSIT, seats_taken: 1, capacity: 4 }.to_xdr(&s.env, &s.id);
    assert!(s.env.events().all().events().contains(&expected));
}

#[test]
fn last_deposit_marks_pod_full() {
    let s = setup();
    let pod_id = s.open(4);
    s.fill(pod_id, 4);
    let pod = s.client.get_pod(&pod_id);
    assert_eq!(pod.status, PodStatus::Full);
    assert_eq!(pod.seats_taken, 4);
    assert_eq!(s.balance(&s.id), DEPOSIT * 4);
}

#[test]
fn incorrect_amount_is_rejected() {
    let s = setup();
    let pod_id = s.open(4);
    let alice = &s.students[0];
    assert_eq!(s.client.try_deposit(alice, &pod_id, &(DEPOSIT - 1)), Err(Ok(err(Error::WrongAmount))));
    assert_eq!(s.client.try_deposit(alice, &pod_id, &(DEPOSIT + 1)), Err(Ok(err(Error::WrongAmount))));
    assert_eq!(s.balance(alice), DEPOSIT * 10);
}

#[test]
fn duplicate_deposit_is_rejected() {
    let s = setup();
    let pod_id = s.open(4);
    let alice = &s.students[0];
    s.client.deposit(alice, &pod_id, &DEPOSIT);
    assert_eq!(s.client.try_deposit(alice, &pod_id, &DEPOSIT), Err(Ok(err(Error::AlreadyDeposited))));
    assert_eq!(s.client.get_pod(&pod_id).seats_taken, 1);
}

#[test]
fn deposit_into_full_pod_is_rejected() {
    let s = setup();
    let pod_id = s.open(4);
    s.fill(pod_id, 4);
    assert_eq!(s.client.try_deposit(&s.students[4], &pod_id, &DEPOSIT), Err(Ok(err(Error::PodNotOpen))));
}

#[test]
fn deposit_after_deadline_is_rejected() {
    let s = setup();
    let pod_id = s.open(4);
    s.pass_deadline();
    assert_eq!(s.client.try_deposit(&s.students[0], &pod_id, &DEPOSIT), Err(Ok(err(Error::DeadlinePassed))));
}

#[test]
fn deposit_into_cancelled_or_released_pod_is_rejected() {
    let s = setup();
    let cancelled = s.open(4);
    s.client.cancel_pod(&cancelled);
    assert_eq!(s.client.try_deposit(&s.students[0], &cancelled, &DEPOSIT), Err(Ok(err(Error::PodNotOpen))));

    let released = s.open(1);
    s.fill(released, 1);
    s.client.release(&released);
    assert_eq!(s.client.try_deposit(&s.students[1], &released, &DEPOSIT), Err(Ok(err(Error::PodNotOpen))));
}

#[test]
fn deposit_into_unknown_pod_is_rejected() {
    let s = setup();
    assert_eq!(s.client.try_deposit(&s.students[0], &99, &DEPOSIT), Err(Ok(err(Error::PodNotFound))));
}

#[test]
fn deposit_needs_the_student_signature() {
    let s = setup();
    let pod_id = s.open(4);
    let alice = &s.students[0];
    let stranger = Address::generate(&s.env);
    s.sign_as(&stranger, "deposit", (alice.clone(), pod_id, DEPOSIT).into_val(&s.env));
    assert!(s.client.try_deposit(alice, &pod_id, &DEPOSIT).is_err());
    assert_eq!(s.balance(alice), DEPOSIT * 10);
}

// ----------------------------------------------------------------------
// release
// ----------------------------------------------------------------------

#[test]
fn full_shared_pod_releases_all_deposits_to_operator() {
    let s = setup();
    let pod_id = s.open(4);
    s.fill(pod_id, 4);
    s.client.release(&pod_id);
    // Events cover the most recent call only, so check them first.
    let expected = Released { pod_id, operator: s.operator.clone(), amount: DEPOSIT * 4, seats: 4 }.to_xdr(&s.env, &s.id);
    assert!(s.env.events().all().events().contains(&expected));

    assert_eq!(s.balance(&s.operator), DEPOSIT * 4);
    assert_eq!(s.balance(&s.id), 0);
    assert_eq!(s.client.get_pod(&pod_id).status, PodStatus::Released);
}

#[test]
fn solo_pod_releases_after_one_deposit() {
    let s = setup();
    let pod_id = s.open(1);
    s.fill(pod_id, 1);
    assert_eq!(s.client.get_pod(&pod_id).status, PodStatus::Full);
    s.client.release(&pod_id);
    assert_eq!(s.balance(&s.operator), DEPOSIT);
}

#[test]
fn full_pod_can_still_be_released_after_deadline() {
    let s = setup();
    let pod_id = s.open(4);
    s.fill(pod_id, 4);
    s.pass_deadline();
    assert_eq!(s.client.get_pod(&pod_id).status, PodStatus::Full);
    s.client.release(&pod_id);
    assert_eq!(s.balance(&s.operator), DEPOSIT * 4);
}

#[test]
fn release_before_full_is_rejected() {
    let s = setup();
    let pod_id = s.open(4);
    s.fill(pod_id, 3);
    assert_eq!(s.client.try_release(&pod_id), Err(Ok(err(Error::PodNotFull))));
    s.pass_deadline();
    assert_eq!(s.client.try_release(&pod_id), Err(Ok(err(Error::PodNotFull))));
    assert_eq!(s.balance(&s.operator), 0);
}

#[test]
fn release_twice_or_after_cancel_is_rejected() {
    let s = setup();
    let released = s.open(1);
    s.fill(released, 1);
    s.client.release(&released);
    assert_eq!(s.client.try_release(&released), Err(Ok(err(Error::PodClosed))));

    let cancelled = s.open(1);
    s.fill(cancelled, 1);
    s.client.cancel_pod(&cancelled);
    assert_eq!(s.client.try_release(&cancelled), Err(Ok(err(Error::PodClosed))));
}

#[test]
fn release_needs_the_operator_signature() {
    let s = setup();
    let pod_id = s.open(1);
    let alice = s.students[0].clone();
    s.fill(pod_id, 1);
    s.sign_as(&alice, "release", (pod_id,).into_val(&s.env));
    assert!(s.client.try_release(&pod_id).is_err());
    assert_eq!(s.balance(&s.id), DEPOSIT);
}

// ----------------------------------------------------------------------
// cancel_pod and refund
// ----------------------------------------------------------------------

#[test]
fn cancellation_lets_every_depositor_refund() {
    let s = setup();
    let pod_id = s.open(4);
    s.fill(pod_id, 3);
    s.client.cancel_pod(&pod_id);
    assert!(s.env.events().all().events().contains(&PodCancelled { pod_id, seats_taken: 3 }.to_xdr(&s.env, &s.id)));
    assert_eq!(s.client.get_pod(&pod_id).status, PodStatus::Cancelled);

    for student in s.students.iter().take(3) {
        s.client.refund(student, &pod_id);
        assert_eq!(s.balance(student), DEPOSIT * 10);
        assert_eq!(s.client.get_seat(&pod_id, student).status, SeatStatus::Refunded);
    }
    assert_eq!(s.balance(&s.id), 0);
    assert_eq!(s.client.get_pod(&pod_id).seats_refunded, 3);
}

#[test]
fn full_pod_can_be_cancelled_and_refunded() {
    let s = setup();
    let pod_id = s.open(4);
    s.fill(pod_id, 4);
    s.client.cancel_pod(&pod_id);
    s.client.refund(&s.students[0], &pod_id);
    assert_eq!(s.balance(&s.students[0]), DEPOSIT * 10);
}

#[test]
fn deadline_expiry_lets_depositors_refund() {
    let s = setup();
    let pod_id = s.open(4);
    s.fill(pod_id, 2);
    s.pass_deadline();
    assert_eq!(s.client.get_pod(&pod_id).status, PodStatus::Expired);

    let alice = &s.students[0];
    s.client.refund(alice, &pod_id);
    let expected = Refunded { pod_id, student: alice.clone(), amount: DEPOSIT }.to_xdr(&s.env, &s.id);
    assert!(s.env.events().all().events().contains(&expected));
    assert_eq!(s.balance(alice), DEPOSIT * 10);
}

#[test]
fn refund_returns_only_the_callers_deposit() {
    let s = setup();
    let pod_id = s.open(4);
    s.fill(pod_id, 2);
    s.client.cancel_pod(&pod_id);

    s.client.refund(&s.students[0], &pod_id);
    assert_eq!(s.balance(&s.id), DEPOSIT);
    assert_eq!(s.client.get_seat(&pod_id, &s.students[1]).status, SeatStatus::Deposited);
    assert_eq!(s.client.try_refund(&s.students[2], &pod_id), Err(Ok(err(Error::SeatNotFound))));
}

#[test]
fn refund_before_eligibility_is_rejected() {
    let s = setup();
    let open = s.open(4);
    s.fill(open, 1);
    assert_eq!(s.client.try_refund(&s.students[0], &open), Err(Ok(err(Error::RefundNotAllowed))));

    let full = s.open(1);
    s.fill(full, 1);
    assert_eq!(s.client.try_refund(&s.students[0], &full), Err(Ok(err(Error::RefundNotAllowed))));

    s.client.release(&full);
    assert_eq!(s.client.try_refund(&s.students[0], &full), Err(Ok(err(Error::RefundNotAllowed))));
}

#[test]
fn refund_twice_is_rejected() {
    let s = setup();
    let pod_id = s.open(4);
    s.fill(pod_id, 1);
    s.client.cancel_pod(&pod_id);
    s.client.refund(&s.students[0], &pod_id);
    assert_eq!(s.client.try_refund(&s.students[0], &pod_id), Err(Ok(err(Error::AlreadyRefunded))));
}

#[test]
fn refund_needs_the_depositor_signature() {
    let s = setup();
    let pod_id = s.open(4);
    let alice = s.students[0].clone();
    let bob = s.students[1].clone();
    s.fill(pod_id, 1);
    s.client.cancel_pod(&pod_id);
    s.sign_as(&bob, "refund", (alice.clone(), pod_id).into_val(&s.env));
    assert!(s.client.try_refund(&alice, &pod_id).is_err());
    assert_eq!(s.balance(&s.id), DEPOSIT);
}

#[test]
fn cancel_released_or_cancelled_pod_is_rejected() {
    let s = setup();
    let pod_id = s.open(1);
    s.fill(pod_id, 1);
    s.client.release(&pod_id);
    assert_eq!(s.client.try_cancel_pod(&pod_id), Err(Ok(err(Error::PodClosed))));

    let other = s.open(4);
    s.client.cancel_pod(&other);
    assert_eq!(s.client.try_cancel_pod(&other), Err(Ok(err(Error::PodClosed))));
}

#[test]
fn cancel_needs_the_operator_signature() {
    let s = setup();
    let pod_id = s.open(4);
    let alice = s.students[0].clone();
    s.sign_as(&alice, "cancel_pod", (pod_id,).into_val(&s.env));
    assert!(s.client.try_cancel_pod(&pod_id).is_err());
}

#[test]
fn unknown_pod_and_seat_reads_fail() {
    let s = setup();
    assert_eq!(s.client.try_get_pod(&42), Err(Ok(err(Error::PodNotFound))));
    let pod_id = s.open(4);
    assert_eq!(s.client.try_get_seat(&pod_id, &s.students[0]), Err(Ok(err(Error::SeatNotFound))));
}
