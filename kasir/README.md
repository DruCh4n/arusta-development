# Kasir — POS + Inventory + Attendance (multi-company)

A separate product inside this repository. It shares nothing with Arusta Development
(its own code, database, logins and deploy). Default language: Bahasa Indonesia; English available.

**Stack:** Python 3.12 · FastAPI · PostgreSQL 16 (Row-Level Security) · SQLAlchemy 2 + Alembic ·
Jinja2 + HTMX + Alpine.js + Tailwind (built CSS committed, all browser files vendored in `app/static`, no CDN).

**Guides:** [Run it on a Mac](docs/RUN_ON_LAPTOP.md) (step by step, no programming) ·
[Free hosting: Supabase + Vercel](docs/DEPLOY_FREE.md) · [Go-live checklist + restore](docs/GO_LIVE.md) ·
[Architecture](docs/ARCHITECTURE.md)

## Phase status

| Phase | Status |
| --- | --- |
| 1 · Tenancy core: roles, RLS, both logins, sessions, CSRF, audit, branches, users, i18n, UI shell | ✅ |
| 2 · Catalog: categories, products, recipes, per-branch prices, tax settings, images, cashier menu | ✅ |
| 3 · POS online: shifts, sales, payments (cash/QRIS/transfer/card), receipts + ESC/POS printing, void, stock ledger | ✅ |
| 4 · Stock documents: receive, transfer, waste, count (opname); on hand, movement history, dashboard low stock | ✅ |
| 5 · Offline POS: service worker, IndexedDB outbox, sync every 15 s, temporary receipt numbers, price-change flags, online/offline badge | ✅ |
| 6 · Attendance: selfie + GPS clock-in, rotating branch QR, weekly schedules, today's board, monthly recap + CSV, manual entries | ✅ |
| 7 · Reports & dashboard: KPIs vs previous period, daily / branch / payment / hour charts, day × hour heatmap, best sellers, CSV | ✅ |
| 8 · Self sign-up, 14-day trial, plans + limits, invoices (bank transfer, admin confirms), platform admin, support mode | ✅ |
| 9 · Optical module: customers, prescriptions (append-only), glasses orders with deposit + balance, orders board, WhatsApp "ready" link, A5 lab job sheet | ✅ |
| 10 · Demo data (`seed-demo`), phone link + `/connect` QR, guides, database setup / backup / restore workflows | ✅ |
| Next #1 · Variants: one model in many colours/sizes, stock per variant, picker on the till | ✅ |
| Next #2 · Lab tracking (lab, dates, cost, late alerts) and real profit per order | ✅ |
| Next #3 · Remake / warranty jobs without a new sale, with a reason | ✅ |
| Next #4 · WhatsApp reminders: yearly eye check, contact-lens rebuy | ✅ |
| Next #5 · Staff commission per sale | ✅ |
| Next #6 · Returns / refunds (partial) | ✅ |
| Next #7 · Split payment in the POS | ✅ |
| Next #8 · Cash in / out during a shift | ✅ |
| Next #9 · Discount limits per role + manager PIN | ✅ |
| Next #10 · Purchase orders to suppliers | ✅ |
| Next #11 · Excel export | ✅ |
| Next #12 · USB printer + automatic cash drawer | ✅ |

## How it is put together

- **Tenant isolation in the database.** Every tenant table has `company_id` and an RLS policy
  `tenant_isolation`: `company_id = (select app.current_company_id())` (the `select` makes Postgres read it once per
  query, not once per row; a test checks every policy). Each request transaction starts with
  `set_config('app.company_id', …, true)` and `set_config('timezone', 'Asia/Jakarta', true)`
  (`app/db.py`). Composite foreign keys `(company_id, x_id)` make cross-company links impossible.
  Branch scope (a manager sees only their branches) is checked in `app/services/*`.
- **Three database roles:** `kasir_owner` owns the tables and runs migrations; `app_rw` (NOLOGIN) holds the
  grants; `kasir_app` is the runtime login (no BYPASSRLS, not an owner). Lookups before the company is known
  use small `SECURITY DEFINER` functions (`auth_*`, `platform_list_companies`, `signup_check`).
