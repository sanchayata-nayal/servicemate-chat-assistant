
import sqlite3

conn = sqlite3.connect("practice.db")

cursor = conn.cursor()

rooms = [
    (1, "Kaveri", 8, "AVAILABLE"),
    (2, "Narmada", 4, "AVAILABLE"),
    (3, "Sahyadri", 12, "AVAILABLE"),
    (4, "Nilgiri", 6, "AVAILABLE"),
    (5, "Hampi", 20, "AVAILABLE"),
    (6, "Tungabhadra", 8, "MAINTENANCE")
]

cursor.executemany("""
    INSERT OR IGNORE INTO rooms
    (room_id, room_name, capacity, status)
    VALUES (?, ?, ?, ?)
""", rooms)

conn.commit()

conn.close()

print("All room insertions completed!")
