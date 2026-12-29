"""Connection boundaries and transaction management."""
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = Path(__file__).with_name("schema.sql")
MIGRATION_2 = Path(__file__).with_name("migrations") / "002_operations.sql"
MIGRATION_3 = Path(__file__).with_name("migrations") / "003_stock_counts.sql"
PG_MIGRATION_3 = Path(__file__).with_name("migrations") / "003_stock_counts_postgres.sql"
MIGRATION_4 = Path(__file__).with_name("migrations") / "004_purchase_orders.sql"
PG_MIGRATION_4 = Path(__file__).with_name("migrations") / "004_purchase_orders_postgres.sql"
LATEST_VERSION = 4
PG_SCHEMA = Path(__file__).with_name("postgres_schema.sql")

class IntegrityConflict(Exception):
    """Backend-neutral constraint failure."""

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
        self.is_postgres = self.path.startswith(("postgresql://", "postgres://"))

    def connect(self):
        if self.is_postgres:
            from .postgres import connect
            return connect(self.path)
        conn = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=10000")
        return conn

    def init(self):
        if self.is_postgres:
            return self.init_postgres()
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
                version = 2
            if version == 2:
                apply_script(conn, MIGRATION_3)
                version = 3
            if version == 3:
                apply_script(conn, MIGRATION_4)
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

    def lock_postgres(self, conn):
        # Serialize application writers within the same database/schema.
        # The transaction releases the lock on commit, rollback or disconnect.
        conn.execute("SET LOCAL lock_timeout = '10s'")
        conn.execute("SELECT pg_advisory_xact_lock(194761032, hashtext(current_schema()))")

    def init_postgres(self):
        with self.write() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS em_schema_version (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                version INTEGER NOT NULL)""")
            row = one(conn, "SELECT version FROM em_schema_version WHERE singleton=1")
            if row is None:
                apply_script(conn, PG_SCHEMA)
                conn.execute("INSERT INTO em_schema_version VALUES(1,?)", (LATEST_VERSION,))
            else:
                version = row["version"]
                if version == 2:
                    apply_script(conn, PG_MIGRATION_3)
                    version = 3
                if version == 3:
                    apply_script(conn, PG_MIGRATION_4)
                    version = 4
                if version != LATEST_VERSION:
                    raise RuntimeError(f"Unsupported PostgreSQL schema version: {version}")
                if version != row["version"]:
                    conn.execute("UPDATE em_schema_version SET version=? WHERE singleton=1", (version,))

    @contextmanager
    def read(self):
        conn = self.connect()
        try:
            if self.is_postgres:
                conn.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
            else:
                conn.execute("BEGIN")
            yield conn
            conn.commit()
        except sqlite3.IntegrityError as exc:
            conn.rollback()
            raise IntegrityConflict() from exc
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
            if self.is_postgres:
                conn.execute("BEGIN ISOLATION LEVEL READ COMMITTED")
                self.lock_postgres(conn)
            else:
                conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except sqlite3.IntegrityError as exc:
            conn.rollback()
            raise IntegrityConflict() from exc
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
