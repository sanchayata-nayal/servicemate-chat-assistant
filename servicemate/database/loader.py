"""Load the synthetic CSVs into SQLite (N04).

    python -m servicemate.database.loader                 # data/*.csv -> data/servicemate.db
    python -m servicemate.database.loader --db data/test.db --reset

The loader validates every row before anything is written. Any problem
(missing ID, malformed date/time, unknown room/employee, overlapping active
bookings, attendees above capacity) raises LoadError listing file + line, and
the database is left untouched.
"""
import argparse
import csv
import re
import sys
from datetime import date, time
from pathlib import Path

from servicemate.database.connection import (
    DEFAULT_DB_PATH, PROJECT_ROOT, connect, create_schema, table_counts,
)
from servicemate.office_policy import slot_problem

DEFAULT_CSV_DIR = PROJECT_ROOT / "data"
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
EMP_RE = re.compile(r"^EMP\d{3}$")


class LoadError(ValueError):
    """Raised when the CSV input is not valid. .problems has one line per issue."""

    def __init__(self, problems):
        self.problems = list(problems)
        preview = "\n  - ".join(self.problems[:20])
        more = f"\n  ... and {len(self.problems) - 20} more" if len(self.problems) > 20 else ""
        super().__init__(f"{len(self.problems)} problem(s) in input:\n  - {preview}{more}")


def _read(path):
    if not path.exists():
        raise LoadError([f"{path.name}: file not found"])
    with open(path, newline="", encoding="utf-8") as fh:
        # line 1 is the header, so data starts on line 2
        return [(i, row) for i, row in enumerate(csv.DictReader(fh), start=2)]


def _valid_date(value):
    try:
        date.fromisoformat(value)
        return len(value) == 10
    except (TypeError, ValueError):
        return False


def validate_rows(employees, rooms, bookings, tickets):
    problems = []

    emp_ids = set()
    for line, r in employees:
        eid = (r.get("employee_id") or "").strip()
        if not EMP_RE.match(eid):
            problems.append(f"employees.csv:{line}: missing or malformed employee_id '{eid}'")
        elif eid in emp_ids:
            problems.append(f"employees.csv:{line}: duplicate employee_id {eid}")
        emp_ids.add(eid)
        if not (r.get("full_name") or "").strip():
            problems.append(f"employees.csv:{line}: missing full_name")

    room_cap = {}
    for line, r in rooms:
        try:
            rid, cap = int(r["room_id"]), int(r["capacity"])
        except (KeyError, TypeError, ValueError):
            problems.append(f"rooms.csv:{line}: missing or non-numeric room_id/capacity")
            continue
        if rid in room_cap:
            problems.append(f"rooms.csv:{line}: duplicate room_id {rid}")
        if r.get("status") not in ("AVAILABLE", "MAINTENANCE"):
            problems.append(f"rooms.csv:{line}: unknown status '{r.get('status')}'")
        room_cap[rid] = (cap, r.get("status"))

    seen_ids = set()
    active = {}
    for line, r in bookings:
        bid = (r.get("booking_id") or "").strip()
        where = f"bookings.csv:{line} ({bid or 'no id'})"
        if not bid:
            problems.append(f"{where}: missing booking_id")
        elif bid in seen_ids:
            problems.append(f"{where}: duplicate booking_id")
        seen_ids.add(bid)
        if r.get("employee_id") not in emp_ids:
            problems.append(f"{where}: unknown employee_id '{r.get('employee_id')}'")
        try:
            rid = int(r.get("room_id"))
        except (TypeError, ValueError):
            problems.append(f"{where}: missing room_id")
            continue
        if rid not in room_cap:
            problems.append(f"{where}: unknown room_id {rid}")
            continue
        if not _valid_date(r.get("booking_date")):
            problems.append(f"{where}: malformed booking_date '{r.get('booking_date')}'")
            continue
        s, e = r.get("start_time") or "", r.get("end_time") or ""
        if not (TIME_RE.match(s) and TIME_RE.match(e)):
            problems.append(f"{where}: malformed time '{s}'-'{e}' (use HH:MM)")
            continue
        if problem := slot_problem(date.fromisoformat(r["booking_date"]), time.fromisoformat(s), time.fromisoformat(e)):
            problems.append(f"{where}: {problem}")
        if r.get("status") not in ("CONFIRMED", "CANCELLED"):
            problems.append(f"{where}: unknown status '{r.get('status')}'")
            continue
        try:
            att = int(r.get("attendees") or 1)
        except ValueError:
            problems.append(f"{where}: attendees is not a number")
            att = 1
        cap, room_status = room_cap[rid]
        if att > cap:
            problems.append(f"{where}: {att} attendees exceed room capacity {cap}")
        if r["status"] == "CONFIRMED":
            if room_status != "AVAILABLE":
                problems.append(f"{where}: confirmed booking in a room under maintenance")
            for other_bid, os_, oe in active.get((rid, r["booking_date"]), []):
                if os_ < e and oe > s:
                    problems.append(f"{where}: overlaps active booking {other_bid}")
            active.setdefault((rid, r["booking_date"]), []).append((bid, s, e))

    for line, r in tickets:
        tid = (r.get("ticket_id") or "").strip()
        if not tid:
            problems.append(f"maintenance_tickets.csv:{line}: missing ticket_id")
        if r.get("employee_id") not in emp_ids:
            problems.append(f"maintenance_tickets.csv:{line}: unknown employee_id")
        try:
            if int(r.get("room_id")) not in room_cap:
                problems.append(f"maintenance_tickets.csv:{line}: unknown room_id")
        except (TypeError, ValueError):
            problems.append(f"maintenance_tickets.csv:{line}: missing room_id")
    return problems


