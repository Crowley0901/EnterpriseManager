"""HTTP API and access-control boundary."""
import os
import secrets
import time
from typing import Literal
from datetime import date
from pathlib import Path

from fastapi import FastAPI, Depends, HTTPException, Request, Response, Query, Path as ApiPath
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import models as m, service as s, security as sec, counting, purchasing
from .db import Database, IntegrityConflict, one, rows
from .reporting import report_csv

STATIC = Path(__file__).resolve().parents[1] / "static"
COOKIE = "em_session"

def create_app(db_path=None, secure_cookie=None):
    db = Database(db_path or os.environ.get("EM_DB", "data/operations.db"))
    db.init()
    secure = secure_cookie if secure_cookie is not None else os.environ.get("EM_SECURE_COOKIE","0") == "1"
    app = FastAPI(title="Enterprise Manager Operations API",version="2.0.0-alpha.8")
    # Random dummy hash keeps unknown-account and wrong-password verification comparable.
    dummy_hash = sec.hash_password(secrets.token_urlsafe(24))

    @app.middleware("http")
    async def guard(request, call_next):
        if request.method not in {"GET","HEAD","OPTIONS"} and request.headers.get("X-EM-Request") != "1":
            return JSONResponse({"detail":"Send X-EM-Request: 1 for all mutations."},status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        if request.url.path == "/":
            response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        return response

    @app.exception_handler(s.Conflict)
    async def conflict(_,exc):
        return JSONResponse({"detail":str(exc)},status_code=409)

    @app.exception_handler(s.NotFound)
    async def missing(_,exc):
        return JSONResponse({"detail":str(exc)},status_code=404)

    @app.exception_handler(IntegrityConflict)
    async def integrity(_,exc):
        return JSONResponse({"detail":"The operation conflicts with an existing record or constraint."},status_code=409)

    @app.exception_handler(RequestValidationError)
    async def validation(_,exc):
        # Never echo credentials or user-provided payloads into errors.
        return JSONResponse({"detail":[{"loc":e["loc"],"msg":e["msg"],"type":e["type"]} for e in exc.errors()]},status_code=422)

    def actor(request: Request):
        with db.read() as conn:
            user = sec.current_user(conn,request.cookies.get(COOKIE))
        if not user:
            raise HTTPException(401,"Sign in to continue.")
        return user

    def allow(user,*roles):
        if user["role"] not in roles:
            raise HTTPException(403,"Your role cannot perform this operation.")

    def scope(conn,branch,user):
        if user["role"] != "admin" and user["branch_id"] != branch:
            raise HTTPException(403,"You do not have access to this branch.")
        if not one(conn,"SELECT id FROM branches WHERE id=?",(branch,)):
            raise s.NotFound("Branch does not exist.")

    @app.get("/healthz")
    def health():
        with db.read() as conn:
            conn.execute("SELECT 1").fetchone()
        return {"status":"ok"}

    @app.post("/api/auth/login")
    def login(body:m.Login,request:Request,response:Response):
        # Count attempts before hashing, including unknown usernames. Never trust forwarded IP headers.
        client = request.client.host if request.client else "unknown"
        t = int(time.time())
        with db.write() as conn:
            conn.execute("DELETE FROM login_limits WHERE window_start<=?",(t-300,))
            limit = one(conn,"SELECT * FROM login_limits WHERE client=?",(client,))
            if limit and limit["attempts"] >= 20:
                raise HTTPException(429,"Too many sign-in attempts. Try again in five minutes.")
            conn.execute("""INSERT INTO login_limits VALUES(?,?,1) ON CONFLICT(client) DO UPDATE SET attempts=login_limits.attempts+1""",(client,t))
            user = one(conn,"SELECT * FROM users WHERE lower(username)=lower(?)",(body.username,))
        valid = sec.verify_password(body.password,user["password_hash"] if user else dummy_hash)
        if not valid or not user or not user["active"]:
            raise HTTPException(401,"Invalid username or password.")
        with db.write() as conn:
            # Invalidate the caller's prior session on successful reauthentication.
            old = request.cookies.get(COOKIE)
            if old:
                conn.execute("DELETE FROM sessions WHERE token_hash=?",(sec.digest_token(old),))
            token = sec.issue_session(conn,user["id"])
            conn.execute("DELETE FROM login_limits WHERE client=?",(client,))
        response.set_cookie(COOKIE,token,httponly=True,secure=secure,samesite="strict",max_age=sec.SESSION_SECONDS,path="/")
        return {"id":user["id"],"username":user["username"],"role":user["role"],"branch_id":user["branch_id"]}

    @app.post("/api/auth/logout")
    def logout(request:Request,response:Response):
        token = request.cookies.get(COOKIE)
        if token:
            with db.write() as conn:
                conn.execute("DELETE FROM sessions WHERE token_hash=?",(sec.digest_token(token),))
        response.delete_cookie(COOKIE,path="/",httponly=True,secure=secure,samesite="strict")
        return {"ok":True}

    @app.get("/api/me")
    def me(user=Depends(actor)):
        return user

    @app.get("/api/branches")
    def branches(user=Depends(actor)):
        with db.read() as conn:
            return rows(conn,"SELECT * FROM branches ORDER BY name") if user["role"]=="admin" else rows(conn,"SELECT * FROM branches WHERE id=?",(user["branch_id"],))

    @app.post("/api/branches",status_code=201)
    def create_branch(body:m.Branch,user=Depends(actor)):
        allow(user,"admin")
        with db.write() as conn:
            ident=conn.execute("INSERT INTO branches(name) VALUES(?) RETURNING id",(body.name,)).fetchone()["id"]
            s.audit(conn,user,"branch.created",{"branch_id":ident},ident)
            return {"id":ident,"name":body.name}

    @app.get("/api/users")
    def accounts(user=Depends(actor)):
        allow(user,"admin")
        with db.read() as conn:
            return rows(conn,"SELECT id,username,role,branch_id,active FROM users ORDER BY username")

    @app.post("/api/users",status_code=201)
    def create_account(body:m.Account,user=Depends(actor)):
        allow(user,"admin")
        password_hash = sec.hash_password(body.password)
        with db.write() as conn:
            if body.branch_id:
                scope(conn,body.branch_id,user)
            ident=conn.execute("INSERT INTO users(username,password_hash,role,branch_id) VALUES(?,?,?,?) RETURNING id",(body.username,password_hash,body.role,body.branch_id)).fetchone()["id"]
            s.audit(conn,user,"user.created",{"user_id":ident,"role":body.role},body.branch_id)
            return {"id":ident,"username":body.username,"role":body.role,"branch_id":body.branch_id}

    @app.post("/api/users/{ident}/status")
    def account_status(ident:int,body:m.AccountStatus,user=Depends(actor)):
        allow(user,"admin")
        if ident==user["id"]:
            raise HTTPException(409,"You cannot change your own account status.")
        with db.write() as conn:
            account=one(conn,"SELECT id,branch_id FROM users WHERE id=?",(ident,))
            if not account:
                raise s.NotFound("Account does not exist.")
            conn.execute("UPDATE users SET active=? WHERE id=?",(int(body.active),ident))
            if not body.active:
                conn.execute("DELETE FROM sessions WHERE user_id=?",(ident,))
            s.audit(conn,user,"user.status_changed",{"user_id":ident,"active":body.active},account["branch_id"])
            return {"id":ident,"active":body.active}

    @app.get("/api/audit/global")
    def global_audit(user=Depends(actor)):
        allow(user,"admin")
        with db.read() as conn:
            return rows(conn,"""SELECT a.id,u.username,a.action,a.detail,a.created_at FROM audit a
                JOIN users u ON u.id=a.user_id WHERE a.branch_id IS NULL ORDER BY a.id DESC LIMIT 100""")

    @app.get("/api/suppliers")
    def suppliers(user=Depends(actor)):
        allow(user,"admin","manager")
        with db.read() as conn:
            return rows(conn,"SELECT * FROM suppliers ORDER BY name")

    @app.post("/api/suppliers",status_code=201)
    def supplier(body:m.Supplier,user=Depends(actor)):
        allow(user,"admin","manager")
        with db.write() as conn:
            ident=conn.execute("INSERT INTO suppliers(name,contact) VALUES(?,?) RETURNING id",(body.name,body.contact)).fetchone()["id"]
            s.audit(conn,user,"supplier.created",{"supplier_id":ident})
            return {"id":ident,"name":body.name}

    @app.post("/api/products",status_code=201)
    def add_product(body:m.Product,user=Depends(actor)):
        allow(user,"admin")
        with db.write() as conn:
            ident=conn.execute("INSERT INTO products(sku,name,price_cents,reorder_level) VALUES(?,?,?,?) RETURNING id",(body.sku,body.name,body.price_cents,body.reorder_level)).fetchone()["id"]
            s.audit(conn,user,"product.created",{"product_id":ident})
            return {"id":ident,**body.model_dump()}

    @app.get("/api/branches/{branch}/inventory")
    def stock(branch:int,user=Depends(actor)):
        with db.read() as conn:
            scope(conn,branch,user)
            return s.inventory(conn,branch)

    @app.get("/api/branches/{branch}/stock-counts/snapshot")
    def count_snapshot(branch:int,request:Request):
        with db.read() as conn:
            user=sec.current_user(conn,request.cookies.get(COOKIE))
            if not user: raise HTTPException(401,"Sign in to continue.")
            allow(user,"admin","manager")
            scope(conn,branch,user)
            return counting.snapshot(conn,branch)

    @app.get("/api/branches/{branch}/stock-counts")
    def count_history(branch:int,request:Request,before:int|None=Query(None,gt=0,le=2**63-1),limit:int=Query(25,ge=1,le=100)):
        with db.read() as conn:
            user=sec.current_user(conn,request.cookies.get(COOKIE))
            if not user: raise HTTPException(401,"Sign in to continue.")
            allow(user,"admin","manager","viewer")
            scope(conn,branch,user)
            return counting.history(conn,branch,before,limit)

    @app.get("/api/branches/{branch}/stock-counts/{ident}")
    def count_detail(branch:int,request:Request,ident:int=ApiPath(gt=0,le=2**63-1)):
        with db.read() as conn:
            user=sec.current_user(conn,request.cookies.get(COOKIE))
            if not user: raise HTTPException(401,"Sign in to continue.")
            allow(user,"admin","manager","viewer")
            scope(conn,branch,user)
            return counting.details(conn,branch,ident)

    @app.post("/api/branches/{branch}/stock-counts",status_code=201)
    def record_count(branch:int,body:m.StockCount,request:Request,response:Response):
        with db.write() as conn:
            # Authorization is checked within the same transaction as the adjustment.
            user=sec.current_user(conn,request.cookies.get(COOKIE))
            if not user: raise HTTPException(401,"Sign in to continue.")
            allow(user,"admin","manager")
            scope(conn,branch,user)
            result=counting.reconcile(conn,branch,user,body)
            if result["replayed"]: response.status_code=200
            return result

    @app.get("/api/branches/{branch}/shift")
    def shift(branch:int,user=Depends(actor)):
        with db.read() as conn:
            scope(conn,branch,user)
            return s.shift_summary(conn,branch)

    @app.post("/api/branches/{branch}/shift/open",status_code=201)
    def open_shift(branch:int,body:m.OpenShift,user=Depends(actor)):
        allow(user,"admin","manager","cashier")
        with db.write() as conn:
            scope(conn,branch,user)
            return s.start_shift(conn,branch,user,body)

    @app.post("/api/branches/{branch}/shift/close")
    def close_shift(branch:int,body:m.CloseShift,user=Depends(actor)):
        allow(user,"admin","manager")
        with db.write() as conn:
            scope(conn,branch,user)
            return s.close_shift(conn,branch,user,body)

    @app.post("/api/branches/{branch}/sales",status_code=201)
    def sale(branch:int,body:m.Sale,user=Depends(actor)):
        allow(user,"admin","manager","cashier")
        with db.write() as conn:
            scope(conn,branch,user)
            return s.record_sale(conn,branch,user,body)

    @app.post("/api/branches/{branch}/receipts",status_code=201)
    def receipt(branch:int,body:m.Receipt,user=Depends(actor)):
        allow(user,"admin","manager")
        with db.write() as conn:
            scope(conn,branch,user)
            return s.record_receipt(conn,branch,user,body)

    def purchasing_actor(conn,branch,request,write=False):
        user=sec.current_user(conn,request.cookies.get(COOKIE))
        if not user: raise HTTPException(401,"Sign in to continue.")
        allow(user,*("admin","manager") if write else ("admin","manager","viewer"))
        scope(conn,branch,user)
        return user

    @app.get("/api/branches/{branch}/purchase-orders")
    def order_history(branch:int,request:Request,before:int|None=Query(None,gt=0,le=2**63-1),
                      limit:int=Query(25,ge=1,le=100),status:Literal["open","partial","received","cancelled"]|None=None):
        with db.read() as conn:
            purchasing_actor(conn,branch,request)
            return purchasing.history(conn,branch,before,limit,status)

    @app.post("/api/branches/{branch}/purchase-orders",status_code=201)
    def create_order(branch:int,body:m.PurchaseOrder,request:Request,response:Response):
        with db.write() as conn:
            user=purchasing_actor(conn,branch,request,write=True)
            result=purchasing.create(conn,branch,user,body)
            if result["replayed"]: response.status_code=200
            return result

    @app.get("/api/branches/{branch}/purchase-orders/{ident}")
    def order_detail(branch:int,request:Request,ident:int=ApiPath(gt=0,le=2**63-1)):
        with db.read() as conn:
            purchasing_actor(conn,branch,request)
            return purchasing.details(conn,branch,ident)

    @app.get("/api/branches/{branch}/purchase-orders/{ident}/receipts")
    def order_receipts(branch:int,request:Request,ident:int=ApiPath(gt=0,le=2**63-1),
                       before:int|None=Query(None,gt=0,le=2**63-1),limit:int=Query(25,ge=1,le=100)):
        with db.read() as conn:
            purchasing_actor(conn,branch,request)
            return purchasing.receipt_history(conn,branch,ident,before,limit)

    @app.post("/api/branches/{branch}/purchase-orders/{ident}/deliveries",status_code=201)
    def order_delivery(branch:int,body:m.OrderDelivery,request:Request,response:Response,ident:int=ApiPath(gt=0,le=2**63-1)):
        with db.write() as conn:
            user=purchasing_actor(conn,branch,request,write=True)
            result=purchasing.deliver(conn,branch,user,ident,body)
            if result["replayed"]: response.status_code=200
            return result

    @app.post("/api/branches/{branch}/purchase-orders/{ident}/cancel")
    def cancel_order(branch:int,body:m.OrderCancellation,request:Request,ident:int=ApiPath(gt=0,le=2**63-1)):
        with db.write() as conn:
            user=purchasing_actor(conn,branch,request,write=True)
            return purchasing.cancel(conn,branch,user,ident,body)

    @app.post("/api/branches/{branch}/expenses",status_code=201)
    def expense(branch:int,body:m.Expense,user=Depends(actor)):
        allow(user,"admin","manager")
        with db.write() as conn:
            scope(conn,branch,user)
            return s.record_expense(conn,branch,user,body)

    @app.post("/api/branches/{branch}/transfers",status_code=201)
    def transfer(branch:int,body:m.Transfer,user=Depends(actor)):
        # Only administrators have permission to write to both branches.
        allow(user,"admin")
        with db.write() as conn:
            scope(conn,branch,user)
            scope(conn,body.destination_branch_id,user)
            return s.move_stock(conn,branch,user,body)

    @app.get("/api/branches/{branch}/returnable-sales")
    def returnable(branch:int,user=Depends(actor)):
        allow(user,"admin","manager")
        with db.read() as conn:
            scope(conn,branch,user)
            return s.returnable_sales(conn,branch)

    @app.get("/api/branches/{branch}/sales/{sale_id}")
    def sale_detail(branch:int,sale_id:int,user=Depends(actor)):
        allow(user,"admin","manager","viewer")
        with db.read() as conn:
            scope(conn,branch,user)
            return s.sale_details(conn,branch,sale_id)

    @app.post("/api/branches/{branch}/returns",status_code=201)
    def sale_return(branch:int,body:m.SaleReturn,user=Depends(actor)):
        allow(user,"admin","manager")
        with db.write() as conn:
            scope(conn,branch,user)
            return s.record_return(conn,branch,user,body)

    @app.get("/api/branches/{branch}/activity/{kind}")
    def activity(branch:int,kind:str,user=Depends(actor)):
        queries = {
          "sales": "SELECT id,reference,method,total_cents,created_at FROM sales WHERE branch_id=? ORDER BY id DESC LIMIT 100",
          "receipts": "SELECT r.id,r.reference,s.name AS supplier,r.total_cents,r.created_at FROM receipts r JOIN suppliers s ON s.id=r.supplier_id WHERE r.branch_id=? ORDER BY r.id DESC LIMIT 100",
          "expenses": "SELECT id,reference,description,category,method,amount_cents,created_at FROM expenses WHERE branch_id=? ORDER BY id DESC LIMIT 100",
          "returns": "SELECT id,reference,sale_id,method,total_cents,reason,created_at FROM sale_returns WHERE branch_id=? ORDER BY id DESC LIMIT 100",
          "transfers": "SELECT t.id,t.reference,b.name AS source,d.name AS destination,t.note,t.created_at FROM stock_transfers t JOIN branches b ON b.id=t.branch_id JOIN branches d ON d.id=t.destination_branch_id WHERE (t.branch_id=? OR t.destination_branch_id=?) ORDER BY t.id DESC LIMIT 100",
          "ledger": "SELECT l.id,p.sku,p.name,l.delta,l.reason,l.reference_id,l.created_at FROM ledger l JOIN products p ON p.id=l.product_id WHERE l.branch_id=? ORDER BY l.id DESC LIMIT 100",
          "shifts": "SELECT id,opened_at,closed_at,opening_cents,expected_cents,counted_cents,variance_cents FROM shifts WHERE branch_id=? ORDER BY id DESC LIMIT 100",
          "audit": "SELECT a.id,u.username,a.action,a.detail,a.created_at FROM audit a JOIN users u ON u.id=a.user_id WHERE a.branch_id=? ORDER BY a.id DESC LIMIT 100",
        }
        if kind not in queries:
            raise s.NotFound("Unknown activity type.")
        if kind in {"receipts","expenses","audit","shifts","returns","transfers"}:
            allow(user,"admin","manager","viewer")
        with db.read() as conn:
            scope(conn,branch,user)
            return rows(conn,queries[kind],(branch,branch) if kind=="transfers" else (branch,))

    def report_data(branch,start,end,user):
        allow(user,"admin","manager","viewer")
        if start>end or (end-start).days>366:
            raise HTTPException(422,"Select a valid date range of at most 367 days.")
        with db.read() as conn:
            scope(conn,branch,user)
            return s.report(conn,branch,start.isoformat(),end.isoformat())

    @app.get("/api/branches/{branch}/report")
    def report(branch:int,start:date,end:date,user=Depends(actor)):
        return report_data(branch,start,end,user)

    @app.get("/api/branches/{branch}/report.csv")
    def download_report(branch:int,start:date,end:date,user=Depends(actor)):
        data=report_data(branch,start,end,user)
        content=report_csv(data,branch,start.isoformat(),end.isoformat())
        name=f"branch-{branch}-operations-{start.isoformat()}_{end.isoformat()}.csv"
        return Response(content=content,media_type="text/csv",
                        headers={"Content-Disposition":f'attachment; filename="{name}"'})

    @app.get("/")
    def home():
        return FileResponse(STATIC/"index.html")

    app.mount("/static",StaticFiles(directory=STATIC),name="static")
    return app
