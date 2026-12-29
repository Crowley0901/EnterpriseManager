-- Preserve historical ledger movements while admitting physical-count adjustments.
CREATE TABLE ledger_v3 (
  id INTEGER PRIMARY KEY, branch_id INTEGER NOT NULL REFERENCES branches(id),
  product_id INTEGER NOT NULL REFERENCES products(id), user_id INTEGER NOT NULL REFERENCES users(id),
  delta INTEGER NOT NULL CHECK(delta!=0),
  reason TEXT NOT NULL CHECK(reason IN ('sale','receipt','return','transfer_out','transfer_in','count_adjustment')),
  reference_id INTEGER NOT NULL, created_at TEXT NOT NULL
);
INSERT INTO ledger_v3 SELECT * FROM ledger;
DROP TABLE ledger;
ALTER TABLE ledger_v3 RENAME TO ledger;
CREATE INDEX ledger_branch_id ON ledger(branch_id,id DESC);
CREATE INDEX ledger_product_version ON ledger(branch_id,product_id,id DESC);
CREATE TABLE stock_counts (
  id INTEGER PRIMARY KEY, branch_id INTEGER NOT NULL REFERENCES branches(id),
  user_id INTEGER NOT NULL REFERENCES users(id), reference TEXT NOT NULL,
  request_hash TEXT NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL,
  UNIQUE(branch_id,reference)
);
CREATE TABLE stock_count_lines (
  count_id INTEGER NOT NULL REFERENCES stock_counts(id),
  product_id INTEGER NOT NULL REFERENCES products(id),
  expected_quantity INTEGER NOT NULL CHECK(expected_quantity>=0),
  counted_quantity INTEGER NOT NULL CHECK(counted_quantity>=0),
  expected_movement_id INTEGER NOT NULL CHECK(expected_movement_id>=0),
  PRIMARY KEY(count_id,product_id)
);
CREATE INDEX counts_branch_id ON stock_counts(branch_id,id DESC);
PRAGMA user_version=3;