- **Sessions** are server-side; only a SHA-256 hash of the token is stored. 5 failed logins lock an account
  for 15 minutes. CSRF uses a double-submit cookie (`csrftoken` + `csrf_token` field or `X-CSRF-Token` header).
  Passwords and PINs are hashed with argon2.
- **Audit log** (`audit_log`, append-only: the app login can only insert) for users, branches and companies.
- **Selling (`app/services/pos.py`).** The tablet makes the sale id, so sending a sale twice stores it once.
  The server re-prices every line (branch price, discounts, tax via `app/tax.py`) and never trusts prices from
  the tablet. Receipt numbers are `BRANCH-YYYYMMDD-0001`, per branch per WIB day, from `next_receipt_number()`.
  Each payment keeps its `shift_id`; closing a shift compares counted cash with opening cash + cash taken.
- **Stock ledger (`app/services/stock.py`).** `stock_movements` is append-only (a trigger refuses update/delete);
  a SECURITY DEFINER trigger keeps `stock_balances`, which the app login can only read. A sale moves the product
  itself if it tracks stock, otherwise its recipe components. A void writes the reverse movements.
  Stock documents (`app/services/stockdocs.py`: receive, transfer, waste, count) are insert-only and numbered
  `RCV/TRF/WST/OPN-BRANCH-YYYYMMDD-01`; a count posts the difference from the system as an adjustment.
- **Offline POS.** `/sw.js` (from `static/js/sw.js`, versioned by a hash of all static files) caches `/pos`,
  the static files, product photos and the QRIS image, network-first. Without internet a sale goes into an
  IndexedDB outbox (`static/js/outbox.js`) with a temporary number `OFF-BRANCH-YYYYMMDD-HHMMSS-xxxx` and a receipt
  printed on the tablet; the outbox is sent every 15 s, when the browser comes back online and on every page load.
  Offline sales keep the tablet's time and the price actually charged; if that differs from the server's price
  (or tax, or the product was switched off) the sale is flagged `price_mismatch` and listed under Sales.
  Sale ids make resending safe: `tests/test_e2e_offline.py` makes 5 sales offline in Chromium and checks each
  arrives exactly once, even when a server answer is lost.
- **Attendance (`app/services/attendance.py`).** `attendance_logs` is append-only (a trigger refuses
  update/delete) and always uses the server's clock. Selfie + GPS: the photo goes to `attendance_photos` and the
  phone must be within the branch radius (haversine). QR: the branch tablet shows `HMAC(branch.qr_secret, 30-s window)`;
  the current and previous window are accepted. Managers can add a manual entry with a reason (audited).
  Late = first clock-in after schedule start + the company's grace minutes; absent = scheduled but no clock-in by
  the end of the shift; overtime = worked minutes beyond the schedule. A shift belongs to the WIB day of its
  clock-in, so night shifts stay on one day. `/attendance/recap.csv` exports the month for payroll.
- **Reports (`app/services/reports.py`).** Completed sales only (voids left out), grouped by WIB day and hour in
  SQL: one grouped query per chart, so `/reports` and `/dashboard` run a fixed number of queries however many
  sales there are (tested). A period is `[start, end)`; it is compared with the same stretch just before it, and
  a period that includes today is compared up to the same time of day ("today so far" vs "yesterday so far").
  Offline sales flagged `price_mismatch` are counted, with a link to review them. Managers see their branches only.
  Charts use vendored ECharts (`static/vendor/echarts.min.js`) through `static/js/charts.js`: data sits in
  `<script type="application/json">`, every chart has a hover tooltip, a table view and a CSV download (`/reports.csv`).
