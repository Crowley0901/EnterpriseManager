# Enterprise Manager 2.0 — Operations Platform

**Status:** alpha.8 under active development. The existing deployed v1 demo remains on the main branch; this independent v2 application is intended for local review.

A branch-aware operations workspace for small businesses, inspired by Anthony Solano's hands-on restaurant administration experience. This portfolio project uses fictional data. This version moves beyond a shared demo role selector: it models actual users, authorization, transactions, multi-line documents, and a cash reconciliation workflow.

## What is implemented

- **Dual persistence:** SQLite for simple local use; optional PostgreSQL for a shared database with serialized application writes and consistent report snapshots. PostgreSQL verification is tracked separately below.

- **Physical stock counts:** branch-scoped, multi-product reconciliation against a captured quantity and latest movement ID. Conflicts roll back the entire count; changed lines generate signed ledger adjustments and unchanged lines retain evidence. Count history and details are available in the browser.
- **Transfers:** atomic, multi-line transfers between branches, paired stock movements and audit history. Only admins can write to both branches.
- **Returns:** partial returns against the immutable original sale. The server enforces the remaining quantity, historical unit price and original tender. Cash refunds reduce the current open shift; closed shifts remain unchanged. Only resellable units are supported. No real payment or refund is executed.
- **Expense retries:** a branch-scoped reference prevents a second expense from the same request; a changed payload conflicts.

- **Point of sale:** server-controlled prices, multi-product sales, payment-method recording, idempotent sale references and transaction-safe inventory deductions.
- **Inventory and purchasing:** separate stock balances per branch, shared catalog and supplier directory, multi-line purchase receipts, low-stock alerts and movement history. Purchase commitments, partial deliveries at agreed prices, cancellation of unreceived balances and linked receipt evidence.
- **Cash register:** one open shift per branch, opening float, cash sales, cash expenses, expected cash, counted cash and signed variance; cash refunds subtract from expected cash, card and bank transfer do not change till cash.
- **Administration:** administrator, manager, cashier and viewer roles; branch-scoped access; account provisioning and deactivation; revocable, expiring, database-backed sessions. Passwords hashed using PBKDF2-SHA256 (600,000 iterations).
- **Reporting:** date-filtered gross sales, returns, net sales and payment breakdowns, expenses and purchase value; daily net sales includes return-only days, and branch-scoped CSV export supports spreadsheet analysis. Audit records identify users and operations. Values are operational indicators, not profit or formal accounting statements.
- **Frontend:** responsive same-origin browser workspace with no external assets, library downloads or API keys.

## Purchase order workflow (alpha.8)

![Verified browser capture of a partial purchase delivery and linked receipt](docs/screenshots/purchase-orders.png)

