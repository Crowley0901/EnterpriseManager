"""Migration tests start with the actual v1 SQL, not an approximation."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from ops.db import Database, SCHEMA, LATEST_VERSION, apply_script

class MigrationTests(unittest.TestCase):
    def test_version_one_rows_preserved_and_migration_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"legacy.db"
            db=Database(path)
            conn=db.connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                apply_script(conn,SCHEMA)
                conn.execute("INSERT INTO branches VALUES(1,'Original')")
                conn.execute("INSERT INTO users VALUES(1,'owner','test-only','admin',NULL,1)")
                conn.execute("INSERT INTO products VALUES(1,'SKU','Coffee',500,1)")
                conn.execute("INSERT INTO stock VALUES(1,1,4)")
                conn.execute("INSERT INTO shifts(id,branch_id,opened_by,opened_at,opening_cents) VALUES(1,1,1,'2026-01-01',1000)")
                conn.execute("INSERT INTO sales VALUES(7,1,1,1,'S1','hash','cash',500,'2026-01-01')")
                conn.execute("INSERT INTO sale_lines VALUES(7,1,1,500)")
                conn.execute("INSERT INTO ledger VALUES(9,1,1,1,-1,'sale',7,'2026-01-01')")
                conn.execute("INSERT INTO expenses VALUES(8,1,1,1,'Fuel','Transport','cash',100,'2026-01-01')")
                conn.commit()
            finally:
                conn.close()
            db.init()
            db.init()
            with db.read() as conn:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0],LATEST_VERSION)
                self.assertIsNone(conn.execute("PRAGMA foreign_key_check").fetchone())
                expense=dict(conn.execute("SELECT * FROM expenses").fetchone())
                self.assertEqual((expense["id"],expense["amount_cents"],expense["reference"]),(8,100,"legacy-expense-8"))
                self.assertEqual(conn.execute("SELECT id,delta FROM ledger").fetchone()[:],(9,-1))
                self.assertEqual(conn.execute("SELECT quantity FROM stock").fetchone()[0],4)
                self.assertEqual(conn.execute("SELECT id FROM sales").fetchone()[0],7)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM stock_transfers").fetchone()[0],0)

    def test_future_version_rejected_without_modification(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"future.db"
            with sqlite3.connect(path) as conn:
                conn.execute("PRAGMA user_version=99")
            with self.assertRaises(RuntimeError):
                Database(path).init()
            with sqlite3.connect(path) as conn:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0],99)
