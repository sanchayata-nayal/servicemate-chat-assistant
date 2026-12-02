
import argparse
import sqlite3
import json

from pathlib import Path


def inspect_database(db_path):

    path = Path(db_path).resolve()

    if not path.is_file():

        raise FileNotFoundError(path)

    conn = sqlite3.connect(
        path.as_uri() + "?mode=ro",
        uri=True
    )

    conn.row_factory = sqlite3.Row

    try:

        conn.execute("PRAGMA query_only = ON")

        print("DATABASE:", path)

        tables = [
            row["name"]
            for row in conn.execute(
                """
                SELECT name
                FROM sqlite_master
                WHERE type = 'table'
                ORDER BY name
                """
            )
        ]

        print("AVAILABLE TABLES:", tables)

        for table in [
            "bookings",
            "action_receipts"
        ]:

            print("\n" + "=" * 60)
            print("TABLE:", table)
            print("=" * 60)

            if table not in tables:

                print("Table not found.")
                continue

            rows = conn.execute(
                f"SELECT * FROM {table}"
            ).fetchall()

            print("TOTAL ROWS:", len(rows))

            for row in rows:

                print(
                    json.dumps(
                        dict(row),
                        indent=2,
                        default=str
                    )
                )

    finally:

        conn.close()


if __name__ == "__main__":

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "db_path",
        help="Path to an existing SQLite database"
    )

    args = parser.parse_args()

    inspect_database(args.db_path)
