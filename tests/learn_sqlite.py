
import sqlite3

# Step 1: Connect to the database
conn = sqlite3.connect("practice.db")

# Step 2: Create a cursor
cursor = conn.cursor()

# Step 3: Create a table
cursor.execute("""
    CREATE TABLE IF NOT EXISTS rooms (
        room_id INTEGER PRIMARY KEY,
        room_name TEXT NOT NULL,
        capacity INTEGER NOT NULL,
        status TEXT NOT NULL
    )
""")

# Step 4: Save the changes
conn.commit()

# Step 5: Close the connection
conn.close()

print("Rooms table created successfully!")