[Alpha.8 GitHub Actions](https://github.com/Crowley0901/EnterpriseManager/actions/runs/52575957968) passed **88 distinct checks**: 75 SQLite/API and recovery checks, six additional PostgreSQL-specific checks, and seven Chromium workflows. The PostgreSQL 16 job passed all 81 tests, including 59 repeated business-operation tests. The screenshot was produced in the successful browser test using fictional records.

A purchase order establishes a branch-scoped commitment to a supplier. It records agreed integer-cent unit costs and ordered quantities, but **does not move stock or record a payment**. The separate direct receipt workflow remains available for unplanned stock arrivals.

1. An administrator or branch manager creates a multi-product order. An identical order reference retries safely; a changed payload conflicts.
2. Record one or more partial deliveries. Products must belong to the order, and the server derives supplier and costs from the order. New deliveries cannot exceed unreceived units.
3. Each successful delivery atomically creates a normal purchase receipt, its lines, inventory movement, audit entries and an order-to-receipt link in the same writer transaction.
4. The status derives from linked receipt quantities (open, partial, received), or a recorded cancellation. Cancelling releases only the outstanding commitment; received inventory and receipt history are unchanged.
5. Review the branch-scoped register, status filters, cursor pagination, line-level receipts and ordered / received / open-commitment values. Viewers may read; cashiers have no purchase-order access.

The receipt reference is unique per branch across direct and ordered receipts. Exact delivery retries return the same receipt even after completion or cancellation. A reused reference associated with another order or direct receipt conflicts. No payment, supplier communication, invoice matching, taxes, supplier returns, accounts payable or formal accounting is implemented. Purchase receipts continue to feed the existing operational report and CSV contract; unreceived order value is not reported as received purchase value.

The schema v4 migration creates three new tables without rewriting historic inventory, receipt, or stock-count rows. SQLite snapshots support v2, v3 and v4, and checked PostgreSQL import verifies every order, line and receipt link. The same business-operation tests are intended to run against both engines; this alpha remains local development, not a production purchasing system.

| API (branch-scoped) | Purpose |
|---|---|
| `GET/POST /purchase-orders` | Paginated register / issue order |
| `GET /purchase-orders/{id}` | Quantities, commitments and status |
| `GET /purchase-orders/{id}/receipts` | Paginated linked receipts and lines |
| `POST /purchase-orders/{id}/deliveries` | Atomically receive partial or complete delivery |
| `POST /purchase-orders/{id}/cancel` | Cancel only outstanding quantities |

## Screenshots

Captured by the passing [GitHub Actions browser run](https://github.com/Crowley0901/EnterpriseManager/actions/runs/51392259688) using fictional sample records.

![Desktop operations overview](docs/screenshots/overview.png)

[Mobile inventory view](docs/screenshots/mobile.png) · [Returns workflow (alpha.2)](docs/screenshots/returns.png) · [Transfers workflow (alpha.2)](docs/screenshots/transfers.png)

Alpha.2 workflow screenshots were captured by the successful Actions browser run and use fictional data.

## Run locally

Requires Python 3.12. Use a terminal in the repository:

```bash
cd v2
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS / Linux: source .venv/bin/activate
python -m pip install -r requirements.txt
python -m ops.seed --demo
python -m uvicorn ops.api:create_app --factory --reload
```

The bootstrap prompts for an administrator password (minimum 12 characters; no default password). Open http://127.0.0.1:8000 and sign in as `admin` with the password you chose. The `--demo` flag seeds two fictional branches, a supplier, five products and initial transactions in the Central branch. Without the flag, bootstrap creates an empty Central branch and admin. It refuses to run on an already-initialized user database.

Workflow: **Overview → Point of sale → Returns → Cash register → Purchases → Purchase orders → Inventory → Stock counts → Transfers → Activity → Administration.** Add a second account with a branch assignment to exercise access controls. A demo database is local and does not need a paid service.

Environment:
- `EM_DB`: database path, default `data/operations.db`, relative to the v2 working directory; or a PostgreSQL connection URI.
- `EM_SECURE_COOKIE=1`: enable Secure cookies when running behind HTTPS. Required for remote HTTPS deployments.
- `EM_BOOTSTRAP_PASSWORD`: optional secret supplied during local/non-interactive bootstrap; prefer the interactive prompt and never commit secrets.

### Optional PostgreSQL

Use a dedicated, empty PostgreSQL 16 database/schema with an account that can create tables in that schema. PostgreSQL is free software and is optional; no hosted database or paid service is needed. Use a local server or your own infrastructure.

```bash
python -m pip install -r requirements-postgres.txt
# Set EM_DB to the connection URI from your local database configuration.
# Example only (replace placeholders, do not commit credentials):
export EM_DB='postgresql://USER:PASSWORD@localhost:5432/enterprise_ops'
python -m ops.seed --demo
python -m uvicorn ops.api:create_app --factory
```

PowerShell: set `$env:EM_DB` instead of using `export`. Use TLS and an appropriate database role for any non-local connection. Keep the URI in an environment secret. The initializer creates the current schema atomically and refuses an unrecognized schema version. For an existing SQLite database, use the verified import procedure below rather than pointing the PostgreSQL initializer at the file.

Every application write acquires a PostgreSQL transaction-scoped advisory lock before reading business state. Reports use a read-only repeatable-read snapshot. This deliberately prioritizes correctness over write throughput; a busy deployment needs measured contention, connection pooling, tuned timeouts, and a more granular locking strategy. The lock protects writers using this application boundary, not unrelated SQL clients. The PostgreSQL schema uses 64-bit integer cents and quantity columns. Database sequences may have gaps after rollbacks. Case-insensitive catalog uniqueness follows the database's case rules; non-ASCII comparison may differ from SQLite.

### Optional Docker

```bash
docker build -t enterprise-ops .
docker volume create enterprise-ops-data
docker run --rm -it -v enterprise-ops-data:/app/data enterprise-ops python -m ops.seed --demo
docker run --rm -p 127.0.0.1:8000:8000 -v enterprise-ops-data:/app/data enterprise-ops
```

The local volume preserves the database. The image runs as a non-root account. Docker build/runtime were not verified in the development environment.

## Architecture

```mermaid
flowchart LR
  UI[Browser workspace] --> HTTP[FastAPI routes]
  HTTP --> Auth[Session and branch authorization]
  HTTP --> Models[Pydantic inputs]
  Auth --> Service[Operations services]
  Models --> Service
  Service --> DB[SQLite / PostgreSQL transaction boundary]
  DB --> Sales[Sales and receipt lines]
  DB --> Stock[Stock and ledger]
  DB --> Cash[Cash shifts and expenses]
  DB --> Audit[Audit events]
```

| Module | Responsibility |
|---|---|
| `ops/api.py` | Routing, input validation, session/role and branch checks, HTTP errors |
| `ops/security.py` | Password hashing and opaque session token storage |
| `ops/service.py` | Sales, receipts, shifts, expense, inventory and reporting logic |
| `ops/reporting.py` | Stable operational CSV export with integer-cent values |
| `ops/db.py` / `schema.sql` | Connections, transactions, constraints, schema version and transactional migrations |
| `ops/seed.py` | Explicit local setup and fictional data |
| `static/` | Responsive HTML/CSS/JS client |
| `tests/` | API integration and invariant tests |
| `e2e/` | Desktop and mobile browser workflows |

### Important engineering decisions

- Integer cents are stored in the database; the demo currency is USD. Quantities are whole units. The server computes the sale total from catalog prices; the client never supplies authoritative prices.
- A write begins with `BEGIN IMMEDIATE`. A conditional stock deduction, sale rows, ledger and audit event commit together. Any error rolls all of them back. A duplicate reference with identical normalized input replays the original result; a changed payload yields HTTP 409.
- Cookie credentials are HttpOnly, SameSite=Strict, opaque and hashed in storage. Mutations require the custom `X-EM-Request: 1` header; no cross-origin access is enabled. The login throttle is a local IP-window safeguard, not a hardened distributed rate limiter.
- Reports use UTC calendar dates and present gross sales, refunds recognized on their own dates, and net sales rather than net profit. A late refund can make net sales negative for its return period. A supplier receipt records the inventory purchase value, not a payment; if money leaves the till, record the cash expense separately.
- The shared catalog is global, but inventory, sales, receipts, expenses, shifts and branch audit records are filtered by branch. Global administrative audit is separate.
- Schema v4 automatically migrates v1, v2 and v3 SQLite databases under a write lock; previous IDs and records are preserved. Legacy expenses get synthetic references; back up your database before any upgrade.
- SQLite remains the default. PostgreSQL starts from a new, versioned schema; the same business operation tests run against both engines in CI. An explicit verified SQLite-to-PostgreSQL import is available for a new schema (alpha.6). Schema v4 adds purchase orders and receipt links; existing PostgreSQL v2/v3 schemas upgrade transactionally.
- No real payment processor, tax engine, payroll, customer data or business-specific credentials.

## Authorization matrix

| Action | Admin | Manager (own branch) | Cashier (own branch) | Viewer (own branch) |
|---|---|---|---|---|
| Read inventory, sales, ledger, shift | Yes | Yes | Yes | Yes |
| Record sales / open shift | Yes | Yes | Yes | No |
| Receive stock, expense, close shift, record return | Yes | Yes | No | No |
| Transfer stock between branches | Yes | No | No | No |
| Read transfers and returns history | Yes | Yes | No | Yes |
| Reports and branch audit | Yes | Yes | No | Yes |
| Create supplier | Yes | Yes | No | No |
| Create products/branches/accounts | Yes | No | No | No |
| Activate/deactivate accounts; global audit | Yes | No | No | No |

## Physical stock reconciliation (alpha.7)

![Physical stock reconciliation and signed adjustment history](docs/screenshots/stock-counts.png)

Capture from [passing Chromium workflows](https://github.com/Crowley0901/EnterpriseManager/actions/runs/52423928240) using fictional records.

Open **Stock counts** for a branch. Administrators and managers obtain a consistent snapshot of system quantities and per-product latest movement IDs. Record actual quantities only for the products physically counted; blank is distinct from zero. Add a reason and confirm the document. The server checks every line against the snapshot inside the same writer transaction, catching even offsetting movements that return to the original balance. A stale line rejects the entire operation; reload and physically recount. Each nonzero difference produces a signed `count_adjustment` ledger entry, while unchanged counts preserve evidence without a stock movement. Reusing a branch-scoped reference with identical input returns the original count; changed input conflicts. Every completed count records its actor, timestamp, reason, original and counted quantities, and adjustment lineage. Managers and viewers cannot read other branches; viewers may inspect history only. History is cursor-paged; each count has up to 100 distinct products. Counts are finalized documents, not editable drafts or dual-approval workflows. No physical quantity can be verified independently of the operator.

This release introduces SQLite and PostgreSQL schema v3. Existing v1/v2 SQLite data migrates sequentially under a writer lock; existing PostgreSQL v2 schema upgrades transactionally. Legacy v2 backup bundles are still verifiable and restorable; PostgreSQL import upgrades a private restored copy before row verification. Keep a backup before upgrading. Count history and movement IDs are preserved in v3 snapshots and imports.

| Endpoint (branch-scoped) | Purpose |
|---|---|
| GET \`stock-counts/snapshot\` | Current expected quantities and movement IDs |
| POST \`stock-counts\` | Atomic idempotent reconciliation |
| GET \`stock-counts\` | Cursor-paged count history |
| GET \`stock-counts/{id}\` | Full count evidence |

## Operational report export (alpha.3)

On **Overview**, select a UTC date range and apply it. The daily net-sales table includes dates with refunds but no sales. Download CSV exports the selected branch and applied date range in a single consistent database read.

- Rows distinguish period totals, payment methods and daily activity. Amounts use integer USD cents; counts use separate columns. Returns are reported on their own dates, so net sales can be negative.
- Export contains only server-controlled metric labels, payment-method enums, IDs, dates and numbers. It excludes free-text product names, notes, suppliers, usernames and other arbitrary spreadsheet formula content.
- Admins, managers and viewers may export only branches they are authorized to read. Cashiers and signed-out users cannot export. The same date-range validation applies to JSON and CSV (at most 367 inclusive days).
- This is an operational summary, not a complete accounting ledger, tax report or inventory valuation. Stock on hand and current cash shifts appear in the dashboard but are intentionally omitted from the period CSV.

## API examples

OpenAPI at `/docs`; mutation requests require the header and session cookie. The browser handles this automatically. In a terminal, sign in interactively through the app or use an HTTP client with cookie support. Do not paste credentials into shared logs.

```text
POST /api/auth/login
GET  /api/branches/{branch}/report.csv?start=2026-12-01&end=2026-12-31
GET  /api/branches
GET  /api/branches/{branch}/inventory
POST /api/branches/{branch}/shift/open   {"opening_cents": 10000}
POST /api/branches/{branch}/sales        {"reference":"sale-001","method":"cash","lines":[{"product_id":1,"quantity":2}]}
POST /api/branches/{branch}/transfers    {"reference":"T-001","destination_branch_id":2,"note":"Balance stock","lines":[{"product_id":1,"quantity":1}]}
POST /api/branches/{branch}/returns      {"reference":"R-001","sale_id":1,"reason":"Resellable return","lines":[{"product_id":1,"quantity":1}]}
POST /api/branches/{branch}/expenses     {"reference":"E-001","description":"Supplies","category":"Office","method":"cash","amount_cents":100}
POST /api/branches/{branch}/shift/close  {"counted_cents": 10900}
```

Errors: 401 invalid session, 403 unauthorized action/branch, 404 missing record, 409 business conflict, 422 invalid input, 429 login throttle.

## SQLite backup and recovery (alpha.5)

The offline operator can capture a consistent online SQLite snapshot even when committed writes remain in the WAL. The utility uses SQLite's backup API, checks database and foreign-key integrity, records table counts and a SHA-256 digest, and writes a completion manifest. It intentionally removes sessions and login rate-limit records from the **copy**, so restored users must sign in again. The source is not modified. No password hashes are printed; they remain in the database file.

```bash
mkdir -p backups recovery
python -m ops.recovery backup --source data/operations.db --bundle backups/snapshot-001
python -m ops.recovery verify --bundle backups/snapshot-001
python -m ops.recovery restore --bundle backups/snapshot-001 --target recovery/restored.db
```

Inspect the verification report. Stop the local app before changing its database configuration; point `EM_DB` at the new recovered file only after checking business data. The command refuses existing destinations and sidecars, never overwrites an existing backup, and restores the verified image through an atomic no-overwrite hard link (requires a supporting filesystem). An interrupted or incomplete snapshot is refused. The utility accepts schema v2, v3 and v4 SQLite bundles and does not restore PostgreSQL directly; the separate alpha.6 import utility supports SQLite-to-PostgreSQL. Store private backups in access-controlled storage; a checksum detects accidental corruption, not deliberate tampering with both files. Backups include password hashes and business records and are not encrypted; do not commit them to GitHub. No automatic retention, offsite copy or production disaster-recovery guarantee is provided.

Seven new tests exercise a recovered authenticated API, inventory parity, WAL consistency, corruption, malformed/foreign schemas, symlinks and no-overwrite behavior. The suite always exercises SQLite recovery, including when CI also runs operations against PostgreSQL.

## SQLite-to-PostgreSQL migration (alpha.6)

Use a verified SQLite recovery bundle, a PostgreSQL 16 instance under your control and a database role permitted to create a new schema. Install `requirements-postgres.txt`. Supply the target PostgreSQL URI via `EM_MIGRATION_DSN` in your environment (do not commit it).

```bash
python -m ops.migrate --bundle backups/snapshot-001 --schema em_import
python -m ops.migrate --bundle backups/snapshot-001 --schema em_import --apply
```

The first invocation is a real transactional rehearsal: it creates a temporary new schema, imports all parent/child rows, verifies exact typed row fingerprints and counts on both engines, restarts identity sequences after the maximum imported IDs, and rolls back. The explicit second invocation commits only after those checks. A schema that already exists is refused; no existing target is overwritten. A copied, verified SQLite image is used; sessions and login rate-limit rows are excluded by the recovery bundle. No actual connection strings, account data or raw records are printed.

Stop writes to the old app and take a fresh final backup before cutover. Confirm the migration result and inspect the new schema with the application configured to use that schema via the PostgreSQL connection search path. Keep the original SQLite file and recovery bundle; no automatic switch, reverse migration, ongoing replication or native PostgreSQL backup is included. PostgreSQL locale/constraint incompatibilities, unsupported SQLite value types and exhausted identities fail safely rather than being silently normalized. A network failure during commit can leave an uncertain outcome: inspect the schema before retrying.

Three validation tests run locally; five integration tests require the actual PostgreSQL CI service and cover transactional rehearsal/rollback, real imported API use, identity continuation, and refusal to overwrite an existing schema.

## Testing

```bash
python -m unittest discover -s tests -v
python -m pip install -r requirements-browser.txt
python -m playwright install chromium
python -m unittest discover -s e2e -v
```

The default test suite uses a temporary SQLite database. Set `EM_TEST_PG_DSN` to a dedicated test PostgreSQL URI (not a real business database) to run the operation tests in disposable, randomly named schemas; the SQLite migration tests still use SQLite. The PostgreSQL CI job starts a PostgreSQL 16 service. The browser suite starts a separate local server and uses only fictional sample data. Set `EM_SCREENSHOTS` to a directory to capture the overview and mobile view. Set `CHROMIUM_PATH` only if using a locally installed Chromium executable.

[Alpha.7 GitHub Actions](https://github.com/Crowley0901/EnterpriseManager/actions/runs/52422650967) passed 66 SQLite/API tests, five additional PostgreSQL-specific tests and five Chromium workflows (76 distinct checks). PostgreSQL 16 passed all 71 tests, including 52 repeated operation tests. New coverage includes count reconciliation, idempotent replay, concurrent movement detection, zero balances, branch permissions, legacy migration and v3 backup/import.

[Alpha.6 GitHub Actions](https://github.com/Crowley0901/EnterpriseManager/actions/runs/52410990098) verified 56 SQLite/API tests, three additional PostgreSQL-specific import tests and four Chromium workflows (63 distinct checks). PostgreSQL 16 ran 59 tests total, including 44 repeated operation tests. The importer was exercised against a real PostgreSQL service for rollback, identity allocation, verified row parity and refusal to overwrite existing schemas.

[Alpha.5 GitHub Actions](https://github.com/Crowley0901/EnterpriseManager/actions/runs/52400685992) passed all 53 SQLite API/integration, migration and recovery tests and four Chromium workflows. The PostgreSQL 16 job also passed 53 tests: 44 operation tests on PostgreSQL plus nine SQLite migration and recovery tests.

Verification: [Alpha.4 GitHub Actions](https://github.com/Crowley0901/EnterpriseManager/actions/runs/52395555061) passed 46 SQLite API/integration/migration tests, 44 equivalent operation tests on PostgreSQL 16 (the PostgreSQL job also runs two SQLite-only migration tests), and all four Chromium browser workflows, including the CSV download. The current [overview](docs/screenshots/overview.png), [transfers](docs/screenshots/transfers.png), [returns](docs/screenshots/returns.png) and [mobile](docs/screenshots/mobile.png) captures come from that successful run with fictional data. Docker deployment, high-throughput operation and production recovery remain unverified.

## Roadmap & boundaries

This is an alpha, not production-ready. The next increments are:
1. Extend the passing browser checks to supplier receipts, account administration and additional accessibility cases. Do not reuse idempotency references with a modified payload; browser keys are retained during a form retry, not across page reloads.
2. Expand PostgreSQL operational verification and native PostgreSQL backup/restore, performance and schema upgrades and deployment-specific concurrency checks; add React/TypeScript only where component/state complexity justifies the move.
3. Extend the return workflow for damaged goods, non-restocking returns, formal reversal review, and location-aware user administration. Add paging/search to the returnable sales list.
4. Stronger session lifecycle, account recovery, distributed login throttling, backups, structured logs, paginated history and export.
5. Preserve a safe free public demo with fictional, isolated data; do not deploy this authenticated alpha with real customer records.

The original live portfolio demo is intentionally not overwritten by this development branch.
