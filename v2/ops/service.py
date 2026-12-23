"""Business operations. API transport is deliberately separate from transactions."""
import hashlib
import json

from .db import now, one, rows

class Conflict(Exception):
    pass

class NotFound(Exception):
    pass

def audit(conn, user, action, detail, branch=None):
    conn.execute("INSERT INTO audit(branch_id,user_id,action,detail,created_at) VALUES(?,?,?,?,?)",
                 (branch,user["id"],action,json.dumps(detail,sort_keys=True),now()))

def open_shift(conn, branch):
    return one(conn, "SELECT * FROM shifts WHERE branch_id=? AND closed_at IS NULL", (branch,))

def require_shift(conn, branch):
    shift = open_shift(conn, branch)
    if shift is None:
        raise Conflict("Open a cash shift before recording this operation.")
    return shift

def start_shift(conn, branch, user, body):
    if open_shift(conn, branch):
        raise Conflict("A shift is already open for this branch.")
    ident = conn.execute("INSERT INTO shifts(branch_id,opened_by,opened_at,opening_cents) VALUES(?,?,?,?)",
                         (branch,user["id"],now(),body.opening_cents)).lastrowid
    audit(conn,user,"shift.opened",{"shift_id":ident,"opening_cents":body.opening_cents},branch)
    return shift_summary(conn,branch)

def shift_summary(conn, branch):
    shift = open_shift(conn,branch)
    if shift is None:
        return None
    cash = conn.execute("SELECT COALESCE(SUM(total_cents),0) FROM sales WHERE shift_id=? AND method='cash'",(shift["id"],)).fetchone()[0]
    expense = conn.execute("SELECT COALESCE(SUM(amount_cents),0) FROM expenses WHERE shift_id=? AND method='cash'",(shift["id"],)).fetchone()[0]
    return {**shift,"cash_sales_cents":cash,"cash_expenses_cents":expense,
            "expected_cents":shift["opening_cents"]+cash-expense}

def close_shift(conn, branch, user, body):
    shift = shift_summary(conn,branch)
    if shift is None:
        raise Conflict("There is no open shift.")
    variance = body.counted_cents - shift["expected_cents"]
    conn.execute("""UPDATE shifts SET closed_by=?,closed_at=?,counted_cents=?,expected_cents=?,variance_cents=?
                    WHERE id=?""",
                 (user["id"],now(),body.counted_cents,shift["expected_cents"],variance,shift["id"]))
    audit(conn,user,"shift.closed",{"shift_id":shift["id"],"variance_cents":variance},branch)
    return one(conn,"SELECT * FROM shifts WHERE id=?",(shift["id"],))

def fingerprint(body):
    payload = body.model_dump()
    payload["lines"].sort(key=lambda x:x["product_id"])
    return hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(",",":")).encode()).hexdigest()

def replay(conn, table, branch, body):
    # 'table' is a private constant supplied by our own service functions.
    existing = one(conn,f"SELECT * FROM {table} WHERE branch_id=? AND reference=?",(branch,body.reference))
    if existing:
        if existing["request_hash"] != fingerprint(body):
            raise Conflict("This reference has already been used with different data.")
        existing.pop("request_hash")
        return {**existing,"replayed":True}
    return None

def product(conn, ident):
    result = one(conn,"SELECT * FROM products WHERE id=?",(ident,))
    if not result:
        raise NotFound(f"Product {ident} does not exist.")
    return result

def record_sale(conn, branch, user, body):
    existing = replay(conn,"sales",branch,body)
    if existing:
        return existing
    shift = require_shift(conn,branch)
    priced = []
    for line in body.lines:
        p = product(conn,line.product_id)
        changed = conn.execute("""UPDATE stock SET quantity=quantity-?
             WHERE branch_id=? AND product_id=? AND quantity>=?""",
             (line.quantity,branch,line.product_id,line.quantity)).rowcount
        if changed != 1:
            raise Conflict(f"Insufficient stock for {p['sku']}. No sale was recorded.")
        priced.append((line.product_id,line.quantity,p["price_cents"]))
    total = sum(q * price for _,q,price in priced)
    ident = conn.execute("""INSERT INTO sales(branch_id,shift_id,user_id,reference,request_hash,method,total_cents,created_at)
                  VALUES(?,?,?,?,?,?,?,?)""",(branch,shift["id"],user["id"],body.reference,fingerprint(body),body.method,total,now())).lastrowid
    conn.executemany("INSERT INTO sale_lines VALUES(?,?,?,?)",[(ident,*line) for line in priced])
    conn.executemany("""INSERT INTO ledger(branch_id,product_id,user_id,delta,reason,reference_id,created_at)
                  VALUES(?,?,?,?,?,?,?)""",[(branch,p,user["id"],-q,"sale",ident,now()) for p,q,_ in priced])
    audit(conn,user,"sale.recorded",{"sale_id":ident,"total_cents":total},branch)
    return {"id":ident,"reference":body.reference,"total_cents":total,"replayed":False}

