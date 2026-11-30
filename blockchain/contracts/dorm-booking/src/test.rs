#![cfg(test)]

use super::*;
use soroban_sdk::{
    testutils::Address as _,
    token::{StellarAssetClient, TokenClient},
    Address, Env, String,
};

const PRICE: i128 = 5_000_000; // 0.5 XLM in stroops

fn contract_error(e: Error) -> soroban_sdk::Error {
    soroban_sdk::Error::from_contract_error(e as u32)
}

struct Setup<'a> {
    env: Env,
    client: DormMatchBookingClient<'a>,
    token: TokenClient<'a>,
    treasury: Address,
    alice: Address,
    bob: Address,
    carol: Address,
    solo: u32,
    shared: u32,
}

fn setup<'a>() -> Setup<'a> {
    let env = Env::default();
    env.mock_all_auths();

    let admin = Address::generate(&env);
    let treasury = Address::generate(&env);
    let alice = Address::generate(&env);
    let bob = Address::generate(&env);
    let carol = Address::generate(&env);

    let sac = env.register_stellar_asset_contract_v2(admin.clone());
    let token = TokenClient::new(&env, &sac.address());
    let minter = StellarAssetClient::new(&env, &sac.address());
    minter.mint(&alice, &(PRICE * 10));
    minter.mint(&bob, &(PRICE * 10));
    minter.mint(&carol, &(PRICE * 10));

    let contract_id = env.register(DormMatchBooking, (&admin, &sac.address(), &treasury));
    let client = DormMatchBookingClient::new(&env, &contract_id);

    let solo = client.list_dorm(
        &String::from_str(&env, "Class A Solo"),
        &String::from_str(&env, "Manila"),
        &RoomType::Solo,
        &1,
        &PRICE,
    );
    let shared = client.list_dorm(
        &String::from_str(&env, "Class B Shared"),
        &String::from_str(&env, "Quezon City"),
        &RoomType::Shared,
        &2,
        &PRICE,
    );

    Setup { env, client, token, treasury, alice, bob, carol, solo, shared }
}

#[test]
fn stores_dorm_details() {
    let s = setup();
    let dorm = s.client.get_dorm(&s.shared);
    assert_eq!(dorm.name, String::from_str(&s.env, "Class B Shared"));
    assert_eq!(dorm.capacity, 2);
    assert_eq!(dorm.occupied, OccupiedStatus::No);
    assert_eq!(s.client.dorm_count(), 2);
}

#[test]
fn rejects_solo_dorm_with_capacity_other_than_one() {
    let s = setup();
    let res = s.client.try_list_dorm(
        &String::from_str(&s.env, "Bad"),
        &String::from_str(&s.env, "X"),
        &RoomType::Solo,
        &2,
        &PRICE,
    );
    assert_eq!(res, Err(Ok(contract_error(Error::InvalidCapacity))));
}

// ---------------------------------------------------------------------
// Solo rooms: approved instantly, no admin step
// ---------------------------------------------------------------------

#[test]
fn solo_booking_is_approved_and_paid_out_immediately() {
    let s = setup();
    let id = s.client.book(&s.alice, &s.solo);

    let booking = s.client.get_booking(&id);
    assert_eq!(booking.status, BookingStatus::Approved);
    assert_eq!(booking.amount, 0); // released, nothing left in escrow
    assert_eq!(s.token.balance(&s.alice), PRICE * 9);
    assert_eq!(s.token.balance(&s.treasury), PRICE);
    assert_eq!(s.token.balance(&s.client.address), 0);

    let dorm = s.client.get_dorm(&s.solo);
    assert_eq!(dorm.approved, 1);
    assert_eq!(dorm.occupied, OccupiedStatus::Yes);
}

#[test]
fn full_solo_room_rejects_new_bookings() {
    let s = setup();
    s.client.book(&s.alice, &s.solo);
    assert_eq!(s.client.try_book(&s.bob, &s.solo), Err(Ok(contract_error(Error::DormFull))));
}

#[test]
fn approved_booking_cannot_be_cancelled() {
    let s = setup();
    let id = s.client.book(&s.alice, &s.solo);
    assert_eq!(s.client.try_cancel(&s.alice, &id), Err(Ok(contract_error(Error::InvalidStatus))));
    assert_eq!(s.token.balance(&s.treasury), PRICE);
}

#[test]
fn approved_booking_cannot_be_declined() {
    let s = setup();
    let id = s.client.book(&s.alice, &s.solo);
    assert_eq!(s.client.try_decline(&id), Err(Ok(contract_error(Error::InvalidStatus))));
}

// ---------------------------------------------------------------------
// Shared rooms: waitlist in escrow, approve all when full
// ---------------------------------------------------------------------

#[test]
fn first_shared_booking_is_waitlisted_in_escrow() {
    let s = setup();
    let id = s.client.book(&s.alice, &s.shared);

    let booking = s.client.get_booking(&id);
    assert_eq!(booking.status, BookingStatus::Waitlisted);
    assert_eq!(booking.amount, PRICE);
    assert_eq!(s.token.balance(&s.client.address), PRICE);
    assert_eq!(s.token.balance(&s.treasury), 0);

    let dorm = s.client.get_dorm(&s.shared);
    assert_eq!(dorm.waitlisted, 1);
    assert_eq!(dorm.approved, 0);
    assert_eq!(dorm.occupied, OccupiedStatus::Waiting);
}

