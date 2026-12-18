"""POS online: shifts, sales, sale lines, payments, receipt numbers, stock ledger + balances, QRIS image.

Revision ID: 0003
"""
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

SQL = r"""
-- ── Store QR (static QRIS) and other company pictures. Kept out of `companies` so the row stays small. ──
alter table companies add column qris_version integer not null default 0;
create table company_images (
  company_id uuid not null references companies(id) on delete cascade,
  kind text not null check (kind in ('qris')),
  content_type text not null check (content_type in ('image/jpeg', 'image/png', 'image/webp')),
  data bytea not null check (length(data) <= 307200),
  version integer not null,
  primary key (company_id, kind)
);

-- ── Shifts: one open shift per cashier per branch ──
create table shifts (
  id uuid primary key default gen_random_uuid(),
  company_id uuid not null references companies(id) on delete cascade,
  branch_id uuid not null,
  user_id uuid not null,
  opened_at timestamptz not null default now(),
  opening_cash bigint not null check (opening_cash between 0 and 1000000000),
  closed_at timestamptz,
  closed_by uuid,
  counted_cash bigint check (counted_cash between 0 and 1000000000),
  expected_cash bigint,
  close_note text not null default '' check (length(close_note) <= 300),
  unique (company_id, id),
  foreign key (company_id, branch_id) references branches (company_id, id),
  foreign key (company_id, user_id) references users (company_id, id),
  check ((closed_at is null) = (counted_cash is null))
);
create unique index shifts_one_open on shifts (company_id, branch_id, user_id) where closed_at is null;
create index shifts_branch_time on shifts (company_id, branch_id, opened_at desc);

-- ── Receipt numbers: BRANCH-YYYYMMDD-0001, per branch per WIB day ──
create table receipt_counters (
  company_id uuid not null,
  branch_id uuid not null,
  day date not null,
  last_no integer not null,
  primary key (branch_id, day),
  foreign key (company_id, branch_id) references branches (company_id, id) on delete cascade
);

create function next_receipt_number(p_branch uuid, p_at timestamptz) returns text
language plpgsql security invoker set search_path = public, pg_temp as $$
declare
  d date := (p_at at time zone 'Asia/Jakarta')::date;
  b_code text;
  n integer;
begin
  select code into b_code from branches where id = p_branch;  -- RLS: only this company's branches
  if b_code is null then
    raise exception 'unknown branch';
  end if;
  insert into receipt_counters as rc (company_id, branch_id, day, last_no)
  values (app.current_company_id(), p_branch, d, 1)
  on conflict (branch_id, day) do update set last_no = rc.last_no + 1
  returning last_no into n;
  return b_code || '-' || to_char(d, 'YYYYMMDD') || '-' || lpad(n::text, 4, '0');
end $$;

-- ── Sales. The id is made by the tablet, so sending the same sale twice is harmless. ──
create table sales (
  id uuid primary key,
  company_id uuid not null references companies(id) on delete cascade,
  branch_id uuid not null,
  shift_id uuid not null,
  cashier_id uuid not null,
  receipt_no text not null,
  status text not null default 'completed' check (status in ('completed', 'void')),
  sold_at timestamptz not null default now(),        -- tablet time for offline sales (phase 5)
  created_at timestamptz not null default now(),     -- when the server stored it
  subtotal bigint not null check (subtotal >= 0),    -- after line discounts
  order_discount bigint not null default 0 check (order_discount >= 0),
  tax bigint not null default 0 check (tax >= 0),
  total bigint not null check (total >= 0),
  paid bigint not null default 0 check (paid >= 0),
  change_given bigint not null default 0 check (change_given >= 0),
  balance bigint not null default 0 check (balance >= 0),  -- still owed (deposit sales, optical)
  tax_mode text not null,
  tax_rate numeric(5, 2) not null,
  tax_name text not null default '',
  note text not null default '' check (length(note) <= 300),
  offline boolean not null default false,
  price_mismatch boolean not null default false,
  void_reason text,
  voided_by uuid,
  voided_at timestamptz,
  unique (company_id, id),
  unique (branch_id, receipt_no),
  foreign key (company_id, branch_id) references branches (company_id, id),
  foreign key (company_id, shift_id) references shifts (company_id, id),
  foreign key (company_id, cashier_id) references users (company_id, id),
  check ((status = 'void') = (voided_at is not null)),
  check (status <> 'void' or length(trim(void_reason)) between 3 and 300)
);
create index sales_branch_time on sales (company_id, branch_id, sold_at desc);
create index sales_shift on sales (company_id, shift_id);

create table sale_lines (
  id uuid primary key default gen_random_uuid(),
  company_id uuid not null,
  sale_id uuid not null,
  line_no integer not null,
  product_id uuid not null,
  name text not null,           -- snapshot, so old receipts never change
  unit text not null,
  quantity numeric(14, 3) not null check (quantity > 0),
  unit_price bigint not null check (unit_price >= 0),
  discount bigint not null default 0 check (discount >= 0),
  total bigint not null check (total >= 0),
  unique (sale_id, line_no),
  foreign key (company_id, sale_id) references sales (company_id, id) on delete cascade,
  foreign key (company_id, product_id) references products (company_id, id)
);
create index sale_lines_product on sale_lines (company_id, product_id);

-- Each payment remembers the shift it was taken in (a deposit and its balance can be in different shifts).
create table payments (
  id uuid primary key default gen_random_uuid(),
  company_id uuid not null,
  sale_id uuid not null,
  shift_id uuid not null,
  method text not null check (method in ('cash', 'qris', 'transfer', 'card')),
  amount bigint not null check (amount > 0),
  tendered bigint check (tendered >= amount),
  reference text not null default '' check (length(reference) <= 60),
  created_at timestamptz not null default now(),
  created_by uuid not null,
  foreign key (company_id, sale_id) references sales (company_id, id) on delete cascade,
  foreign key (company_id, shift_id) references shifts (company_id, id),
  foreign key (company_id, created_by) references users (company_id, id)
);
create index payments_shift on payments (company_id, shift_id);
create index payments_sale on payments (company_id, sale_id);

-- ── Stock ledger. Append-only; a trigger keeps the balances. The app can only read balances. ──
create table stock_movements (
  id bigint generated always as identity primary key,
  company_id uuid not null,
  branch_id uuid not null,
  product_id uuid not null,
  quantity numeric(14, 3) not null check (quantity <> 0),   -- + in, - out
  kind text not null check (kind in ('sale', 'void', 'receive', 'transfer_in', 'transfer_out', 'waste', 'adjust')),
  ref_type text not null,
  ref_id uuid,
  note text not null default '',
  created_at timestamptz not null default now(),
  created_by uuid,
  foreign key (company_id, branch_id) references branches (company_id, id),
  foreign key (company_id, product_id) references products (company_id, id)
);
create index stock_movements_product on stock_movements (company_id, branch_id, product_id, id desc);
create index stock_movements_ref on stock_movements (company_id, ref_type, ref_id);

create table stock_balances (
  company_id uuid not null,
  branch_id uuid not null,
  product_id uuid not null,
  quantity numeric(14, 3) not null default 0,
  updated_at timestamptz not null default now(),
  primary key (branch_id, product_id),
  foreign key (company_id, branch_id) references branches (company_id, id),
  foreign key (company_id, product_id) references products (company_id, id)
);
create index stock_balances_company on stock_balances (company_id, branch_id);

create function stock_apply_movement() returns trigger
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  insert into stock_balances as b (company_id, branch_id, product_id, quantity, updated_at)
  values (new.company_id, new.branch_id, new.product_id, new.quantity, now())
  on conflict (branch_id, product_id) do update set quantity = b.quantity + excluded.quantity, updated_at = now();
  return new;
end $$;
revoke all on function stock_apply_movement() from public;
create trigger stock_movements_apply after insert on stock_movements
  for each row execute function stock_apply_movement();

create function stock_movements_immutable() returns trigger language plpgsql as $$
begin
  raise exception 'stock_movements is append-only';
end $$;
create trigger stock_movements_no_change before update or delete on stock_movements
  for each row execute function stock_movements_immutable();
"""

TENANT = ("company_images", "shifts", "receipt_counters", "sales", "sale_lines", "payments",
          "stock_movements", "stock_balances")


def upgrade() -> None:
    op.execute(SQL)
    for t in TENANT:
        op.execute(f"alter table {t} enable row level security")
        op.execute(f"create policy tenant_isolation on {t} using (company_id = app.current_company_id()) "
                   f"with check (company_id = app.current_company_id())")
    op.execute("grant select, insert, update, delete on company_images to app_rw")
    op.execute("grant select, insert, update on shifts, receipt_counters, sales to app_rw")
    op.execute("grant select, insert on sale_lines, payments, stock_movements to app_rw")
    op.execute("grant select on stock_balances to app_rw")  # only the ledger trigger writes balances
    op.execute("grant execute on function next_receipt_number(uuid, timestamptz) to app_rw")


def downgrade() -> None:
    op.execute("drop table if exists stock_balances, stock_movements, payments, sale_lines, sales, receipt_counters, "
               "shifts, company_images cascade")
    op.execute("drop function if exists stock_apply_movement(), stock_movements_immutable(), "
               "next_receipt_number(uuid, timestamptz)")
    op.execute("alter table companies drop column if exists qris_version")
