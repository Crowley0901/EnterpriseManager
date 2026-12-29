"""Verified SQLite snapshots and recovery to a new database path.

For trusted local data only. PostgreSQL requires a separate native recovery plan.
"""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import time
from .db import LATEST_VERSION

FORMAT=1
DATA="operations.db"
MANIFEST="manifest.json"
TABLES_V2={"branches","users","sessions","login_limits","products","stock","suppliers",
        "shifts","sales","sale_lines","receipts","receipt_lines","expenses","ledger",
        "audit","stock_transfers","transfer_lines","sale_returns","return_lines"}
TABLES_V3=TABLES_V2 | {"stock_counts","stock_count_lines"}
TABLES=TABLES_V3 | {"purchase_orders","purchase_order_lines","purchase_order_receipts"}
MAX_MANIFEST=16384

class RecoveryError(Exception):
    pass

def file_hash(path):
    h=hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda:stream.read(1024*1024),b""):
            h.update(block)
    return h.hexdigest()

def local_path(value):
    if str(value).startswith(("postgres://","postgresql://")):
        raise RecoveryError("This utility supports SQLite only.")
    return Path(value).expanduser().absolute()

def regular(path):
    if path.is_symlink() or not path.is_file():
        raise RecoveryError("Expected a regular local file, not a symbolic link.")
    return path

def read_only(path, *, immutable=False):
    # URI encoding escapes filename delimiters such as '?' and '#'.
    return sqlite3.connect(regular(path).resolve().as_uri()+"?mode=ro"+("&immutable=1" if immutable else ""),uri=True,timeout=5)

def check_database(conn, *, sanitized=False):
    version=conn.execute("PRAGMA user_version").fetchone()[0]
    if version not in (2,3,LATEST_VERSION):
        raise RecoveryError("Unsupported SQLite application schema version.")
    present={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    tables={2:TABLES_V2,3:TABLES_V3,LATEST_VERSION:TABLES}[version]
    if not tables.issubset(present):
        raise RecoveryError("Database does not contain the complete operations schema.")
    if conn.execute("PRAGMA integrity_check").fetchall()!=[("ok",)]:
        raise RecoveryError("SQLite integrity check failed.")
    if conn.execute("PRAGMA foreign_key_check").fetchone():
        raise RecoveryError("SQLite foreign key check failed.")
    # Read counts from the same verified snapshot; no names or credentials are exported.
    counts={table:conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0] for table in sorted(tables)}
    if sanitized and (counts["sessions"] or counts["login_limits"]):
        raise RecoveryError("Snapshot contains transient authentication state.")
    return counts

def sync_file(path):
    with path.open("rb") as stream:
        os.fsync(stream.fileno())

def exclusive_file(path):
    fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    os.close(fd)

def backup(source,bundle):
    source=regular(local_path(source));bundle=local_path(bundle)
    # The output directory must be new. Never delete or update a previous backup.
    bundle.mkdir(mode=0o700,parents=False,exist_ok=False)
    snapshot=bundle/DATA
    try:
        exclusive_file(snapshot)
        deadline=time.monotonic()+60
        def progress(status,remaining,total):
            if time.monotonic()>deadline:
                raise RecoveryError("Snapshot timed out; retry during a quieter interval.")
        with closing(read_only(source)) as src, closing(sqlite3.connect(snapshot,timeout=5)) as dest:
            src.backup(dest,pages=256,progress=progress,sleep=.1)
            # Portable single-file image, with fresh sign-in required after recovery.
            dest.execute("PRAGMA journal_mode=DELETE")
            check_database(dest)
            dest.execute("DELETE FROM sessions")
            dest.execute("DELETE FROM login_limits")
            dest.commit()
            counts=check_database(dest,sanitized=True)
            version=dest.execute("PRAGMA user_version").fetchone()[0]
        sync_file(snapshot)
        manifest={"format":FORMAT,"application":"Enterprise Manager v2","schema_version":version,
                  "created_at":datetime.now(timezone.utc).isoformat(),"file":DATA,
                  "bytes":snapshot.stat().st_size,"sha256":file_hash(snapshot),"counts":counts}
        path=bundle/MANIFEST
        exclusive_file(path)
        # The manifest is the completion marker. Interrupted snapshots are rejected.
        with path.open("w",encoding="utf-8") as out:
            json.dump(manifest,out,indent=2);out.write("\n");out.flush();os.fsync(out.fileno())
        verify(bundle)
        return manifest
    except BaseException:
        # Only remove the newly created output bundle; never touch the original.
        shutil.rmtree(bundle,ignore_errors=True)
        raise

