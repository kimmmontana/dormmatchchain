//! DormEscrow: group deposits for a dorm room on Stellar (Soroban).
//!
//! A pod is one round of filling a room. The rules are small and fixed:
//! 1. The operator opens a pod with a capacity (1 for Solo, up to 4 for
//!    Shared), a deposit amount and a deadline.
//! 2. Each student deposits the exact amount for one seat before the
//!    deadline. The deposit that takes the last seat marks the pod Full.
//! 3. The operator releases a Full pod: every deposit goes to the operator.
//! 4. If the deadline passes before the pod is full (Expired), or the operator
//!    cancels it, each student refunds their own deposit.
//!
//! Nobody else can move a deposit. The admin set by `init` has no powers
//! after initialization; there is no override, upgrade or batch operation.
//! Deposits are held in the Stellar Asset Contract token set by `init`
//! (native XLM on testnet).
#![no_std]

use soroban_sdk::{contract, contracterror, contractevent, contractimpl, contracttype, panic_with_error, token, Address, Env};

const DAY_IN_LEDGERS: u32 = 17_280;
const TTL_THRESHOLD: u32 = 30 * DAY_IN_LEDGERS;
const TTL_EXTEND_TO: u32 = 120 * DAY_IN_LEDGERS;
const MAX_CAPACITY: u32 = 4;

#[contracttype]
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum PodStatus {
    /// Taking deposits until the deadline.
    Open,
    /// Every seat is paid; waiting for the operator to release.
    Full,
    /// Deposits paid out to the operator. Final.
    Released,
    /// Cancelled by the operator; depositors can refund. Final.
    Cancelled,
    /// The deadline passed while Open; depositors can refund. Never stored:
    /// `get_pod` reports it for an Open pod whose deadline has passed.
    Expired,
}

#[contracttype]
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum SeatStatus {
    Deposited,
    Refunded,
}

#[contracttype]
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Pod {
    /// The room's ID in the DormMatch database.
    pub room_id: u32,
    pub operator: Address,
    pub token: Address,
    pub capacity: u32,
    /// Exact deposit per seat, in the token's smallest unit (stroops for XLM).
    pub deposit: i128,
    /// Unix timestamp (seconds). Deposits are accepted strictly before it.
    pub deadline: u64,
    pub status: PodStatus,
    pub seats_taken: u32,
    pub seats_refunded: u32,
}

#[contracttype]
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Seat {
    pub student: Address,
    pub amount: i128,
    pub status: SeatStatus,
}

#[contracttype]
#[derive(Clone)]
enum DataKey {
    Admin,
    Token,
    PodCount,
    Pod(u64),
    Seat(u64, Address),
}

#[contracterror]
#[derive(Clone, Copy, Debug, Eq, PartialEq, PartialOrd, Ord)]
#[repr(u32)]
pub enum Error {
    AlreadyInitialized = 1,
    NotInitialized = 2,
    InvalidCapacity = 3,
    InvalidDeposit = 4,
    InvalidDeadline = 5,
    PodNotFound = 6,
    PodNotOpen = 7,
    DeadlinePassed = 8,
    AlreadyDeposited = 9,
    WrongAmount = 10,
    PodNotFull = 11,
    PodClosed = 12,
    SeatNotFound = 13,
    RefundNotAllowed = 14,
    AlreadyRefunded = 15,
}

#[contractevent]
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct PodOpened {
    #[topic]
    pub pod_id: u64,
    #[topic]
    pub room_id: u32,
    pub operator: Address,
    pub token: Address,
    pub capacity: u32,
    pub deposit: i128,
    pub deadline: u64,
}

#[contractevent]
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Deposited {
    #[topic]
    pub pod_id: u64,
    #[topic]
    pub student: Address,
    pub amount: i128,
    pub seats_taken: u32,
    pub capacity: u32,
}

#[contractevent]
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Released {
    #[topic]
    pub pod_id: u64,
    pub operator: Address,
    pub amount: i128,
    pub seats: u32,
}

#[contractevent]
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct PodCancelled {
    #[topic]
    pub pod_id: u64,
    pub seats_taken: u32,
}

