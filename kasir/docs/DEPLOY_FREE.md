# Put Kasir online for free (Supabase + Vercel + GitHub Actions)

The result: Kasir at an address like `https://kasir-xxxx.vercel.app`, with its database at Supabase,
automatic tests on every change, and an encrypted backup every night. All on free plans.

| Part | What it does | Free plan limit that matters |
| --- | --- | --- |
| **Supabase** | PostgreSQL database | 500 MB data; the project pauses after 7 days with no use (the nightly backup counts as use) |
| **Vercel** | Runs the app, gives the https address | Hobby plan is for non-commercial use; move to Pro (or a small server) before charging customers |
| **GitHub Actions** | Tests, database setup, nightly backups | Free for public repositories |

> **Status:** the code is prepared for this (serverless mode, pooler settings, setup and backup workflows,
> setup tested on a PostgreSQL without superuser rights like Supabase's), but this route has **not yet been
> run end-to-end on a real Supabase + Vercel account**. We will do the first one together, step by step.

**Passwords rule:** every password below goes **only** into the Supabase, Vercel or GitHub settings pages
(or your password manager). Never paste one into a chat, an email, or a file in the repository.

---

## Step 1 — Make 4 passwords (in your password manager)

You need four long random passwords. Use only letters and numbers (special characters break the
database addresses). In Terminal on your Mac, this prints one; run it 4 times:

```bash
openssl rand -hex 16
```

Save them in your password manager as:

| Name | Used for |
| --- | --- |
| `KASIR_SUPABASE_DB` | the Supabase database admin (step 2) |
| `KASIR_OWNER` | the login that owns the tables (setup and backups only) |
| `KASIR_APP` | the login the website uses (cannot see other companies' data, cannot change billing) |
| `KASIR_BACKUP` | encrypts the nightly backups; without it a backup cannot be opened, so keep it safe |

Also make a **secret key** for the website, longer: `openssl rand -hex 32` → save as `KASIR_SECRET_KEY`.

## Step 2 — Supabase: create the database

1. Go to **supabase.com** → **Start your project** → sign in with GitHub.
2. **New project**: name `kasir`, **Database password**: paste `KASIR_SUPABASE_DB`,
   **Region**: *Southeast Asia (Singapore)*, plan **Free**. Click **Create new project** and wait ~2 minutes.
3. Click **Connect** (top of the project page) and find the **Session pooler** address. It looks like
   `postgresql://postgres.abcdefghijklmnop:[YOUR-PASSWORD]@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres`.
   Note two parts of it (they are not secret):
   - your **project ref**: the letters after `postgres.` (here `abcdefghijklmnop`)
   - your **pooler host**: the part after `@` and before `:5432` (here `aws-0-ap-southeast-1.pooler.supabase.com`)

## Step 3 — Write the 4 database addresses (in your password manager)

Replace `REF`, `HOST` and the passwords with yours. Keep `postgresql+psycopg://` at the start.

| Name | Address |
| --- | --- |
| `KASIR_DATABASE_ADMIN_URL` | `postgresql+psycopg://postgres.REF:KASIR_SUPABASE_DB@HOST:5432/postgres` |
| `KASIR_DATABASE_OWNER_URL` | `postgresql+psycopg://kasir_owner.REF:KASIR_OWNER@HOST:5432/kasir` |
| `KASIR_DATABASE_URL` | `postgresql+psycopg://kasir_app.REF:KASIR_APP@HOST:5432/kasir` |
| website `DATABASE_URL` | `postgresql+psycopg://kasir_app.REF:KASIR_APP@HOST:6543/kasir` ← note **6543** |

(5432 = session pooler, for setup and backups. 6543 = transaction pooler, for the website, which opens a
fresh connection per request.)

## Step 4 — GitHub: save the secrets

1. Go to **github.com/DruCh4n/arusta-development** → **Settings** → **Secrets and variables** → **Actions**.
2. For each row, click **New repository secret**, type the **Name**, paste the value, **Add secret**:

| Name | Value |
| --- | --- |
| `KASIR_DATABASE_ADMIN_URL` | from step 3 |
| `KASIR_DATABASE_OWNER_URL` | from step 3 |
| `KASIR_DATABASE_URL` | from step 3 (the **5432** one) |
| `KASIR_BACKUP_PASSPHRASE` | `KASIR_BACKUP` |
| `KASIR_ADMIN_EMAIL` | the email you will use as platform admin |
| `KASIR_ADMIN_PASSWORD` | a new password for that admin login (at least 12 characters) |

GitHub hides secrets in logs. This repository is public, so this is the **only** place they may go.

## Step 5 — Create the tables (GitHub Actions)

1. In the repository, click **Actions** → **Kasir database setup** (left list) → **Run workflow** → **Run workflow**.
2. Wait ~1 minute. **You should see** a green tick. Inside, the step *Roles, database and tables* ends with
   `Database is up to date.`

It is safe to run again (it only adds what is missing). Run it again after every update that changes the
database — the update notes will say so. It never adds demo data.

## Step 6 — Vercel: put the website online

1. Go to **vercel.com** → **Sign up** → **Continue with GitHub**.
2. **Add New… → Project** → find `arusta-development` → **Import**.
3. **Root Directory**: click **Edit** and choose **`kasir`**. **Framework Preset**: *Other*.
4. Open **Environment Variables** and add:

| Key | Value |
| --- | --- |
| `APP_ENV` | `production` |
| `SECRET_KEY` | `KASIR_SECRET_KEY` |
| `DATABASE_URL` | the website address from step 3 (the **6543** one) |

   The website gets only the `kasir_app` login. It does not need the admin or owner passwords.
5. Click **Deploy** and wait ~2 minutes. Open the address Vercel shows (`https://….vercel.app`).
6. Log in with `KASIR_ADMIN_EMAIL` / `KASIR_ADMIN_PASSWORD`. **You should see** the platform admin page.
7. **Settings → Domains** in Vercel lets you add your own domain later.

Every push to `main` now redeploys the website automatically.

## Step 7 — Check the backups

**Actions → Kasir nightly backup → Run workflow** once by hand. After a green tick, open the run:
under **Artifacts** there is `kasir-backup` (a `.dump.gpg` file). Backups run every night at 02:17 WIB and
are kept 14 days. How to restore one: [GO_LIVE.md](GO_LIVE.md#restore-a-backup).

## What runs where

| Workflow (`.github/workflows/`) | When | Needs |
| --- | --- | --- |
| `kasir-ci.yml` | every push touching `kasir/` | nothing (its own throw-away database) |
| `kasir-db-setup.yml` | by hand | `KASIR_DATABASE_*_URL`, optional `KASIR_ADMIN_*` |
| `kasir-backup.yml` | nightly, or by hand | `KASIR_DATABASE_OWNER_URL`, `KASIR_BACKUP_PASSPHRASE` (skips quietly until both exist) |

## Good to know

- **Demo data never goes online.** `seed-demo` refuses to run when `APP_ENV=production`.
- **Slow first click:** after a quiet period Vercel starts the app fresh (~2–4 s). Later clicks are fast.
- **Phones:** the Vercel address is already https, so selfie attendance, QR scanning and "install app" work.
- **Offline POS** keeps working when the shop's internet drops, and syncs when it is back.
- If the **Supabase project pauses**, open it in the Supabase dashboard and click **Restore**.
- If step 5 fails on `create database`, the setup run's log says why; send me the error **line** (never a password).
