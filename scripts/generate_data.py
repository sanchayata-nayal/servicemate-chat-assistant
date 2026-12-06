"""Generate the synthetic ServiceMate dataset (N01 / N03).

    python -m scripts.generate_data                # writes data/*.csv with seed 111
    python -m scripts.generate_data --seed 111 --out data --check

Builds exactly 10 rooms, 50 employees and 200 bookings over 10 working days,
plus a few maintenance tickets. Everything is fictional. The same seed always
produces byte-identical CSV files.

A small set of hand-picked fixture records (FIXED_BOOKINGS) and reserved free
windows (FREE_WINDOWS) are kept stable so the test cases can rely on a known
free slot, a known occupied slot and a known maintenance room.
"""
import argparse
import csv
import random
import sys
from datetime import date, time
from pathlib import Path

DEFAULT_SEED = 111
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from servicemate.office_policy import OFFICE_CLOSE, OFFICE_OPEN, SLOT_MINUTES, slot_problem

TARGET_BOOKINGS = 200

# Working days for the frozen data set (Mon-Fri, 25 Dec skipped as a holiday).
WORKING_DATES = [
    "2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18",
    "2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24", "2026-12-28",
]

# The six core rooms are identical to servicemate/tools/database.py so that
# Vamsi's initialize_database() and this data never disagree.
ROOMS = [
    # room_id, room_name, floor, capacity, equipment, status
    (1, "Kaveri", 3, 8, "Projector,VC", "AVAILABLE"),
    (2, "Narmada", 3, 4, "TV", "AVAILABLE"),
    (3, "Sahyadri", 5, 12, "Projector,VC", "AVAILABLE"),
    (4, "Nilgiri", 2, 6, "TV", "AVAILABLE"),
    (5, "Hampi", 4, 20, "Projector,Mic", "AVAILABLE"),
    (6, "Tungabhadra", 3, 8, "Projector", "MAINTENANCE"),
    (7, "Kabini", 2, 10, "Projector,VC", "AVAILABLE"),
    (8, "Sharavathi", 4, 6, "TV,VC", "AVAILABLE"),
    (9, "Krishna", 5, 16, "Projector,VC,Mic", "AVAILABLE"),
    (10, "Bhadra", 2, 4, "TV", "AVAILABLE"),
]

CORE_EMPLOYEES = [
    ("EMP101", "Arjun Menon", "Engineering", 3),
    ("EMP102", "Divya Kulkarni", "Finance", 4),
    ("EMP103", "Rahul Shetty", "Human Resources", 2),
]

FIRST_NAMES = [
    "Aditi", "Rohan", "Sneha", "Karthik", "Meera", "Vikram", "Ananya", "Suresh",
    "Pooja", "Nikhil", "Lakshmi", "Harish", "Kavya", "Manoj", "Shruti", "Ganesh",
    "Neha", "Prakash", "Ritu", "Sandeep", "Deepa", "Arvind", "Swati", "Rajesh",
    "Nandini", "Tarun", "Bhavya", "Kiran", "Sowmya", "Ajay",
]
LAST_NAMES = [
    "Iyer", "Nair", "Reddy", "Hegde", "Joshi", "Patil", "Gowda", "Pillai",
    "Bhat", "Rao", "Kamath", "Desai", "Naidu", "Shenoy", "Murthy", "Acharya",
]
DEPARTMENTS = ["Engineering", "Finance", "Human Resources", "Sales",
               "Operations", "Legal", "Design", "IT Support"]

