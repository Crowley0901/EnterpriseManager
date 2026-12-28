"""Explicit local bootstrap. No default public account or embedded password."""
import argparse
import getpass
import os
from .db import Database, one
from .security import hash_password
from . import models as m, service as s

def bootstrap(db, username, password, demo=False):
    account=m.Account(username=username,password=password,role="admin")
    pw=hash_password(account.password)
    db.init()
    with db.write() as conn:
        if one(conn,"SELECT id FROM users LIMIT 1"):
            raise RuntimeError("Database already contains users; bootstrap refused.")
        admin=conn.execute("INSERT INTO users(username,password_hash,role) VALUES(?,?,'admin') RETURNING id",(account.username,pw)).fetchone()["id"]
        main=conn.execute("INSERT INTO branches(name) VALUES('Central') RETURNING id").fetchone()["id"]
        conn.execute("INSERT INTO branches(name) VALUES('North')") if demo else None
        if demo:
            supplier=conn.execute("INSERT INTO suppliers(name,contact) VALUES('Atlas Supply','Fictional sample') RETURNING id").fetchone()["id"]
            sample=[("COF-01","House coffee",450,12,36,180),("TEA-02","Herbal tea",350,10,24,120),
                    ("CUP-03","Ceramic cup",1250,8,18,550),("BAG-04","Coffee beans 250g",1800,5,4,850),
                    ("FLT-05","Paper filters",600,6,28,220)]
            lines=[]
            for sku,name,price,reorder,qty,cost in sample:
                p=conn.execute("INSERT INTO products(sku,name,price_cents,reorder_level) VALUES(?,?,?,?) RETURNING id",(sku,name,price,reorder)).fetchone()["id"]
                lines.append(m.ReceiptLine(product_id=p,quantity=qty,cost_cents=cost))
            actor={"id":admin}
            s.record_receipt(conn,main,actor,m.Receipt(reference="SEED-001",supplier_id=supplier,lines=lines))
            s.start_shift(conn,main,actor,m.OpenShift(opening_cents=10000))
            s.record_sale(conn,main,actor,m.Sale(reference="SEED-SALE-001",method="cash",lines=[m.SaleLine(product_id=lines[0].product_id,quantity=2),m.SaleLine(product_id=lines[1].product_id,quantity=1)]))
    print("Bootstrap complete. Sign in with the administrator account you created.")

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--username",default="admin")
    parser.add_argument("--demo",action="store_true",help="Add fictional coffee-shop data.")
    args=parser.parse_args()
    password=os.environ.get("EM_BOOTSTRAP_PASSWORD") or getpass.getpass("Admin password (12+ characters): ")
    bootstrap(Database(os.environ.get("EM_DB","data/operations.db")),args.username,password,args.demo)

if __name__=="__main__":
    main()
