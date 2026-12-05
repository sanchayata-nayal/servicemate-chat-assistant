"""N02 - schema smoke tests."""
import sqlite3

import pytest

from servicemate.database.connection import connect, create_schema, table_counts


@pytest.fixture
def conn(tmp_path):
    c = connect(tmp_path / "schema.db")
    create_schema(c)
    yield c
    c.close()


def test_fresh_schema_has_all_tables(conn):
    assert set(table_counts(conn)) == {"employees", "rooms", "bookings", "maintenance_tickets",
                                       "approved_actions", "action_receipts"}


def test_small_valid_set_loads(conn):
    conn.execute("INSERT INTO employees VALUES ('EMP101','Arjun Menon','Engineering',3,'ACTIVE')")
    conn.execute("INSERT INTO rooms VALUES (1,'Kaveri',3,8,'Projector,VC','AVAILABLE')")
    conn.execute("INSERT INTO bookings (booking_id, employee_id, room_id, booking_date, start_time, end_time, status)"
                 " VALUES ('BK-T1','EMP101',1,'2026-12-15','11:00','12:00','CONFIRMED')")
    conn.commit()
    assert table_counts(conn)["bookings"] == 1


def test_foreign_key_violation_is_caught(conn):
    conn.execute("INSERT INTO employees VALUES ('EMP101','Arjun Menon','Engineering',3,'ACTIVE')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO bookings (booking_id, employee_id, room_id, booking_date, start_time, end_time, status)"
                     " VALUES ('BK-T2','EMP101',99,'2026-12-15','11:00','12:00','CONFIRMED')")


def test_bad_time_and_status_rejected(conn):
    conn.execute("INSERT INTO employees VALUES ('EMP101','Arjun Menon','Engineering',3,'ACTIVE')")
    conn.execute("INSERT INTO rooms VALUES (1,'Kaveri',3,8,'Projector,VC','AVAILABLE')")
    with pytest.raises(sqlite3.IntegrityError):  # end before start
        conn.execute("INSERT INTO bookings (booking_id, employee_id, room_id, booking_date, start_time, end_time, status)"
                     " VALUES ('BK-T3','EMP101',1,'2026-12-15','12:00','11:00','CONFIRMED')")
    with pytest.raises(sqlite3.IntegrityError):  # unknown status
        conn.execute("INSERT INTO bookings (booking_id, employee_id, room_id, booking_date, start_time, end_time, status)"
                     " VALUES ('BK-T4','EMP101',1,'2026-12-15','11:00','12:00','MAYBE')")


def test_room_columns_match_vamsi_tools(conn):
    """tools/database.py drops/refuses a rooms table whose columns differ - keep them identical."""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(rooms)")}
    assert cols == {"room_id", "room_name", "floor", "capacity", "equipment", "status"}
