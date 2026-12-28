"""PostgreSQL boundary. Driver is optional for SQLite-only installations."""
from decimal import Decimal

from .db import IntegrityConflict

def connect(dsn):
    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError as exc:
        raise RuntimeError("Install requirements-postgres.txt to use PostgreSQL.") from exc

    def row_factory(cursor):
        make_dict = dict_row(cursor)
        def convert(values):
            # SUM(bigint) returns numeric in PostgreSQL. Our schema uses integer
            # cents and counts only, so preserve the integer JSON/CSV contract.
            return {k: int(v) if isinstance(v, Decimal) and v == v.to_integral_value() else v
                    for k, v in make_dict(values).items()}
        return convert

    raw = psycopg.connect(dsn, autocommit=True, connect_timeout=10, row_factory=row_factory)
    return Connection(raw, psycopg.IntegrityError)

class Row(dict):
    def __getitem__(self, key):
        if isinstance(key, int):
            return tuple(self.values())[key]
        return super().__getitem__(key)

class Cursor:
    def __init__(self, cursor):
        self.cursor = cursor

    @property
    def rowcount(self):
        return self.cursor.rowcount

    def fetchone(self):
        row = self.cursor.fetchone()
        return None if row is None else Row(row)

    def __iter__(self):
        return (Row(row) for row in self.cursor)

class Connection:
    def __init__(self, raw, integrity_error):
        self.raw = raw
        self.integrity_error = integrity_error

    def execute(self, query, args=()):
        # All statements are application-owned SQL with qmark parameters.
        # User input is passed only in args, never interpolated into SQL.
        try:
            return Cursor(self.raw.execute(query.replace("?", "%s"), args or None))
        except self.integrity_error as exc:
            raise IntegrityConflict() from exc

    def executemany(self, query, args):
        try:
            with self.raw.cursor() as cursor:
                cursor.executemany(query.replace("?", "%s"), args)
        except self.integrity_error as exc:
            raise IntegrityConflict() from exc

    def commit(self):
        self.raw.execute("COMMIT")

    def rollback(self):
        self.raw.execute("ROLLBACK")

    def close(self):
        self.raw.close()
