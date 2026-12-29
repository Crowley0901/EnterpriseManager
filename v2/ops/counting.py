"""Branch stock reconciliation with optimistic movement guards and evidence."""
from .db import now, one, rows
from .service import Conflict, NotFound, audit, fingerprint, product

def snapshot(conn, branch):
    return rows(conn, """SELECT p.id AS product_id,p.sku,p.name,
        COALESCE(s.quantity,0) AS expected_quantity,
        COALESCE((SELECT MAX(l.id) FROM ledger l WHERE l.branch_id=? AND l.product_id=p.id),0) AS expected_movement_id
        FROM products p LEFT JOIN stock s ON s.branch_id=? AND s.product_id=p.id ORDER BY p.name,p.id""",
        (branch,branch))

def details(conn, branch, ident):
    count=one(conn, """SELECT c.id,c.reference,c.branch_id,c.reason,c.created_at,u.username
        FROM stock_counts c JOIN users u ON u.id=c.user_id WHERE c.branch_id=? AND c.id=?""",(branch,ident))
    if not count:
        raise NotFound("Stock count does not exist in this branch.")
    count["lines"]=rows(conn, """SELECT l.product_id,p.sku,p.name,l.expected_quantity,l.counted_quantity,
        l.counted_quantity-l.expected_quantity AS delta,l.expected_movement_id
        FROM stock_count_lines l JOIN products p ON p.id=l.product_id WHERE count_id=?
        ORDER BY p.name,p.id""",(ident,))
    return count

def history(conn, branch, before=None, limit=25):
    args=[branch]
    clause=""
    if before is not None:
        clause=" AND c.id<?";args.append(before)
    result=rows(conn, """SELECT c.id,c.reference,c.reason,c.created_at,u.username,
        COUNT(l.product_id) AS products,
        SUM(CASE WHEN l.counted_quantity<>l.expected_quantity THEN 1 ELSE 0 END) AS discrepancies,
        SUM(l.counted_quantity-l.expected_quantity) AS net_units
        FROM stock_counts c JOIN users u ON u.id=c.user_id
        JOIN stock_count_lines l ON l.count_id=c.id
        WHERE c.branch_id=?"""+clause+""" GROUP BY c.id,c.reference,c.reason,c.created_at,u.username
        ORDER BY c.id DESC LIMIT ?""", (*args,limit+1))
    return {"items":result[:limit],"next_before":result[limit-1]["id"] if len(result)>limit else None}

def reconcile(conn, branch, user, body):
    """Caller owns a serialized writer transaction and rechecks branch access."""
    existing=one(conn,"SELECT id,request_hash FROM stock_counts WHERE branch_id=? AND reference=?",(branch,body.reference))
    digest=fingerprint(body)
    if existing:
        if existing["request_hash"]!=digest:
            raise Conflict("This count reference has already been used with different data.")
        return {**details(conn,branch,existing["id"]),"replayed":True}
    # Validate every line before creating any evidence or writing stock. Checking
    # the last movement ID also catches quantities that changed and changed back.
    for line in body.lines:
        p=product(conn,line.product_id)
        quantity=one(conn,"SELECT quantity FROM stock WHERE branch_id=? AND product_id=?",(branch,line.product_id))
        last=conn.execute("SELECT COALESCE(MAX(id),0) FROM ledger WHERE branch_id=? AND product_id=?",(branch,line.product_id)).fetchone()[0]
        if (quantity["quantity"] if quantity else 0)!=line.expected_quantity or last!=line.expected_movement_id:
            raise Conflict(f"Stock changed for {p['sku']}. Reload the snapshot and recount before applying this count.")
    timestamp=now()
    ident=conn.execute("""INSERT INTO stock_counts(branch_id,user_id,reference,request_hash,reason,created_at)
        VALUES(?,?,?,?,?,?) RETURNING id""",(branch,user["id"],body.reference,digest,body.reason,timestamp)).fetchone()["id"]
    changed=0
    for line in body.lines:
        conn.execute("INSERT INTO stock_count_lines VALUES(?,?,?,?,?)",
                     (ident,line.product_id,line.expected_quantity,line.counted_quantity,line.expected_movement_id))
        delta=line.counted_quantity-line.expected_quantity
        if delta:
            conn.execute("""INSERT INTO stock(branch_id,product_id,quantity) VALUES(?,?,?)
                ON CONFLICT(branch_id,product_id) DO UPDATE SET quantity=excluded.quantity""",
                (branch,line.product_id,line.counted_quantity))
            conn.execute("""INSERT INTO ledger(branch_id,product_id,user_id,delta,reason,reference_id,created_at)
                VALUES(?,?,?,?,?,?,?)""",(branch,line.product_id,user["id"],delta,"count_adjustment",ident,timestamp))
            changed+=1
    audit(conn,user,"stock.reconciled",{"count_id":ident,"products":len(body.lines),"discrepancies":changed},branch)
    return {**details(conn,branch,ident),"replayed":False}
