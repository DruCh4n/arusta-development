# Arusta Development

A workforce system for shift teams and head office: schedules, anti-cheat clock-in, leave, claims,
approvals, the employee lifecycle and payroll-ready reports. Standalone, with its own database.

| Folder | What | Live |
| --- | --- | --- |
| `site/` | Pitch website presenting the features (screens use sample data) | https://druch4n.github.io/arusta-development/ |
| `app/` | The working system: web admin + installable staff phone app | https://druch4n.github.io/arusta-development/app/ |
| `supabase/` | Database: tables, privacy rules and the business rules (SQL) | Supabase project `arusta-development` (Singapore) |

Everything runs on free tiers for testing: GitHub Pages hosts both front ends, Supabase holds the
database, logins and private photo storage. **Use test data only** until the company moves to a paid,
Indonesia-hosted plan.

## How it fits together

- The **rules live in the database** (`supabase/migrations/0002_attendance.sql`, `0003_actions.sql`):
  break rule, statuses, paid hours, clock-in windows, GPS check, corrections. Every screen and the Excel
  export read the same function (`attendance_days`), so attendance, labour cost and payroll always agree.
- **Privacy rules** (`0004_security.sql`): every table is locked; an Area Manager only ever sees their
  own stores, staff only see themselves. Attendance can only be changed through the database functions.
- **Photos** (selfies, evidence, profile photos) are in private storage buckets, one folder per login,
  readable only by the owner and the managers allowed to see that person.
- The app uses the public *publishable* key; it can do nothing the privacy rules don't allow.

## Phase status

