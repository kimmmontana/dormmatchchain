#!/usr/bin/env python3
"""Simulated load rehearsal: 20 scripted students against real Stellar testnet.

THIS IS NOT TESTER EVIDENCE. The students are scripts, the wallets are
throwaway keypairs, and nothing here counts toward the external-tester,
survey or product-transaction targets.

It never touches production: it builds its own environment, uses its own
SQLite file, refuses any other database, and deploys a fresh DormEscrow.
Secret keys and passwords live in memory only and are never printed.

    .venv/bin/python scripts/rehearse_cohort.py --students 4 --out /tmp/trial
    .venv/bin/python scripts/rehearse_cohort.py --students 20 --out /tmp/full

--students must be a multiple of 4 (each pod has 4 seats).
"""
import argparse
import base64
import json
import os
import secrets
import statistics
import subprocess
import sys
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
from stellar_sdk import Keypair, SorobanServer, TransactionBuilder, scval
from stellar_sdk.contract import ContractClient
from stellar_sdk.exceptions import PrepareTransactionException

ROOT = Path(__file__).resolve().parent.parent
WASM = ROOT / "blockchain/target/wasm32v1-none/release/dorm_escrow.wasm"
RPC = "https://soroban-testnet.stellar.org"
PASSPHRASE = "Test SDF Network ; September 2015"
XLM = "CDLZFC3SYJYDZT7K67VZ75HPJVIEUVNIXF47ZG2FB2RMQQVU2HHGCYSC"
LIVE_CONTRACT = "CAY6XZGIXJD4J7CFKYB4M5IHLFCUIKWWGF6I2IXLYCVPYWC7CNZE3XTN"
DEPOSIT = 10_000_000
PORT = 8097
BASE = f"http://127.0.0.1:{PORT}"

lock = threading.Lock()
timings = defaultdict(list)
http_codes = Counter()
notes = Counter()
problems = []
txs = []


def log(msg):
    with lock:
        print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def problem(msg):
    with lock:
        problems.append(msg)
    log(f"PROBLEM: {msg}")


def timed(name, fn):
    start = time.monotonic()
    try:
        return fn()
    finally:
        with lock:
            timings[name].append(time.monotonic() - start)


def network(fn, what):
    """Retry testnet hiccups (timeouts, rate limits), counting each one."""
    for attempt in range(6):
        try:
            return fn()
        except PrepareTransactionException:
            raise
        except Exception as exc:
            with lock:
                notes[f"testnet retry: {what}: {type(exc).__name__}"] += 1
            if attempt == 5:
                raise
            time.sleep(1.5 * (attempt + 1))


def submit(kp, contract, function, args):
    """Build, simulate, assemble, sign, send, poll: the steps escrow.js runs."""
    server = SorobanServer(RPC)

    def prepare():
        account = server.load_account(kp.public_key)
        tx = (TransactionBuilder(account, PASSPHRASE, base_fee=1000)
              .append_invoke_contract_function_op(contract, function, args).set_timeout(180).build())
        return server.prepare_transaction(tx)

    tx = network(prepare, "prepare")
    tx.sign(kp)
    sent = network(lambda: server.send_transaction(tx), "send")
    if sent.status.value not in ("PENDING", "DUPLICATE"):
        raise RuntimeError(f"{function}: network answered {sent.status.value}")
    end = time.monotonic() + 120
    while time.monotonic() < end:
        result = network(lambda: server.get_transaction(sent.hash), "poll")
        if result.status.value == "SUCCESS":
            with lock:
                txs.append((function, sent.hash))
            return sent.hash
        if result.status.value == "FAILED":
            raise RuntimeError(f"{function} failed on-chain: {sent.hash}")
        time.sleep(1.5)
    raise RuntimeError(f"{function} not final after 120s: {sent.hash}")


def addr(value):
    return scval.to_address(value if isinstance(value, str) else value.public_key)