def load_csv_dir(csv_dir=DEFAULT_CSV_DIR, db_path=None, reset=False):
    """Validate the CSVs, then (re)build the database. Returns table counts."""
    csv_dir = Path(csv_dir)
    employees = _read(csv_dir / "employees.csv")
    rooms = _read(csv_dir / "rooms.csv")
    bookings = _read(csv_dir / "bookings.csv")
    tickets = _read(csv_dir / "maintenance_tickets.csv")

    problems = validate_rows(employees, rooms, bookings, tickets)
    if problems:
        raise LoadError(problems)

    db_path = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
    if reset and db_path.exists():
        db_path.unlink()
        for suffix in ("-journal", "-wal", "-shm"):
            Path(str(db_path) + suffix).unlink(missing_ok=True)

    conn = connect(db_path)
    try:
        create_schema(conn)
        if conn.execute("SELECT COUNT(*) FROM bookings").fetchone()[0]:
            raise LoadError([f"{db_path} already has bookings; use --reset to rebuild it"])
        with conn:  # one transaction: all rows or nothing
            conn.executemany(
                "INSERT INTO employees VALUES (?, ?, ?, ?, ?)",
                [(r["employee_id"], r["full_name"], r["department"], int(r["floor"]), r["status"])
                 for _, r in employees])
            conn.executemany(
                "INSERT OR REPLACE INTO rooms VALUES (?, ?, ?, ?, ?, ?)",
                [(int(r["room_id"]), r["room_name"], int(r["floor"]), int(r["capacity"]),
                  r["equipment"], r["status"]) for _, r in rooms])
            conn.executemany(
                "INSERT INTO bookings (booking_id, employee_id, room_id, booking_date, start_time,"
                " end_time, status, attendees) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [(r["booking_id"], r["employee_id"], int(r["room_id"]), r["booking_date"],
                  r["start_time"], r["end_time"], r["status"], int(r.get("attendees") or 1))
                 for _, r in bookings])
            conn.executemany(
                "INSERT INTO maintenance_tickets VALUES (?, ?, ?, ?, ?, ?)",
                [(r["ticket_id"], r["employee_id"], int(r["room_id"]), r["issue"],
                  r["status"], r["created_at"]) for _, r in tickets])
        return table_counts(conn)
    finally:
        conn.close()


def fresh_fixture_db(db_path, csv_dir=DEFAULT_CSV_DIR):
    """Rebuild a separate database so an independent test case starts clean."""
    return load_csv_dir(csv_dir, db_path, reset=True)


def main(argv=None):
    p = argparse.ArgumentParser(description="Load ServiceMate CSVs into SQLite.")
    p.add_argument("--csv-dir", default=str(DEFAULT_CSV_DIR))
    p.add_argument("--db", default=str(DEFAULT_DB_PATH))
    p.add_argument("--reset", action="store_true", help="delete and rebuild the database")
    args = p.parse_args(argv)
    try:
        counts = load_csv_dir(args.csv_dir, args.db, reset=args.reset)
    except LoadError as err:
        print(f"LOAD REJECTED - {err}", file=sys.stderr)
        return 1
    print(f"Loaded into {args.db}: {counts}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
