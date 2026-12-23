-- Preserve all v1 rows and IDs while expanding the permissible ledger events.
CREATE TABLE ledger_v2 (
  id INTEGER PRIMARY KEY, branch_id INTEGER NOT NULL REFERENCES branches(id),
  product_id INTEGER NOT NULL REFERENCES products(id), user_id INTEGER NOT NULL REFERENCES users(id),
  delta INTEGER NOT NULL CHECK(delta!=0),
  reason TEXT NOT NULL CHECK(reason IN ('sale','receipt','return','transfer_out','transfer_in')),
  reference_id INTEGER NOT NULL, created_at TEXT NOT NULL
);
INSERT INTO ledger_v2 SELECT * FROM ledger;
DROP TABLE ledger;
ALTER TABLE ledger_v2 RENAME TO ledger;
CREATE INDEX ledger_branch_id ON ledger(branch_id,id DESC);

CREATE TABLE expenses_v2 (
  id INTEGER PRIMARY KEY, branch_id INTEGER NOT NULL REFERENCES branches(id),
  shift_id INTEGER REFERENCES shifts(id), user_id INTEGER NOT NULL REFERENCES users(id),
  reference TEXT NOT NULL, request_hash TEXT NOT NULL,
  description TEXT NOT NULL, category TEXT NOT NULL, method TEXT NOT NULL CHECK(method IN ('cash','card','transfer')),
  amount_cents INTEGER NOT NULL CHECK(amount_cents>0), created_at TEXT NOT NULL,
  CHECK(method!='cash' OR shift_id IS NOT NULL), UNIQUE(branch_id,reference)
);
INSERT INTO expenses_v2
  SELECT id,branch_id,shift_id,user_id,'legacy-expense-' || id,'legacy',
         description,category,method,amount_cents,created_at FROM expenses;
DROP TABLE expenses;
ALTER TABLE expenses_v2 RENAME TO expenses;
CREATE INDEX expenses_branch_date ON expenses(branch_id,created_at);

CREATE TABLE stock_transfers (
  id INTEGER PRIMARY KEY, branch_id INTEGER NOT NULL REFERENCES branches(id),
  destination_branch_id INTEGER NOT NULL REFERENCES branches(id), user_id INTEGER NOT NULL REFERENCES users(id),
  reference TEXT NOT NULL, request_hash TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL,
  CHECK(branch_id != destination_branch_id), UNIQUE(branch_id,reference)
);
CREATE TABLE transfer_lines (
  transfer_id INTEGER NOT NULL REFERENCES stock_transfers(id),
  product_id INTEGER NOT NULL REFERENCES products(id), quantity INTEGER NOT NULL CHECK(quantity>0),
  PRIMARY KEY(transfer_id,product_id)
);
CREATE INDEX transfer_destination_id ON stock_transfers(destination_branch_id,id DESC);

CREATE TABLE sale_returns (
  id INTEGER PRIMARY KEY, branch_id INTEGER NOT NULL REFERENCES branches(id),
  sale_id INTEGER NOT NULL REFERENCES sales(id), shift_id INTEGER NOT NULL REFERENCES shifts(id),
  user_id INTEGER NOT NULL REFERENCES users(id), reference TEXT NOT NULL, request_hash TEXT NOT NULL,
  method TEXT NOT NULL CHECK(method IN ('cash','card','transfer')),
  reason TEXT NOT NULL, total_cents INTEGER NOT NULL CHECK(total_cents>0), created_at TEXT NOT NULL,
  UNIQUE(branch_id,reference)
);
CREATE TABLE return_lines (
  return_id INTEGER NOT NULL REFERENCES sale_returns(id), product_id INTEGER NOT NULL REFERENCES products(id),
  quantity INTEGER NOT NULL CHECK(quantity>0), price_cents INTEGER NOT NULL CHECK(price_cents>0),
  PRIMARY KEY(return_id,product_id)
);
CREATE INDEX returns_sale ON sale_returns(sale_id);
CREATE INDEX returns_branch_date ON sale_returns(branch_id,created_at);
CREATE INDEX returns_shift ON sale_returns(shift_id);
PRAGMA user_version=2;
