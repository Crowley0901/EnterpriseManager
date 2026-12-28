"""SQLite recovery drills, including an actual restored API session."""
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient
from ops.api import create_app,COOKIE
from ops.db import Database
from ops.security import hash_password, issue_session
from ops.seed import bootstrap
from ops.recovery import backup,verify,restore,RecoveryError,DATA,MANIFEST

PASSWORD="fictional-recovery-password-123"
HEADERS={"X-EM-Request":"1"}

class SQLiteRecoveryTests(unittest.TestCase):
    # These tests deliberately exercise SQLite even in the PostgreSQL CI job.
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.source=self.root/"source #1.db"
        self.bundle=self.root/"snapshot"
        self.target=self.root/"restored.db"
        self.db=Database(self.source)
        bootstrap(self.db,"owner",PASSWORD,demo=True)

    def test_restore_drill_preserves_business_data_and_reauthenticates(self):
        with self.db.write() as conn:
            token=issue_session(conn,1)
            conn.execute("INSERT INTO login_limits VALUES('test',1,2)")
        original=TestClient(create_app(str(self.source)),headers=HEADERS)
        self.addCleanup(original.close)
        self.assertEqual(original.post("/api/auth/login",json={"username":"owner","password":PASSWORD}).status_code,200)
        before=original.get("/api/branches/1/inventory").json()
        m=backup(self.source,self.bundle)
        self.assertEqual(m["counts"]["sales"],1)
        self.assertEqual(m["counts"]["sessions"],0)
        self.assertEqual(m["counts"]["login_limits"],0)
        self.assertEqual(verify(self.bundle),m)
        with self.db.read() as conn:
            self.assertGreater(conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0],0)
        # A subsequent business write is not part of the earlier snapshot.
        with self.db.write() as conn:
            conn.execute("UPDATE products SET price_cents=900 WHERE id=1")
        restore(self.bundle,self.target)
        recovered=TestClient(create_app(str(self.target)),headers=HEADERS,cookies={COOKIE:token})
        self.addCleanup(recovered.close)
        self.assertEqual(recovered.get("/api/branches/1/inventory").status_code,401)
        self.assertEqual(recovered.post("/api/auth/login",json={"username":"owner","password":PASSWORD}).status_code,200)
        self.assertEqual(recovered.get("/api/branches/1/inventory").json(),before)
        with Database(self.target).read() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sale_lines").fetchone()[0],2)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM ledger").fetchone()[0],7)
            self.assertIsNone(conn.execute("PRAGMA foreign_key_check").fetchone())
        if os.name=="posix":
            self.assertEqual(self.target.stat().st_mode & 0o777,0o600)

    def test_online_backup_includes_committed_wal_state(self):
        conn=self.db.connect();self.addCleanup(conn.close)
        conn.execute("PRAGMA wal_autocheckpoint=0")
        conn.execute("INSERT INTO branches(name) VALUES('Wal branch')")
        self.assertTrue(Path(str(self.source)+"-wal").exists())
        m=backup(self.source,self.bundle)
        self.assertEqual(m["counts"]["branches"],3)
        self.assertFalse((self.bundle/(DATA+"-wal")).exists())
        restore(self.bundle,self.target)
        with sqlite3.connect(self.target) as recovered:
            self.assertEqual(recovered.execute("SELECT name FROM branches WHERE id=3").fetchone()[0],"Wal branch")

    def test_tampered_image_is_rejected_without_destination(self):
        backup(self.source,self.bundle)
        path=self.bundle/DATA
        with path.open("ab") as stream:stream.write(b"corruption")
        with self.assertRaisesRegex(RecoveryError,"checksum"):
            restore(self.bundle,self.target)
        self.assertFalse(self.target.exists())

    def test_manifest_counts_and_unexpected_files_are_rejected(self):
        backup(self.source,self.bundle)
        path=self.bundle/MANIFEST
        manifest=json.loads(path.read_text());manifest["counts"]["stock"]+=1
        path.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(RecoveryError,"counts"):verify(self.bundle)
        (self.bundle/"operations.db-wal").write_bytes(b"x")
        with self.assertRaisesRegex(RecoveryError,"unexpected files"):verify(self.bundle)

    def test_existing_bundles_and_destinations_are_never_replaced(self):
        backup(self.source,self.bundle);before=(self.bundle/MANIFEST).read_bytes()
        with self.assertRaises(FileExistsError):backup(self.source,self.bundle)
        self.assertEqual((self.bundle/MANIFEST).read_bytes(),before)
        self.target.write_bytes(b"keep")
        with self.assertRaisesRegex(RecoveryError,"new database path"):restore(self.bundle,self.target)
        self.assertEqual(self.target.read_bytes(),b"keep")
        self.target.unlink();Path(str(self.target)+"-wal").touch()
        with self.assertRaises(RecoveryError):restore(self.bundle,self.target)

    def test_unrelated_and_incomplete_databases_refused(self):
        other=self.root/"other.db"
        with sqlite3.connect(other) as conn:conn.execute("PRAGMA user_version=2")
        with self.assertRaisesRegex(RecoveryError,"complete operations schema"):backup(other,self.bundle)
        self.assertFalse(self.bundle.exists())
        self.bundle.mkdir()
        with self.assertRaises(RecoveryError):verify(self.bundle)
        with self.assertRaises(RecoveryError):backup("postgresql://localhost/test",self.root/"pg")

    def test_symbolic_link_image_refused(self):
        if os.name!="posix":self.skipTest("POSIX symlink test")
        backup(self.source,self.bundle)
        path=self.bundle/DATA;path.unlink();path.symlink_to(self.source)
        with self.assertRaisesRegex(RecoveryError,"symbolic link"):verify(self.bundle)

if __name__=="__main__":unittest.main()