| Phase | Status |
| --- | --- |
| 0 · Foundation: logins, People roles, Role Access, AM store scopes, stores & locations, audit log, (i) guides, Excel export, practice/test flag | ✅ |
| 1 · Attendance core: shift templates, opening hours, break rule, Work Schedule + lock, store counter clock with personal codes, phone clock-in (code + GPS + selfie), head-office clock, statuses & paid hours, Attendance Review, Corrections, Attendance Report, Home “Today on the floor” | ✅ |
| 2 · Leave & claims: leave types & balances, PH days (earned by working a holiday, 30-day use-by), holidays (+ national sync), departments & direct boss, two-step approval (AM, or boss → People team), corrections of approved leave, claims with numbered multi-receipt forms, photos, per-receipt partial approval, send back, auto-approve; leave shows in attendance and blocks clock-in | ✅ |
| 3 · Scheduling extras: Change Shift (swap / cover, AM then colleague, H-1), Manpower Movement (temporary / permanent), Store & Barista Coverage, Store Captains, Meeting QR (rotating code, 200 m), sales by hour + Recommended Roster with live wage %, Recommended vs Scheduled Hours, HO team attendance for bosses | ✅ |
| 4a · Employee lifecycle (in-app): statutory numbers & documents (+ bulk import), Promotions (ladder or HO role, dated, approved, position history), Contracts & Probation (due list, extend / permanent / end, superseded kept), Disciplinary (Verbal, SP1→SP3, 6 months, automatic numbering), Assets (+ phone take/return requests), Offboarding clearance, My Data self-service updates, Profile Photo approvals, Service Record, Training & Certificates, Birthdays, Barista Emails, Headcount & Turnover, Data Completeness, HO Roles, Home “Needs attention” | ✅ |
| 4b · Public forms (no login): job apply wizard with CV upload and nearest-store distance, Recruitment board + job openings, onboarding form for new hires and existing people (approve → employee, documents, first contract, login), HO probation reviews (objectives, manager 360 + Pass/Fail, new-joiner 360, OKR score), contract documents from templates with phone e-signature and signed PDF, Outbox for every message | ✅ (no email service yet: messages are sent by hand from the Outbox) |
| Face checks (spec 5.6): face match against the profile photo, liveness (random left/right head turn), anti-spoof (printed photo / screen), each Off / Shadow / Enforce with editable thresholds on **Face Checks**; results and the profile photo shown on Attendance Review; refused attempts listed | ✅ (needs a check on real phones: see the limits below) |
| 5 · Reports: Labor Cost & IPLH (summary with charts, stores, store-days, baristas), Monthly Payroll Summary with store incentives shared by hours, Barista Report. Headcount & Turnover, HO probation assessment and Birthdays were already built in 4a/4b | ✅ (bounce scanner, Google Form import and the Lark birthday post don't apply: no email service, no Lark) |

### Brand name: Pragma

The product is called **Pragma** (from the Greek *pragma*, "deed, business affairs"): the app, its phone icon and the
pitch site show Pragma, with **Pragma HR** and **Pragma POS** on the two sides. "Arusta" stays as the sample company in
the demo data and hiring forms. The web address and repository name are unchanged.

### POS inside Arusta Development (being built, step by step)

The shop till is being rebuilt inside the app, behind an **HR | POS** switch at the top of the menu. Each side has
its own menu; one login covers both. Shops are the HR stores, cashiers are the HR employees, and staff clock in with
the HR clock-in (the POS has none). The standalone `kasir/` folder is kept as it was.

| Step | Status |
| --- | --- |
| 1 · Base: HR \| POS switch, POS Today, Shop Settings (tax, service charge, rounding, payment methods, receipt text, POS on/off and shop type per store), Cashiers (can sell, discount limit, supervisor, 6-digit PIN stored as a bcrypt hash, 5 wrong PINs lock 15 min), Role Access for POS pages, optical demo shop (`0013_pos_base.sql`, `seed/pos_demo.sql`) | ✅ |
| 2 · Products: categories per shop type, products with photo or emoji, cost (managers only), recipes (ingredients one sale uses), frame colour/size versions with their own code and stock, store prices and "not sold here", Excel; all changes through checked database functions; public `pos-products` photo bucket, unused uploads removed (`0015_pos_catalog.sql`) | ✅ |
| 3 · Till: cashier PIN sign-in on the shop tablet (till sessions), open/close shift with cash count, cash in/out, menu per shop type, frame versions, discount with supervisor PIN above the cashier's limit, cash/QRIS/transfer/card and split payments, receipts (print on 58 mm), cancel a sale and returns with supervisor PIN, manager Sales and Shifts & Cash pages; every sale priced again by the database, a retried sale never saved twice; QRIS picture per shop and transfer details in Shop Settings (`0016_pos_till.sql`) | ✅ |
| 4 · Offline + printer: the till keeps its menu and the signed-in cashier on the tablet; with no internet it keeps selling, gives an offline receipt and queues the sale, which is sent by itself when the connection is back (orange "Offline" badge, "Send now"); the app also reopens without internet (service worker keeps the app files). Offline sales go into the shift that was open when they were made, are priced again and kept even if the price changed (marked "Price check" on Sales). Needs internet: PIN sign-in, discounts above the cashier's limit, cancel, return, cash in/out, close shift (blocked while sales wait). Printer & drawer per device: browser print (58/80 mm) or a USB ESC/POS receipt printer in Chrome (WebUSB) that prints by itself and opens the cash drawer for cash sales (`0017_pos_offline.sql`) | ✅ |
| 5 · Stock: stock on hand per shop with low / out alerts (also on POS Today) and the history of every change; sales take stock by themselves (the item and its recipe ingredients), cancelled sales put it back, returned items go back on the shelf; the till greys out items that are out and refuses to sell more than the shop has (an offline sale sent later is kept and may go below zero); Stock In & Out: receive from suppliers (the cost becomes the item's cost), transfer between shops (arrives when the other shop confirms, can be taken back until then), waste with a reason, stock count; suppliers and purchase orders (draft / ordered / partly received / received, copy or WhatsApp the order, receive against it). Only Admin, Ops Head and the shop's Area Manager record stock; shop tablets only see it (`0018_pos_stock.sql`) | ✅ |
| 6 · Reports · 7 · Optical · 8 · Finish | to do |

- POS demo data: `DEMO_PIN='……' scripts/seed-pos.sh` (the PIN is never committed; every demo cashier gets it).
- `0014_access_fix.sql`: `can_employee()` now always answers true or false. Before, a login with no employee record
  (an Area Manager or store device) got NULL for people outside its stores, which some functions let through.

### Rule decisions assumed (change them if the business says otherwise)

- Late by more than one hour: paid from the next whole hour after the arrival (in 09:20 for 08:00 → paid from 10:00).
- “Not in yet” from shift start until shift end, then “Absent”. Clock-in allowed until the shift end.
- Late clock-out: counts only when approved, in whole hours rounded down; it waits for review when more than 15 minutes after the end.
- Shifts of 16 hours or more get two breaks (start + 5 h and end − 4 h); one break otherwise above the no-break limit.
- Leave is for Captain, FT and HO; PT, JB and Interns get PH days only. Annual leave is 12 days a year, with no carry-over or pro-rating yet.
- Leave days: baristas skip rostered days off; head office skips weekends and holidays (national + company).
- PH day: one per holiday a barista clocked in on, used oldest first, expires 30 days after the holiday.
- Routing: store staff → Area Manager. Head office → department leader (their parent department's leader if they lead their own) → People team; a boss with no login is skipped (logged).
- Approved leave with a punch on the same day: the punch wins and the day is marked “worked during leave”.
- Change Shift: an approved change may edit a locked week. Only the asker's request waiting for the AM can be cancelled. A rejection needs a note.
- Temporary moves carry the person's already-planned shifts in those days to the other store; cancelling returns shifts from tomorrow on. Permanent moves change the home store from the start date.
- Meeting QR: the code rotates every 30 s (the previous code works 30 s more). A barista with a shift that day must clock in with the store code. Meeting punches count as Present but no paid hours are calculated (there's no rostered time).
- Recommended Roster: sales = average of the last 4 same weekdays with data. Labour cap = hour's sales × wage limit % ÷ average of FT and PT hourly wage (defaults: limit 25%, PT Rp 22,000/h, FT Rp 26,000/h; all editable on Sales Data). Breaks avoid the first two and last hour of a shift when they can. Demo sales are made up.
- Coverage: a store-day is checked hour by hour over the planned window; a sensible barista week has a day off and at most 48 paid hours.
- Claims: a claim whose receipt types need no approval is approved on sending. Approved = owed; payment happens in payroll.
- Promotions: Area Managers propose for their people, the People team decides. Baristas only move up (Intern → PT → JB → FT → Captain, skipping allowed) or into an HO role; HO staff move between HO roles. One waiting promotion per person. A future start date applies by itself at 00:01 WIB. Moving into HO clears store shifts from that date.
- Contracts: only the People team acts. Extend starts the new contract the day after the old end; Make permanent defaults to the day after the current end. “Due” = fixed-term end or open probation within 30 days, or past with no decision. Ending sets the last working day.
- Disciplinary: Area Managers and the People team can issue; the issue date can be up to 30 days back. While SP3 is in force no further letter is allowed (next step: end the contract). A verbal warning counts 6 months but does not change the SP count. Revoking a letter given in error puts the letter it replaced back in force if still within its 6 months.
- Assets: the People team adds items; Area Managers can hand out, take back and decide requests for their own people. Return records a condition and puts the item back as Available, In repair or Lost.
- Offboarding: assets and login are checked automatically (a person with no login counts as switched off).
- My Data: phone, address, birth date, NIK, emergency contact, bank, NPWP and both BPJS are self-service (with approval). Position, store and dates stay with the People team. Replaced documents are kept as history.
- Data Completeness counts 13 items (14 for HO: + department). Birthday posts to a group chat are not included (no Lark).
- Email: no email service is connected (free tiers need their own account). Every message the system would send goes to the **Outbox**, timed for 08:00–20:00 WIB; the People team sends it by email app, WhatsApp or copied link and marks it sent. A bounce scanner does not apply until real email is switched on.
- Apply: CV required (PDF or photo, max 5 MB), payslip optional. “Near” = 10 km or less in a straight line to the nearest store (address found with OpenStreetMap or the phone's location). The same email can't apply twice for one job while an application is open. Unfinished applications are deleted after 2 days. No Lark Sheet or Google Form import.
- Onboarding: KTP photo and a 16-digit NIK required. Only the People team hires; Area Managers can send the form to baristas in their stores to complete data. Approving a new hire adds a first contract (default 6-month fixed term, 3 months probation). Only admin and P&T create logins; the password is shown once and never stored.
- Probation reviews: for head-office people with a probation. The boss is the org-chart reporting line. Up to 7 objectives; the final review and the new-joiner 360 open 14 days before probation ends; OKR score = average objective score × 20. The decision stays on Contracts & Probation.
- Reports use the same paid-hours calculation as the Attendance Report. Earnings = paid hours × the position's hourly wage (Sales Data), plus paid leave days × 8 hours (editable). Labor Cost covers up to 92 days at a time.
- IPLH = items sold ÷ paid barista hours, counting only store-days with both sales and paid hours (the others are listed so they can be fixed). A barista's IPLH = the IPLH of the store-days they worked, weighted by their hours.
- Store incentive: an amount per store per month, typed in by the People team, shared in whole rupiah by the hours each barista worked at that store (leave hours don't count). The shares always add up to the exact amount. Payroll Summary is People team only; Area Managers see Labor Cost and the Barista Report for their stores.
- Face checks run on the phone with open models (face-api, MIT) that ship with the app, about 7 MB downloaded once and then cached. No photo goes to an outside service. Defaults: face match Shadow (max difference 0.5), liveness Shadow (turn 0.18 within 8 s, two tries), anti-spoof Enforce. Shadow records the result and puts a failed or skipped check on Attendance Review; Enforce refuses the punch (with a Try again button) and also refuses when the check did not run. A profile photo must show exactly one face. With no profile photo, the face match counts as not checked. The phone camera fallback (a plain photo) runs the face match only.
- Face check limits: the checks run in the employee's browser and the server trusts their result, so a person with a modified phone could bypass them. Anti-spoof is a heuristic (a flat photo or screen does not turn in 3D), not a certified liveness system: a video of the same person turning the right way could pass. Thresholds were set with sample photos and should be checked on the store phones before switching anything to Enforce.
- Contract documents: templates are HTML with placeholders instead of Word files; every placeholder must be filled before sending. Numbers run PREFIX/0001/YEAR per template. Signing = drawn signature + typed name + agree box, saved as a PDF; or upload a signed copy. The sample templates are for testing only.

## Run locally

```bash
cd app && npm install && npm run dev     # http://localhost:5177
cd site && npm install && npm run dev    # http://localhost:5176
```

## Database changes

Migrations are plain SQL files in `supabase/migrations/`, applied in order with
`scripts/sql.sh <file>` (Supabase Management API; needs a Supabase access token).
Demo data: `DEMO_PASSWORD='…' scripts/seed.sh` (wipes and reloads the made-up demo stores, people and logins).
`scripts/as.sh <email>` runs SQL as a given login to test the privacy rules.

## Deploys

Every push to `main` that touches `site/` or `app/` rebuilds both and publishes them to the `gh-pages`
branch (`.github/workflows/deploy.yml`). `keep-awake.yml` pings the database every 3 days so the free
project doesn't pause.