class Browser:
    """One person's HTTP session: cookies, CSRF, forms and JSON calls."""

    def __init__(self, name):
        self.name, self.http = name, requests.Session()
        self.password = secrets.token_urlsafe(18)
        self.kp = Keypair.random()

    def _count(self, path, response):
        kind = path.split("?")[0].rstrip("0123456789/") or "/"
        with lock:
            http_codes[response.status_code] += 1
        if response.status_code >= 500:
            problem(f"HTTP {response.status_code} on {kind} for {self.name}")
        return response

    def get(self, path, name):
        return self._count(path, timed(name, lambda: self.http.get(BASE + path, timeout=90)))

    def form(self, path, data, name):
        self.get(path, "form page")
        data = {**data, "csrfmiddlewaretoken": self.http.cookies["csrftoken"]}
        return self._count(path, timed(name, lambda: self.http.post(
            BASE + path, data=data, headers={"Referer": BASE + path}, timeout=90, allow_redirects=False)))

    def json(self, path, body, name):
        r = self._count(path, timed(name, lambda: self.http.post(
            BASE + path, json=body, timeout=90, headers={"X-CSRFToken": self.http.cookies["csrftoken"]})))
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, {}

    def join(self):
        r = self.form("/accounts/signup/", {
            "username": self.name, "first_name": "Simulated", "last_name": "Student",
            "email": f"{self.name}@example.com", "password1": self.password, "password2": self.password,
            "gender": "Cisgender Female", "contact_number": "09171234567", "school": "Simulated",
            "degree_program": "Simulated", "birthday": "2005-01-01"}, "sign up")
        if r.status_code != 302:
            raise RuntimeError(f"sign-up for {self.name} answered {r.status_code}")
        r = self.form("/accounts/login/", {"username": self.name, "password": self.password}, "log in")
        if r.status_code != 302:
            raise RuntimeError(f"log-in for {self.name} answered {r.status_code}")

    def link_wallet(self):
        code, c = self.json("/accounts/wallet/challenge/", {"address": self.kp.public_key}, "wallet challenge")
        if code != 200:
            raise RuntimeError(f"challenge {code}: {c}")
        signature = base64.b64encode(self.kp.sign_message(c["message"])).decode()
        code, v = self.json("/accounts/wallet/verify/", {"nonce": c["nonce"], "signature": signature}, "wallet verify")
        if code != 200:
            raise RuntimeError(f"wallet verify {code}: {v}")

    def confirm(self, path, tx_hash, name):
        """Post a hash like escrow.js: again while the server says pending."""
        for _ in range(6):
            code, data = self.json(path, {"tx_hash": tx_hash}, name)
            if code != 202:
                return code, data
            with lock:
                notes["server answered 'pending' (retried)"] += 1
            time.sleep(2)
        return code, data

    def hold(self, pod):
        return self.json(f"/escrow/pods/{pod['pk']}/hold/", {}, "hold seat")

    def deposit(self, pod, contract):
        return submit(self.kp, contract, "deposit",
                      [addr(self.kp), scval.to_uint64(pod["chain"]), scval.to_int128(DEPOSIT)])

    def pay(self, pod, contract):
        start = time.monotonic()
        self.get(f"/waitlist/{pod['room']}/", "room page")
        code, hold = self.hold(pod)
        if code != 200:
            raise RuntimeError(f"{self.name} hold in pod #{pod['chain']}: {code} {hold}")
        tx_hash = timed("deposit on testnet", lambda: self.deposit(pod, contract))
        code, data = self.confirm(hold["confirm_url"], tx_hash, "verify deposit")
        if code != 200 or data.get("booking_status") != "Paid":
            raise RuntimeError(f"{self.name} deposit {tx_hash}: {code} {data}")
        with lock:
            timings["click Pay to Paid"].append(time.monotonic() - start)
        self.get("/booking-status/", "bookings page")
        return hold, tx_hash

    def refund(self, booking_id, pod, contract):
        tx_hash = submit(self.kp, contract, "refund", [addr(self.kp), scval.to_uint64(pod["chain"])])
        code, data = self.confirm(f"/escrow/bookings/{booking_id}/refund/", tx_hash, "verify refund")
        if code != 200 or data.get("booking_status") != "Refunded":
            problem(f"{self.name} refund: {code} {data}")


