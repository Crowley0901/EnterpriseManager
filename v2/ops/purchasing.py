"""Branch purchase commitments, partial deliveries and immutable receipt evidence."""
from .db import now, one, rows
from . import models as m
from .service import Conflict, NotFound, audit, fingerprint, product, record_receipt

# Quantities come from actual receipt lines, not a second mutable stock counter.
TOTALS = """
SELECT l.order_id,
       SUM(l.quantity) AS ordered_units, SUM(l.quantity*l.cost_cents) AS ordered_cents,
       SUM(COALESCE(d.received,0)) AS received_units,
       SUM(COALESCE(d.received,0)*l.cost_cents) AS received_cents
FROM purchase_order_lines l
LEFT JOIN (
    SELECT link.order_id,rl.product_id,SUM(rl.quantity) AS received
    FROM purchase_order_receipts link JOIN receipt_lines rl ON rl.receipt_id=link.receipt_id
    GROUP BY link.order_id,rl.product_id
) d ON d.order_id=l.order_id AND d.product_id=l.product_id
GROUP BY l.order_id
"""
STATUS = """CASE WHEN o.cancelled_at IS NOT NULL THEN 'cancelled'
    WHEN t.received_units=t.ordered_units THEN 'received'
    WHEN t.received_units>0 THEN 'partial' ELSE 'open' END"""
SUMMARY = """SELECT o.id,o.branch_id,o.supplier_id,s.name AS supplier,o.reference,o.note,
    o.created_at,u.username,o.cancelled_at,o.cancel_reason,cu.username AS cancelled_by,
    t.ordered_units,t.received_units,t.ordered_cents,t.received_cents,
    t.ordered_units-t.received_units AS unreceived_units,
    CASE WHEN o.cancelled_at IS NULL THEN t.ordered_cents-t.received_cents ELSE 0 END AS open_commitment_cents,
    """+STATUS+""" AS status
    FROM purchase_orders o JOIN suppliers s ON s.id=o.supplier_id
    JOIN users u ON u.id=o.user_id LEFT JOIN users cu ON cu.id=o.cancelled_by
    JOIN ("""+TOTALS+""") t ON t.order_id=o.id"""

def history(conn, branch, before=None, limit=25, status=None):
    conditions=["o.branch_id=?"]; args=[branch]
    if before is not None:
        conditions.append("o.id<?");args.append(before)
    if status is not None:
        conditions.append("("+STATUS+")=?");args.append(status)
    data=rows(conn,SUMMARY+" WHERE "+" AND ".join(conditions)+" ORDER BY o.id DESC LIMIT ?",(*args,limit+1))
    return {"items":data[:limit],"next_before":data[limit-1]["id"] if len(data)>limit else None}

def details(conn, branch, ident):
    result=one(conn,SUMMARY+" WHERE o.branch_id=? AND o.id=?", (branch,ident))
    if result is None:
        raise NotFound("Purchase order does not exist in this branch.")
    result["lines"]=rows(conn,"""SELECT l.product_id,p.sku,p.name,l.quantity AS ordered_quantity,l.cost_cents,
        COALESCE((SELECT SUM(rl.quantity) FROM purchase_order_receipts link
        JOIN receipt_lines rl ON rl.receipt_id=link.receipt_id
        WHERE link.order_id=l.order_id AND rl.product_id=l.product_id),0) AS received_quantity
        FROM purchase_order_lines l JOIN products p ON p.id=l.product_id
        WHERE l.order_id=? ORDER BY p.name,p.id""",(ident,))
    for line in result["lines"]:
        line["unreceived_quantity"]=line["ordered_quantity"]-line["received_quantity"]
        line["remaining_quantity"]=line["unreceived_quantity"] if result["cancelled_at"] is None else 0
    result["receipt_count"]=one(conn,"SELECT COUNT(*) AS n FROM purchase_order_receipts WHERE order_id=?",(ident,))["n"]
    return result

