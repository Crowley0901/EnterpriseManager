import csv
import io
import concurrent.futures
import os
import tempfile
import time
import unittest
import uuid
from urllib.parse import urlencode
from pathlib import Path

from fastapi.testclient import TestClient

from ops.api import create_app
from ops.db import Database, one
from ops.security import digest_token, hash_password

HEADERS={"X-EM-Request":"1"}
PASSWORD="local-test-password!"
ROOT="/api/branches/1/"

class OperationsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hashed=hash_password(PASSWORD)

    def setUp(self):
        pg_dsn=os.environ.get("EM_TEST_PG_DSN")
        if pg_dsn:
            import psycopg
            from psycopg import sql
            schema="em_test_"+uuid.uuid4().hex
            with psycopg.connect(pg_dsn,autocommit=True) as conn:
                conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
            def drop_schema():
                with psycopg.connect(pg_dsn,autocommit=True) as conn:
                    conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
            self.addCleanup(drop_schema)
            self.db=Database(pg_dsn+("&" if "?" in pg_dsn else "?")+urlencode({"options":f"-csearch_path={schema}"}))
        else:
            self.temp=tempfile.TemporaryDirectory()
            self.addCleanup(self.temp.cleanup)
            self.db=Database(Path(self.temp.name)/"test.db")
        self.db.init()
        with self.db.write() as conn:
            conn.execute("INSERT INTO branches(name) VALUES('Central'),('North')")
            for role,branch in [("admin",None),("manager",1),("cashier",1),("viewer",2)]:
                conn.execute("INSERT INTO users(username,password_hash,role,branch_id) VALUES(?,?,?,?)",(role,self.hashed,role,branch))
            conn.execute("INSERT INTO products(sku,name,price_cents,reorder_level) VALUES('ONE','Coffee',450,3),('TWO','Tea',350,2)")
            conn.execute("INSERT INTO suppliers(name,contact) VALUES('Atlas','')")
            conn.execute("INSERT INTO stock VALUES(1,1,5),(1,2,2),(2,1,9)")
        self.app=create_app(self.db.path)
        self.client=self.login("admin")

    def login(self,name):
        client=TestClient(self.app,headers=HEADERS)
        self.addCleanup(client.close)
        self.assertEqual(client.post("/api/auth/login",json={"username":name,"password":PASSWORD}).status_code,200)
        return client

    def post(self,path,body,client=None):
        return (client or self.client).post(ROOT+path,json=body)

    def stock(self,product=1,branch=1):
        with self.db.read() as c:
            return one(c,"SELECT quantity FROM stock WHERE branch_id=? AND product_id=?",(branch,product))["quantity"]

    def shift(self):
        self.assertEqual(self.post("shift/open",{"opening_cents":1000}).status_code,201)

    def sale(self,ref="S1",qty=1,method="cash",product=1):
        return {"reference":ref,"method":method,"lines":[{"product_id":product,"quantity":qty}]}

    def count_payload(self,reference="COUNT-1",quantities=None,branch=1):
        quantities=quantities or {1:3,2:4}
        snap=self.client.get(f"/api/branches/{branch}/stock-counts/snapshot")
        self.assertEqual(snap.status_code,200)
        lines=[{k:p[k] for k in ("product_id","expected_quantity","expected_movement_id")} | {"counted_quantity":quantities[p["product_id"]]}
               for p in snap.json() if p["product_id"] in quantities]
        return {"reference":reference,"reason":"Physical cycle count","lines":lines}

    def order_payload(self, reference="PO-1", lines=None):
        return {"reference":reference,"supplier_id":1,"note":"Restock sample",
                "lines":lines or [{"product_id":1,"quantity":4,"cost_cents":225},{"product_id":2,"quantity":3,"cost_cents":110}]}

    def make_order(self,reference="PO-1",client=None):
        r=self.post("purchase-orders",self.order_payload(reference),client)
        self.assertEqual(r.status_code,201,r.text)
        return r.json()

    def delivery(self,ident,reference="DEL-1",lines=None,client=None):
        return self.post(f"purchase-orders/{ident}/deliveries",
            {"reference":reference,"lines":lines or [{"product_id":1,"quantity":2}]},client)

    def test_purchase_order_commitment_and_partial_receipt_reconcile(self):
        self.shift()
        original_shift=self.client.get(ROOT+"shift").json()
        order=self.make_order()
        ident=order["id"]
        self.assertEqual((order["status"],order["ordered_cents"],order["open_commitment_cents"],order["received_cents"]),("open",1230,1230,0))
        self.assertEqual((self.stock(1),self.stock(2)),(5,2))
        first=self.delivery(ident)
        self.assertEqual(first.status_code,201,first.text)
        part=first.json()
        self.assertEqual((part["order"]["status"],part["order"]["received_units"],part["order"]["received_cents"],part["order"]["open_commitment_cents"]),("partial",2,450,780))
        self.assertEqual(part["receipt"]["total_cents"],450)
        second=self.delivery(ident,"DEL-2",[{"product_id":2,"quantity":3},{"product_id":1,"quantity":2}])
        self.assertEqual(second.status_code,201,second.text)
        complete=second.json()["order"]
        self.assertEqual((complete["status"],complete["received_units"],complete["received_cents"],complete["open_commitment_cents"]),("received",7,1230,0))
        self.assertEqual((self.stock(1),self.stock(2),self.stock(1,2)),(9,5,9))
        self.assertEqual(self.client.get(ROOT+"shift").json(),original_shift)
        day=__import__("datetime").datetime.now(__import__("datetime").timezone.utc).date().isoformat()
        report=self.client.get(ROOT+"report",params={"start":day,"end":day}).json()
        self.assertEqual(report["receipts_cents"],1230)
        with self.db.read() as c:
            self.assertEqual(c.execute("SELECT SUM(delta) FROM ledger WHERE reason='receipt'").fetchone()[0],7)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM purchase_order_receipts").fetchone()[0],2)

    def test_purchase_order_replay_and_cross_workflow_reference_collision(self):
        body=self.order_payload()
        ident=self.make_order()["id"]
        body["lines"].reverse()
        result=self.post("purchase-orders",body)
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.json()["id"],ident)
        body["note"]="Changed"
        self.assertEqual(self.post("purchase-orders",body).status_code,409)
        all_lines=[{"product_id":1,"quantity":4},{"product_id":2,"quantity":3}]
        first=self.delivery(ident,"DEL",all_lines)
        self.assertEqual(first.status_code,201)
        replay=self.delivery(ident,"DEL",all_lines[::-1])
        self.assertEqual(replay.status_code,200)
        self.assertEqual(first.json()["receipt"]["id"],replay.json()["receipt"]["id"])
        self.assertEqual(self.delivery(ident,"DEL",[{"product_id":1,"quantity":1}]).status_code,409)
        second=self.make_order("PO-2")["id"]
        self.assertEqual(self.delivery(second,"DEL",all_lines).status_code,409)
        self.assertEqual(self.post("receipts",{"reference":"DEL","supplier_id":1,"lines":self.order_payload()["lines"]}).status_code,409)
        self.assertEqual((self.stock(1),self.stock(2)),(9,5))
        direct={"reference":"DIRECT","supplier_id":1,"lines":[{"product_id":1,"quantity":2,"cost_cents":225}]}
        self.assertEqual(self.post("receipts",direct).status_code,201)
        self.assertEqual(self.delivery(second,"DIRECT").status_code,409)
        self.assertEqual(self.client.get(ROOT+f"purchase-orders/{second}").json()["received_units"],0)

    def test_purchase_order_rejects_overdelivery_and_unknown_items_atomically(self):
        ident=self.make_order()["id"]
        self.assertEqual(self.delivery(ident,"TOO-MANY",[{"product_id":2,"quantity":1},{"product_id":1,"quantity":5}]).status_code,409)
        self.assertEqual(self.delivery(ident,"UNKNOWN",[{"product_id":1,"quantity":1},{"product_id":999,"quantity":1}]).status_code,409)
        self.assertEqual(self.delivery(ident,"DUP",[{"product_id":1,"quantity":1},{"product_id":1,"quantity":1}]).status_code,422)
        bad=self.order_payload("BAD");bad["supplier_id"]=999
        self.assertEqual(self.post("purchase-orders",bad).status_code,404)
        bad=self.order_payload("BAD", [{"product_id":999,"quantity":1,"cost_cents":100}])
        self.assertEqual(self.post("purchase-orders",bad).status_code,404)
        bad=self.order_payload("BAD");bad["lines"][0]["quantity"]=True
        self.assertEqual(self.post("purchase-orders",bad).status_code,422)
        self.assertEqual((self.stock(1),self.stock(2)),(5,2))
        with self.db.read() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM receipts").fetchone()[0],0)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM purchase_orders").fetchone()[0],1)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM ledger").fetchone()[0],0)

    def test_purchase_order_cancellation_preserves_received_stock_and_evidence(self):
        ident=self.make_order()["id"]
        self.assertEqual(self.delivery(ident).status_code,201)
        path=f"purchase-orders/{ident}/cancel"
        reason={"reason":"Supplier cannot complete order"}
        r=self.post(path,reason)
        self.assertEqual(r.status_code,200)
        order=r.json()
        self.assertEqual((order["status"],order["received_cents"],order["unreceived_units"],order["open_commitment_cents"]),("cancelled",450,5,0))
        self.assertTrue(all(l["remaining_quantity"]==0 for l in order["lines"]))
        self.assertEqual(order["cancelled_by"],"admin")
        self.assertTrue(self.post(path,reason).json()["replayed"])
        self.assertEqual(self.post(path,{"reason":"Different reason"}).status_code,409)
        self.assertEqual(self.delivery(ident,"DEL-2").status_code,409)
        self.assertEqual(self.delivery(ident).status_code,200)
        self.assertEqual((self.stock(1),self.stock(2)),(7,2))
        second=self.make_order("DONE")["id"]
        self.assertEqual(self.delivery(second,"DONE-DEL",[{"product_id":1,"quantity":4},{"product_id":2,"quantity":3}]).status_code,201)
        self.assertEqual(self.post(f"purchase-orders/{second}/cancel",reason).status_code,409)
        with self.db.read() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM audit WHERE action='purchase_order.cancelled'").fetchone()[0],1)

    def test_purchase_order_scope_and_roles(self):
        manager=self.login("manager");cashier=self.login("cashier");viewer=self.login("viewer")
        ident=self.make_order(client=manager)["id"]
        self.assertEqual(manager.get(ROOT+f"purchase-orders/{ident}").status_code,200)
        self.assertEqual(cashier.get(ROOT+"purchase-orders").status_code,403)
        self.assertEqual(self.post("purchase-orders",self.order_payload("CASHIER"),cashier).status_code,403)
        self.assertEqual(self.delivery(ident,client=cashier).status_code,403)
        self.assertEqual(viewer.get(ROOT+f"purchase-orders/{ident}").status_code,403)
        other="/api/branches/2/purchase-orders"
        o=self.client.post(other,json=self.order_payload()).json()
        self.assertEqual(viewer.get(other+f"/{o['id']}").status_code,200)
        self.assertEqual(viewer.post(other+f"/{o['id']}/cancel",json={"reason":"Not authorized"}).status_code,403)
        self.assertEqual(viewer.post(other+f"/{o['id']}/deliveries",json={"reference":"X","lines":[{"product_id":1,"quantity":1}]}).status_code,403)
        self.assertEqual(self.client.get(other+f"/{ident}").status_code,404)
        self.assertEqual(self.client.get(other+f"/{ident}/receipts").status_code,404)
        self.assertEqual(manager.get(other).status_code,403)
        self.assertEqual(TestClient(self.app).get(ROOT+"purchase-orders").status_code,401)

    def test_purchase_order_pagination_and_receipt_line_trace(self):
        one_id=self.make_order("FIRST")["id"];two=self.make_order("SECOND")["id"];three=self.make_order("THIRD")["id"]
        r=self.client.get(ROOT+"purchase-orders",params={"limit":2}).json()
        self.assertEqual([o["id"] for o in r["items"]],[three,two])
        self.assertEqual([o["id"] for o in self.client.get(ROOT+"purchase-orders",params={"before":r["next_before"]}).json()["items"]],[one_id])
        self.assertEqual(self.delivery(two,"ONE",[{"product_id":1,"quantity":1}]).status_code,201)
        self.assertEqual(self.delivery(two,"TWO",[{"product_id":1,"quantity":1}]).status_code,201)
        filtered=self.client.get(ROOT+"purchase-orders",params={"status":"partial"}).json()
        self.assertEqual([o["id"] for o in filtered["items"]],[two])
        path=ROOT+f"purchase-orders/{two}/receipts"
        first=self.client.get(path,params={"limit":1}).json()
        self.assertEqual(first["items"][0]["reference"],"TWO")
        self.assertEqual(first["items"][0]["lines"][0]["cost_cents"],225)
        previous=self.client.get(path,params={"before":first["next_before"]}).json()["items"]
        self.assertEqual(previous[0]["reference"],"ONE")
        self.assertEqual(previous[0]["lines"][0]["quantity"],1)

    def test_purchase_order_concurrent_delivery_never_exceeds_remaining(self):
        ident=self.make_order()["id"]
        # Two separately authenticated clients race for the same remaining stock commitment.
        a,b=self.login("admin"),self.login("manager")
        def deliver(pair):
            client,ref=pair
            return self.delivery(ident,ref,[{"product_id":1,"quantity":3}],client).status_code
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(deliver,[(a,"RACE-A"),(b,"RACE-B")]))
        self.assertEqual(sorted(results),[201,409])
        self.assertEqual(self.stock(),8)
        order=self.client.get(ROOT+f"purchase-orders/{ident}").json()
        self.assertEqual((order["received_units"],order["received_cents"],order["receipt_count"]),(3,675,1))

    def test_count_atomic_ledger_and_history(self):
        payload=self.count_payload()
        response=self.post("stock-counts",payload)
        self.assertEqual(response.status_code,201,response.text)
        created=response.json()
        self.assertEqual([self.stock(1),self.stock(2),self.stock(1,2)],[3,4,9])
        self.assertEqual([l["delta"] for l in created["lines"]],[-2,2])
        history=self.client.get(ROOT+"stock-counts").json()["items"]
        self.assertEqual((history[0]["products"],history[0]["discrepancies"],history[0]["net_units"]),(2,2,0))
        self.assertEqual(self.client.get(ROOT+"stock-counts/"+str(created["id"])).json()["lines"],created["lines"])
        with self.db.read() as c:
            ledger=list(c.execute("SELECT delta,reason,reference_id FROM ledger ORDER BY product_id"))
            self.assertEqual([(r["delta"],r["reason"],r["reference_id"]) for r in ledger],[(-2,"count_adjustment",created["id"]),(2,"count_adjustment",created["id"])])
            self.assertEqual(c.execute("SELECT COUNT(*) FROM audit WHERE action='stock.reconciled'").fetchone()[0],1)

    def test_count_idempotent_and_changed_payload_conflict(self):
        body=self.count_payload()
        first=self.post("stock-counts",body)
        self.assertEqual(first.status_code,201)
        body["lines"].reverse()
        second=self.post("stock-counts",body)
        self.assertEqual(second.status_code,200)
        self.assertEqual(second.json()["id"],first.json()["id"])
        body["reason"]="Different count reason"
        self.assertEqual(self.post("stock-counts",body).status_code,409)
        self.assertEqual(self.stock(),3)
        with self.db.read() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM stock_counts").fetchone()[0],1)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM ledger").fetchone()[0],2)

    def test_count_stale_movement_and_round_trip_quantity(self):
        body=self.count_payload()
        self.shift()
        self.assertEqual(self.post("sales",self.sale(qty=1)).status_code,201)
        self.assertEqual(self.post("receipts",{"reference":"BACK","supplier_id":1,"lines":[{"product_id":1,"quantity":1,"cost_cents":100}]}).status_code,201)
        self.assertEqual(self.stock(),5)
        self.assertEqual(self.post("stock-counts",body).status_code,409)
        self.assertEqual(self.stock(2),2)
        with self.db.read() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM stock_counts").fetchone()[0],0)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM ledger").fetchone()[0],2)

    def test_count_concurrent_adjustments_only_one_wins(self):
        a,b=self.count_payload("COUNT-A",{1:2}),self.count_payload("COUNT-B",{1:1})
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            outcomes=list(executor.map(lambda body:self.post("stock-counts",body).status_code,[a,b]))
        self.assertEqual(sorted(outcomes),[201,409])
        self.assertIn(self.stock(),(1,2))

    def test_count_zero_unchanged_and_new_branch_stock(self):
        response=self.post("stock-counts",self.count_payload(quantities={1:0,2:2}))
        self.assertEqual(response.status_code,201)
        self.assertEqual(self.stock(1),0)
        self.assertEqual([r["delta"] for r in response.json()["lines"]],[-5,0])
        result=self.client.post("/api/branches/2/stock-counts",json=self.count_payload("COUNT-2",{2:7},branch=2))
        self.assertEqual(result.status_code,201,result.text)
        self.assertEqual(self.stock(2,2),7)
        with self.db.read() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM stock_count_lines").fetchone()[0],3)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM ledger").fetchone()[0],2)

    def test_count_permission_and_branch_scope(self):
        body=self.count_payload()
        cashier=self.login("cashier");viewer=self.login("viewer");manager=self.login("manager")
        self.assertEqual(cashier.get(ROOT+"stock-counts/snapshot").status_code,403)
        self.assertEqual(self.post("stock-counts",body,cashier).status_code,403)
        self.assertEqual(viewer.get("/api/branches/2/stock-counts").status_code,200)
        self.assertEqual(viewer.get("/api/branches/2/stock-counts/snapshot").status_code,403)
        self.assertEqual(viewer.get(ROOT+"stock-counts").status_code,403)
        self.assertEqual(manager.post("/api/branches/2/stock-counts",json=body).status_code,403)
        r=self.post("stock-counts",body,manager)
        self.assertEqual(r.status_code,201)
        self.assertEqual(viewer.get("/api/branches/2/stock-counts/"+str(r.json()["id"])).status_code,404)

    def test_count_validation_and_missing_product_rolls_back(self):
        body=self.count_payload()
        for invalid in (True,-1,1.25,"2"):
            changed={**body,"lines":[{**body["lines"][0],"counted_quantity":invalid}]}
            self.assertEqual(self.post("stock-counts",changed).status_code,422)
        self.assertEqual(self.post("stock-counts",{**body,"lines":[body["lines"][0],body["lines"][0]]}).status_code,422)
        self.assertEqual(self.post("stock-counts",{**body,"lines":[*body["lines"],{"product_id":999,"expected_quantity":0,"expected_movement_id":0,"counted_quantity":1}]}).status_code,404)
        self.assertEqual(self.stock(),5)
        self.assertEqual(self.stock(2),2)
        self.assertEqual(self.client.get(ROOT+"stock-counts").json()["items"],[])

    def test_count_history_cursor_and_no_stock_change(self):
        for i in range(3):
            response=self.post("stock-counts",self.count_payload(f"COUNT-{i}",{1:5}))
            self.assertEqual(response.status_code,201)
        page=self.client.get(ROOT+"stock-counts?limit=2").json()
        self.assertEqual(len(page["items"]),2)
        nxt=self.client.get(ROOT+"stock-counts",params={"before":page["next_before"],"limit":2}).json()
        self.assertEqual(len(nxt["items"]),1)
        self.assertIsNone(nxt["next_before"])
        self.assertEqual(nxt["items"][0]["discrepancies"],0)
        with self.db.read() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM ledger").fetchone()[0],0)

    def test_case_insensitive_account_and_sku_conflicts(self):
        visitor=TestClient(self.app,headers=HEADERS)
        self.addCleanup(visitor.close)
        self.assertEqual(visitor.post("/api/auth/login",json={"username":"ADMIN","password":PASSWORD}).status_code,200)
        duplicate=self.client.post("/api/users",json={"username":"ADMIN","password":PASSWORD,"role":"admin"})
        self.assertEqual(duplicate.status_code,409)
        duplicate=self.client.post("/api/products",json={"sku":"one","name":"Duplicate","price_cents":100,"reorder_level":1})
        self.assertEqual(duplicate.status_code,409)

    def test_large_integer_cents_survive_both_engines(self):
        self.shift()
        with self.db.write() as conn:
            conn.execute("UPDATE products SET price_cents=100000000 WHERE id=1")
            conn.execute("UPDATE stock SET quantity=100000 WHERE branch_id=1 AND product_id=1")
        sale=self.post("sales",self.sale(qty=100000,method="card"))
        self.assertEqual(sale.status_code,201)
        self.assertEqual(sale.json()["total_cents"],10_000_000_000_000)
        today=time.strftime("%Y-%m-%d",time.gmtime())
        report=self.client.get(ROOT+"report",params={"start":today,"end":today})
        self.assertEqual(report.status_code,200)
        self.assertIs(type(report.json()["sales_cents"]),int)
        self.assertEqual(report.json()["sales_cents"],10_000_000_000_000)

    def test_anonymous_denied(self):
        self.assertEqual(TestClient(self.app).get(ROOT+"inventory").status_code,401)

    def test_csrf_header_required(self):
        visitor=TestClient(self.app)
        self.assertEqual(visitor.post("/api/auth/login",json={"username":"admin","password":PASSWORD}).status_code,403)

    def test_bad_credentials(self):
        r=TestClient(self.app,headers=HEADERS).post("/api/auth/login",json={"username":"admin","password":"wrong"})
        self.assertEqual(r.status_code,401)
        self.assertNotIn("wrong",r.text)

    def test_login_throttle(self):
        with self.db.write() as c:
            c.execute("INSERT INTO login_limits VALUES(?,?,20)",("testclient",int(time.time())))
        r=TestClient(self.app,headers=HEADERS).post("/api/auth/login",json={"username":"admin","password":PASSWORD})
        self.assertEqual(r.status_code,429)

    def test_password_and_session_not_plaintext(self):
        token=self.client.cookies.get("em_session")
        with self.db.read() as c:
            self.assertEqual(one(c,"SELECT token_hash FROM sessions")["token_hash"],digest_token(token))
            self.assertNotIn(PASSWORD,one(c,"SELECT password_hash FROM users WHERE id=1")["password_hash"])

    def test_logout_revokes_session(self):
        token=self.client.cookies.get("em_session")
        self.assertEqual(self.client.post("/api/auth/logout",json={}).status_code,200)
        self.client.cookies.set("em_session",token)
        self.assertEqual(self.client.get("/api/me").status_code,401)

    def test_expired_session_denied(self):
        with self.db.write() as c:
            c.execute("UPDATE sessions SET expires_at=0")
        self.assertEqual(self.client.get("/api/me").status_code,401)

    def test_user_creation_admin_only(self):
        manager=self.login("manager")
        body={"username":"another","password":"another-password!","role":"cashier","branch_id":1}
        self.assertEqual(manager.post("/api/users",json=body).status_code,403)
        self.assertEqual(self.client.post("/api/users",json=body).status_code,201)
        self.assertEqual(self.client.post("/api/users",json=body).status_code,409)
        self.assertNotIn("password",self.client.get("/api/users").text)

    def test_disabling_account_revokes_existing_sessions(self):
        manager=self.login("manager")
        self.assertEqual(self.client.post("/api/users/2/status",json={"active":False}).status_code,200)
        self.assertEqual(manager.get("/api/me").status_code,401)
        self.assertEqual(self.client.post("/api/users/1/status",json={"active":False}).status_code,409)
        self.assertEqual(self.client.post("/api/users/2/status",json={"active":True}).status_code,200)
        self.assertEqual(manager.get("/api/me").status_code,401)

    def test_global_audit_admin_only(self):
        self.client.post("/api/products",json={"sku":"NEW","name":"New product","price_cents":100,"reorder_level":2})
        self.assertEqual(self.client.get("/api/audit/global").json()[0]["action"],"product.created")
        self.assertEqual(self.login("manager").get("/api/audit/global").status_code,403)

    def test_branch_isolation(self):
        manager=self.login("manager")
        self.assertEqual(manager.get("/api/branches/2/inventory").status_code,403)
        self.assertEqual(manager.post("/api/branches/2/shift/open",json={"opening_cents":0}).status_code,403)
        self.assertEqual([b["id"] for b in manager.get("/api/branches").json()],[1])

    def test_viewer_cannot_mutate(self):
        viewer=self.login("viewer")
        self.assertEqual(viewer.get("/api/branches/2/inventory").status_code,200)
        self.assertEqual(viewer.post("/api/branches/2/shift/open",json={"opening_cents":0}).status_code,403)

    def test_cashier_cannot_close_shift_or_receive(self):
        cashier=self.login("cashier")
        self.assertEqual(self.post("shift/open",{"opening_cents":100},cashier).status_code,201)
        self.assertEqual(self.post("shift/close",{"counted_cents":100},cashier).status_code,403)
        self.assertEqual(self.post("receipts",{"reference":"R","supplier_id":1,"lines":[{"product_id":1,"quantity":1,"cost_cents":1}]},cashier).status_code,403)
        self.assertEqual(self.post("sales",self.sale(),cashier).status_code,201)

    def test_sale_requires_shift(self):
        self.assertEqual(self.post("sales",self.sale()).status_code,409)
        self.assertEqual(self.stock(),5)

    def test_one_open_shift(self):
        self.shift()
        self.assertEqual(self.post("shift/open",{"opening_cents":5}).status_code,409)

    def test_sale_multiline_server_prices_and_ledger(self):
        self.shift()
        body=self.sale()
        body["lines"].append({"product_id":2,"quantity":2})
        r=self.post("sales",body)
        self.assertEqual(r.status_code,201,r.text)
        self.assertEqual(r.json()["total_cents"],1150)
        self.assertEqual((self.stock(),self.stock(2),self.stock(branch=2)),(4,0,9))
        ledger=self.client.get(ROOT+"activity/ledger").json()
        self.assertEqual(sorted(l["delta"] for l in ledger),[-2,-1])

    def test_failed_multiline_sale_rolls_back(self):
        self.shift()
        body=self.sale()
        body["lines"].append({"product_id":2,"quantity":3})
        self.assertEqual(self.post("sales",body).status_code,409)
        self.assertEqual(self.stock(),5)
        self.assertEqual(self.client.get(ROOT+"activity/sales").json(),[])
        self.assertEqual(self.client.get(ROOT+"activity/ledger").json(),[])

    def test_duplicate_retry_does_not_reduce_stock(self):
        self.shift()
        body=self.sale()
        first=self.post("sales",body).json()
        again=self.post("sales",body).json()
        self.assertEqual(first["id"],again["id"])
        self.assertTrue(again["replayed"])
        self.assertEqual(self.stock(),4)
        self.assertEqual(self.post("sales",self.sale(qty=2)).status_code,409)

    def test_invalid_lines_and_injected_price(self):
        self.shift()
        body=self.sale()
        body["lines"][0]["price_cents"]=1
        self.assertEqual(self.post("sales",body).status_code,422)
        self.assertEqual(self.post("sales",self.sale(qty=-1)).status_code,422)
        self.assertEqual(self.stock(),5)

    def test_concurrent_sales_cannot_oversell(self):
        self.shift()
        def sell(i):
            with TestClient(self.app,headers=HEADERS,cookies=dict(self.client.cookies)) as client:
                return self.post("sales",self.sale(ref=f"C{i}",qty=4),client).status_code
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(sell,[1,2]))
        self.assertEqual(sorted(results),[201,409])
        self.assertEqual(self.stock(),1)

    def test_supplier_receipt_transaction_and_retry(self):
        body={"reference":"R1","supplier_id":1,"lines":[{"product_id":1,"quantity":3,"cost_cents":200},{"product_id":2,"quantity":1,"cost_cents":100}]}
        first=self.post("receipts",body)
        self.assertEqual(first.status_code,201,first.text)
        self.assertEqual(first.json()["total_cents"],700)
        body["lines"].reverse()
        self.assertTrue(self.post("receipts",body).json()["replayed"])
        self.assertEqual((self.stock(),self.stock(2)),(8,3))

    def test_receipt_unknown_product_rolls_back(self):
        body={"reference":"R1","supplier_id":1,"lines":[{"product_id":1,"quantity":3,"cost_cents":200},{"product_id":99,"quantity":1,"cost_cents":100}]}
        self.assertEqual(self.post("receipts",body).status_code,404)
        self.assertEqual(self.stock(),5)
        self.assertEqual(self.client.get(ROOT+"activity/receipts").json(),[])

    def test_cash_reconciliation_excludes_card_and_transfer(self):
        self.shift()
        for ref,method in [("S1","cash"),("S2","card"),("S3","transfer")]:
            self.assertEqual(self.post("sales",self.sale(ref=ref,method=method)).status_code,201)
        for method in ("cash","card"):
            self.assertEqual(self.post("expenses",{"reference":"E-"+method,"description":"Supplies","category":"Other","method":method,"amount_cents":100}).status_code,201)
        self.assertEqual(self.client.get(ROOT+"shift").json()["expected_cents"],1350)
        closed=self.post("shift/close",{"counted_cents":1300}).json()
        self.assertEqual(closed["variance_cents"],-50)
        self.assertIsNone(self.client.get(ROOT+"shift").json())
        self.assertEqual(self.post("sales",self.sale(ref="S4")).status_code,409)

    def test_cash_expense_cannot_exceed_cash(self):
        self.shift()
        r=self.post("expenses",{"reference":"RENT","description":"Rent","category":"Other","method":"cash","amount_cents":1001})
        self.assertEqual(r.status_code,409)
        self.assertEqual(self.client.get(ROOT+"shift").json()["expected_cents"],1000)

    def test_duplicate_expense_deducted_once(self):
        self.shift()
        body={"reference":"E01","description":"Rent","category":"Other","method":"cash","amount_cents":300}
        first=self.post("expenses",body)
        self.assertEqual(first.status_code,201,first.text)
        repeat=self.post("expenses",body)
        self.assertEqual(repeat.json()["id"],first.json()["id"])
        self.assertTrue(repeat.json()["replayed"])
        self.assertEqual(self.post("expenses",{**body,"amount_cents":301}).status_code,409)
        self.assertEqual(self.client.get(ROOT+"shift").json()["expected_cents"],700)
        self.post("shift/close",{"counted_cents":700})
        self.assertTrue(self.post("expenses",body).json()["replayed"])

    def transfer_body(self,qty=2,ref="T1",destination=2):
        return {"reference":ref,"destination_branch_id":destination,"note":"Stock balancing","lines":[{"product_id":1,"quantity":qty}]}

    def test_atomic_transfer_preserves_total_stock_and_paired_ledger(self):
        body=self.transfer_body()
        result=self.post("transfers",body)
        self.assertEqual(result.status_code,201,result.text)
        self.assertEqual((self.stock(),self.stock(branch=2)),(3,11))
        self.assertTrue(self.post("transfers",body).json()["replayed"])
        self.assertEqual((self.stock(),self.stock(branch=2)),(3,11))
        self.assertEqual(self.post("transfers",self.transfer_body(qty=1)).status_code,409)
        a=self.client.get(ROOT+"activity/ledger").json()[0]
        b=self.client.get("/api/branches/2/activity/ledger").json()[0]
        self.assertEqual((a["delta"],b["delta"],a["reason"],b["reason"]),(-2,2,"transfer_out","transfer_in"))
        self.assertEqual(a["reference_id"],b["reference_id"])
        self.assertEqual(self.client.get("/api/branches/2/activity/transfers").json()[0]["id"],result.json()["id"])

    def test_transfer_failed_multiline_rolls_back(self):
        body=self.transfer_body()
        body["lines"].append({"product_id":2,"quantity":3})
        self.assertEqual(self.post("transfers",body).status_code,409)
        self.assertEqual((self.stock(),self.stock(branch=2)),(5,9))
        self.assertEqual(self.client.get(ROOT+"activity/transfers").json(),[])
        self.assertEqual(self.client.get(ROOT+"activity/ledger").json(),[])

    def test_transfer_permissions_and_destination_checks(self):
        manager=self.login("manager")
        self.assertEqual(self.post("transfers",self.transfer_body(),manager).status_code,403)
        self.assertEqual(self.post("transfers",self.transfer_body(destination=1)).status_code,409)
        self.assertEqual(self.post("transfers",self.transfer_body(destination=99)).status_code,404)
        self.assertEqual((self.stock(),self.stock(branch=2)),(5,9))

    def test_concurrent_transfer_and_sale_cannot_oversell(self):
        self.shift()
        def execute(kind):
            with TestClient(self.app,headers=HEADERS,cookies=dict(self.client.cookies)) as client:
                return self.post("transfers",self.transfer_body(qty=4),client).status_code if kind=="transfer" else self.post("sales",self.sale(qty=4),client).status_code
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            statuses=list(pool.map(execute,["transfer","sale"]))
        self.assertEqual(sorted(statuses),[201,409])
        self.assertEqual(self.stock(),1)

    def return_body(self,sale_id,qty=1,ref="RET1",product=1):
        return {"reference":ref,"sale_id":sale_id,"reason":"Changed mind","lines":[{"product_id":product,"quantity":qty}]}

    def test_partial_returns_use_historical_price_and_reconcile_cash(self):
        self.shift()
        sale_id=self.post("sales",self.sale(qty=3)).json()["id"]
        with self.db.write() as conn:
            conn.execute("UPDATE products SET price_cents=900 WHERE id=1")
        first=self.post("returns",self.return_body(sale_id))
        self.assertEqual(first.status_code,201,first.text)
        self.assertEqual(first.json()["total_cents"],450)
        self.assertEqual(self.stock(),3)
        self.assertEqual(self.client.get(ROOT+"shift").json()["expected_cents"],1900)
        self.assertEqual(self.client.get(ROOT+f"sales/{sale_id}").json()["lines"][0]["remaining_quantity"],2)
        self.assertEqual(self.client.get(ROOT+"activity/sales").json()[0]["total_cents"],1350)
        self.assertTrue(self.post("returns",self.return_body(sale_id)).json()["replayed"])
        self.assertEqual(self.stock(),3)
        self.assertEqual(self.post("returns",self.return_body(sale_id,qty=3,ref="RET2")).status_code,409)
        self.assertEqual(self.post("returns",self.return_body(sale_id,qty=2,ref="RET2")).status_code,201)
        self.assertEqual(self.stock(),5)
        self.assertEqual(self.client.get(ROOT+"returnable-sales").json(),[])
        self.assertEqual(self.client.get(ROOT+"shift").json()["expected_cents"],1000)
        day=time.strftime("%Y-%m-%d",time.gmtime())
        report=self.client.get(ROOT+f"report?start={day}&end={day}").json()
        self.assertEqual((report["sales_cents"],report["return_cents"],report["net_sales_cents"]),(1350,1350,0))

    def test_return_wrong_product_and_branch_rejected(self):
        self.shift()
        sale=self.post("sales",self.sale()).json()["id"]
        self.assertEqual(self.post("returns",self.return_body(sale,product=2)).status_code,409)
        self.assertEqual(self.client.post("/api/branches/2/returns",json=self.return_body(sale)).status_code,404)
        cashier=self.login("cashier")
        self.assertEqual(self.post("returns",self.return_body(sale),cashier).status_code,403)
        self.assertEqual(self.stock(),4)

    def test_return_cannot_exceed_till_and_card_refund_does_not_touch_cash(self):
        self.shift()
        cash_sale=self.post("sales",self.sale()).json()["id"]
        card_sale=self.post("sales",self.sale(ref="CARD1",method="card")).json()["id"]
        self.post("expenses",{"reference":"E","description":"Supplies","category":"Other","method":"cash","amount_cents":1450})
        self.assertEqual(self.post("returns",self.return_body(cash_sale)).status_code,409)
        result=self.post("returns",self.return_body(card_sale,ref="CARD-RET"))
        self.assertEqual(result.status_code,201)
        self.assertEqual(result.json()["method"],"card")
        self.assertEqual(self.client.get(ROOT+"shift").json()["expected_cents"],0)
        self.assertEqual(self.stock(),4)

    def test_refund_in_new_shift_does_not_change_closed_shift(self):
        self.shift()
        sale=self.post("sales",self.sale()).json()["id"]
        closed=self.post("shift/close",{"counted_cents":1450}).json()
        self.assertEqual(self.post("returns",self.return_body(sale)).status_code,409)
        self.shift()
        self.assertEqual(self.post("returns",self.return_body(sale)).status_code,201)
        self.assertEqual(self.client.get(ROOT+"shift").json()["expected_cents"],550)
        history=self.client.get(ROOT+"activity/shifts").json()
        original=next(x for x in history if x["id"]==closed["id"])
        self.assertEqual(original["expected_cents"],1450)
        self.assertEqual(original["variance_cents"],0)

    def test_concurrent_returns_cannot_refund_more_than_sold(self):
        self.shift()
        sale=self.post("sales",self.sale()).json()["id"]
        def submit(i):
            with TestClient(self.app,headers=HEADERS,cookies=dict(self.client.cookies)) as client:
                return self.post("returns",self.return_body(sale,ref=f"R{i}"),client).status_code
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            result=list(pool.map(submit,[1,2]))
        self.assertEqual(sorted(result),[201,409])
        self.assertEqual(self.stock(),5)

    def test_reports_scope_and_date_filter(self):
        self.shift()
        self.post("sales",self.sale(qty=2))
        day=time.strftime("%Y-%m-%d",time.gmtime())
        r=self.client.get(ROOT+f"report?start={day}&end={day}").json()
        self.assertEqual(r["sales_cents"],900)
        self.assertEqual(r["transactions"],1)
        self.assertEqual(self.client.get(ROOT+"report?start=2000-01-01&end=2000-01-01").json()["sales_cents"],0)
        self.assertEqual(self.client.get("/api/branches/2/report?start="+day+"&end="+day).json()["sales_cents"],0)

    def test_csv_period_totals_match_json_report(self):
        self.shift()
        sale_id=self.post("sales",self.sale(qty=2)).json()["id"]
        self.assertEqual(self.post("returns",self.return_body(sale_id)).status_code,201)
        day=time.strftime("%Y-%m-%d",time.gmtime())
        query=f"?start={day}&end={day}"
        report=self.client.get(ROOT+"report"+query).json()
        response=self.client.get(ROOT+"report.csv"+query)
        self.assertEqual(response.status_code,200)
        self.assertTrue(response.headers["content-type"].startswith("text/csv"))
        self.assertIn("attachment",response.headers["content-disposition"])
        self.assertEqual(response.headers["cache-control"],"no-store")
        entries=list(csv.DictReader(io.StringIO(response.text)))
        period={x["metric"]:x for x in entries if x["record_type"]=="period"}
        self.assertEqual(int(period["gross_sales"]["amount_cents"]),report["sales_cents"])
        self.assertEqual(int(period["returns"]["amount_cents"]),report["return_cents"])
        self.assertEqual(int(period["net_sales"]["amount_cents"]),report["net_sales_cents"])
        self.assertEqual(int(period["return_transactions"]["count"]),1)

    def test_report_return_only_day_and_negative_net(self):
        self.shift()
        sale_id=self.post("sales",self.sale(qty=2)).json()["id"]
        self.assertEqual(self.post("returns",self.return_body(sale_id)).status_code,201)
        day=time.strftime("%Y-%m-%d",time.gmtime())
        with self.db.write() as conn:
            conn.execute("UPDATE sales SET created_at='2000-01-01T12:00:00+00:00' WHERE id=?",(sale_id,))
        query=f"?start={day}&end={day}"
        data=self.client.get(ROOT+"report"+query).json()
        self.assertEqual(data["daily_sales"],[])
        self.assertEqual(data["daily_activity"],[{"day":day,"sales_cents":0,"return_cents":450,"net_sales_cents":-450,"sale_transactions":0,"return_transactions":1}])
        response=self.client.get(ROOT+"report.csv"+query)
        rows=list(csv.DictReader(io.StringIO(response.text)))
        self.assertTrue(any(x["record_type"]=="day" and x["metric"]=="net_sales" and x["amount_cents"]=="-450" for x in rows))

    def test_report_csv_permissions_and_branch_isolation(self):
        self.shift()
        self.post("sales",self.sale(qty=2))
        day=time.strftime("%Y-%m-%d",time.gmtime())
        query=f"?start={day}&end={day}"
        self.assertEqual(TestClient(self.app).get(ROOT+"report.csv"+query).status_code,401)
        self.assertEqual(self.login("cashier").get(ROOT+"report.csv"+query).status_code,403)
        self.assertEqual(self.login("manager").get("/api/branches/2/report.csv"+query).status_code,403)
        viewer=self.login("viewer")
        self.assertEqual(viewer.get(ROOT+"report.csv"+query).status_code,403)
        result=viewer.get("/api/branches/2/report.csv"+query)
        self.assertEqual(result.status_code,200)
        entries=list(csv.DictReader(io.StringIO(result.text)))
        self.assertEqual({x["branch_id"] for x in entries},{"2"})
        self.assertEqual(next(x for x in entries if x["metric"]=="gross_sales")["amount_cents"],"0")

    def test_report_csv_range_validation(self):
        for query in ("?start=2026-12-31&end=2026-12-01","?start=2020-01-01&end=2026-01-01","?start=invalid&end=2026-01-01"):
            self.assertEqual(self.client.get(ROOT+"report.csv"+query).status_code,422)

    def test_report_csv_omits_untrusted_text(self):
        self.shift()
        with self.db.write() as conn:
            conn.execute("UPDATE products SET name='=1+1' WHERE id=1")
        self.post("sales",self.sale(qty=1))
        self.post("expenses",{"reference":"EXP1","description":"=2+2","category":"Supplies","method":"cash","amount_cents":25})
        day=time.strftime("%Y-%m-%d",time.gmtime())
        response=self.client.get(ROOT+f"report.csv?start={day}&end={day}")
        self.assertEqual(response.status_code,200)
        self.assertNotIn("=1+1",response.text)
        self.assertNotIn("=2+2",response.text)
        self.assertNotIn("Supplies",response.text)

    def test_audit_has_actor_and_branch(self):
        self.shift()
        self.post("sales",self.sale())
        audit=self.client.get(ROOT+"activity/audit").json()
        self.assertEqual(audit[0]["action"],"sale.recorded")
        self.assertEqual(audit[0]["username"],"admin")
        self.assertEqual(self.client.get("/api/branches/2/activity/audit").json(),[])

    def test_persistence_after_restart(self):
        self.shift()
        self.post("sales",self.sale())
        restarted=TestClient(create_app(self.db.path),headers=HEADERS,cookies=dict(self.client.cookies))
        self.addCleanup(restarted.close)
        self.assertEqual(restarted.get(ROOT+"inventory").status_code,200)
        self.assertEqual(restarted.get(ROOT+"shift").json()["expected_cents"],1450)
        self.assertEqual(self.stock(),4)

if __name__=="__main__":
    unittest.main()
