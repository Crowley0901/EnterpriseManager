"""Migration validation and PostgreSQL 16 integration (real CI service)."""
import os
import tempfile
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from fastapi.testclient import TestClient
from ops.api import create_app,COOKIE
from ops.db import Database,SCHEMA,MIGRATION_2,apply_script,LATEST_VERSION
from ops.seed import bootstrap
from ops.security import issue_session
from ops.recovery import backup,RecoveryError
from ops.migrate import checked_import,validate_schema,row_fingerprint,MigrationError,MAX_INT

PASSWORD="fictional-import-password-123"
HEADERS={"X-EM-Request":"1"}
PG=os.environ.get("EM_TEST_PG_DSN")

class ImportValidationTests(unittest.TestCase):
    def test_schema_validation_rejects_system_names_and_sql(self):
        for name in ("public","pg_catalog","information_schema","a;drop","TEST","x"):
            with self.subTest(name=name),self.assertRaises(MigrationError):
                validate_schema(name)
        self.assertEqual(validate_schema("em_import"),"em_import")

    def test_fingerprint_is_typed_ordered_and_length_framed(self):
        self.assertNotEqual(row_fingerprint([(1,"2")]),row_fingerprint([("1",2)]))
        self.assertNotEqual(row_fingerprint([(1,),(2,)]),row_fingerprint([(2,),(1,)]))
        self.assertNotEqual(row_fingerprint([("ab","c")]),row_fingerprint([("a","bc")]))
        with self.assertRaises(MigrationError):
            row_fingerprint([(1.5,)])

    def test_invalid_dsn_refused_before_touching_snapshot(self):
        with self.assertRaisesRegex(MigrationError,"connection URI"):
            checked_import("/missing","sqlite:///test","em_import")

