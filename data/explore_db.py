"""Explore the Northwind SQLite database: tables, row counts, columns and order date range."""
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent / "northwind.db"


def main() -> None:
    # Open the database in read-only mode
    conn = sqlite3.connect(f"file:{DB_PATH.as_posix()}?mode=ro", uri=True)
    cur = conn.cursor()

    tables = [row[0] for row in cur.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]

    print("=== Tables and row counts ===")
    for t in tables:
        count = cur.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
        print(f"{t:25} {count:>8}")

    print("\n=== Columns per table ===")
    for t in tables:
        cols = [row[1] for row in cur.execute(f'PRAGMA table_info("{t}")')]
        print(f"{t}: {', '.join(cols)}")

    print("\n=== Order date range ===")
    first, last = cur.execute("SELECT MIN(OrderDate), MAX(OrderDate) FROM Orders").fetchone()
    print(f"First order: {first}")
    print(f"Last order:  {last}")

    conn.close()


if __name__ == "__main__":
    main()