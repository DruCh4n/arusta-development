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
| 1 · Attendance core: shift templates, opening hours, break rule, Work Schedule + lock, store counter clock with personal codes, phone clock-in (code + GPS + selfie), head-office clock, statuses & paid hours, Attendance Review, Corrections, Attendance Report, Home “Today on the floor” | ✅ (face match / liveness / anti-spoof are recorded as *pending*; the checks themselves come next) |
| 2 · Leave & claims: leave types & balances, PH days (earned by working a holiday, 30-day use-by), holidays (+ national sync), departments & direct boss, two-step approval (AM, or boss → People team), corrections of approved leave, claims with numbered multi-receipt forms, photos, per-receipt partial approval, send back, auto-approve; leave shows in attendance and blocks clock-in | ✅ |
| 3 · Scheduling extras (swap/cover, manpower moves, coverage, captains, meeting QR, recommended roster) | later |
| 4 · Employee lifecycle | later |
| 5 · Reports & extras | later |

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
- Claims: a claim whose receipt types need no approval is approved on sending. Approved = owed; payment happens in payroll.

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