- **Billing (`app/services/billing.py`, migration 0007).** No payment gateway. States: exempt · trial (14 days
  from sign-up, Pro limits) · active (paid) · grace (14 days after a paid period ends, still selling, red banner) ·
  expired (online sales and opening shifts blocked; offline sales already made still sync; the owner can log in
  and pay). Plan limits (active branches / users) are checked when adding or switching one back on.
  The owner makes an invoice (1, 3 or 12 months; 12 months cost 10), transfers, and clicks "I have paid"; the
  platform admin confirms it, which extends `paid_until` from the later of now and the current end date.
  **The database guards the money:** a trigger keeps billing columns (`plan_code`, `trial_ends_at`, `paid_until`,
  `billing_exempt`, `status`) fixed for the app login, sets every invoice's number and amount itself, and refuses
  "paid" or deletes; only SECURITY DEFINER `platform_*` functions that check a live platform-admin session can
  confirm, reject, change plans, exempt/suspend a company or set the bank details. Everything is audited in the
  company's own log.
- **Optical module (`app/services/optical.py`, migration 0008).** Switched on per company (Settings or
  business type "optical"); otherwise its pages return 404. Customers (phone unique per company), prescriptions
  that are never edited (a trigger refuses changes; values checked in 0.25 steps, AXIS needed with CYL, PD 40–85
  in 0.5 steps, in the app *and* the database). A glasses order is an ordinary sale taken with a down payment
  (`pos.create_sale(..., deposit=True)`): `sales.balance` is what is still owed, and `pos.pay_balance` takes the
  rest later in whatever shift is open, so each payment counts in the shift it was taken in. Status only moves
  forward (ordered → in progress → ready → picked up; a trigger enforces it), pickup needs the balance paid,
  cancelling (manager/owner, with a reason) voids the sale so the frame and lens stock comes back. The order
  number is the sale's receipt number. `/orders/{id}/sheet` is a one-page A5 job sheet with a QR code; packages
  are listed with their frame + lenses.
- **Labs + profit (migration 0010).** `/labs` (owner/manager) lists outside labs with orders there now, late ones
  and the last 30 days' jobs and cost. On an order anyone working it records the lab, sent / lab-promised / back
  dates (sending moves "ordered" to "in progress"); owners and managers add the lab cost. "Lab late" = sent, not
  back, past the lab's date: a board filter, a chip and a dashboard tile. Profit per order (owners/managers only)
  = sale without tax − lab cost − frame/lens cost at the average purchase price from receives; it says "unknown"
  instead of guessing when a purchase price or the lab cost is missing.
- **Remakes / warranty (migration 0011).** On an order that is ready or picked up, owners and managers create a
  remake or warranty job with a reason and the items it uses again. No new sale: the customer pays nothing, but the
  items still come off stock (movement kind `remake`) and their average purchase cost plus the job's own lab cost
  count against the original order's profit. Each job has its own page (`/remakes/{id}`): open → ready → handed
  over, and its own lab dates. The orders board has a "Remake" filter and chip for orders with a job not handed over.
- **Reminders (migration 0012).** `/reminders` lists customers to invite back: an eye check about 12 months after their
  latest prescription, and contact lenses running out (a product's "remind to buy again after N days" × the quantity
  bought on a glasses order). Shown up to 7 days early. "Send WhatsApp" logs it and opens wa.me with a ready
  Indonesian message (nothing is sent automatically, no paid API); "Skip" logs it too. A handled reminder never comes
  back for the same exam / purchase. Customers can be opted out (customer form or "Doesn't want reminders").
- **Commission (migration 0013).** Each product can carry a staff commission: a percent of the line total or a fixed
  Rupiah amount per unit (variants follow their model). It is worked out when the sale is made and kept on the sale
  line, so a later rate change never alters what was earned. `/commission` (owners/managers; managers see their
  branches) totals it per cashier for a date range, with the sales behind it. Voided sales never count; a glasses order
  counts on the day it is paid in full.
- **Returns / refunds (migration 0014).** From a sale's page, owners/managers return some or all items (up to 30
  days, never more than was sold) with a reason. The refund is each item's share of what was actually paid; the last
  return of a sale refunds exactly what is left. Items go back on the shelf unless unticked (damaged goods). A cash
  refund comes out of the refunder's open shift at that branch so the drawer count still matches; transfer/QRIS/card
  refunds keep a reference. Reports and commission go down on the day of the return; earlier days do not change. Glasses
  orders use cancel/remake instead, and a sale with a return can no longer be voided.
