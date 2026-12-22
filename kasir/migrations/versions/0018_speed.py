"""Speed with a year of data (found by the safety check with 60,000 sales).

1. Every tenant_isolation policy now reads the company once per query, `(select app.current_company_id())`,
   instead of once per row. Same rule, same result; Postgres can then use indexes instead of reading whole
   tables. New tables must use the same form (tests/test_rls.py checks every policy).
2. Two indexes: sales by time for all branches (owner reports, dashboard), and sale lines by sale.

Revision ID: 0018
"""
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None

REWRITE = r"""
do $$
declare p record; q text; c text;
begin
  for p in select schemaname, tablename, qual, with_check from pg_policies where policyname = 'tenant_isolation' loop
    q := replace(replace(p.qual, '( SELECT app.current_company_id() AS current_company_id)', 'app.current_company_id()'),
                 'app.current_company_id()', %(new)s);
    c := replace(replace(p.with_check, '( SELECT app.current_company_id() AS current_company_id)', 'app.current_company_id()'),
                 'app.current_company_id()', %(new)s);
    execute format('alter policy tenant_isolation on %%I.%%I using (%%s) with check (%%s)', p.schemaname, p.tablename, q, c);
  end loop;
end $$;
"""


def upgrade() -> None:
    op.execute(REWRITE % {"new": "'(select app.current_company_id())'"})
    op.execute("create index if not exists sales_time on sales (company_id, sold_at)")
    op.execute("create index if not exists sale_lines_sale on sale_lines (company_id, sale_id)")
    op.execute("analyze sales")
    op.execute("analyze sale_lines")


def downgrade() -> None:
    op.execute("drop index if exists sale_lines_sale")
    op.execute("drop index if exists sales_time")
    op.execute(REWRITE % {"new": "'app.current_company_id()'"})
