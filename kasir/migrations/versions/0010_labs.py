"""Lab tracking for glasses orders: which lab, sent / promised / received dates, lab cost.

Revision ID: 0010
"""
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

SQL = r"""
create table labs (
  id uuid primary key default gen_random_uuid(),
  company_id uuid not null references companies(id) on delete cascade,
  name text not null check (length(trim(name)) between 2 and 80),
  phone text not null default '' check (phone = '' or phone ~ '^\+?[0-9]{8,15}$'),
  notes text not null default '' check (length(notes) <= 300),
  active boolean not null default true,
  created_at timestamptz not null default now(),
  unique (company_id, id)
);
create unique index labs_name on labs (company_id, lower(name));

alter table optical_orders
  add column lab_id uuid,
  add column lab_sent_on date,
  add column lab_due_on date,
  add column lab_received_on date,
  add column lab_cost bigint check (lab_cost between 0 and 1000000000),
  add column lab_note text not null default '' check (length(lab_note) <= 300),
  add constraint optical_orders_lab_fk foreign key (company_id, lab_id) references labs (company_id, id),
  add constraint optical_orders_lab_dates check (
    (lab_sent_on is null or lab_id is not null)
    and (lab_received_on is null or lab_sent_on is not null)
    and (lab_due_on is null or lab_sent_on is null or lab_due_on >= lab_sent_on)
    and (lab_received_on is null or lab_received_on >= lab_sent_on));
create index optical_orders_at_lab on optical_orders (company_id, lab_due_on)
  where lab_sent_on is not null and lab_received_on is null;
"""


def upgrade() -> None:
    op.execute(SQL)
    op.execute("alter table labs enable row level security")
    op.execute("create policy tenant_isolation on labs using (company_id = app.current_company_id()) "
               "with check (company_id = app.current_company_id())")
    op.execute("grant select, insert, update on labs to app_rw")


def downgrade() -> None:
    op.execute("drop index if exists optical_orders_at_lab")
    op.execute("alter table optical_orders drop constraint optical_orders_lab_dates, drop constraint optical_orders_lab_fk, "
               "drop column lab_id, drop column lab_sent_on, drop column lab_due_on, drop column lab_received_on, "
               "drop column lab_cost, drop column lab_note")
    op.execute("drop table if exists labs")
