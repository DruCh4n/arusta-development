"""WhatsApp reminders for optical customers: yearly eye check and contact-lens rebuy.

Revision ID: 0012
"""
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

SQL = r"""
alter table products add column repurchase_days int check (repurchase_days between 1 and 365);
alter table customers add column reminders_off boolean not null default false;

-- One row per reminder handled (sent on WhatsApp or skipped). basis_on is the exam / purchase date the reminder
-- was about, so the same reminder never comes back; a new exam or purchase starts a new one.
create table customer_reminders (
  id uuid primary key default gen_random_uuid(),
  company_id uuid not null references companies(id) on delete cascade,
  customer_id uuid not null,
  kind text not null check (kind in ('eye_check', 'contact_lens')),
  product_id uuid,
  basis_on date not null,
  due_on date not null,
  action text not null check (action in ('sent', 'skipped')),
  created_at timestamptz not null default now(),
  created_by uuid not null,
  foreign key (company_id, customer_id) references customers (company_id, id),
  foreign key (company_id, product_id) references products (company_id, id),
  foreign key (company_id, created_by) references users (company_id, id),
  check ((kind = 'contact_lens') = (product_id is not null))
);
create unique index customer_reminders_once on customer_reminders
  (company_id, customer_id, kind, coalesce(product_id, '00000000-0000-0000-0000-000000000000'::uuid), basis_on);
create index customer_reminders_recent on customer_reminders (company_id, created_at desc);
"""


def upgrade() -> None:
    op.execute(SQL)
    op.execute("alter table customer_reminders enable row level security")
    op.execute("create policy tenant_isolation on customer_reminders using (company_id = app.current_company_id()) "
               "with check (company_id = app.current_company_id())")
    op.execute("grant select, insert on customer_reminders to app_rw")


def downgrade() -> None:
    op.execute("drop table if exists customer_reminders")
    op.execute("alter table customers drop column reminders_off")
    op.execute("alter table products drop column repurchase_days")