# Hand-picked bookings the test cases depend on. Do not change without
# updating evaluation/cases/test_plan_v1.json.
FIXED_BOOKINGS = [
    # booking_id, employee_id, room_id, date, start, end, status, attendees, purpose
    ("BK-0001", "EMP102", 1, "2026-12-15", "11:00", "13:00", "CONFIRMED", 6),   # Kaveri busy slot
    ("BK-0002", "EMP101", 2, "2026-12-16", "10:00", "11:00", "CONFIRMED", 3),   # EMP101 own, cancellable
    ("BK-0003", "EMP103", 3, "2026-12-16", "14:00", "15:00", "CONFIRMED", 10),  # not EMP101's -> refuse cancel
    ("BK-0004", "EMP101", 4, "2026-12-17", "09:00", "10:00", "CANCELLED", 4),   # already cancelled
    ("BK-0005", "EMP104", 3, "2026-12-22", "10:00", "11:00", "CONFIRMED", 12),  # all 12+ rooms full 10-11
    ("BK-0006", "EMP105", 5, "2026-12-22", "10:00", "11:00", "CONFIRMED", 18),
    ("BK-0007", "EMP106", 9, "2026-12-22", "10:00", "11:00", "CONFIRMED", 14),
    ("BK-0008", "EMP102", 7, "2026-12-21", "15:00", "16:00", "CONFIRMED", 8),   # EMP102 own (shared-account negative test)
]

# Windows kept empty so "free slot" cases stay free.
FREE_WINDOWS = [
    (1, "2026-12-15", "14:00", "18:00"),   # Kaveri afternoon
    (2, "2026-12-15", "09:00", "12:00"),   # Narmada morning
    (3, "2026-12-15", "14:00", "18:00"),   # Sahyadri afternoon
    (4, "2026-12-21", "10:00", "12:00"),   # Nilgiri
    (5, "2026-12-18", OFFICE_OPEN, OFFICE_CLOSE),  # Hampi whole day
    (7, "2026-12-14", "09:00", "12:00"),   # Kabini
    (9, "2026-12-23", "14:00", "17:00"),   # Krishna
    (1, "2026-12-28", "10:00", "12:00"),   # Kaveri, returning-user session 3
]

MAINTENANCE_TICKETS = [
    # ticket_id, employee_id, room_id, issue, status, created_at
    ("MT-0001", "EMP103", 6, "Projector does not power on; room closed for repair.",
     "OPEN", "2026-12-10T04:30:00+00:00"),
    ("MT-0002", "EMP110", 5, "Handheld mic crackles at high volume.",
     "RESOLVED", "2026-12-08T06:15:00+00:00"),
    ("MT-0003", "EMP121", 1, "VC camera shows a black screen intermittently.",
     "IN_PROGRESS", "2026-12-11T09:45:00+00:00"),
]


def to_minutes(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def to_hhmm(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def overlaps(a_start, a_end, b_start, b_end):
    return a_start < b_end and a_end > b_start


def build_employees(rng):
    employees = list(CORE_EMPLOYEES)
    used = {name for _, name, _, _ in employees}
    number = 104
    while len(employees) < 50:
        name = f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)}"
        if name in used:
            continue
        used.add(name)
        employees.append((f"EMP{number}", name, rng.choice(DEPARTMENTS), rng.randint(1, 6)))
        number += 1
    return employees