def verify(bundle):
    bundle=local_path(bundle)
    if bundle.is_symlink() or not bundle.is_dir():
        raise RecoveryError("Expected a local snapshot directory.")
    path=regular(bundle/MANIFEST)
    if path.stat().st_size>MAX_MANIFEST:
        raise RecoveryError("Manifest is too large.")
    try:
        m=json.loads(path.read_text(encoding="utf-8"))
    except (ValueError,UnicodeError) as exc:
        raise RecoveryError("Invalid snapshot manifest.") from exc
    if not isinstance(m,dict) or m.get("format")!=FORMAT or m.get("application")!="Enterprise Manager v2" or m.get("schema_version") not in (2,3,LATEST_VERSION) or m.get("file")!=DATA:
        raise RecoveryError("Unsupported or incomplete snapshot manifest.")
    if {p.name for p in bundle.iterdir()}!={DATA,MANIFEST}:
        raise RecoveryError("Snapshot directory contains unexpected files.")
    snapshot=regular(bundle/DATA)
    if type(m.get("bytes")) is not int or snapshot.stat().st_size!=m["bytes"] or file_hash(snapshot)!=m.get("sha256"):
        raise RecoveryError("Snapshot checksum or file size mismatch.")
    # Immutable mode deliberately ignores external WAL files; only the verified
    # standalone image is read. Snapshots are not edited after creation.
    with closing(read_only(snapshot,immutable=True)) as conn:
        counts=check_database(conn,sanitized=True)
        if conn.execute("PRAGMA user_version").fetchone()[0]!=m["schema_version"]:
            raise RecoveryError("Snapshot schema version differs from the manifest.")
    if counts!=m.get("counts"):
        raise RecoveryError("Snapshot record counts differ from the manifest.")
    return m

def restore(bundle,target):
    bundle=local_path(bundle);target=local_path(target)
    manifest=verify(bundle)
    if target.exists() or target.is_symlink() or any(Path(str(target)+suffix).exists() or Path(str(target)+suffix).is_symlink() for suffix in ("-wal","-shm","-journal")):
        raise RecoveryError("Choose a new database path without existing database or sidecar files.")
    if not target.parent.is_dir():
        raise RecoveryError("Target parent directory must exist.")
    fd,temp=tempfile.mkstemp(prefix=".em-restore-",suffix=".db",dir=target.parent)
    candidate=Path(temp)
    try:
        with os.fdopen(fd,"wb") as output,(bundle/DATA).open("rb") as source:
            shutil.copyfileobj(source,output);output.flush();os.fsync(output.fileno())
        # Check the copied image too: the source may have changed after verification.
        if candidate.stat().st_size!=manifest["bytes"] or file_hash(candidate)!=manifest["sha256"]:
            raise RecoveryError("Snapshot changed while being copied.")
        with closing(read_only(candidate,immutable=True)) as conn:
            if check_database(conn,sanitized=True)!=manifest["counts"]:
                raise RecoveryError("Restored record counts do not match.")
        # Publish atomically without overwriting an existing file, even on a race.
        # Requires same-filesystem hard-link support; otherwise fails safely.
        os.link(candidate,target)
        return manifest
    finally:
        candidate.unlink(missing_ok=True)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="command",required=True)
    create=sub.add_parser("backup");create.add_argument("--source",required=True);create.add_argument("--bundle",required=True)
    inspect=sub.add_parser("verify");inspect.add_argument("--bundle",required=True)
    recover=sub.add_parser("restore");recover.add_argument("--bundle",required=True);recover.add_argument("--target",required=True)
    args=parser.parse_args()
    try:
        if args.command=="backup":result=backup(args.source,args.bundle)
        elif args.command=="verify":result=verify(args.bundle)
        else:result=restore(args.bundle,args.target)
    except (RecoveryError,OSError,sqlite3.Error) as exc:
        parser.error(str(exc))
    print(json.dumps({"status":"verified","schema_version":result["schema_version"],"bytes":result["bytes"],
                      "sha256":result["sha256"],"counts":result["counts"]},indent=2))

if __name__=="__main__":
    main()