#[contractevent]
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Refunded {
    #[topic]
    pub pod_id: u64,
    #[topic]
    pub student: Address,
    pub amount: i128,
}

#[contract]
pub struct DormEscrow;

#[contractimpl]
impl DormEscrow {
    /// One-time setup. `token` is the Stellar Asset Contract that holds
    /// deposits. The admin is recorded but has no powers afterwards.
    pub fn init(env: Env, admin: Address, token: Address) {
        let s = env.storage().instance();
        if s.has(&DataKey::Token) {
            panic_with_error!(&env, Error::AlreadyInitialized);
        }
        admin.require_auth();
        s.set(&DataKey::Admin, &admin);
        s.set(&DataKey::Token, &token);
        s.set(&DataKey::PodCount, &0u64);
        bump_instance(&env);
    }

    /// The operator opens a pod for a room and receives its ID.
    pub fn open_pod(env: Env, operator: Address, room_id: u32, capacity: u32, deposit: i128, deadline: u64) -> u64 {
        let token = load_token(&env);
        operator.require_auth();
        if capacity == 0 || capacity > MAX_CAPACITY {
            panic_with_error!(&env, Error::InvalidCapacity);
        }
        if deposit <= 0 {
            panic_with_error!(&env, Error::InvalidDeposit);
        }
        if deadline <= env.ledger().timestamp() {
            panic_with_error!(&env, Error::InvalidDeadline);
        }

        let pod_id: u64 = env.storage().instance().get(&DataKey::PodCount).unwrap_or(0) + 1;
        env.storage().instance().set(&DataKey::PodCount, &pod_id);

        let pod = Pod {
            room_id,
            operator: operator.clone(),
            token: token.clone(),
            capacity,
            deposit,
            deadline,
            status: PodStatus::Open,
            seats_taken: 0,
            seats_refunded: 0,
        };
        save_pod(&env, pod_id, &pod);
        PodOpened { pod_id, room_id, operator, token, capacity, deposit, deadline }.publish(&env);
        pod_id
    }

    /// A student pays exactly the pod's deposit for one seat. `amount` must
    /// equal the pod's deposit, so a student never pays a price they did not see.
    pub fn deposit(env: Env, student: Address, pod_id: u64, amount: i128) {
        load_token(&env);
        student.require_auth();
        let mut pod = load_pod(&env, pod_id);
        match status_now(&env, &pod) {
            PodStatus::Open => {}
            PodStatus::Expired => panic_with_error!(&env, Error::DeadlinePassed),
            _ => panic_with_error!(&env, Error::PodNotOpen),
        }
        if amount != pod.deposit {
            panic_with_error!(&env, Error::WrongAmount);
        }
        let seat_key = DataKey::Seat(pod_id, student.clone());
        if env.storage().persistent().has(&seat_key) {
            panic_with_error!(&env, Error::AlreadyDeposited);
        }

        token::Client::new(&env, &pod.token).transfer(&student, &env.current_contract_address(), &amount);

        pod.seats_taken += 1;
        if pod.seats_taken == pod.capacity {
            pod.status = PodStatus::Full;
        }
        save_pod(&env, pod_id, &pod);
        save_persistent(&env, &seat_key, &Seat { student: student.clone(), amount, status: SeatStatus::Deposited });
        Deposited { pod_id, student, amount, seats_taken: pod.seats_taken, capacity: pod.capacity }.publish(&env);
    }

    /// The operator collects every deposit of a Full pod.
    pub fn release(env: Env, pod_id: u64) {
        load_token(&env);
        let mut pod = load_pod(&env, pod_id);
        pod.operator.require_auth();
        match status_now(&env, &pod) {
            PodStatus::Full => {}
            PodStatus::Open | PodStatus::Expired => panic_with_error!(&env, Error::PodNotFull),
            _ => panic_with_error!(&env, Error::PodClosed),
        }
        let amount = pod.deposit * pod.seats_taken as i128;
        pod.status = PodStatus::Released;
        save_pod(&env, pod_id, &pod);
        token::Client::new(&env, &pod.token).transfer(&env.current_contract_address(), &pod.operator, &amount);
        Released { pod_id, operator: pod.operator, amount, seats: pod.seats_taken }.publish(&env);
    }