#[test]
fn filling_shared_room_approves_everyone_and_releases_payments() {
    let s = setup();
    let a = s.client.book(&s.alice, &s.shared);
    let b = s.client.book(&s.bob, &s.shared);

    assert_eq!(s.client.get_booking(&a).status, BookingStatus::Approved);
    assert_eq!(s.client.get_booking(&b).status, BookingStatus::Approved);
    assert_eq!(s.token.balance(&s.treasury), PRICE * 2);
    assert_eq!(s.token.balance(&s.client.address), 0);

    let dorm = s.client.get_dorm(&s.shared);
    assert_eq!(dorm.waitlisted, 2);
    assert_eq!(dorm.approved, 2);
    assert_eq!(dorm.occupied, OccupiedStatus::Yes);
}

#[test]
fn full_shared_room_rejects_new_bookings() {
    let s = setup();
    s.client.book(&s.alice, &s.shared);
    s.client.book(&s.bob, &s.shared);
    assert_eq!(s.client.try_book(&s.carol, &s.shared), Err(Ok(contract_error(Error::DormFull))));
}

#[test]
fn rejects_second_open_booking_for_same_dorm() {
    let s = setup();
    s.client.book(&s.alice, &s.shared);
    assert_eq!(s.client.try_book(&s.alice, &s.shared), Err(Ok(contract_error(Error::AlreadyBooked))));
}

// ---------------------------------------------------------------------
// Cancel (student) and decline (admin moderation) from Waitlisted
// ---------------------------------------------------------------------

#[test]
fn student_can_cancel_waitlisted_booking_for_refund() {
    let s = setup();
    let id = s.client.book(&s.alice, &s.shared);
    s.client.cancel(&s.alice, &id);

    let booking = s.client.get_booking(&id);
    assert_eq!(booking.status, BookingStatus::Cancelled);
    assert_eq!(booking.amount, 0);
    assert_eq!(s.token.balance(&s.alice), PRICE * 10);
    assert_eq!(s.token.balance(&s.client.address), 0);

    let dorm = s.client.get_dorm(&s.shared);
    assert_eq!(dorm.waitlisted, 0);
    assert_eq!(dorm.occupied, OccupiedStatus::No);
}

#[test]
fn cancel_keeps_room_waiting_when_others_remain() {
    let mut s = setup();
    // A 3-bed room so two bookings don't fill it.
    let big = s.client.list_dorm(
        &String::from_str(&s.env, "Class C Shared"),
        &String::from_str(&s.env, "Makati"),
        &RoomType::Shared,
        &3,
        &PRICE,
    );
    s.shared = big;
    let a = s.client.book(&s.alice, &s.shared);
    s.client.book(&s.bob, &s.shared);
    s.client.cancel(&s.alice, &a);

    let dorm = s.client.get_dorm(&s.shared);
    assert_eq!(dorm.waitlisted, 1);
    assert_eq!(dorm.occupied, OccupiedStatus::Waiting);
}

#[test]
fn only_booking_owner_can_cancel() {
    let s = setup();
    let id = s.client.book(&s.alice, &s.shared);
    assert_eq!(s.client.try_cancel(&s.bob, &id), Err(Ok(contract_error(Error::NotStudent))));
}

#[test]
fn student_can_rebook_after_cancelling() {
    let s = setup();
    let first = s.client.book(&s.alice, &s.shared);
    s.client.cancel(&s.alice, &first);
    let second = s.client.book(&s.alice, &s.shared);

    assert_ne!(first, second);
    assert_eq!(s.client.get_booking(&second).status, BookingStatus::Waitlisted);
    assert_eq!(s.client.get_dorm(&s.shared).waitlisted, 1);
}

#[test]
fn cancelled_seat_is_freed_for_someone_else() {
    let s = setup();
    let a = s.client.book(&s.alice, &s.shared);
    s.client.cancel(&s.alice, &a);
    s.client.book(&s.bob, &s.shared);
    s.client.book(&s.carol, &s.shared); // fills the room

    assert_eq!(s.client.get_booking(&a).status, BookingStatus::Cancelled);
    assert_eq!(s.client.get_dorm(&s.shared).approved, 2);
    // Only Bob and Carol were paid out; Alice was refunded.
    assert_eq!(s.token.balance(&s.treasury), PRICE * 2);
    assert_eq!(s.token.balance(&s.alice), PRICE * 10);
}

#[test]
fn admin_decline_refunds_waitlisted_booking_and_reopens_dorm() {
    let s = setup();
    let id = s.client.book(&s.alice, &s.shared);
    s.client.decline(&id);

    assert_eq!(s.client.get_booking(&id).status, BookingStatus::Declined);
    assert_eq!(s.token.balance(&s.alice), PRICE * 10);
    let dorm = s.client.get_dorm(&s.shared);
    assert_eq!(dorm.waitlisted, 0);
    assert_eq!(dorm.occupied, OccupiedStatus::No);
}

#[test]
fn admin_can_change_treasury() {
    let s = setup();
    s.client.set_treasury(&s.bob);
    assert_eq!(s.client.treasury(), s.bob);
}

#[test]
#[should_panic]
fn non_admin_cannot_list_dorms() {
    let env = Env::default();
    let admin = Address::generate(&env);
    let treasury = Address::generate(&env);
    let sac = env.register_stellar_asset_contract_v2(admin.clone());
    let contract_id = env.register(DormMatchBooking, (&admin, &sac.address(), &treasury));
    let client = DormMatchBookingClient::new(&env, &contract_id);

    // No auths mocked: the admin signature is missing.
    client.list_dorm(
        &String::from_str(&env, "X"),
        &String::from_str(&env, "Y"),
        &RoomType::Shared,
        &2,
        &PRICE,
    );
}
