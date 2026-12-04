-- ServiceMate (Group 111 V04) - shared SQLite schema
-- Owner: Nischal (N02). Reviewer: Vamsi.
--
-- Time representation
--   booking_date : TEXT 'YYYY-MM-DD' (local office date, Asia/Kolkata)
--   start_time   : TEXT 'HH:MM' 24h IST, 30-minute blocks
--   end_time     : TEXT 'HH:MM' 24h IST, end is exclusive
--   created_at / approved_at : ISO-8601 UTC timestamp
-- Because times are zero-padded 'HH:MM', string comparison gives the
-- correct order, so the overlap rule used by the tools is simply:
--   existing.start_time < new.end_time AND existing.end_time > new.start_time
--
-- The rooms / bookings / approved_actions / action_receipts /
-- maintenance_tickets column names match servicemate/tools/database.py
-- (Vamsi) so his tools work unchanged on a database built from this file.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS employees (
    employee_id   TEXT PRIMARY KEY CHECK (employee_id GLOB 'EMP[0-9][0-9][0-9]'),
    full_name     TEXT NOT NULL,
    department    TEXT NOT NULL,
    floor         INTEGER NOT NULL CHECK (floor BETWEEN 1 AND 6),
    status        TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'INACTIVE'))
);

-- Columns must stay exactly as in tools/database.py (it checks the set).
CREATE TABLE IF NOT EXISTS rooms (
    room_id    INTEGER PRIMARY KEY,
    room_name  TEXT UNIQUE NOT NULL,
    floor      INTEGER NOT NULL,
    capacity   INTEGER NOT NULL,
    equipment  TEXT NOT NULL,           -- comma separated, e.g. 'Projector,VC'
    status     TEXT NOT NULL            -- 'AVAILABLE' | 'MAINTENANCE'
);

CREATE TABLE IF NOT EXISTS bookings (
    booking_id    TEXT PRIMARY KEY,     -- seed data 'BK-0001'; tools use 'BK-<uuid hex>'
    employee_id   TEXT NOT NULL,
    room_id       INTEGER NOT NULL,
    booking_date  TEXT NOT NULL CHECK (booking_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    start_time    TEXT NOT NULL CHECK (start_time GLOB '[0-2][0-9]:[0-5][0-9]'),
    end_time      TEXT NOT NULL CHECK (end_time GLOB '[0-2][0-9]:[0-5][0-9]'),
    status        TEXT NOT NULL CHECK (status IN ('CONFIRMED', 'CANCELLED')),
    attendees     INTEGER NOT NULL DEFAULT 1 CHECK (attendees >= 1),
    CHECK (start_time < end_time),
    FOREIGN KEY (room_id)     REFERENCES rooms(room_id),
    FOREIGN KEY (employee_id) REFERENCES employees(employee_id)
);

-- Written only by the trusted confirmation step, never by the LLM.
CREATE TABLE IF NOT EXISTS approved_actions (
    action_id     TEXT PRIMARY KEY,
    employee_id   TEXT NOT NULL,
    tool_name     TEXT NOT NULL,
    payload_hash  TEXT NOT NULL,
    approved_at   TEXT NOT NULL
);

-- One row per completed write; a replayed action_id returns this row
-- instead of writing again (duplicate-safe).
CREATE TABLE IF NOT EXISTS action_receipts (
    action_id     TEXT PRIMARY KEY,
    employee_id   TEXT NOT NULL,
    tool_name     TEXT NOT NULL,
    payload_hash  TEXT NOT NULL,
    result_json   TEXT NOT NULL,
    FOREIGN KEY (action_id) REFERENCES approved_actions(action_id)
);

CREATE TABLE IF NOT EXISTS maintenance_tickets (
    ticket_id    TEXT PRIMARY KEY,
    employee_id  TEXT NOT NULL,
    room_id      INTEGER NOT NULL,
    issue        TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'IN_PROGRESS', 'RESOLVED')),
    created_at   TEXT NOT NULL,
    FOREIGN KEY (room_id)     REFERENCES rooms(room_id),
    FOREIGN KEY (employee_id) REFERENCES employees(employee_id)
);

CREATE INDEX IF NOT EXISTS idx_booking_slot
    ON bookings (room_id, booking_date, status, start_time, end_time);
CREATE INDEX IF NOT EXISTS idx_booking_owner
    ON bookings (employee_id, booking_date);
CREATE INDEX IF NOT EXISTS idx_maintenance_room
    ON maintenance_tickets (room_id, status);
