"""Command line: python -m app.cli <command>

  bootstrap [--no-migrate] create the roles + database (needs DATABASE_ADMIN_URL), then migrate
  migrate                 run the migrations as kasir_owner
  seed-demo               demo companies with N days of history (--business all|kopi|optik --days N)
  create-app-login        set the password of the runtime login kasir_app (KASIR_APP_PASSWORD)
  create-platform-admin   --email --name (password asked, or KASIR_ADMIN_PASSWORD)
  create-company          --name --code --owner-name --owner-email --branch-name --branch-code
"""
import argparse
import getpass
import os
import sys

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

from .config import settings

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _password(env: str, prompt: str) -> str:
    v = os.environ.get(env)
    if v:
        return v
    if not sys.stdin.isatty():
        raise SystemExit(f"Set {env} (no terminal to ask for it).")
    p1 = getpass.getpass(prompt)
    if p1 != getpass.getpass("Again: "):
        raise SystemExit("The passwords do not match.")
    return p1


def _lit(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def _url_password(url: str) -> str:
    return make_url(url).password or ""


def migrate(url: str | None = None) -> None:
    cfg = Config(os.path.join(HERE, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(HERE, "migrations"))
    if url:
        cfg.attributes["url"] = url
    command.upgrade(cfg, "head")
    print("Database is up to date.")


def bootstrap(a: argparse.Namespace) -> None:
    app_url, owner_url = make_url(settings.database_url), make_url(settings.owner_database_url)
    owner_pw = os.environ.get("KASIR_OWNER_PASSWORD") or owner_url.password or ""
    app_pw = os.environ.get("KASIR_APP_PASSWORD") or app_url.password or ""
    if not owner_pw or not app_pw:
        raise SystemExit("Set KASIR_OWNER_PASSWORD and KASIR_APP_PASSWORD (or put them in the database URLs).")
    db_name = app_url.database
    admin = create_engine(settings.admin_database_url, poolclass=NullPool, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        def role(name: str, sql: str) -> None:
            exists = c.execute(text("select 1 from pg_roles where rolname = :n"), {"n": name}).first()
            c.execute(text(("alter role " if exists else "create role ") + name + " " + sql))
        role("kasir_owner", f"login password {_lit(owner_pw)}")
        role("app_rw", "nologin")
        role("kasir_app", f"login password {_lit(app_pw)}")  # new roles never get BYPASSRLS
        if c.execute(text("select rolbypassrls or rolsuper from pg_roles where rolname = 'kasir_app'")).scalar():
            raise SystemExit("kasir_app must not bypass Row-Level Security: run 'alter role kasir_app nobypassrls nosuperuser'.")
        c.execute(text("grant app_rw to kasir_app"))
        c.execute(text("grant kasir_app, app_rw to kasir_owner"))  # lets the owner grant to app_rw
        if not c.execute(text("select rolsuper from pg_roles where rolname = current_user")).scalar():
            # Hosted Postgres (Supabase) gives an admin without superuser: it must be a member of
            # kasir_owner to create a database owned by it.
            c.execute(text("grant kasir_owner to current_user"))
        if not c.execute(text("select 1 from pg_database where datname = :d"), {"d": db_name}).first():
            c.execute(text(f'create database "{db_name}" owner kasir_owner'))
            print(f"Created database {db_name}.")
    db_admin = create_engine(make_url(settings.admin_database_url).set(database=db_name), poolclass=NullPool, isolation_level="AUTOCOMMIT")
    with db_admin.connect() as c:
        c.execute(text("create extension if not exists citext"))
        try:
            c.execute(text("create extension if not exists pg_stat_statements"))
        except Exception as e:  # noqa: BLE001 - optional on some hosts
            print("pg_stat_statements not available:", str(e).splitlines()[0])
        owns = c.execute(text("select n.nspowner in ('kasir_owner'::regrole, 'pg_database_owner'::regrole) "
                              "from pg_namespace n where n.nspname = 'public'")).scalar()
        if not owns:  # PostgreSQL 15+ already gives public to the database owner
            c.execute(text("grant all on schema public to kasir_owner"))
            c.execute(text("alter schema public owner to kasir_owner"))
    print("Roles ready: kasir_owner (owner), app_rw (grants), kasir_app (runtime login, no BYPASSRLS).")
    if not getattr(a, "no_migrate", False):
        migrate()


def create_app_login(_: argparse.Namespace) -> None:
    pw = _password("KASIR_APP_PASSWORD", "New password for kasir_app: ")
    eng = create_engine(settings.owner_database_url, poolclass=NullPool, isolation_level="AUTOCOMMIT")
    with eng.connect() as c:
        c.execute(text(f"alter role kasir_app with login password {_lit(pw)}"))
    print("kasir_app password set. Put it in DATABASE_URL on the server.")


def create_platform_admin(a: argparse.Namespace) -> None:
    from .security import hash_secret

    pw = _password("KASIR_ADMIN_PASSWORD", f"Password for {a.email}: ")
    if len(pw) < 8:
        raise SystemExit("Use at least 8 characters.")
    eng = create_engine(settings.owner_database_url, poolclass=NullPool)
    with eng.begin() as c:
        c.execute(text("""insert into platform_admins (email, name, password_hash) values (:e, :n, :h)
                          on conflict (email) do update set name = excluded.name, password_hash = excluded.password_hash,
                          failed_count = 0, locked_until = null"""),
                  {"e": a.email.strip().lower(), "n": a.name, "h": hash_secret(pw)})
    print(f"Platform admin {a.email} is ready.")


def create_company(a: argparse.Namespace) -> None:
    from .db import SessionLocal
    from .services import companies

    pw = _password("KASIR_OWNER_LOGIN_PASSWORD", f"Password for {a.owner_email}: ")
    with SessionLocal() as db:
        cid = companies.create_company(db, None, name=a.name, code=a.code, owner_name=a.owner_name,
                                       owner_email=a.owner_email, owner_password=pw,
                                       branch_name=a.branch_name, branch_code=a.branch_code)
        db.commit()
    print(f"Company {a.code} created ({cid}).")


def seed_demo(a: argparse.Namespace) -> None:
    from . import demo

    try:
        made = demo.seed(a.business, a.days)
    except demo.DemoRefused as e:
        raise SystemExit(str(e)) from None
    for k, v in made.items():
        print(f"{k}: {'created' if v else 'already there, left alone'}")
    print("\nDemo logins:")
    for who, login, secret in demo.logins():
        print(f"  {who:32} {login:32} {secret}")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m app.cli")
    sub = p.add_subparsers(dest="cmd", required=True)
    pb = sub.add_parser("bootstrap")
    pb.add_argument("--no-migrate", action="store_true", help="roles + empty database only (before restoring a backup)")
    pb.set_defaults(fn=bootstrap)
    sub.add_parser("migrate").set_defaults(fn=lambda _: migrate())
    sub.add_parser("create-app-login").set_defaults(fn=create_app_login)
    pa = sub.add_parser("create-platform-admin")
    pa.add_argument("--email", required=True)
    pa.add_argument("--name", default="Platform admin")
    pa.set_defaults(fn=create_platform_admin)
    pc = sub.add_parser("create-company")
    for f in ("name", "code", "owner-name", "owner-email", "branch-name", "branch-code"):
        pc.add_argument(f"--{f}", required=True)
    pc.set_defaults(fn=create_company)
    ps = sub.add_parser("seed-demo", help="demo companies with history (never in production)")
    ps.add_argument("--business", choices=("all", "kopi", "optik"), default="all")
    ps.add_argument("--days", type=int, default=30)
    ps.set_defaults(fn=seed_demo)
    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
