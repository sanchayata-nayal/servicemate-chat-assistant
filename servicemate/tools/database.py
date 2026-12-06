
import sqlite3
from pathlib import Path


# Locate the project directory
BASE_DIR = Path(__file__).resolve().parents[2]

# Define the database file location
DB_PATH = BASE_DIR / "data" / "servicemate.db"



def get_connection(db_path=None):

    path = Path(
        db_path if db_path is not None else DB_PATH
    )

    path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    connection = sqlite3.connect(
        path,
        timeout=2
    )

    connection.row_factory = sqlite3.Row

    connection.execute(
        "PRAGMA foreign_keys = ON"
    )

    return connection



def initialize_database(db_path=None):
    conn = get_connection(db_path)

    try:
        expected_room_columns = {
            "room_id",
            "room_name",
            "floor",
            "capacity",
            "equipment",
            "status",
        }
        room_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'rooms'"
        ).fetchone()

        if room_table:
            room_columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(rooms)")
            }
            if room_columns != expected_room_columns:
                has_rooms = conn.execute("SELECT 1 FROM rooms LIMIT 1").fetchone()
                if has_rooms:
                    raise sqlite3.OperationalError(
                        "The existing rooms table has an incompatible schema and "
                        "contains data. Back up or migrate it before initializing."
                    )
                conn.execute("DROP TABLE rooms")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS rooms (
                room_id INTEGER PRIMARY KEY,
                room_name TEXT UNIQUE NOT NULL,
                floor INTEGER NOT NULL,
                capacity INTEGER NOT NULL,
                equipment TEXT NOT NULL,
                status TEXT NOT NULL
            )
        """)

        conn.execute("""
            CREATE TABLE IF NOT EXISTS bookings (
                booking_id TEXT PRIMARY KEY,
                employee_id TEXT NOT NULL,
                room_id INTEGER NOT NULL,
                booking_date TEXT NOT NULL,
                start_time TEXT NOT NULL,
                end_time TEXT NOT NULL,
                status TEXT NOT NULL,
                attendees INTEGER NOT NULL DEFAULT 1 CHECK (attendees >= 1),
                FOREIGN KEY (room_id)
                    REFERENCES rooms(room_id)
            )
        """)

        # VA03: Trusted user confirmations
        conn.execute("""
            CREATE TABLE IF NOT EXISTS approved_actions (
                action_id TEXT PRIMARY KEY,
                employee_id TEXT NOT NULL,
                tool_name TEXT NOT NULL,
                payload_hash TEXT NOT NULL,
                approved_at TEXT NOT NULL
            )
        """)

        # VA03: Persisted action receipts
        conn.execute("""
            CREATE TABLE IF NOT EXISTS action_receipts (
                action_id TEXT PRIMARY KEY,
                employee_id TEXT NOT NULL,
                tool_name TEXT NOT NULL,
                payload_hash TEXT NOT NULL,
                result_json TEXT NOT NULL,

                FOREIGN KEY (action_id)
                    REFERENCES approved_actions(action_id)
            )
        """)

        # VA04: Maintenance tickets
        conn.execute("""
            CREATE TABLE IF NOT EXISTS maintenance_tickets (
                ticket_id TEXT PRIMARY KEY,
                employee_id TEXT NOT NULL,
                room_id INTEGER NOT NULL,
                issue TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'OPEN',
                created_at TEXT NOT NULL,

                FOREIGN KEY (room_id)
                    REFERENCES rooms(room_id)
            )
        """)

        # Index for retrieving room-related tickets
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_maintenance_room
            ON maintenance_tickets (room_id, status)
        """)

        # Improve booking conflict query performance
        conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_booking_slot
            ON bookings (
                room_id,
                booking_date,
                status,
                start_time,
                end_time
            )
        """)

        rooms = [
            (1, "Kaveri", 3, 8,
             "Projector,VC", "AVAILABLE"),

            (2, "Narmada", 3, 4,
             "TV", "AVAILABLE"),

            (3, "Sahyadri", 5, 12,
             "Projector,VC", "AVAILABLE"),

            (4, "Nilgiri", 2, 6,
             "TV", "AVAILABLE"),

            (5, "Hampi", 4, 20,
             "Projector,Mic", "AVAILABLE"),

            (6, "Tungabhadra", 3, 8,
             "Projector", "MAINTENANCE")
        ]

        conn.executemany("""
            INSERT OR IGNORE INTO rooms
                (room_id, room_name, floor, capacity, equipment, status)
            VALUES (?, ?, ?, ?, ?, ?)
        """, rooms)

        conn.commit()

        print("Database initialized successfully.")
        print(
        "Database location:",
        db_path if db_path is not None else DB_PATH
        )

    finally:
        conn.close()


if __name__ == "__main__":
    initialize_database()
