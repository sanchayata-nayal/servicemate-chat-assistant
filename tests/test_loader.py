"""N04 - loader validation and repeatable loading."""
import csv
import shutil
from pathlib import Path

import pytest

from servicemate.database.loader import LoadError, load_csv_dir

DATA = Path(__file__).resolve().parents[1] / "data"
EXPECTED = {"employees": 50, "rooms": 10, "bookings": 200, "maintenance_tickets": 3,
            "approved_actions": 0, "action_receipts": 0}


def copy_data(tmp_path):
    d = tmp_path / "csv"
    d.mkdir()
    for f in DATA.glob("*.csv"):
        shutil.copy(f, d / f.name)
    return d


def edit_booking(csv_dir, target_id, **changes):
    path = csv_dir / "bookings.csv"
    rows = list(csv.DictReader(open(path, encoding="utf-8")))
    for r in rows:
        if r["booking_id"] == target_id:
            r.update(changes)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=rows[0].keys(), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def test_two_fresh_loads_give_same_counts(tmp_path):
    assert load_csv_dir(DATA, tmp_path / "a.db") == EXPECTED
    assert load_csv_dir(DATA, tmp_path / "b.db") == EXPECTED


def test_reset_rebuilds_same_state(tmp_path):
    db = tmp_path / "s.db"
    load_csv_dir(DATA, db)
    with pytest.raises(LoadError):
        load_csv_dir(DATA, db)  # refuses to double-load
    assert load_csv_dir(DATA, db, reset=True) == EXPECTED


@pytest.mark.parametrize("changes, message", [
    ({"booking_date": "2026-13-40"}, "malformed booking_date"),
    ({"start_time": "9am"}, "malformed time"),
    ({"employee_id": "EMP999"}, "unknown employee_id"),
    ({"room_id": "42"}, "unknown room_id"),
    ({"booking_id": ""}, "missing booking_id"),
    ({"attendees": "30"}, "exceed room capacity"),
])
def test_broken_input_is_rejected(tmp_path, changes, message):
    d = copy_data(tmp_path)
    edit_booking(d, "BK-0002", **changes)
    with pytest.raises(LoadError) as err:
        load_csv_dir(d, tmp_path / "x.db")
    assert any(message in p for p in err.value.problems)
    assert not (tmp_path / "x.db").exists()  # nothing written


def test_overlapping_active_bookings_rejected(tmp_path):
    d = copy_data(tmp_path)
    # move BK-0008 (Kabini) onto Kaveri 11:30 on 15 Dec, overlapping BK-0001
    edit_booking(d, "BK-0008", room_id="1", booking_date="2026-12-15", start_time="11:30", end_time="12:30")
    with pytest.raises(LoadError) as err:
        load_csv_dir(d, tmp_path / "x.db")
    assert any("overlaps active booking BK-0001" in p for p in err.value.problems)


def test_vamsi_initialize_database_accepts_loaded_db(tmp_path):
    """Running the tools' own initialiser on our DB must not drop or duplicate anything."""
    from servicemate.tools.database import initialize_database
    db = tmp_path / "s.db"
    load_csv_dir(DATA, db)
    initialize_database(db)
    import sqlite3
    c = sqlite3.connect(db)
    assert c.execute("SELECT COUNT(*) FROM rooms").fetchone()[0] == 10
    assert c.execute("SELECT COUNT(*) FROM bookings").fetchone()[0] == 200
