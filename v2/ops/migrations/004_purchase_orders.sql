-- Order commitments do not move inventory. Receipt links retain original evidence.
CREATE TABLE purchase_orders (
  id INTEGER PRIMARY KEY, branch_id INTEGER NOT NULL REFERENCES branches(id),
  supplier_id INTEGER NOT NULL REFERENCES suppliers(id), user_id INTEGER NOT NULL REFERENCES users(id),
  reference TEXT NOT NULL, request_hash TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL,
  cancelled_at TEXT, cancelled_by INTEGER REFERENCES users(id), cancel_reason TEXT,
  UNIQUE(branch_id,reference),
  CHECK((cancelled_at IS NULL AND cancelled_by IS NULL AND cancel_reason IS NULL)
     OR (cancelled_at IS NOT NULL AND cancelled_by IS NOT NULL AND cancel_reason IS NOT NULL))
);
CREATE TABLE purchase_order_lines (
  order_id INTEGER NOT NULL REFERENCES purchase_orders(id),
  product_id INTEGER NOT NULL REFERENCES products(id),
  quantity INTEGER NOT NULL CHECK(quantity BETWEEN 1 AND 100000),
  cost_cents INTEGER NOT NULL CHECK(cost_cents BETWEEN 1 AND 100000000),
  PRIMARY KEY(order_id,product_id)
);
CREATE TABLE purchase_order_receipts (
  receipt_id INTEGER PRIMARY KEY REFERENCES receipts(id),
  order_id INTEGER NOT NULL REFERENCES purchase_orders(id)
);
CREATE INDEX orders_branch_id ON purchase_orders(branch_id,id DESC);
CREATE INDEX order_receipts_order_id ON purchase_order_receipts(order_id,receipt_id DESC);
PRAGMA user_version=4;