def together(people, fn):
    """Run fn(person) for everyone at the same moment; collect failures."""
    barrier = threading.Barrier(len(people))

    def run(person):
        barrier.wait()
        try:
            return fn(person)
        except Exception as exc:
            problem(f"{person.name}: {type(exc).__name__}: {str(exc)[:220]}")
            return None
    with ThreadPoolExecutor(len(people)) as pool:
        return list(pool.map(run, people))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--students", type=int, default=20)
    parser.add_argument("--out", required=True)
    opts = parser.parse_args()
    assert opts.students % 4 == 0 and opts.students > 0, "--students must be a multiple of 4"
    out = Path(opts.out)
    out.mkdir(parents=True, exist_ok=True)
    db = out / "rehearsal.sqlite3"
    db.unlink(missing_ok=True)

    # --- chain: fund, deploy a fresh contract ------------------------------
    operator = Browser("sim_operator")
    students = [Browser(f"sim_{i:02d}") for i in range(1, opts.students + 1)]
    log("funding the operator with Friendbot")
    network(lambda: requests.get("https://friendbot.stellar.org/", params={"addr": operator.kp.public_key},
                                 headers={"User-Agent": "dormescrow-e2e-tests"}, timeout=60).raise_for_status(), "friendbot")
    server = SorobanServer(RPC)
    account = server.load_account(operator.kp.public_key)
    builder = TransactionBuilder(account, PASSPHRASE, base_fee=1000)
    for s in students:
        builder.append_create_account_op(s.kp.public_key, "100")
    tx = builder.set_timeout(180).build()
    tx.sign(operator.kp)
    sent = server.send_transaction(tx)
    for _ in range(60):
        status = server.get_transaction(sent.hash).status.value
        if status != "NOT_FOUND":
            break
        time.sleep(1.5)
    assert status == "SUCCESS", f"funding students: {status}"
    log(f"funded {len(students)} student wallets")
    wasm_id = ContractClient.upload_contract_wasm(WASM.read_bytes(), operator.kp.public_key, operator.kp, server,
                                                  network_passphrase=PASSPHRASE)
    contract = ContractClient.create_contract(wasm_id, operator.kp.public_key, operator.kp, server,
                                              network_passphrase=PASSPHRASE)
    assert contract != LIVE_CONTRACT
    submit(operator.kp, contract, "init", [addr(operator.kp), scval.to_address(XLM)])
    txs.clear()  # count only lifecycle calls
    log(f"fresh contract {contract}")

    # --- app: isolated environment ------------------------------------------
    (out / "rehearsal_settings.py").write_text(
        "from django_project.settings import *\n"
        # One writer at a time, like the row locks PostgreSQL gives in production.
        "DATABASES['default']['OPTIONS'] = {'transaction_mode': 'IMMEDIATE', 'timeout': 60}\n"
        "DATABASES['default']['CONN_MAX_AGE'] = 0\n")
    os.environ.update({
        "DATABASE_URL": f"sqlite:///{db}", "S3_BUCKET": "", "DJANGO_DEBUG": "True",
        "DJANGO_ALLOWED_HOSTS": "127.0.0.1", "DJANGO_SECRET_KEY": secrets.token_urlsafe(48),
        "STELLAR_ESCROW_CONTRACT_ID": contract, "STELLAR_RPC_URL": RPC, "STELLAR_XLM_TOKEN_ID": XLM,
        "STELLAR_NETWORK_PASSPHRASE": PASSPHRASE, "CRON_SECRET": secrets.token_hex(16),
        "DJANGO_SETTINGS_MODULE": "rehearsal_settings",
        "PYTHONPATH": f"{out}{os.pathsep}{ROOT}", "OBJC_DISABLE_INITIALIZE_FORK_SAFETY": "YES"})
    sys.path[:0] = [str(out), str(ROOT)]
    import django
    django.setup()
    from django.core.management import call_command
    from django.db import connection
    assert connection.vendor == "sqlite" and Path(connection.settings_dict["NAME"]) == db, "not the rehearsal database"
    call_command("migrate", verbosity=0)
    from dormmatch import escrow
    from dormmatch.models import BookingStatus, ChainTransaction, DormAccommodation, Pod, StellarTransaction
    from accounts.models import CustomUser

    main_pods = opts.students // 2            # two seats per student, four seats per pod
    rooms = [DormAccommodation.objects.create(
        dorm_name=f"Sim Room {i}", dorm_loc="Simulated", room_type="Shared", resident_capacity=4,
        price="3000", price_xlm="1") for i in range(1, main_pods + 4)]
    server_log = open(out / "server.log", "w")
    web = subprocess.Popen([sys.executable, "-m", "gunicorn", "django_project.wsgi:application", "-b", f"127.0.0.1:{PORT}",
                            "-w", "4", "--threads", "8", "--timeout", "120"], cwd=ROOT, stdout=server_log, stderr=server_log)
    try:
        for _ in range(60):
            try:
                if requests.get(BASE + "/accounts/login/", timeout=5).ok:
                    break
            except requests.RequestException:
                time.sleep(0.5)
        else:
            raise SystemExit("the app did not start; see server.log")
        run(opts, out, contract, operator, students, rooms, main_pods, call_command, escrow,
            BookingStatus, ChainTransaction, Pod, StellarTransaction, CustomUser)
    finally:
        web.terminate()
        web.wait(20)
        server_log.close()