def receipt_history(conn,branch,ident,before=None,limit=25):
    if not one(conn,"SELECT id FROM purchase_orders WHERE branch_id=? AND id=?",(branch,ident)):
        raise NotFound("Purchase order does not exist in this branch.")
    args=[ident,branch]; clause=""
    if before is not None:
        clause=" AND r.id<?";args.append(before)
    data=rows(conn,"""SELECT r.id,r.reference,r.total_cents,r.created_at,u.username
        FROM purchase_order_receipts link JOIN receipts r ON r.id=link.receipt_id
        JOIN users u ON u.id=r.user_id WHERE link.order_id=? AND r.branch_id=?"""+clause+
        " ORDER BY r.id DESC LIMIT ?",(*args,limit+1))
    for receipt in data[:limit]:
        receipt["lines"]=rows(conn,"""SELECT rl.product_id,p.sku,p.name,rl.quantity,rl.cost_cents
            FROM receipt_lines rl JOIN products p ON p.id=rl.product_id WHERE rl.receipt_id=? ORDER BY p.name,p.id""",(receipt["id"],))
    return {"items":data[:limit],"next_before":data[limit-1]["id"] if len(data)>limit else None}

def create(conn, branch, user, body):
    existing=one(conn,"SELECT id,request_hash FROM purchase_orders WHERE branch_id=? AND reference=?",(branch,body.reference))
    digest=fingerprint(body)
    if existing:
        if existing["request_hash"]!=digest:
            raise Conflict("This order reference has already been used with different data.")
        return {**details(conn,branch,existing["id"]),"replayed":True}
    if not one(conn,"SELECT id FROM suppliers WHERE id=?",(body.supplier_id,)):
        raise NotFound("Supplier does not exist.")
    for line in body.lines:
        product(conn,line.product_id)
    ident=conn.execute("""INSERT INTO purchase_orders(branch_id,supplier_id,user_id,reference,request_hash,note,created_at)
        VALUES(?,?,?,?,?,?,?) RETURNING id""",(branch,body.supplier_id,user["id"],body.reference,digest,body.note,now())).fetchone()["id"]
    conn.executemany("INSERT INTO purchase_order_lines VALUES(?,?,?,?)",
        [(ident,l.product_id,l.quantity,l.cost_cents) for l in body.lines])
    audit(conn,user,"purchase_order.created",{"order_id":ident,"lines":len(body.lines)},branch)
    return {**details(conn,branch,ident),"replayed":False}

def deliver(conn, branch, user, ident, body):
    order=details(conn,branch,ident)
    indexed={l["product_id"]:l for l in order["lines"]}
    priced=[]
    for line in body.lines:
        if line.product_id not in indexed:
            raise Conflict("A delivery item is not part of this order.")
        priced.append(m.ReceiptLine(product_id=line.product_id,quantity=line.quantity,cost_cents=indexed[line.product_id]["cost_cents"]))
    receipt=m.Receipt(reference=body.reference,supplier_id=order["supplier_id"],lines=priced)
    # Check replay BEFORE terminal-state and remaining-quantity guards; an exact
    # network retry must return the original receipt even after order completion.
    existing=one(conn,"SELECT id FROM receipts WHERE branch_id=? AND reference=?",(branch,body.reference))
    if existing:
        result=record_receipt(conn,branch,user,receipt,order_id=ident)
        return {"receipt":result,"order":order,"replayed":True}
    if order["status"] not in ("open","partial"):
        raise Conflict("This order is no longer open for deliveries.")
    for line in body.lines:
        if line.quantity>indexed[line.product_id]["remaining_quantity"]:
            raise Conflict("Delivery exceeds the remaining ordered quantity. Nothing was received.")
    result=record_receipt(conn,branch,user,receipt,order_id=ident)
    conn.execute("INSERT INTO purchase_order_receipts VALUES(?,?)",(result["id"],ident))
    audit(conn,user,"purchase_order.delivered",{"order_id":ident,"receipt_id":result["id"]},branch)
    return {"receipt":result,"order":details(conn,branch,ident),"replayed":False}

def cancel(conn, branch, user, ident, body):
    order=details(conn,branch,ident)
    if order["status"]=="cancelled":
        if body.reason!=order["cancel_reason"]:
            raise Conflict("This order has already been cancelled with a different reason.")
        return {**order,"replayed":True}
    if order["status"]=="received":
        raise Conflict("A completely received order cannot be cancelled.")
    conn.execute("UPDATE purchase_orders SET cancelled_at=?,cancelled_by=?,cancel_reason=? WHERE id=? AND branch_id=?",
                 (now(),user["id"],body.reason,ident,branch))
    audit(conn,user,"purchase_order.cancelled",{"order_id":ident,"unreceived_units":order["unreceived_units"]},branch)
    return {**details(conn,branch,ident),"replayed":False}