@unittest.skipUnless(PG,"Requires the PostgreSQL CI service")
class PostgreSQLImportTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg import sql
        self.psycopg=psycopg;self.sql=sql
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.source=self.root/"source.db";self.bundle=self.root/"snapshot"
        self.schema="em_import_"+uuid.uuid4().hex[:24]
        self.addCleanup(self.drop)
        self.db=Database(self.source);bootstrap(self.db,"owner",PASSWORD,demo=True)
        self.original=TestClient(create_app(str(self.source)),headers=HEADERS);self.addCleanup(self.original.close)
        self.assertEqual(self.original.post("/api/auth/login",json={"username":"owner","password":PASSWORD}).status_code,200)
        self.assertEqual(self.original.post("/api/branches/1/transfers",json={"destination_branch_id":2,"reference":"T-IMPORT","note":"Sample","lines":[{"product_id":1,"quantity":1}]}).status_code,201)
        self.assertEqual(self.original.post("/api/branches/1/returns",json={"sale_id":1,"reference":"R-IMPORT","reason":"Sample","lines":[{"product_id":1,"quantity":1}]}).status_code,201)
        self.assertEqual(self.original.post("/api/branches/1/expenses",json={"reference":"E-IMPORT","description":"Sample","category":"Other","method":"cash","amount_cents":100}).status_code,201)
        with self.db.write() as conn:
            self.old_token=issue_session(conn,1)
        self.scoped=PG+("&" if "?" in PG else "?")+urlencode({"options":"-csearch_path="+self.schema})

    def drop(self):
        with self.psycopg.connect(PG,autocommit=True) as conn:
            conn.execute(self.sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(self.sql.Identifier(self.schema)))

    def exists(self):
        with self.psycopg.connect(PG) as conn:
            return bool(conn.execute("SELECT 1 FROM pg_namespace WHERE nspname=%s",(self.schema,)).fetchone())

    def test_rehearsal_rolls_back_then_apply_and_use_imported_api(self):
        first=self.original.get("/api/branches/1/stock-counts/snapshot").json()[0]
        line={k:first[k] for k in ("product_id","expected_quantity","expected_movement_id")}
        line["counted_quantity"]=line["expected_quantity"]+1
        count=self.original.post("/api/branches/1/stock-counts",json={"reference":"IMPORT-COUNT","reason":"Fictional inventory count","lines":[line]})
        self.assertEqual(count.status_code,201)
        root="/api/branches/1/purchase-orders"
        order=self.original.post(root,json={"reference":"PO-IMPORT","supplier_id":1,"lines":[{"product_id":1,"quantity":5,"cost_cents":100}]})
        self.assertEqual(order.status_code,201,order.text)
        ident=order.json()["id"]
        received=self.original.post(root+f"/{ident}/deliveries",json={"reference":"DEL-IMPORT","lines":[{"product_id":1,"quantity":2}]})
        self.assertEqual(received.status_code,201,received.text)
        original_order=self.original.get(root+f"/{ident}").json()
        original_receipts=self.original.get(root+f"/{ident}/receipts").json()
        original_inventory=self.original.get("/api/branches/1/inventory").json()
        today=datetime.now(timezone.utc).date().isoformat()
        report_params={"start":today,"end":today}
        report=self.original.get("/api/branches/1/report",params=report_params)
        self.assertEqual(report.status_code,200)
        original_report=report.json()
        m=backup(self.source,self.bundle)
        dry=checked_import(self.bundle,PG,self.schema)
        self.assertEqual(dry["mode"],"rehearsal");self.assertFalse(self.exists())
        self.assertEqual(dry["counts"],m["counts"])
        live=checked_import(self.bundle,PG,self.schema,apply=True)
        self.assertEqual(live["counts"],m["counts"]);self.assertTrue(self.exists())
        restored=TestClient(create_app(self.scoped),headers=HEADERS,cookies={COOKIE:self.old_token})
        self.addCleanup(restored.close)
        self.assertEqual(restored.get("/api/branches/1/inventory").status_code,401)
        self.assertEqual(restored.post("/api/auth/login",json={"username":"owner","password":PASSWORD}).status_code,200)
        self.assertEqual(restored.get("/api/branches/1/inventory").json(),original_inventory)
        self.assertEqual(restored.get("/api/branches/1/report",params=report_params).json(),original_report)
        self.assertEqual(restored.get(root+f"/{ident}").json(),original_order)
        self.assertEqual(restored.get(root+f"/{ident}/receipts").json(),original_receipts)
        self.assertEqual(restored.post(root+f"/{ident}/deliveries",json={"reference":"DEL-IMPORT","lines":[{"product_id":1,"quantity":2}]}).status_code,200)
        final=restored.post(root+f"/{ident}/deliveries",json={"reference":"AFTER-DEL-IMPORT","lines":[{"product_id":1,"quantity":3}]})
        self.assertEqual(final.status_code,201,final.text)
        self.assertEqual(final.json()["order"]["status"],"received")
        next_order=restored.post(root,json={"reference":"PO-AFTER-IMPORT","supplier_id":1,"lines":[{"product_id":1,"quantity":1,"cost_cents":100}]})
        self.assertEqual(next_order.status_code,201,next_order.text)
        self.assertGreater(next_order.json()["id"],ident)
        count_detail=restored.get("/api/branches/1/stock-counts/"+str(count.json()["id"])).json()
        self.assertEqual(count_detail["lines"],count.json()["lines"])
        next_snapshot=restored.get("/api/branches/1/stock-counts/snapshot").json()[0]
        next_line={k:next_snapshot[k] for k in ("product_id","expected_quantity","expected_movement_id")}
        next_line["counted_quantity"]=next_line["expected_quantity"]-1
        next_count=restored.post("/api/branches/1/stock-counts",json={"reference":"AFTER-IMPORT","reason":"Second inventory count","lines":[next_line]})
        self.assertEqual(next_count.status_code,201)
        self.assertGreater(next_count.json()["id"],count.json()["id"])
        self.assertEqual(restored.post("/api/products",json={"sku":"AFTER","name":"After import","price_cents":100,"reorder_level":2}).status_code,201)
        with Database(self.scoped).read() as conn:
            self.assertEqual(conn.execute("SELECT id FROM products WHERE sku='AFTER'").fetchone()[0],6)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sale_returns").fetchone()[0],1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM stock_transfers").fetchone()[0],1)
        with self.assertRaisesRegex(MigrationError,"already exists"):
            checked_import(self.bundle,PG,self.schema,apply=True)

    def test_existing_postgres_v2_schema_upgrades_in_place(self):
        with self.psycopg.connect(PG,autocommit=True) as conn:
            conn.execute(self.sql.SQL("CREATE SCHEMA {}").format(self.sql.Identifier(self.schema)))
        db=Database(self.scoped)
        db.init()
        # Remove the v4 and v3 additions to simulate an existing v2 instance with data.
        with db.write() as conn:
            conn.execute("DROP TABLE purchase_order_receipts")
            conn.execute("DROP TABLE purchase_order_lines")
            conn.execute("DROP TABLE purchase_orders")
            conn.execute("DROP TABLE stock_count_lines")
            conn.execute("DROP TABLE stock_counts")
            conn.execute("DROP INDEX ledger_product_version")
            conn.execute("ALTER TABLE ledger DROP CONSTRAINT ledger_reason_check")
            conn.execute("ALTER TABLE ledger ADD CONSTRAINT ledger_reason_check CHECK(reason IN ('sale','receipt','return','transfer_out','transfer_in'))")
            conn.execute("UPDATE em_schema_version SET version=2")
            conn.execute("INSERT INTO branches(name) VALUES('Prior branch')")
            conn.execute("INSERT INTO users(username,password_hash,role) VALUES('prior','not-real','admin')")
            conn.execute("INSERT INTO products(sku,name,price_cents,reorder_level) VALUES('OLD','Prior product',200,1)")
            conn.execute("INSERT INTO ledger(branch_id,product_id,user_id,delta,reason,reference_id,created_at) VALUES(1,1,1,5,'receipt',1,'2026-01-01')")
        db.init();db.init()
        with db.read() as conn:
            self.assertEqual(conn.execute("SELECT version FROM em_schema_version").fetchone()[0],LATEST_VERSION)
            self.assertEqual(conn.execute("SELECT delta FROM ledger WHERE id=1").fetchone()[0],5)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM stock_counts").fetchone()[0],0)

    def test_existing_postgres_v3_schema_upgrades_without_losing_count_history(self):
        with self.psycopg.connect(PG,autocommit=True) as conn:
            conn.execute(self.sql.SQL("CREATE SCHEMA {}").format(self.sql.Identifier(self.schema)))
        db=Database(self.scoped);db.init()
        with db.write() as conn:
            for table in ("purchase_order_receipts","purchase_order_lines","purchase_orders"):
                conn.execute("DROP TABLE "+table)
            conn.execute("UPDATE em_schema_version SET version=3")
            conn.execute("INSERT INTO branches(name) VALUES('Prior')")
            conn.execute("INSERT INTO users(username,password_hash,role) VALUES('prior','test-only','admin')")
            conn.execute("INSERT INTO products(sku,name,price_cents,reorder_level) VALUES('OLD','Prior product',100,1)")
            conn.execute("INSERT INTO stock_counts(branch_id,user_id,reference,request_hash,reason,created_at) VALUES(1,1,'PREVIOUS','hash','Prior count','2026-01-01')")
            conn.execute("INSERT INTO stock_count_lines VALUES(1,1,3,2,0)")
        db.init();db.init()
        with db.read() as conn:
            self.assertEqual(conn.execute("SELECT version FROM em_schema_version").fetchone()[0],LATEST_VERSION)
            self.assertEqual(conn.execute("SELECT counted_quantity FROM stock_count_lines WHERE count_id=1").fetchone()[0],2)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM purchase_orders").fetchone()[0],0)

    def test_legacy_sqlite_bundle_imports_into_current_schema(self):
        path=self.root/"old.db"
        conn=Database(path).connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            apply_script(conn,SCHEMA);apply_script(conn,MIGRATION_2)
            conn.execute("INSERT INTO branches VALUES(4,'Legacy')")
            conn.commit()
        finally:conn.close()
        old=backup(path,self.bundle)
        self.assertEqual(old["schema_version"],2)
        result=checked_import(self.bundle,PG,self.schema,apply=True)
        self.assertEqual(result["counts"]["stock_counts"],0)
        self.assertEqual(result["counts"]["branches"],1)
        with Database(self.scoped).read() as conn:
            self.assertEqual(conn.execute("SELECT name FROM branches WHERE id=4").fetchone()[0],"Legacy")

    def test_failure_rolls_back_everything(self):
        with self.db.write() as conn:
            conn.execute("INSERT INTO products(id,sku,name,price_cents,reorder_level) VALUES(?,?,?,?,?)",(MAX_INT,"EDGE","Edge",100,0))
        backup(self.source,self.bundle)
        with self.assertRaisesRegex(MigrationError,"Identity exhausted"):
            checked_import(self.bundle,PG,self.schema,apply=True)
        self.assertFalse(self.exists())

    def test_existing_schema_never_touched(self):
        backup(self.source,self.bundle)
        with self.psycopg.connect(PG,autocommit=True) as conn:
            conn.execute(self.sql.SQL("CREATE SCHEMA {}").format(self.sql.Identifier(self.schema)))
            conn.execute(self.sql.SQL("CREATE TABLE {}.keep_me (id integer)").format(self.sql.Identifier(self.schema)))
        with self.assertRaisesRegex(MigrationError,"already exists"):
            checked_import(self.bundle,PG,self.schema,apply=True)
        with self.psycopg.connect(PG) as conn:
            self.assertIsNotNone(conn.execute("SELECT to_regclass(%s)",(self.schema+".keep_me",)).fetchone()[0])