def record_receipt(conn, branch, user, body):
    existing = replay(conn,"receipts",branch,body)
    if existing:
        return existing
    if not one(conn,"SELECT id FROM suppliers WHERE id=?",(body.supplier_id,)):
        raise NotFound("Supplier does not exist.")
    total = sum(line.quantity*line.cost_cents for line in body.lines)
    ident = conn.execute("""INSERT INTO receipts(branch_id,supplier_id,user_id,reference,request_hash,total_cents,created_at)
                        VALUES(?,?,?,?,?,?,?)""",(branch,body.supplier_id,user["id"],body.reference,fingerprint(body),total,now())).lastrowid
    for line in body.lines:
        product(conn,line.product_id)
        conn.execute("""INSERT INTO stock(branch_id,product_id,quantity) VALUES(?,?,?)
            ON CONFLICT(branch_id,product_id) DO UPDATE SET quantity=quantity+excluded.quantity""",
            (branch,line.product_id,line.quantity))
        conn.execute("INSERT INTO receipt_lines VALUES(?,?,?,?)",(ident,line.product_id,line.quantity,line.cost_cents))
        conn.execute("""INSERT INTO ledger(branch_id,product_id,user_id,delta,reason,reference_id,created_at)
            VALUES(?,?,?,?,?,?,?)""",(branch,line.product_id,user["id"],line.quantity,"receipt",ident,now()))
    audit(conn,user,"receipt.recorded",{"receipt_id":ident,"total_cents":total},branch)
    return {"id":ident,"reference":body.reference,"total_cents":total,"replayed":False}

def record_expense(conn, branch, user, body):
    shift_id = None
    if body.method == "cash":
        shift = shift_summary(conn,branch)
        if shift is None:
            raise Conflict("Open a cash shift before recording a cash expense.")
        if body.amount_cents > shift["expected_cents"]:
            raise Conflict("Cash expense exceeds the expected cash in the till.")
        shift_id = shift["id"]
    ident = conn.execute("""INSERT INTO expenses(branch_id,shift_id,user_id,description,category,method,amount_cents,created_at)
                       VALUES(?,?,?,?,?,?,?,?)""",(branch,shift_id,user["id"],body.description,body.category,body.method,body.amount_cents,now())).lastrowid
    audit(conn,user,"expense.recorded",{"expense_id":ident,"amount_cents":body.amount_cents},branch)
    return {"id":ident,"amount_cents":body.amount_cents}

def inventory(conn,branch):
    return rows(conn,"""SELECT p.*,COALESCE(s.quantity,0) AS quantity FROM products p
        LEFT JOIN stock s ON s.product_id=p.id AND s.branch_id=? ORDER BY p.name""",(branch,))

def report(conn,branch,start,end):
    params = (branch,start,end)
    by_method = rows(conn,"""SELECT method, COUNT(*) AS transactions,SUM(total_cents) AS total_cents
        FROM sales WHERE branch_id=? AND substr(created_at,1,10) BETWEEN ? AND ? GROUP BY method""",params)
    expenses = conn.execute("SELECT COALESCE(SUM(amount_cents),0) FROM expenses WHERE branch_id=? AND substr(created_at,1,10) BETWEEN ? AND ?",params).fetchone()[0]
    receipts = conn.execute("SELECT COALESCE(SUM(total_cents),0) FROM receipts WHERE branch_id=? AND substr(created_at,1,10) BETWEEN ? AND ?",params).fetchone()[0]
    daily = rows(conn,"""SELECT substr(created_at,1,10) AS day,SUM(total_cents) AS sales_cents,COUNT(*) AS transactions
        FROM sales WHERE branch_id=? AND substr(created_at,1,10) BETWEEN ? AND ? GROUP BY day ORDER BY day""",params)
    items = inventory(conn,branch)
    total = sum(row["total_cents"] for row in by_method)
    return {"sales_cents":total,"transactions":sum(row["transactions"] for row in by_method),
            "expense_cents":expenses,"receipts_cents":receipts,"stock_units":sum(item["quantity"] for item in items),
            "low_stock":[item for item in items if item["quantity"]<=item["reorder_level"]],
            "sales_by_method":by_method,"daily_sales":daily,"open_shift":shift_summary(conn,branch)}
