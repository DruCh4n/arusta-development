"""Purchase orders to suppliers. Goods received against an order are ordinary 'receive' stock documents
that point to it, so stock only goes up when goods arrive.

Revision ID: 0017
"""
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None

SQL = r"""
create table purchase_orders (
  id uuid primary key default gen_random_uuid(),
  company_id uuid not null references companies(id) on delete cascade,
  number text not null,
  branch_id uuid not null,
  supplier text not null check (length(trim(supplier)) between 2 and 80),
  supplier_phone text not null default '' check (length(supplier_phone) <= 20),
  expected_on date,
  note text not null default '' check (length(note) <= 300),
  status text not null default 'draft' check (status in ('draft', 'sent', 'partial', 'received', 'closed', 'cancelled')),
  sent_at timestamptz,
  closed_at timestamptz,
  created_at timestamptz not null default now(),
  created_by uuid not null,
  unique (company_id, id),
  unique (company_id, number),
  foreign key (company_id, branch_id) references branches (company_id, id),
  foreign key (company_id, created_by) references users (company_id, id)
);
create index purchase_orders_open on purchase_orders (company_id, status, expected_on);

create table purchase_order_lines (
  id uuid primary key default gen_random_uuid(),
  company_id uuid not null,
  order_id uuid not null,
  line_no integer not null,
  product_id uuid not null,
  quantity numeric(14, 3) not null check (quantity > 0),
  unit_cost bigint check (unit_cost between 0 and 1000000000),   -- expected buying price per unit
  unique (order_id, line_no),
  unique (order_id, product_id),
  foreign key (company_id, order_id) references purchase_orders (company_id, id) on delete cascade,
  foreign key (company_id, product_id) references products (company_id, id)
);

alter table stock_documents add column purchase_order_id uuid,
  add foreign key (company_id, purchase_order_id) references purchase_orders (company_id, id),
  add check (purchase_order_id is null or kind = 'receive');
create index stock_documents_po on stock_documents (purchase_order_id) where purchase_order_id is not null;

-- the next number: PO-<branch>-<yyyymmdd>-<nn>, same counters as stock documents
create or replace function next_po_number(p_branch uuid, p_at timestamptz) returns text
language plpgsql security invoker set search_path = public, pg_temp as $$
declare
  d date := (p_at at time zone 'Asia/Jakarta')::date;
  pre text;
  n integer;
begin
  select 'PO-' || code into pre from branches where id = p_branch;
  if pre is null then raise exception 'unknown branch'; end if;
  insert into doc_counters as c (company_id, prefix, day, last_no) values (app.current_company_id(), pre, d, 1)
  on conflict (company_id, prefix, day) do update set last_no = c.last_no + 1
  returning last_no into n;
  return pre || '-' || to_char(d, 'YYYYMMDD') || '-' || lpad(n::text, 2, '0');
end $$;
"""


def upgrade() -> None:
    op.execute(SQL)
    for t in ("purchase_orders", "purchase_order_lines"):
        op.execute(f"alter table {t} enable row level security")
        op.execute(f"create policy tenant_isolation on {t} using (company_id = app.current_company_id()) "
                   f"with check (company_id = app.current_company_id())")
    op.execute("grant select, insert, update on purchase_orders to app_rw")
    op.execute("grant select, insert, delete on purchase_order_lines to app_rw")
    op.execute("revoke all on function next_po_number(uuid, timestamptz) from public")
    op.execute("grant execute on function next_po_number(uuid, timestamptz) to app_rw")


def downgrade() -> None:
    op.execute("alter table stock_documents drop column if exists purchase_order_id")
    op.execute("drop table if exists purchase_order_lines, purchase_orders")
    op.execute("drop function if exists next_po_number(uuid, timestamptz)")
