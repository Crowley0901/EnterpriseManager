# Enterprise Manager
A full-stack portfolio demo for inventory, sales and stock operations. The original business concept draws on hands-on restaurant operations experience; the implementation is a portfolio demonstration.

**[Launch the live Enterprise Manager demo](https://enterprisemanager.onrender.com)** · Fictional data; the free service may take a moment to wake up.

## Latest engineering milestone — v2

**[Enterprise Manager 2.0 — Operations Platform](https://github.com/Crowley0901/EnterpriseManager/tree/v2/operations-platform/v2)** · Alpha 8, separate local development application.

Authenticated sales, inventory, purchasing, transfers, returns, cash reconciliation, physical stock counts with atomic ledger adjustments and stale-count detection, report export, verified SQLite backup/recovery and transactional migration into a new PostgreSQL schema.

**New in Alpha 8:** branch purchase commitments, partial deliveries at agreed prices, cancellation of unreceived balances, linked receipt and ledger evidence, and schema v4 recovery/import verification. [Purchase order technical notes](https://github.com/Crowley0901/EnterpriseManager/tree/v2/operations-platform/v2#purchase-order-workflow-alpha8) · [Verified purchase order capture](https://github.com/Crowley0901/EnterpriseManager/blob/c49177f80516c1bdf09f3549743558ae58939ff9/v2/docs/screenshots/purchase-orders.png).

**Verification:** 88 distinct passing checks (75 SQLite/API, 6 PostgreSQL-specific, 7 Chromium); 59 operation tests were also repeated on PostgreSQL 16. [View successful CI run](https://github.com/Crowley0901/EnterpriseManager/actions/runs/52575957968).

The v2 operations-report CSV format is consumed by DataFlow's strict operational contract, with verified financial reconciliation and SQLite publication. [Cross-project integration case study](https://github.com/Crowley0901/DataFlow/tree/v2/pipeline-workbench/v2#operational-data-interoperability-alpha-8) · [Integration CI](https://github.com/Crowley0901/DataFlow/actions/runs/52559490000).

[Architecture, setup and limitations](https://github.com/Crowley0901/EnterpriseManager/tree/v2/operations-platform/v2#architecture) · [Source code](https://github.com/Crowley0901/EnterpriseManager/tree/v2/operations-platform/v2) · [Browser captures](https://github.com/Crowley0901/EnterpriseManager/tree/v2/operations-platform/v2/docs/screenshots) · [Physical reconciliation capture](https://github.com/Crowley0901/EnterpriseManager/blob/8541c97b3bd8008210ef8b19faf53987945d8d44/v2/docs/screenshots/stock-counts.png) · [Development pull request](https://github.com/Crowley0901/EnterpriseManager/pull/1)

![Enterprise Manager 2.0 — Operations Platform verified browser capture using fictional records](https://raw.githubusercontent.com/Crowley0901/EnterpriseManager/v2/operations-platform/v2/docs/screenshots/overview.png)

The live demonstration above is v1. The newer alpha remains local-only and has not been deployed as a production service.

## Why it exists
Small businesses need accurate stock and sales data. This prototype illustrates a transaction-safe workflow, role-based API checks, low-stock alerts and audit history rather than a production accounting or payment system.

## Screenshots

Captured from the running application by the [automated browser tests](https://github.com/Crowley0901/EnterpriseManager/actions/runs/50920681435); all records are fictional.

![Desktop dashboard](docs/screenshots/enterprise-dashboard.webp)

[View the mobile screenshot](docs/screenshots/enterprise-mobile.webp)

## Run locally (free)
Python 3.12:
```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn app:app --reload
```
Open http://127.0.0.1:8000. Select Manager or Viewer in the sidebar. This is deliberately a public-demo role selector, not real authentication. No account, API key or paid service is required.

## Architecture
```mermaid
flowchart LR
 UI[HTML / CSS / JavaScript dashboard] --> API[FastAPI REST endpoints]
 API --> ACL[Demo role checks]
 ACL --> TX[SQLite transactions]
 TX --> P[Products]
 TX --> S[Sales]
 TX --> L[Stock ledger]
```
- SQLite transactions with BEGIN IMMEDIATE prevent overselling in concurrent requests.
- Price stored in integer cents, not floats.
- Sale references prevent duplicate writes; conflicts and invalid inputs fail explicitly.
- Stock ledger records receipts and sales, with category metrics and reorder thresholds.
- OpenAPI documentation at /docs.

## Tests
```bash
python -m unittest discover -s tests -v
```
The GitHub Actions workflow performs this test suite on push. Docker is optional: `docker build -t enterprise-manager .` then `docker run --rm -p 8000:8000 enterprise-manager`.

## Boundaries
All data is fictional. The demo database is shared locally, not real customer data. Demo tokens are in memory and roles are openly selectable, so this is **not production authentication**. For production, replace the demo session with a proper identity provider, add tenancy, rate limits, user management, backups and financial controls. SQLite persists to local disk; hosting on an ephemeral filesystem resets data on restart. No actual payments are collected.

### Browser integration checks
The separate GitHub Actions browser job installs Chromium, starts the API with a temporary SQLite database, and exercises the real UI. It also captures desktop and mobile screenshots.

To run locally:
```bash
python -m pip install -r requirements-browser.txt
python -m playwright install chromium
python -m unittest discover -s e2e -v
```

The desktop and mobile browser checks passed in [GitHub Actions](https://github.com/Crowley0901/EnterpriseManager/actions). See the workflow for current results. No paid platform or service is required for local execution.

### Optional free online demo
A free Render web service can run the FastAPI app with build command `pip install -r requirements.txt` and start command `uvicorn app:app --host 0.0.0.0 --port $PORT`. Select the Free instance only. Free services have resource limits, may sleep and may lose local SQLite data after restarts. These are fictional shared demo records; never enter real business data. The public deployment is hosted on Render using the repository Dockerfile.