def build_bookings(rng, employees):
    bookings = list(FIXED_BOOKINGS)
    # occupied[(room_id, date)] -> list of (start_min, end_min); cancelled
    # rows are also kept out of each other's way to keep the data readable.
    occupied = {}
    for b in bookings:
        occupied.setdefault((b[2], b[3]), []).append((to_minutes(b[4]), to_minutes(b[5])))
    for room_id, d, s, e in FREE_WINDOWS:
        occupied.setdefault((room_id, d), []).append((to_minutes(s), to_minutes(e)))

    bookable = [r for r in ROOMS if r[5] == "AVAILABLE"]
    weights = [3 if r[3] <= 8 else 2 for r in bookable]  # small rooms are busier
    employee_ids = [e[0] for e in employees]
    open_min, close_min = to_minutes(OFFICE_OPEN), to_minutes(OFFICE_CLOSE)
    next_id = len(bookings) + 1
    guard = 0
    while len(bookings) < TARGET_BOOKINGS:
        guard += 1
        if guard > 100_000:
            raise RuntimeError("Could not place 200 bookings; relax constraints.")
        room = rng.choices(bookable, weights=weights, k=1)[0]
        d = rng.choice(WORKING_DATES)
        duration = rng.choice([30, 60, 60, 90, 120])
        # peak hours 10-17 are picked more often
        start = rng.choice(range(open_min, close_min - duration + 1, SLOT_MINUTES))
        if not (600 <= start <= 1020) and rng.random() < 0.5:
            continue
        end = start + duration
        slots = occupied.setdefault((room[0], d), [])
        if any(overlaps(start, end, s, e) for s, e in slots):
            continue
        slots.append((start, end))
        status = "CANCELLED" if rng.random() < 0.08 else "CONFIRMED"
        attendees = rng.randint(max(1, room[3] // 3), room[3])
        bookings.append((f"BK-{next_id:04d}", rng.choice(employee_ids), room[0], d,
                         to_hhmm(start), to_hhmm(end), status, attendees))
        next_id += 1
    bookings.sort(key=lambda b: b[0])
    return bookings


def write_csv(path, header, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def generate(out_dir, seed=DEFAULT_SEED):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    employees = build_employees(rng)
    bookings = build_bookings(rng, employees)
    write_csv(out / "employees.csv", ["employee_id", "full_name", "department", "floor", "status"],
              [(*e, "ACTIVE") for e in employees])
    write_csv(out / "rooms.csv", ["room_id", "room_name", "floor", "capacity", "equipment", "status"], ROOMS)
    write_csv(out / "bookings.csv", ["booking_id", "employee_id", "room_id", "booking_date",
                                     "start_time", "end_time", "status", "attendees"], bookings)
    write_csv(out / "maintenance_tickets.csv", ["ticket_id", "employee_id", "room_id", "issue",
                                                "status", "created_at"], MAINTENANCE_TICKETS)
    return {"employees": len(employees), "rooms": len(ROOMS), "bookings": len(bookings),
            "maintenance_tickets": len(MAINTENANCE_TICKETS), "seed": seed}


def validate(out_dir):
    """Self-check of the generated CSVs. Returns a list of problems (empty = OK)."""
    out = Path(out_dir)
    problems = []
    rooms = {int(r["room_id"]): r for r in csv.DictReader(open(out / "rooms.csv", encoding="utf-8"))}
    emps = {r["employee_id"] for r in csv.DictReader(open(out / "employees.csv", encoding="utf-8"))}
    rows = list(csv.DictReader(open(out / "bookings.csv", encoding="utf-8")))
    if len(rooms) != 10: problems.append(f"expected 10 rooms, got {len(rooms)}")
    if len(emps) != 50: problems.append(f"expected 50 employees, got {len(emps)}")
    if len(rows) != 200: problems.append(f"expected 200 bookings, got {len(rows)}")
    dates = {r["booking_date"] for r in rows}
    if len(dates) != 10: problems.append(f"expected 10 working dates, got {len(dates)}")
    for r in rows:
        room = rooms.get(int(r["room_id"]))
        if room is None or r["employee_id"] not in emps:
            problems.append(f"{r['booking_id']}: unknown room or employee")
            continue
        if problem := slot_problem(date.fromisoformat(r["booking_date"]),
                                   time.fromisoformat(r["start_time"]), time.fromisoformat(r["end_time"])):
            problems.append(f"{r['booking_id']}: {problem}")
        if int(r["attendees"]) > int(room["capacity"]):
            problems.append(f"{r['booking_id']}: attendees exceed capacity")
        if room["status"] != "AVAILABLE" and r["status"] == "CONFIRMED":
            problems.append(f"{r['booking_id']}: confirmed booking in maintenance room")
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--out", default=str(Path(__file__).resolve().parents[1] / "data"))
    parser.add_argument("--check", action="store_true", help="validate after writing")
    args = parser.parse_args(argv)
    summary = generate(args.out, args.seed)
    print("Generated:", summary)
    if args.check:
        problems = validate(args.out)
        if problems:
            print("VALIDATION FAILED:")
            for p in problems:
                print("  -", p)
            return 1
        print("Validation OK: 10 rooms, 50 employees, 200 bookings, 10 working dates.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
