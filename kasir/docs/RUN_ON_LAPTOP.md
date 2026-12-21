# Run Kasir on your Mac

This puts the whole app (cashier screen, stock, attendance, reports, optical shop) on your own Mac,
filled with demo shops so you can click around and show it to customers. Nothing goes on the internet
unless you turn on the phone link (step 8), and that link stops working when you close it.

You need: a Mac, about 5 GB of free disk space, and internet for the first start (it downloads the parts).
It takes about 20 minutes the first time and 1 minute after that.

Type or paste each command into **Terminal** and press **Return**. Do one step at a time and check that you
see what the step says before you go on.

---

## 1. Install Docker Desktop (once)

Docker is a free program that runs the app and its database in a sealed box, so nothing else on your Mac changes.

1. Find out which chip your Mac has: click the **Apple menu ** → **About This Mac**. It says **Chip: Apple M…**
   or **Processor: Intel…**.
2. Go to **docker.com/products/docker-desktop**, click **Download for Mac** and pick **Apple Silicon** (for M chips)
   or **Intel**.
3. Open the downloaded `Docker.dmg` and drag the whale into **Applications**.
4. Open **Docker** from Applications. Accept the terms. If it asks you to sign in, you can choose **Skip**.
5. Wait until the whale icon in the top menu bar stops moving. Clicking it should say **Docker Desktop is running**.

## 2. Download the app (once)

1. Go to **github.com/DruCh4n/arusta-development**.
2. Click the green **Code** button → **Download ZIP**.
3. Open your **Downloads** folder and double-click `arusta-development-main.zip`.
   You now have a folder called **arusta-development-main**.

## 3. Open Terminal

Press **⌘ Command + Space**, type `Terminal`, press **Return**. A window with a text prompt opens.

Paste this and press Return:

```bash
cd ~/Downloads/arusta-development-main/kasir
```

**You should see:** no message, just a new prompt line ending with `kasir %`.
(If it says *no such file or directory*, check that the folder from step 2 is in Downloads with that exact name.)

## 4. Make your private settings file (once)

The app needs a few passwords for its own database. This command makes long random ones for you and
saves them in a file called `.env` on your Mac. You never need to type them, and you should never send
this file to anyone (not even to me).

```bash
cp .env.example .env && sed -i '' "s/change-me-postgres/$(openssl rand -hex 16)/; s/change-me-owner/$(openssl rand -hex 16)/; s/change-me-app/$(openssl rand -hex 16)/; s/change-me-long-random-string/$(openssl rand -hex 32)/" .env && grep -c change-me .env
```

**You should see:** `0` (zero placeholders left).

## 5. Start the app

```bash
docker compose up -d --build
```

The first time this takes 3–10 minutes (it downloads Python and PostgreSQL). **You should see** lines ending with:

```
 ✔ Container kasir-db-1   Healthy
 ✔ Container kasir-app-1  Started
```

## 6. Fill it with demo shops

```bash
docker compose exec app python -m app.cli seed-demo
```

**You should see** `kopi: created`, `optik: created`, `trial: created` and then a table of demo logins.
This makes 30 days of history: a coffee chain with 3 branches, an optical shop with 2 branches and a
shop that is still on its free trial. Running it again leaves existing demo shops alone.

## 7. Open it

Open **Safari** or **Chrome** and go to **http://localhost:8000**

| Who | Log in with | Password / PIN |
| --- | --- | --- |
| Platform admin (you, the seller) | `admin@kasir.test` | `demo12345` |
| Kopi Demo — owner | `owner@kopidemo.test` | `demo12345` |
| Kopi Demo — manager | `manager@kopidemo.test` | `demo12345` |
| Kopi Demo — cashier | **PIN** tab: company `kopi-demo`, user `kasir1` | `123456` |
| Kopi Demo — manager PIN (approves big discounts) | user `manajer1` | `123456` |
| Kopi Demo — barista (attendance) | **PIN** tab: company `kopi-demo`, user `barista1` | `123456` |
| Optik Demo — owner | `owner@optikdemo.test` | `demo12345` |
| Optik Demo — cashier | **PIN** tab: company `optik-demo`, user `kasir1` | `123456` |
| Warung Coba (trial) — owner | `owner@cobademo.test` | `demo12345` |

These are demo passwords that everyone knows. They are only for your Mac. Never use them on a live server.

Try: **Dashboard** and **Reports** as the Kopi owner · **POS** as `kasir1` (make a sale, print a receipt) ·
**Orders** as the Optik owner · **Billing** as the trial owner.

## 8. Open it on a phone or tablet (optional)

Phones need an **https** link for the camera (selfie attendance, QR scanning) and to install the app.
This command makes a temporary https link through Cloudflare (free, no account):

```bash
./scripts/phone.sh
```

**You should see** a link like `https://some-random-words.trycloudflare.com` after about 10–30 seconds.

Then on the Mac open **http://localhost:8000/connect**: it shows that link as a **QR code**. Scan it with the
phone camera. Anyone who has the link can reach your Mac's app while it runs, so only share it with people
you are demoing to. The link changes every time and stops when you stop the app.

To turn only the phone link off: `docker compose stop tunnel`

## 9. Stop, start again, start fresh

| What | Command |
| --- | --- |
| Stop (your data is kept) | `docker compose down` |
| Start again later | `cd ~/Downloads/arusta-development-main/kasir` then `docker compose up -d` |
| See what the app is saying (if something looks wrong) | `docker compose logs app --tail 50` |
| **Delete everything and start fresh** (all data gone) | `docker compose down -v` then steps 5 and 6 |

You can also quit Docker Desktop from the whale menu when you are done; the app stops with it.

## If something goes wrong

| You see | Do this |
| --- | --- |
| `Cannot connect to the Docker daemon` | Docker Desktop is not running. Open it (step 1.4) and wait for the whale to stop moving. |
| `port is already allocated` / `address already in use` | Something else uses port 8000. Quit other dev tools, or restart the Mac, then step 5 again. |
| `set POSTGRES_PASSWORD in .env` | You are in the wrong folder or skipped step 4. Do step 3 again, then step 4. |
| The page says *This site can't be reached* | Wait 20 seconds after step 5 and reload. Still nothing: `docker compose logs app --tail 50`. |
| `seed-demo` says *refuses to run in production* | Good: that is a safety lock. Your `.env` has `APP_ENV=production`; set it back to `development` for a demo Mac. |

## Updating to a newer version

1. `docker compose down` in the old folder.
2. In Finder, rename the old folder to `arusta-development-old` (press **⌘ Shift .** to see hidden files like `.env`).
3. Download and unzip the new ZIP (step 2).
4. Copy `.env` from `arusta-development-old/kasir` into the new `arusta-development-main/kasir`.
5. Steps 3 and 5. Your data stays (it lives in Docker, not in the folder). You can then delete the old folder.
