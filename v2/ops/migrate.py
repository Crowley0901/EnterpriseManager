"""Import a verified SQLite recovery bundle into a new PostgreSQL schema.

Default is a transactional rehearsal; --apply commits only after exact row checks.
Existing schemas are never overwritten. Use trusted local snapshots only.
"""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
from .db import LATEST_VERSION, PG_SCHEMA, apply_script, Database
from .recovery import restore, read_only, RecoveryError

# Parent tables before child tables. Primary-key ordering is deterministic on
# both engines; the two transient authentication tables must be empty.
ORDER=(
    ("branches",("id",)),("users",("id",)),("products",("id",)),
    ("suppliers",("id",)),("stock",("branch_id","product_id")),
    ("shifts",("id",)),("sales",("id",)),("sale_lines",("sale_id","product_id")),
    ("receipts",("id",)),("receipt_lines",("receipt_id","product_id")),
    ("expenses",("id",)),("stock_transfers",("id",)),
    ("transfer_lines",("transfer_id","product_id")),("sale_returns",("id",)),
    ("return_lines",("return_id","product_id")),("stock_counts",("id",)),
    ("stock_count_lines",("count_id","product_id")),
    ("purchase_orders",("id",)),("purchase_order_lines",("order_id","product_id")),
    ("purchase_order_receipts",("receipt_id",)),("ledger",("id",)),
    ("audit",("id",)),("sessions",("token_hash",)),("login_limits",("client",)),
)
SCHEMA_NAME=re.compile(r"[a-z][a-z0-9_]{2,47}\Z")
MAX_INT=2**63-1

class MigrationError(Exception):
    pass

def validate_schema(name):
    if not SCHEMA_NAME.fullmatch(name) or name in {"public","information_schema"} or name.startswith("pg_"):
        raise MigrationError("Choose a new non-system lowercase schema name (3–48 characters).")
    return name

def row_fingerprint(rows):
    """Length-framed canonical records; no sensitive row contents in output."""
    digest=hashlib.sha256()
    count=0
    for row in rows:
        # SQLite's flexible typing can hold BLOBs or floats in typed columns;
        # refuse them rather than silently coercing values on import.
        if any(type(value) not in (str,int,type(None)) for value in row):
            raise MigrationError("Snapshot contains a non-portable field type.")
        encoded=json.dumps(list(row),ensure_ascii=False,separators=(",",":")).encode("utf-8")
        digest.update(len(encoded).to_bytes(8,"big"));digest.update(encoded)
        count+=1
    return count,digest.hexdigest()