- **Split payment.** On the pay screen the cashier can take part of the bill with one method ("Split payment",
  amount, Add) and the rest with another, up to 4 parts. The parts must add up to the total exactly; only one part can
  be cash, and only cash gives change. Each part is its own payment row, so the receipt, the sales list and the shift
  count show every method. Works offline too (the outbox sends `payments: [...]`; old `payment: {...}` still works).
- **Cash in / out (migration 0015).** On an open shift's page the cashier (or an owner/manager) records money put into
  or taken out of the drawer without a sale, with an amount and a reason. Cash in adds to the expected cash, cash out
  takes it away, so the closing count still matches. Entries can't be edited or deleted (add an opposite entry to fix a
  mistake). A cash out above the company's limit (Settings, default Rp 500.000) needs an owner or manager, and never
  more than the drawer holds. Each entry is in the shift history and the audit log.
- **Discount limits (migration 0016).** A sale's discount (item discounts + order discount, as a share of the price
  before discounts) may be up to 10% for cashiers and 50% for managers (owner changes both in Settings; owners have no
  limit). Above it, the pay screen asks an owner/manager for their username and PIN; the server checks it (5 wrong PINs
  lock that person for 15 minutes; no self-approval; a manager must work at that branch and be within their own
  limit) and keeps the approver on the sale. Offline sales cannot check a PIN, so they are saved and flagged; the PIN is
  never stored on the tablet. `/discounts` lists both kinds for owners/managers.
- **Purchase orders (migration 0017).** Owners and managers write an order to a supplier for one branch (items,
  quantities, expected prices, delivery date); "suggest" pre-fills items under their minimum stock (up to twice the
  minimum, at the last price paid). Draft → sent (WhatsApp message or printout) → partly received / received, or
  closed (rest never came) / cancelled (nothing came). Stock only goes up when goods are received: "Terima barang" opens
  the normal receive form filled with what is still missing, so short deliveries are just a smaller number. Late
  orders (past their date, still open) are flagged on the list.
- **Excel export (no migration).** An "Excel" button on Sales (that day, voids included), Reports
  (one file: per day / branch / payment / hour / products / every transaction in the period), Stock, Stock movements,
  Attendance recap and Commission (summary + the sales behind it). Same filters and rights as the page (owners and
  managers). Money is a plain number with thousand separators so SUM works, dates are real dates (WIB), text is always
  stored as text (a name like `=1+1` never becomes a formula), and a sheet stops at 50,000 rows with a note. The file
  is written directly (`app/services/export.py`), so 50,000 rows take about 2–3 seconds.
- **USB printer + cash drawer (no migration).** The printer button on the cashier screen connects a thermal
  printer once per device over USB (WebUSB), Serial/COM or Bluetooth (Chrome/Edge); the browser remembers it.
  Then every paid sale prints by itself, and the drawer plugged into the printer's DK port opens for cash payments
  only (ESC p kick sent before the receipt). Settings per device: paper 58/80 mm, auto print, drawer on cash.
  "Buka laci" opens the drawer without a sale and writes it to the activity log (queued on the tablet when offline)
  and to the shift page. Without a supported browser (e.g. Safari on iPhone) the browser print window still works.
- **Safety check (migration 0018).** Library upgrades for known issues (FastAPI/Starlette, python-multipart),
  stricter security headers (Content-Security-Policy, Permissions-Policy, HSTS in production), login redirects that
  refuse `/\…` tricks, escaped chart tooltips, and a test that sweeps every route as a visitor and as staff. Speed
  with a year of data (60,000 sales): security policies read the company once per query, new indexes on sales by
  time and sale lines by sale, commission and the Excel files no longer total all history first. Busiest pages stay
  under about 0.3 s; a full-year report takes 1–2 s.
- **Variants (migration 0009).** A model (e.g. a frame) gets one product row per colour/size (`variant_of`,
  `variant_color`, `variant_size`), so every variant is an ordinary product for sales, stock documents, counts and
  reports, with its own stock, price, SKU and branch settings. "Add variants" on the model's page makes every
  colour × size at once (SKUs from an optional prefix). The model stops tracking stock and is never sold itself
  (the server refuses it, a trigger keeps it one level deep); the till shows one tile per model and a picker.
 A platform admin can enter a company and see it as its owner (amber banner, exit button);
  employee-only actions (POS, shifts, stock documents, attendance, claiming payment) are blocked. Entering and
  leaving are audited.
