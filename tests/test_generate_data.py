"""N01/N03 - synthetic data generator."""
import csv
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("generate_data", ROOT / "scripts" / "generate_data.py")
gen = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gen)


def read(path):
    return list(csv.DictReader(open(path, encoding="utf-8")))


def test_same_seed_gives_identical_files(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    gen.generate(a, seed=111)
    gen.generate(b, seed=111)
    for name in ("rooms.csv", "employees.csv", "bookings.csv", "maintenance_tickets.csv"):
        assert (a / name).read_bytes() == (b / name).read_bytes(), name


def test_different_seed_changes_bookings(tmp_path):
    gen.generate(tmp_path / "a", seed=111)
    gen.generate(tmp_path / "b", seed=112)
    assert (tmp_path / "a" / "bookings.csv").read_bytes() != (tmp_path / "b" / "bookings.csv").read_bytes()


def test_counts_and_rules(tmp_path):
    gen.generate(tmp_path, seed=111)
    assert gen.validate(tmp_path) == []
    bookings = read(tmp_path / "bookings.csv")
    assert len(bookings) == 200
    assert len({b["booking_date"] for b in bookings}) == 10
    assert len(read(tmp_path / "rooms.csv")) == 10
    emps = read(tmp_path / "employees.csv")
    assert len(emps) == 50 and {"EMP101", "EMP102", "EMP103"} <= {e["employee_id"] for e in emps}


def test_fixture_slots_are_stable(tmp_path):
    gen.generate(tmp_path, seed=111)
    rows = {b["booking_id"]: b for b in read(tmp_path / "bookings.csv")}
    assert rows["BK-0001"]["room_id"] == "1" and rows["BK-0001"]["start_time"] == "11:00"  # Kaveri busy
    assert rows["BK-0004"]["status"] == "CANCELLED"
    # reserved free window: nothing confirmed in Kaveri on 15 Dec 14:00-18:00
    clash = [b for b in rows.values() if b["room_id"] == "1" and b["booking_date"] == "2026-12-15"
             and b["start_time"] < "18:00" and b["end_time"] > "14:00"]
    assert clash == []
    # maintenance room has no bookings at all
    assert not [b for b in rows.values() if b["room_id"] == "6"]


def test_committed_csvs_match_generator(tmp_path):
    """data/*.csv in the repo must be exactly what seed 111 produces."""
    gen.generate(tmp_path, seed=111)
    for name in ("rooms.csv", "employees.csv", "bookings.csv", "maintenance_tickets.csv"):
        assert (ROOT / "data" / name).read_bytes() == (tmp_path / name).read_bytes(), name
