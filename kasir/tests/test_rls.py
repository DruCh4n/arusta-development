"""Database-level tenant isolation: company A can never read or write company B, even with guessed IDs."""
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, ProgrammingError

from app.db import set_company


def _ids(db, table: str) -> set:
    return {r[0] for r in db.execute(text(f"select company_id from {table}"))}


def test_runtime_login_cannot_bypass_rls(db):
    r = db.execute(text("select rolbypassrls, rolsuper from pg_roles where rolname = current_user")).one()
    assert db.scalar(text("select current_user")) == "kasir_app"
    assert r == (False, False)
    owners = {r[0] for r in db.execute(text("select distinct tableowner from pg_tables where schemaname = 'public'"))}
    assert owners == {"kasir_owner"}
    # every table with a company_id has RLS and the tenant_isolation policy
    tables = [r[0] for r in db.execute(text("""select table_name from information_schema.columns
        where table_schema = 'public' and column_name = 'company_id'"""))]
    for t in tables:
        assert db.scalar(text("select relrowsecurity from pg_class where relname = :t"), {"t": t}), t
        assert db.scalar(text("select count(*) from pg_policies where tablename = :t and policyname = 'tenant_isolation'"), {"t": t}) == 1, t
    # ...and reads the company once per query: (select app.current_company_id()), never per row (migration 0018).
    slow = [r[0] for r in db.execute(text("""select tablename from pg_policies where policyname = 'tenant_isolation'
        and not (qual like '%( SELECT app.current_company_id() AS current_company_id)%'
                 and with_check like '%( SELECT app.current_company_id() AS current_company_id)%')"""))]
    assert slow == [], "write new policies as company_id = (select app.current_company_id())"


def test_no_company_sees_nothing(db, make_company):
    make_company()
    set_company(db, None)
    for t in ("companies", "branches", "users", "audit_log"):
        assert db.scalar(text(f"select count(*) from {t}")) == 0, t


def test_company_a_cannot_read_b(db, make_company):
    a, b = make_company(), make_company()
    set_company(db, a["id"])
    assert _ids(db, "branches") == {a["id"]}
    assert _ids(db, "users") == {a["id"]}
    assert {r[0] for r in db.execute(text("select id from companies"))} == {a["id"]}
    # guessed id of B's branch returns nothing
    set_company(db, b["id"])
    b_branch = db.scalar(text("select id from branches"))
    b_user = db.scalar(text("select id from users"))
    set_company(db, a["id"])
    assert db.execute(text("select * from branches where id = :i"), {"i": b_branch}).first() is None
    assert db.execute(text("update branches set name = 'hacked' where id = :i"), {"i": b_branch}).rowcount == 0
    assert db.execute(text("update users set role = 'staff' where id = :i"), {"i": b_user}).rowcount == 0
    assert db.execute(text("delete from users where id = :i"), {"i": b_user}).rowcount == 0


def test_company_a_cannot_write_into_b(db, make_company):
    a, b = make_company(), make_company()
    set_company(db, a["id"])
    with pytest.raises(ProgrammingError, match="row-level security"):
        with db.begin_nested():
            db.execute(text("insert into branches (company_id, name, code) values (:c, 'X', 'XX')"), {"c": b["id"]})
    with pytest.raises(ProgrammingError, match="row-level security"):
        with db.begin_nested():
            db.execute(text("update branches set company_id = :c"), {"c": b["id"]})
    with pytest.raises(ProgrammingError, match="row-level security"):
        with db.begin_nested():
            db.execute(text("insert into audit_log (company_id, actor_name, action, entity) values (:c, 'x', 'x', 'x')"), {"c": b["id"]})


def test_composite_fk_blocks_cross_company_links(owner_engine, make_company):
    """Even the table owner (no RLS) cannot link A's user to B's branch."""
    a, b = make_company(), make_company()
    with owner_engine.begin() as c:
        ua = c.scalar(text("select id from users where company_id = :c"), {"c": a["id"]})
        bb = c.scalar(text("select id from branches where company_id = :c"), {"c": b["id"]})
    with pytest.raises(DBAPIError, match="foreign key"):
        with owner_engine.begin() as c:
            c.execute(text("insert into user_branches (company_id, user_id, branch_id) values (:c, :u, :b)"),
                      {"c": a["id"], "u": ua, "b": bb})


def test_secrets_tables_are_closed(db):
    for t in ("sessions", "platform_admins"):
        with pytest.raises(ProgrammingError, match="permission denied"):
            with db.begin_nested():
                db.execute(text(f"select * from {t}"))


def test_audit_log_is_append_only(db, make_company):
    a = make_company()
    set_company(db, a["id"])
    for sql in ("update audit_log set action = 'x'", "delete from audit_log"):
        with pytest.raises(ProgrammingError, match="permission denied"):
            with db.begin_nested():
                db.execute(text(sql))


def test_platform_list_needs_admin_session(db):
    with pytest.raises(ProgrammingError, match="not a platform admin"):
        with db.begin_nested():
            db.execute(text("select * from platform_list_companies(:h)"), {"h": uuid.uuid4().hex})


def test_signup_check(db, make_company):
    a = make_company()
    assert db.scalar(text("select signup_check(:c)"), {"c": a["code"]}) is False
    assert db.scalar(text("select signup_check(:c)"), {"c": "free-code-" + uuid.uuid4().hex[:6]}) is True
    assert db.scalar(text("select signup_check('A b')")) is False