def checked_import(bundle,dsn,schema,*,apply=False):
    validate_schema(schema)
    if not isinstance(dsn,str) or not dsn.startswith(("postgresql://","postgres://")):
        raise MigrationError("Supply a PostgreSQL connection URI through the environment.")
    try:
        import psycopg
        from psycopg import sql
    except ImportError as exc:
        raise MigrationError("Install requirements-postgres.txt before importing.") from exc
    with tempfile.TemporaryDirectory(prefix="em-migration-") as temp:
        # restore() verifies the manifest AND the private copied image. Never
        # read directly from a source file that may change during the import.
        snapshot=Path(temp)/"snapshot.db"
        manifest=restore(bundle,snapshot)
        # Upgrade only the verified private copy of an older bundle.
        if manifest["schema_version"] != LATEST_VERSION:
            Database(snapshot).init()
        try:
            with closing(read_only(snapshot)) as src, psycopg.connect(dsn,connect_timeout=10) as conn:
                # psycopg connection context commits on success, rolls back on error.
                conn.execute("SET LOCAL lock_timeout = '10s'")
                conn.execute("SET LOCAL statement_timeout = '120s'")
                if conn.execute("SELECT 1 FROM pg_catalog.pg_namespace WHERE nspname=%s",(schema,)).fetchone():
                    raise MigrationError("Target schema already exists. No existing schema can be imported over.")
                conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
                conn.execute(sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(schema)))
                apply_script(conn,PG_SCHEMA)
                conn.execute("CREATE TABLE em_schema_version(singleton INTEGER PRIMARY KEY CHECK(singleton=1),version INTEGER NOT NULL)")
                conn.execute("INSERT INTO em_schema_version VALUES(1,%s)",(LATEST_VERSION,))
                counts={}
                for table,keys in ORDER:
                    # Match the exact source column set to the known destination
                    # schema. Identifiers are quoted; all data is parameterized.
                    source_cols=[r[1] for r in src.execute(f'PRAGMA table_info("{table}")')]
                    target_cols=[r[0] for r in conn.execute("""SELECT column_name FROM information_schema.columns
                        WHERE table_schema=%s AND table_name=%s ORDER BY ordinal_position""",(schema,table))]
                    if set(source_cols)!=set(target_cols) or len(source_cols)!=len(target_cols):
                        raise MigrationError(f"Column mismatch in {table}.")
                    # Ordering is canonical in target order, not source physical order.
                    col_sql=",".join('"'+column.replace('"','""')+'"' for column in target_cols)
                    key_sql=",".join('"'+key+'"' for key in keys)
                    cursor=src.execute(f'SELECT {col_sql} FROM "{table}" ORDER BY {key_sql}')
                    statement=sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                        sql.Identifier(table),sql.SQL(",").join(map(sql.Identifier,target_cols)),
                        sql.SQL(",").join(sql.Placeholder() for _ in target_cols))
                    with conn.cursor() as dest:
                        while chunk:=cursor.fetchmany(500):
                            dest.executemany(statement,chunk)
                    # Compare every field and primary key, beyond row counts.
                    before=row_fingerprint(src.execute(f'SELECT {col_sql} FROM "{table}" ORDER BY {key_sql}'))
                    query=sql.SQL("SELECT {} FROM {} ORDER BY {}").format(sql.SQL(",").join(map(sql.Identifier,target_cols)),
                        sql.Identifier(table),sql.SQL(",").join(map(sql.Identifier,keys)))
                    with conn.cursor(name="verify_"+table) as dest:
                        dest.execute(query)
                        after=row_fingerprint(dest)
                    if before!=after or before[0]!=manifest["counts"].get(table,0):
                        raise MigrationError(f"Row verification failed for {table}.")
                    counts[table]=before[0]
                    if keys==("id",):
                        high=conn.execute(sql.SQL("SELECT MAX(id) FROM {}").format(sql.Identifier(table))).fetchone()[0]
                        next_id=max(1,(high or 0)+1)
                        if next_id>MAX_INT:
                            raise MigrationError(f"Identity exhausted in {table}.")
                        conn.execute(sql.SQL("ALTER TABLE {} ALTER COLUMN id RESTART WITH {}").format(sql.Identifier(table),sql.Literal(next_id)))
                if counts["sessions"] or counts["login_limits"]:
                    raise MigrationError("Unexpected session or rate-limit records.")
                if conn.execute("SELECT version FROM em_schema_version WHERE singleton=1").fetchone()!=(LATEST_VERSION,):
                    raise MigrationError("Destination schema version mismatch.")
                result={"mode":"applied" if apply else "rehearsal","schema":schema,"tables_verified":len(counts),"counts":counts,"sessions_copied":0}
                if not apply:
                    conn.rollback()
                return result
        except psycopg.Error as exc:
            # Driver exceptions may include connection info or data values.
            raise MigrationError(f"PostgreSQL import failed ({type(exc).__name__}, SQLSTATE {exc.sqlstate or 'unavailable'}). Transaction rolled back or commit outcome unknown; inspect the target schema before retrying.") from None

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle",required=True)
    parser.add_argument("--schema",required=True)
    parser.add_argument("--apply",action="store_true",help="Commit verified import. Default rolls back after verification.")
    args=parser.parse_args()
    try:
        result=checked_import(args.bundle,os.environ.get("EM_MIGRATION_DSN",""),args.schema,apply=args.apply)
    except (MigrationError,RecoveryError,OSError,sqlite3.Error) as exc:
        parser.error(str(exc))
    print(json.dumps(result,indent=2))

if __name__=="__main__":main()
