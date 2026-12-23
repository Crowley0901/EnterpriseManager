"""Connection boundaries and transaction management."""
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = Path(__file__).with_name("schema.sql")

def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")

class Database:
    def __init__(self, path):
        self.path = str(path)

    def connect(self):
        conn = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=10000")
        return conn

    def init(self):
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                conn.executescript("BEGIN IMMEDIATE;\n" + SCHEMA.read_text() + "\nCOMMIT;")
            elif version != 1:
                raise RuntimeError(f"Unsupported schema version: {version}")
        conn.close()

    @contextmanager
    def read(self):
        conn = self.connect()
        try:
            conn.execute("BEGIN")
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    @contextmanager
    def write(self):
        conn = self.connect()
        try:
            # Reserve the write lock before reading inventory or cash state.
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

def rows(conn, query, args=()):
    return [dict(row) for row in conn.execute(query, args)]

def one(conn, query, args=()):
    row = conn.execute(query, args).fetchone()
    return dict(row) if row is not None else None