    /// The operator cancels a pod that has not been released. Every depositor
    /// can then refund.
    pub fn cancel_pod(env: Env, pod_id: u64) {
        load_token(&env);
        let mut pod = load_pod(&env, pod_id);
        pod.operator.require_auth();
        if matches!(pod.status, PodStatus::Released | PodStatus::Cancelled) {
            panic_with_error!(&env, Error::PodClosed);
        }
        pod.status = PodStatus::Cancelled;
        save_pod(&env, pod_id, &pod);
        PodCancelled { pod_id, seats_taken: pod.seats_taken }.publish(&env);
    }

    /// A student takes back their own deposit from a Cancelled or Expired pod.
    pub fn refund(env: Env, student: Address, pod_id: u64) {
        load_token(&env);
        student.require_auth();
        let mut pod = load_pod(&env, pod_id);
        if !matches!(status_now(&env, &pod), PodStatus::Cancelled | PodStatus::Expired) {
            panic_with_error!(&env, Error::RefundNotAllowed);
        }
        let seat_key = DataKey::Seat(pod_id, student.clone());
        let mut seat: Seat = env
            .storage()
            .persistent()
            .get(&seat_key)
            .unwrap_or_else(|| panic_with_error!(&env, Error::SeatNotFound));
        if seat.status == SeatStatus::Refunded {
            panic_with_error!(&env, Error::AlreadyRefunded);
        }

        seat.status = SeatStatus::Refunded;
        save_persistent(&env, &seat_key, &seat);
        pod.seats_refunded += 1;
        save_pod(&env, pod_id, &pod);
        token::Client::new(&env, &pod.token).transfer(&env.current_contract_address(), &student, &seat.amount);
        Refunded { pod_id, student, amount: seat.amount }.publish(&env);
    }

    /// The pod, with `Expired` reported for an Open pod past its deadline.
    pub fn get_pod(env: Env, pod_id: u64) -> Pod {
        let mut pod = load_pod(&env, pod_id);
        pod.status = status_now(&env, &pod);
        pod
    }

    pub fn get_seat(env: Env, pod_id: u64, student: Address) -> Seat {
        env.storage()
            .persistent()
            .get(&DataKey::Seat(pod_id, student))
            .unwrap_or_else(|| panic_with_error!(&env, Error::SeatNotFound))
    }
}

// ----------------------------------------------------------------------
// Helpers
// ----------------------------------------------------------------------

/// The configured token. Panics with NotInitialized before `init`, and keeps
/// the instance storage alive on every state-changing call.
fn load_token(env: &Env) -> Address {
    let token = env
        .storage()
        .instance()
        .get(&DataKey::Token)
        .unwrap_or_else(|| panic_with_error!(env, Error::NotInitialized));
    bump_instance(env);
    token
}

fn status_now(env: &Env, pod: &Pod) -> PodStatus {
    if pod.status == PodStatus::Open && env.ledger().timestamp() >= pod.deadline {
        PodStatus::Expired
    } else {
        pod.status
    }
}

fn bump_instance(env: &Env) {
    env.storage().instance().extend_ttl(TTL_THRESHOLD, TTL_EXTEND_TO);
}

fn save_persistent<V: soroban_sdk::IntoVal<Env, soroban_sdk::Val>>(env: &Env, key: &DataKey, value: &V) {
    env.storage().persistent().set(key, value);
    env.storage().persistent().extend_ttl(key, TTL_THRESHOLD, TTL_EXTEND_TO);
}

fn load_pod(env: &Env, pod_id: u64) -> Pod {
    env.storage()
        .persistent()
        .get(&DataKey::Pod(pod_id))
        .unwrap_or_else(|| panic_with_error!(env, Error::PodNotFound))
}

fn save_pod(env: &Env, pod_id: u64, pod: &Pod) {
    save_persistent(env, &DataKey::Pod(pod_id), pod);
}

mod demo;
mod test;
