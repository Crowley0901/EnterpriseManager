"""Operations dashboard: transactional inventory and sales API."""
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timezone
from pathlib import Path
import os, secrets, sqlite3, threading
from fastapi import FastAPI, HTTPException, Header
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT=Path(__file__).parent
DB=Path(os.getenv("ENTERPRISE_DB", ROOT/"enterprise.db"))
LOCK=threading.Lock()
TOKENS={}
PRODUCTS=[("HW-101","Wireless keyboard","Hardware",4599,37,10),("HW-102","USB-C docking station","Hardware",8999,8,12),("HW-103","Noise-canceling headset","Hardware",12999,21,8),("SW-201","Project management license","Software",2499,60,10),("AC-301","Laptop stand","Accessories",3199,5,10),("AC-302","Webcam HD","Accessories",5499,18,5)]
def now(): return datetime.now(timezone.utc).isoformat(timespec="seconds")
@contextmanager
def conn():
    db=sqlite3.connect(DB, timeout=10)
    db.row_factory=sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback(); raise
    finally: db.close()

def initialize():
    DB.parent.mkdir(parents=True,exist_ok=True)
    with conn() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS products(id INTEGER PRIMARY KEY,sku TEXT UNIQUE NOT NULL,name TEXT NOT NULL,category TEXT NOT NULL,price_cents INTEGER NOT NULL CHECK(price_cents>=0),stock INTEGER NOT NULL CHECK(stock>=0),reorder INTEGER NOT NULL CHECK(reorder>=0));
        CREATE TABLE IF NOT EXISTS sales(id INTEGER PRIMARY KEY,reference TEXT UNIQUE NOT NULL,product_id INTEGER REFERENCES products(id),quantity INTEGER NOT NULL CHECK(quantity>0),unit_price_cents INTEGER NOT NULL CHECK(unit_price_cents>=0),created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS ledger(id INTEGER PRIMARY KEY,product_id INTEGER REFERENCES products(id),quantity_change INTEGER NOT NULL,reason TEXT NOT NULL,created_at TEXT NOT NULL);
        """)
        if not db.execute("SELECT 1 FROM products LIMIT 1").fetchone():
            db.executemany("INSERT INTO products(sku,name,category,price_cents,stock,reorder) VALUES (?,?,?,?,?,?)",PRODUCTS)
            for i,p in enumerate(PRODUCTS,1):
                db.execute("INSERT INTO ledger(product_id,quantity_change,reason,created_at) VALUES(?,?,?,?)",(i,p[4],"Opening balance",now()))
            # Seed a few fictional sales so the dashboard is useful immediately.
            for n,(pid,qty) in enumerate([(1,3),(3,2),(4,5),(6,1),(2,2),(1,1)],1):
                price=PRODUCTS[pid-1][3]; ref=f"DEMO-{n:05d}"; t=now()
                db.execute("UPDATE products SET stock=stock-? WHERE id=?",(qty,pid))
                db.execute("INSERT INTO sales(reference,product_id,quantity,unit_price_cents,created_at) VALUES(?,?,?,?,?)",(ref,pid,qty,price,t))
                db.execute("INSERT INTO ledger(product_id,quantity_change,reason,created_at) VALUES(?,?,?,?)",(pid,-qty,"Sale "+ref,t))
@asynccontextmanager
async def lifespan(app):
    initialize(); yield
app=FastAPI(title="Enterprise Manager API",description="Fictional inventory and sales operations demo. No real payments.",version="0.1.0",lifespan=lifespan)
app.mount("/static",StaticFiles(directory=ROOT/"static"),name="static")
@app.get("/",include_in_schema=False)
def home(): return FileResponse(ROOT/"static/index.html")
class Login(BaseModel):
    role:str
class Sale(BaseModel):
    product_id:int=Field(gt=0)
    quantity:int=Field(gt=0,le=10000)
    reference:str=Field(min_length=8,max_length=100)
class Restock(BaseModel):
    product_id:int=Field(gt=0)
    quantity:int=Field(gt=0,le=10000)
def access(authorization,write=False):
    token=(authorization or "").removeprefix("Bearer ")
    with LOCK: role=TOKENS.get(token)
    if not role: raise HTTPException(401,"Start a demo session.")
    if write and role!="manager": raise HTTPException(403,"Manager access required.")
    return role
@app.post("/api/session")
def session(payload:Login):
    if payload.role not in {"manager","viewer"}: raise HTTPException(400,"Choose manager or viewer.")
    token=secrets.token_urlsafe(32)
    with LOCK:
        if len(TOKENS)>=5000: TOKENS.pop(next(iter(TOKENS)))
        TOKENS[token]=payload.role
    return {"token":token,"role":payload.role}
@app.get("/api/products")
def products(authorization:str|None=Header(None)):
    access(authorization)
    with conn() as db: return [dict(r) for r in db.execute("SELECT * FROM products ORDER BY name")]
@app.get("/api/sales")
def sales(authorization:str|None=Header(None)):
    access(authorization)
    with conn() as db: return [dict(r) for r in db.execute("SELECT s.*,p.name FROM sales s JOIN products p ON p.id=s.product_id ORDER BY s.id DESC LIMIT 100")]
@app.get("/api/ledger")
def ledger(authorization:str|None=Header(None)):
    access(authorization)
    with conn() as db: return [dict(r) for r in db.execute("SELECT l.*,p.name FROM ledger l JOIN products p ON p.id=l.product_id ORDER BY l.id DESC LIMIT 100")]
@app.get("/api/dashboard")
def dashboard(authorization:str|None=Header(None)):
    access(authorization)
    with conn() as db:
        catalog=db.execute("SELECT COUNT(*) count, SUM(stock) units,SUM(stock*price_cents) inventory_value, SUM(stock<=reorder) low_stock FROM products").fetchone()
        totals=db.execute("SELECT COUNT(*) sale_count,COALESCE(SUM(quantity*unit_price_cents),0) revenue,COALESCE(SUM(quantity),0) sold FROM sales").fetchone()
        cats=db.execute("SELECT category,SUM(stock*price_cents) value FROM products GROUP BY category ORDER BY value DESC").fetchall()
        return {**dict(catalog),**dict(totals),"categories":[dict(r) for r in cats]}
@app.post("/api/sales",status_code=201)
def create_sale(payload:Sale,authorization:str|None=Header(None)):
    access(authorization,True)
    with conn() as db:
        db.execute("BEGIN IMMEDIATE")
        existing=db.execute("SELECT * FROM sales WHERE reference=?",(payload.reference,)).fetchone()
        if existing:
            if existing["product_id"]!=payload.product_id or existing["quantity"]!=payload.quantity: raise HTTPException(409,"Reference already used for different sale.")
            return {**dict(existing),"replayed":True}
        product=db.execute("SELECT * FROM products WHERE id=?",(payload.product_id,)).fetchone()
        if not product: raise HTTPException(404,"Product not found.")
        if product["stock"]<payload.quantity: raise HTTPException(409,"Insufficient stock.")
        db.execute("UPDATE products SET stock=stock-? WHERE id=?",(payload.quantity,payload.product_id))
        t=now()
        row=db.execute("INSERT INTO sales(reference,product_id,quantity,unit_price_cents,created_at) VALUES(?,?,?,?,?)",(payload.reference,payload.product_id,payload.quantity,product["price_cents"],t))
        db.execute("INSERT INTO ledger(product_id,quantity_change,reason,created_at) VALUES(?,?,?,?)",(payload.product_id,-payload.quantity,"Sale "+payload.reference,t))
        return {**dict(db.execute("SELECT * FROM sales WHERE id=?",(row.lastrowid,)).fetchone()),"replayed":False}
@app.post("/api/restock")
def restock(payload:Restock,authorization:str|None=Header(None)):
    access(authorization,True)
    with conn() as db:
        db.execute("BEGIN IMMEDIATE")
        row=db.execute("UPDATE products SET stock=stock+? WHERE id=?",(payload.quantity,payload.product_id))
        if not row.rowcount: raise HTTPException(404,"Product not found.")
        db.execute("INSERT INTO ledger(product_id,quantity_change,reason,created_at) VALUES(?,?,?,?)",(payload.product_id,payload.quantity,"Restock",now()))
        return dict(db.execute("SELECT * FROM products WHERE id=?",(payload.product_id,)).fetchone())
