CREATE TABLE IF NOT EXISTS branches (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE,
  password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin','manager','cashier','viewer')),
  branch_id INTEGER REFERENCES branches(id), active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
  CHECK(role='admin' OR branch_id IS NOT NULL)
);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
  expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS login_limits (
  client TEXT PRIMARY KEY, window_start INTEGER NOT NULL, attempts INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS products (
  id INTEGER PRIMARY KEY, sku TEXT NOT NULL UNIQUE COLLATE NOCASE, name TEXT NOT NULL,
  price_cents INTEGER NOT NULL CHECK(price_cents BETWEEN 1 AND 100000000),
  reorder_level INTEGER NOT NULL CHECK(reorder_level>=0)
);
CREATE TABLE IF NOT EXISTS stock (
  branch_id INTEGER NOT NULL REFERENCES branches(id), product_id INTEGER NOT NULL REFERENCES products(id),
  quantity INTEGER NOT NULL CHECK(quantity>=0), PRIMARY KEY(branch_id, product_id)
);
CREATE TABLE IF NOT EXISTS suppliers (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE, contact TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS shifts (
  id INTEGER PRIMARY KEY, branch_id INTEGER NOT NULL REFERENCES branches(id),
  opened_by INTEGER NOT NULL REFERENCES users(id), opened_at TEXT NOT NULL,
  opening_cents INTEGER NOT NULL CHECK(opening_cents>=0),
  closed_by INTEGER REFERENCES users(id), closed_at TEXT,
  counted_cents INTEGER CHECK(counted_cents>=0), expected_cents INTEGER, variance_cents INTEGER
);
CREATE UNIQUE INDEX IF NOT EXISTS one_open_shift ON shifts(branch_id) WHERE closed_at IS NULL;
CREATE TABLE IF NOT EXISTS sales (
  id INTEGER PRIMARY KEY, branch_id INTEGER NOT NULL REFERENCES branches(id),
  shift_id INTEGER NOT NULL REFERENCES shifts(id), user_id INTEGER NOT NULL REFERENCES users(id),
  reference TEXT NOT NULL, request_hash TEXT NOT NULL, method TEXT NOT NULL CHECK(method IN ('cash','card','transfer')),
  total_cents INTEGER NOT NULL CHECK(total_cents>0), created_at TEXT NOT NULL,
  UNIQUE(branch_id, reference)
);
CREATE TABLE IF NOT EXISTS sale_lines (
  sale_id INTEGER NOT NULL REFERENCES sales(id), product_id INTEGER NOT NULL REFERENCES products(id),
  quantity INTEGER NOT NULL CHECK(quantity>0), price_cents INTEGER NOT NULL CHECK(price_cents>0),
  PRIMARY KEY(sale_id,product_id)
);
CREATE TABLE IF NOT EXISTS receipts (
  id INTEGER PRIMARY KEY, branch_id INTEGER NOT NULL REFERENCES branches(id),
  supplier_id INTEGER NOT NULL REFERENCES suppliers(id), user_id INTEGER NOT NULL REFERENCES users(id),
  reference TEXT NOT NULL, request_hash TEXT NOT NULL, total_cents INTEGER NOT NULL CHECK(total_cents>0),
  created_at TEXT NOT NULL, UNIQUE(branch_id,reference)
);
CREATE TABLE IF NOT EXISTS receipt_lines (
  receipt_id INTEGER NOT NULL REFERENCES receipts(id), product_id INTEGER NOT NULL REFERENCES products(id),
  quantity INTEGER NOT NULL CHECK(quantity>0), cost_cents INTEGER NOT NULL CHECK(cost_cents>0),
  PRIMARY KEY(receipt_id,product_id)
);
CREATE TABLE IF NOT EXISTS expenses (
  id INTEGER PRIMARY KEY, branch_id INTEGER NOT NULL REFERENCES branches(id),
  shift_id INTEGER REFERENCES shifts(id), user_id INTEGER NOT NULL REFERENCES users(id),
  description TEXT NOT NULL, category TEXT NOT NULL, method TEXT NOT NULL CHECK(method IN ('cash','card','transfer')),
  amount_cents INTEGER NOT NULL CHECK(amount_cents>0), created_at TEXT NOT NULL,
  CHECK(method!='cash' OR shift_id IS NOT NULL)
);
CREATE TABLE IF NOT EXISTS ledger (
  id INTEGER PRIMARY KEY, branch_id INTEGER NOT NULL REFERENCES branches(id),
  product_id INTEGER NOT NULL REFERENCES products(id), user_id INTEGER NOT NULL REFERENCES users(id),
  delta INTEGER NOT NULL CHECK(delta!=0), reason TEXT NOT NULL CHECK(reason IN ('sale','receipt')),
  reference_id INTEGER NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY, branch_id INTEGER REFERENCES branches(id),
  user_id INTEGER NOT NULL REFERENCES users(id), action TEXT NOT NULL,
  detail TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS sales_branch_date ON sales(branch_id, created_at);
CREATE INDEX IF NOT EXISTS receipts_branch_date ON receipts(branch_id, created_at);
CREATE INDEX IF NOT EXISTS expenses_branch_date ON expenses(branch_id, created_at);
CREATE INDEX IF NOT EXISTS audit_branch_id ON audit(branch_id,id DESC);
CREATE INDEX IF NOT EXISTS ledger_branch_id ON ledger(branch_id,id DESC);
CREATE INDEX IF NOT EXISTS sessions_expiry ON sessions(expires_at);
PRAGMA user_version=1;
