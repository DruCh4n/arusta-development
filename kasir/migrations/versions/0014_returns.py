"""Returns / refunds: part or all of a completed sale, with a reason. Insert-only.

Revision ID: 0014
"""
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

SQL = r"""
alter table stock_movements drop constraint stock_movements_kind_check;
alter table stock_movements add constraint stock_movements_kind_check
  check (kind in ('sale', 'void', 'receive', 'transfer_in', 'transfer_out', 'waste', 'adjust', 'remake', 'return'));

create table sale_returns (
  id uuid primary key default gen_random_uuid(),
  company_id uuid not null references companies(id) on delete cascade,
  sale_id uuid not null,
  branch_id uuid not null,
  shift_id uuid,                         -- the shift whose drawer paid a cash refund
  reason text not null check (length(trim(reason)) between 3 and 300),
  method text not null check (method in ('cash', 'qris', 'transfer', 'card')),
  reference text not null default '' check (length(reference) <= 60),
  amount bigint not null check (amount >= 0),
  commission bigint not null default 0 check (commission >= 0),
  restock boolean not null,
  created_at timestamptz not null default now(),
  created_by uuid not null,
  unique (company_id, id),
  foreign key (company_id, sale_id) references sales (company_id, id),
  foreign key (company_id, branch_id) references branches (company_id, id),
  foreign key (company_id, shift_id) references shifts (company_id, id),
  foreign key (company_id, created_by) references users (company_id, id),
  check (method <> 'cash' or shift_id is not null)
);
create index sale_returns_sale on sale_returns (company_id, sale_id);
create index sale_returns_time on sale_returns (company_id, created_at);
create index sale_returns_shift on sale_returns (shift_id) where shift_id is not null;

create table sale_return_lines (
  id uuid primary key default gen_random_uuid(),
  company_id uuid not null,
  return_id uuid not null,
  sale_line_id uuid not null,
  product_id uuid not null,
  name text not null,
  quantity numeric(14, 3) not null check (quantity > 0),
  amount bigint not null check (amount >= 0),
  commission bigint not null default 0 check (commission >= 0),
  foreign key (company_id, return_id) references sale_returns (company_id, id) on delete cascade,
  foreign key (company_id, product_id) references products (company_id, id)
);
create index sale_return_lines_return on sale_return_lines (return_id);
create index sale_return_lines_line on sale_return_lines (sale_line_id);
"""


def upgrade() -> None:
    op.execute(SQL)
    for t in ("sale_returns", "sale_return_lines"):
        op.execute(f"alter table {t} enable row level security")
        op.execute(f"create policy tenant_isolation on {t} using (company_id = app.current_company_id()) "
                   f"with check (company_id = app.current_company_id())")
        op.execute(f"grant select, insert on {t} to app_rw")


def downgrade() -> None:
    op.execute("drop table if exists sale_return_lines, sale_returns")
    # stock_movements is append-only, so return rows stay and the wider kind check is kept.
