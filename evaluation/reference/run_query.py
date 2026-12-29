"""Run a reference query on the Northwind database (read-only) and save the result.

Usage (from the project folder):
    python evaluation/reference/run_query.py N1                 run N1.sql and save N1.csv
    python evaluation/reference/run_query.py checks/N1_check    run a check query
    python evaluation/reference/run_query.py --verify           re-run every answer, change nothing
"""

import csv
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DB_PATH = HERE.parents[1] / "data" / "northwind.db"


def run_sql(sql_path: Path) -> list[list[str]]:
    """Return the header and the rows of one query, as the text that goes into the CSV."""
    connection = sqlite3.connect(f"{DB_PATH.as_uri()}?mode=ro", uri=True)
    try:
        cursor = connection.execute(sql_path.read_text(encoding="utf-8-sig"))
        if cursor.description is None:
            raise ValueError(f"{sql_path.name} is empty or is not a SELECT")
        header = [column[0] for column in cursor.description]
        rows = [["" if value is None else str(value) for value in row] for row in cursor]
    finally:
        connection.close()
    return [header, *rows]


def print_table(table: list[list[str]]) -> None:
    """Print the header and the rows as aligned columns."""
    widths = [max(len(line[i]) for line in table) for i in range(len(table[0]))]
    for number, line in enumerate(table):
        print(" | ".join(value.ljust(width) for value, width in zip(line, widths, strict=True)))
        if number == 0:
            print("-+-".join("-" * width for width in widths))
    print(f"\n{len(table) - 1} rows")


def verify() -> int:
    """Re-run every answer and compare it to its CSV. Return 0 if all of them match."""
    different = 0
    sql_paths = sorted(HERE.glob("*.sql"))
    for sql_path in sql_paths:
        with sql_path.with_suffix(".csv").open(encoding="utf-8-sig", newline="") as file:
            saved = list(csv.reader(file))
        matches = run_sql(sql_path) == saved
        different += not matches
        print(f"{sql_path.stem}: {'OK' if matches else 'DIFFERENT'}")
    print(f"\n{len(sql_paths) - different} of {len(sql_paths)} match")
    return 1 if different else 0


def main() -> int:
    """Run the query named on the command line, or verify all of them."""
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if len(sys.argv) != 2:
        print(__doc__)
        return 1
    if not DB_PATH.is_file():
        print(f"Database not found: {DB_PATH}")
        return 1

    sql_path = HERE / f"{sys.argv[1].removesuffix('.sql')}.sql"
    try:
        if sys.argv[1] == "--verify":
            return verify()
        table = run_sql(sql_path)
    except (OSError, ValueError, sqlite3.Error, sqlite3.Warning) as error:
        print(f"Error: {error}")
        return 1

    print_table(table)
    csv_path = sql_path.with_suffix(".csv")
    with csv_path.open("w", newline="", encoding="utf-8-sig") as file:
        csv.writer(file).writerows(table)
    print(f"Saved to {csv_path.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
