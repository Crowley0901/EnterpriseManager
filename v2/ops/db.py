"""Connection boundaries and transaction management."""
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = Path(__file__).with_name("schema.sql")
MIGRATION_2 = Path(__file__).with_name("migrations") / "002_operations.sql"
LATEST_VERSION = 2

def apply_script(conn, path):
    """Execute complete statements without sqlite3.executescript's implicit COMMIT."""
    buffer = ""
    for line in path.read_text(encoding="utf-8").splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            conn.execute(buffer)
            buffer = ""
    if buffer.strip():
        raise RuntimeError(f"Incomplete SQL statement in {path.name}")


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
        conn = self.connect()
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            # Read the version only after obtaining the writer lock; two startup
            # processes cannot both migrate the same database.
            conn.execute("BEGIN IMMEDIATE")
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version < 0 or version > LATEST_VERSION:
                raise RuntimeError(f"Unsupported schema version: {version}")
            if version == 0:
                apply_script(conn, SCHEMA)
                version = 1
            if version == 1:
                apply_script(conn, MIGRATION_2)
            if conn.execute("PRAGMA user_version").fetchone()[0] != LATEST_VERSION:
                raise RuntimeError("Migration version mismatch")
            if conn.execute("PRAGMA foreign_key_check").fetchone():
                raise RuntimeError("Foreign key violation after migration")
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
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
