# Go live: the checklist before real shops use Kasir

Work through this list once, top to bottom, before the first paying shop. Tick each box.
Free hosting setup is in [DEPLOY_FREE.md](DEPLOY_FREE.md); this page is what to check on top of it.

## 1. Settings on the server

- [ ] `APP_ENV` is `production` in Vercel → Project → **Settings → Environment Variables**.
      This turns on secure cookies and locks `seed-demo` so demo data can never appear.
- [ ] `SECRET_KEY` there is a fresh `openssl rand -hex 32`, used nowhere else. (Changing it later logs everyone out, nothing else.)
- [ ] `DATABASE_URL` there uses the **`kasir_app`** login and port **6543**. The website must never get the
      admin (`postgres`) or `kasir_owner` password.
- [ ] No `.env` file, password or database address is in the repository: on GitHub, search the repository for
      `pooler.supabase.com` and `password` → no real values.

## 2. Accounts

- [ ] The platform admin is **your** email with a strong password (set through the `KASIR_ADMIN_*` GitHub
      secrets and the *Kasir database setup* run). `admin@kasir.test` / `demo12345` exist only on demo Macs.
- [ ] Log in as platform admin → **Bank details**: enter the account shops transfer to. (Typed into the admin
      page only, never into code or chat.)
- [ ] Plans and prices on the platform admin page are the ones you want to sell.
- [ ] Sign up a test shop through the public sign-up page, make an invoice, mark it paid, confirm it as admin.
      Then remove the test shop from the admin page (suspend).

## 3. Backups

- [ ] `KASIR_BACKUP_PASSPHRASE` is saved in your password manager **and** in GitHub. Without it, no backup can be opened.
- [ ] **Actions → Kasir nightly backup** shows a green run from last night, with a `kasir-backup` artifact.
- [ ] You did a restore test once (below) into a spare Supabase project, and the counts matched.
  (The same steps were rehearsed on a laptop copy in December 2026: all 42 tables came back with identical counts
  and both logins worked.)
- [ ] Size check: a year of a busy 3-branch café (60,000 sales) is about 170 MB, so Supabase's free 500 MB lasts a
  shop like that roughly 2½ years. Supabase → Database → shows the size.

## 4. In the shop

- [ ] Each branch has its address and GPS point set (Branches page) — attendance checks the distance.
- [ ] The cashier tablet opened `/pos` once with internet, so it works offline afterwards.
- [ ] A test receipt prints on the shop's printer (Chrome or Edge; Bluetooth or USB).
- [ ] Staff log in with company code + username + PIN; managers and owners with email + password.
- [ ] The branch QR for attendance is shown on the branch tablet (Attendance → branch QR).

## 5. Before charging money

- [ ] Vercel's free Hobby plan is for non-commercial use: move the project to **Vercel Pro** (or a small server
      running the Docker image) before shops pay you.
- [ ] Supabase Free pauses after 7 days without use and has no automatic backups of its own: the nightly
      backup covers both, but consider Supabase Pro once you have several shops.
- [ ] Terms of use and a privacy notice for shop owners (staff selfies and GPS are personal data under
      Indonesia's PDP law). Not written yet — ask me when you are ready.

## Restore a backup

Use this if the database is lost or broken. It loads a nightly backup into an **empty** database and refuses
to touch a database that already has Kasir data, so it cannot overwrite anything by mistake.

1. Make a new Supabase project (DEPLOY_FREE step 2) and update the three `KASIR_DATABASE_*_URL` secrets in
   GitHub to point at it (step 3–4; same passwords are fine).
2. Find the backup: **Actions → Kasir nightly backup** → click the run you want. The address ends in
   `/actions/runs/1234567890` — that number is the **run number**.
3. **Actions → Kasir restore backup → Run workflow**, paste the run number, **Run workflow**.
4. **You should see** a green tick and, in the last step, the number of companies, sales and users.
5. Point Vercel's `DATABASE_URL` at the new project (port 6543) and **redeploy** (Vercel → Deployments →
   ⋯ → Redeploy). Log in and check a recent sale is there.

Backups are kept 14 days. Anything after the last backup (at most one day) is lost, except offline sales
still waiting on the cashier tablets, which sync again on their own.
