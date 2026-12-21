"""Cash in / cash out during a shift (money into or out of the drawer without a sale). Insert-only.

Revision ID: 0015
"""
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

SQL = r"""
alter table companies add column cash_out_limit bigint not null default 500000
  check (cash_out_limit between 0 and 1000000000);

create table cash_moves (
  id uuid primary key default gen_random_uuid(),
  company_id uuid not null references companies(id) on delete cascade,
  shift_id uuid not null,
  kind text not null check (kind in ('in', 'out')),
  amount bigint not null check (amount between 1 and 1000000000),
  reason text not null check (length(trim(reason)) between 3 and 300),
  created_at timestamptz not null default now(),
  created_by uuid not null,
  foreign key (company_id, shift_id) references shifts (company_id, id),
  foreign key (company_id, created_by) references users (company_id, id)
);
create index cash_moves_shift on cash_moves (company_id, shift_id);
alter table cash_moves enable row level security;
create policy tenant_isolation on cash_moves using (company_id = app.current_company_id())
  with check (company_id = app.current_company_id());
grant select, insert on cash_moves to app_rw;
"""


def upgrade() -> None:
    op.execute(SQL)


def downgrade() -> None:
    op.execute("drop table if exists cash_moves; alter table companies drop column if exists cash_out_limit")
