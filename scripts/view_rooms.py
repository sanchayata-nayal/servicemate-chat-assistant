
from servicemate.tools.database import get_connection


def view_rooms():

    conn = get_connection()

    try:
        rooms = conn.execute(
            "SELECT * FROM rooms ORDER BY room_id"
        ).fetchall()

        print("\nSERVICEMATE - GROUP 111")
        print("-" * 75)

        for room in rooms:
            print(
                room["room_id"],
                room["room_name"],
                room["floor"],
                room["capacity"],
                room["equipment"],
                room["status"],
                sep=" | "
            )

        print("-" * 75)
        print("Total rooms:", len(rooms))

    finally:
        conn.close()


if __name__ == "__main__":
    view_rooms()