def run(opts, out, contract, operator, students, rooms, main_pods, call_command, escrow,
        BookingStatus, ChainTransaction, Pod, StellarTransaction, CustomUser):
    started = time.monotonic()
    operator.join()
    CustomUser.objects.filter(username=operator.name).update(is_staff=True)
    operator.link_wallet()
    log(f"{len(students)} students sign up, log in and link wallets at the same time")
    together(students, lambda s: (s.join(), s.link_wallet()))

    def open_pod(room, seconds):
        h = submit(operator.kp, contract, "open_pod", [addr(operator.kp), scval.to_uint32(room.pk), scval.to_uint32(4),
                   scval.to_int128(DEPOSIT), scval.to_uint64(int(time.time()) + seconds)])
        code, data = operator.confirm(f"/escrow/rooms/{room.pk}/open-pod/", h, "verify open pod")
        assert code == 200, (code, data)
        return {"pk": data["pod_id"], "chain": data["chain_pod_id"], "room": room.pk}

    def operator_call(function, path, pod):
        h = submit(operator.kp, contract, function, [scval.to_uint64(pod["chain"])])
        code, data = operator.confirm(f"/escrow/pods/{pod['pk']}/{path}/", h, f"verify {path}")
        if code != 200:
            problem(f"{path} pod #{pod['chain']}: {code} {data}")

    # Last-seat race first, so its deadline passes while the other pods fill.
    crowd = students[:min(8, len(students))]
    race = open_pod(rooms[main_pods], 150)
    log(f"{len(crowd)} students race for 4 seats in pod #{race['chain']} (150-second deadline)")
    holds = together(crowd, lambda s: s.hold(race))
    winners = [(s, h[1]) for s, h in zip(crowd, holds) if h and h[0] == 200]
    refused = [h for h in holds if h and h[0] == 400]
    log(f"race result: {len(winners)} seats held, {len(refused)} politely refused")
    if len(winners) != 4 or len(refused) != len(crowd) - 4:
        problem(f"seat race: {len(winners)} holds for 4 seats, {len(refused)} refused")

    def pay_held(pair):
        s, hold = pair
        h = s.deposit(race, contract)
        code, data = s.confirm(hold["confirm_url"], h, "verify deposit")
        if code != 200:
            problem(f"{s.name} in race pod: {code} {data}")
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(pay_held, winners[:3]))          # the 4th walks away without paying
    log(f"operator opens {main_pods} pods")
    pods = [open_pod(r, 3600) for r in rooms[:main_pods]]
    sample = []
    half = main_pods // 2
    for number, group in enumerate((pods[:half], pods[half:]), 1):
        log(f"round {number}: all {len(students)} students pay at the same moment into {len(group)} pods")
        seat = {s.name: group[i // 4] for i, s in enumerate(students)}
        results = together(students, lambda s: s.pay(seat[s.name], contract))
        sample += [(s, r) for s, r in zip(students, results) if r]
        for pod in group:
            status = Pod.objects.get(pk=pod["pk"]).status
            if status != "Full":
                problem(f"pod #{pod['chain']} is {status} after every seat was paid")
                continue
            operator_call("release", "release", pod)
        log(f"round {number}: pods released")

    # The same hash posted twice at the same moment must change nothing.
    if sample:
        student, (hold, tx_hash) = sample[0]
        before = StellarTransaction.objects.count()
        with ThreadPoolExecutor(4) as pool:
            codes = [c for c, _ in pool.map(lambda _: student.confirm(hold["confirm_url"], tx_hash, "verify deposit"), range(4))]
        if set(codes) != {200} or StellarTransaction.objects.count() != before:
            problem(f"repeated hash: codes {codes}, ledger rows {before} -> {StellarTransaction.objects.count()}")
        else:
            log("the same payment reported 4 more times at once: nothing changed")

    log("race pod: 3 paid, 1 walked away; checking that it expired")
    for _ in range(60):
        if network(lambda: escrow.get_pod(race["chain"]), "read pod")["status"] == "Expired":
            break
        time.sleep(5)
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(lambda p: p[0].refund(p[1]["booking_id"], race, contract), winners[:3]))
    log("expiry refunds done")

    # Cancelled pod.
    cancelled = open_pod(rooms[main_pods + 1], 3600)
    pair = students[-2:]
    paid = together(pair, lambda s: s.pay(cancelled, contract))
    operator_call("cancel_pod", "cancel", cancelled)
    for s, r in zip(pair, paid):
        if r:
            s.refund(r[0]["booking_id"], cancelled, contract)
    log("cancellation refunds done")

    # Closed tab: the deposit lands but the browser never reports it.
    lost = open_pod(rooms[main_pods + 2], 3600)
    s = students[0]
    _, hold = s.hold(lost)
    s.deposit(lost, contract)
    r = timed("monitor pass", lambda: requests.get(
        BASE + "/escrow/monitor/run/", headers={"Authorization": f"Bearer {os.environ['CRON_SECRET']}"}, timeout=120))
    log(f"monitor endpoint: {r.status_code} {r.text[:260]}")
    if BookingStatus.objects.get(pk=hold["booking_id"]).book_status != "Paid":
        problem("the monitor did not recover the unreported deposit")
    operator_call("cancel_pod", "cancel", lost)
    s.refund(hold["booking_id"], lost, contract)
    elapsed = time.monotonic() - started

    # --- every record against the contract ----------------------------------
    log("comparing every pod and seat with the contract")
    for pod in Pod.objects.all():
        chain = network(lambda: escrow.get_pod(pod.chain_pod_id), "read pod")
        if chain["status"] != pod.display_status:
            problem(f"pod #{pod.chain_pod_id}: app {pod.display_status}, contract {chain['status']}")
    want = {"Paid": "Deposited", "Refunded": "Refunded"}
    checked = 0
    for b in BookingStatus.objects.filter(book_status__in=want).select_related("pod"):
        seat = network(lambda: escrow.get_seat(b.pod.chain_pod_id, b.wallet_address), "read seat")
        checked += 1
        if not seat or seat["status"] != want[b.book_status]:
            problem(f"booking {b.pk}: app {b.book_status}, contract {seat}")
    from io import StringIO
    audit = StringIO()
    call_command("monitor_escrow", "--audit", stdout=audit)
    log("audit: " + audit.getvalue().strip().replace("\n", " | "))
    if "every Paid, Refunded, Released and Cancelled record matches" not in audit.getvalue():
        problem("audit did not pass")

    def stat(v):
        v = sorted(v)
        return {"count": len(v), "median": round(statistics.median(v), 2),
                "p95": round(v[max(0, int(len(v) * 0.95 + 0.999) - 1)], 2), "max": round(v[-1], 2)}
    calls = Counter(f for f, _ in txs)
    report = {
        "label": "SIMULATED LOAD REHEARSAL - not external testers", "students": len(students), "contract": contract,
        "minutes": round(elapsed / 60, 1), "calls": dict(calls), "transactions": len(txs),
        "monitored": dict(Counter(ChainTransaction.objects.values_list("status", flat=True))),
        "bookings": dict(Counter(BookingStatus.objects.values_list("book_status", flat=True))),
        "pods": dict(Counter(p.display_status for p in Pod.objects.all())), "seats_checked": checked,
        "http": dict(http_codes), "notes": dict(notes), "timings": {k: stat(v) for k, v in timings.items()},
        "problems": problems, "hashes": txs}
    (out / "report.json").write_text(json.dumps(report, indent=1))
    print(json.dumps({k: v for k, v in report.items() if k != "hashes"}, indent=1))


if __name__ == "__main__":
    main()
