import sqlite3
from pathlib import Path


def apply_schema(database_path: str | Path, schema_paths: list[str | Path]) -> None:
    """Create an SQLite database by applying ordered schema scripts."""
    connection = sqlite3.connect(database_path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        for schema_path in schema_paths:
            connection.executescript(Path(schema_path).read_text(encoding="utf-8"))
        connection.commit()
    finally:
        connection.close()
