# Kasir architecture

For developers. Plain-language guides: [RUN_ON_LAPTOP](RUN_ON_LAPTOP.md) · [DEPLOY_FREE](DEPLOY_FREE.md) ·
[GO_LIVE](GO_LIVE.md). Feature-level notes per module are in the [README](../README.md#how-it-is-put-together).

## Shape

```
 browser / tablet / phone (PWA)          one FastAPI app (server-rendered)            PostgreSQL 16
 ─────────────────────────────           ─────────────────────────────────            ─────────────
 Jinja pages + HTMX + Alpine     ──────▶  app/routes/*   (HTTP, forms, auth deps)  ──▶  RLS on every tenant table
 /pos offline: sw.js + IndexedDB          app/services/* (rules, all SQL)               triggers: append-only ledgers,
 outbox, synced every 15 s               app/web.py     (session, CSRF, ctx)            stock balances, billing guard,
 ESC/POS over Web Bluetooth/Serial       app/db.py      (SET LOCAL company + WIB)       forward-only order status
```

One process, no queue, no cache server, no object storage: photos and images are `bytea` rows with size
checks. That keeps a deploy to "one app + one database" — Docker on a laptop, or Vercel + Supabase.

## Folders

| Path | What |
| --- | --- |
| `app/main.py` | FastAPI app, middleware (query count + `Server-Timing`, security headers), router list |
| `app/web.py` | sessions (hashed token cookie), CSRF double-submit, `Ctx` (user, company, role, branches), templates |
| `app/db.py` | engines (`QueuePool` normally, `NullPool` + no prepared statements when `SERVERLESS`/`VERCEL`), tenant hook |
| `app/routes/` | one file per area: account, branches, users, catalog, pos, stock, attendance, reports, billing, signup, platform, optical, connect, pwa |
| `app/services/` | business rules; routes never write SQL themselves |
| `app/models.py` | SQLAlchemy tables (mapping only; the schema is owned by migrations) |
| `migrations/versions/0001…0008` | raw-SQL Alembic migrations: tables, RLS policies, grants, triggers, SECURITY DEFINER functions |
| `app/demo.py` | demo seeder (`python -m app.cli seed-demo`), bulk inserts, refuses production |
| `app/cli.py` | `bootstrap [--no-migrate]`, `migrate`, `create-*`, `seed-demo` |
| `app/i18n/{id,en}.json` | all UI text; Bahasa Indonesia default |
| `app/static/` | built Tailwind CSS, vendored JS (HTMX, Alpine, ECharts, qrcode), `sw.js`, `outbox.js`, `escpos.js` |
| `tests/` | pytest against a real PostgreSQL (`kasir_test` rebuilt per run) + Playwright browser tests |
| `api/index.py`, `vercel.json` | Vercel entry point |
| `scripts/phone.sh` | starts the cloudflared quick tunnel and prints the https link |

## Multi-tenancy, in layers

1. **Database roles.** `kasir_owner` owns the schema and runs migrations. `kasir_app`, the only login the web
   app has, holds `app_rw` grants, is not an owner and has no `BYPASSRLS` (`bootstrap` refuses to continue if it does).
2. **Row-Level Security.** Every tenant table has `company_id` and policy `tenant_isolation`:
   `company_id = (select app.current_company_id())` (written as a sub-select so Postgres reads it once per query
   and can use indexes; `tests/test_rls.py` checks every policy), read from `set_config('app.company_id', …, true)` that `app/db.py` runs at the
   start of every transaction. Forgetting a `where company_id = …` cannot leak data.
3. **Composite foreign keys** `(company_id, x_id)`: a row can only point at rows of its own company.
4. **Branch scope** (managers see only their branches) is checked in services; tests cover each page.
5. **Before a company is known** (login, sign-up, platform admin), small `SECURITY DEFINER` functions answer
   exactly one question each (`auth_*`, `signup_check`, `platform_*`).
6. **Money columns** (plan, trial, paid until, invoices) can only change through `platform_*` functions that
   check a live platform-admin session; a trigger refuses everything else from the app login.

Append-only tables (refuse update/delete by trigger): `stock_movements`, `attendance_logs`, `audit_log`,
`prescriptions`. Derived `stock_balances` is maintained by a trigger and read-only to the app.

## Request life

`Ctx` dependency → session cookie → `set_company(db, cid)` → service call → template. Every response carries
`X-Query-Count`; tests assert fixed query counts on heavy pages (dashboard, reports, POS) so N+1 queries fail CI.

## Offline POS

The tablet generates sale ids (UUID). Offline sales go to an IndexedDB outbox with a temporary number and are
replayed every 15 s; the server stores a sale id once, re-prices every line, keeps the tablet's time and flags
any difference (`price_mismatch`). See `tests/test_e2e_offline.py`.

## Time and money

All dates are WIB (`Asia/Jakarta`): the DB session time zone is set per transaction and `app/clock.py` is the
only place that reads the clock. Money is integer Rupiah everywhere (no floats).

## Running modes

| Mode | How | Database | Phone access |
| --- | --- | --- | --- |
| Laptop demo | `docker compose up` + `seed-demo` | Postgres container, volume `kasir_db` | `./scripts/phone.sh` → cloudflared quick tunnel; `/connect` reads the URL from the tunnel's metrics (`TUNNEL_METRICS_URL`) and shows a QR |
| Developer | `uvicorn app.main:app --reload` | local Postgres 16 | — |
| Free hosting | Vercel (`api/index.py`, `SERVERLESS`) | Supabase: website on the transaction pooler (6543), setup/backup on the session pooler (5432) | the Vercel https URL |
| Own server | the `Dockerfile` (runs `bootstrap` then uvicorn with proxy headers) | any Postgres 16 | behind any https proxy |

## Demo data (`app/demo.py`)

`seed(business, days, suffix)` builds companies through the normal services (company, branches, users,
products, recipes, settings), then writes history in bulk: a `Book` object collects shifts, sales, payments,
stock movements and documents in memory, orders them by time, derives stock counts from the running balance
and inserts in chunks, so 30 days for three businesses take a few seconds. It refuses `APP_ENV=production`,
and existing demo companies (`kopi-demo`, `optik-demo`, `coba-demo`) are left alone.

## CI and operations (`.github/workflows/`)

| Workflow | What |
| --- | --- |
| `kasir-ci.yml` | `pytest` on every push touching `kasir/`, own throw-away Postgres 16 |
| `kasir-db-setup.yml` | manual: `bootstrap` (roles, database, migrations; works without superuser) + platform admin |
| `kasir-backup.yml` | nightly `pg_dump -Fc` as `kasir_owner`, GPG AES-256 with `KASIR_BACKUP_PASSPHRASE`, 14-day artifact |
| `kasir-restore.yml` | manual: restore an artifact into an **empty** database only, then `migrate` |