- **Printing.** `/sales/{id}/receipt` is a 58/80 mm print page; `static/js/escpos.js` sends ESC/POS bytes to a
  thermal printer over Web Bluetooth or Web Serial (Chrome/Edge).
- **Time:** `app/clock.py` (`now_wib`, `today_wib`, `to_wib`). **Money:** integer Rupiah, `|rupiah` filter.
- **Every response** carries `X-Query-Count` and `Server-Timing`; tests fail on N+1 queries.

## Demo

`python -m app.cli seed-demo [--business all|kopi|optik] [--days 30]` (in Docker:
`docker compose exec app python -m app.cli seed-demo`) makes three companies with history. It refuses to run
when `APP_ENV=production` and leaves existing demo companies alone.

- **Kopi Demo** (`kopi-demo`): coffee chain, 3 branches, menu with recipes, PB1 10 %, two managers, cashiers
  and baristas, daily shifts (today's still open), sales with lunch/afternoon peaks and busier weekends, a few
  voids, attendance with some late and absent days, deliveries sized from usage, transfers, waste, counts.
- **Optik Demo** (`optik-demo`): optical shop, 2 branches, frames, lenses, packages, customers with
  prescriptions, glasses orders in every status (one late), deposits and paid balances.
- **Warung Coba** (`coba-demo`): a restaurant still on its free trial (5 days left).

| Who | Login | Password / PIN |
| --- | --- | --- |
| Platform admin | `admin@kasir.test` | `demo12345` |
| Kopi Demo owner / manager | `owner@kopidemo.test` / `manager@kopidemo.test` | `demo12345` |
| Kopi Demo cashier / barista | company `kopi-demo`, user `kasir1` / `barista1` | PIN `123456` |
| Optik Demo owner | `owner@optikdemo.test` | `demo12345` |
| Optik Demo cashier | company `optik-demo`, user `kasir1` | PIN `123456` |
| Warung Coba owner (trial) | `owner@cobademo.test` | `demo12345` |

Everyone knows these passwords: demo machines only.

**Phone link.** `./scripts/phone.sh` starts the compose profile `phone` (a cloudflared quick tunnel, no
account) and prints a temporary `https://….trycloudflare.com` link; `http://localhost:8000/connect` shows it as a
QR code to scan. Phones need https for the camera and for installing the app.

## Logins

- Owner / manager / platform admin: **email + password**. One email can have accounts in several companies
  (the login then asks which company).
- Cashier / staff: **company code + username + 6-digit PIN**.

## Run it locally (developers)

```bash
cd kasir
cp .env.example .env            # change every value
docker compose up --build       # http://localhost:8000
docker compose exec app python -m app.cli create-platform-admin --email you@example.com
```

Without Docker: Python 3.12 + PostgreSQL 16, then
`pip install -r requirements-dev.txt`, set `DATABASE_ADMIN_URL`, `KASIR_OWNER_PASSWORD`, `KASIR_APP_PASSWORD`
and run `python -m app.cli bootstrap` and `uvicorn app.main:app --reload`.

CLI: `python -m app.cli bootstrap [--no-migrate] | migrate | create-app-login | create-platform-admin |
create-company | seed-demo`. `bootstrap` also works with an admin that is not a superuser (Supabase).

Tests (real PostgreSQL, database `kasir_test` is rebuilt each run): `pytest -q`. The browser test needs
`python -m playwright install chromium` once (it is skipped if Playwright is missing).

CSS and vendored files: `cd frontend && npm install && npm run vendor && npm run build` (output committed).

Step-by-step guides: [docs/RUN_ON_LAPTOP.md](docs/RUN_ON_LAPTOP.md) (Mac + Docker) and
[docs/DEPLOY_FREE.md](docs/DEPLOY_FREE.md) (Supabase + Vercel + GitHub Actions).
