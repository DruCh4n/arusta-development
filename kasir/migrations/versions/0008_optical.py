"""Optical store module: customers, append-only prescriptions, glasses orders (a deposit sale + a status flow).

Revision ID: 0008
"""
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

SQL = r"""
create table customers (
  id uuid primary key default gen_random_uuid(),
  company_id uuid not null references companies(id) on delete cascade,
  name text not null check (length(trim(name)) between 2 and 120),
  phone text not null check (phone ~ '^\+?[0-9]{8,15}$'),
  birth_date date check (birth_date between date '1900-01-01' and current_date),
  notes text not null default '' check (length(notes) <= 500),
  created_at timestamptz not null default now(),
  created_by uuid,
  updated_at timestamptz not null default now(),
  unique (company_id, id),
  unique (company_id, phone),
  foreign key (company_id, created_by) references users (company_id, id)
);
create index customers_name on customers (company_id, lower(name));

-- Lens powers come in 0.25 steps. AXIS is needed when there is a CYL. Never edited: a new exam is a new row.
create table prescriptions (
  id uuid primary key default gen_random_uuid(),
  company_id uuid not null,
  customer_id uuid not null,
  od_sph numeric(5, 2) check (od_sph between -30 and 30 and od_sph * 4 = trunc(od_sph * 4)),
  od_cyl numeric(5, 2) check (od_cyl between -10 and 10 and od_cyl * 4 = trunc(od_cyl * 4)),
  od_axis smallint check (od_axis between 0 and 180),
  od_add numeric(4, 2) check (od_add between 0 and 4 and od_add * 4 = trunc(od_add * 4)),
  os_sph numeric(5, 2) check (os_sph between -30 and 30 and os_sph * 4 = trunc(os_sph * 4)),
  os_cyl numeric(5, 2) check (os_cyl between -10 and 10 and os_cyl * 4 = trunc(os_cyl * 4)),
  os_axis smallint check (os_axis between 0 and 180),
  os_add numeric(4, 2) check (os_add between 0 and 4 and os_add * 4 = trunc(os_add * 4)),
  pd numeric(4, 1) check (pd between 40 and 85 and pd * 2 = trunc(pd * 2)),
  source text not null check (source in ('exam', 'external')),
  examiner text not null default '' check (length(examiner) <= 80),
  notes text not null default '' check (length(notes) <= 500),
  created_at timestamptz not null default now(),
  created_by uuid not null,
  unique (company_id, id),
  unique (company_id, customer_id, id),
  foreign key (company_id, customer_id) references customers (company_id, id) on delete cascade,
  foreign key (company_id, created_by) references users (company_id, id),
  check (coalesce(od_cyl, 0) = 0 or od_axis is not null),
  check (coalesce(os_cyl, 0) = 0 or os_axis is not null),
  check (source <> 'exam' or length(trim(examiner)) >= 2)
);
create index prescriptions_customer on prescriptions (company_id, customer_id, created_at desc);

create function prescriptions_immutable() returns trigger language plpgsql as $$
begin
  if tg_op = 'DELETE' and app.is_table_owner() then
    return old;  -- only the cascade when a whole company is removed
  end if;
  raise exception 'prescriptions are append-only: write a new one';
end $$;
create trigger prescriptions_no_change before update or delete on prescriptions
  for each row execute function prescriptions_immutable();

-- A glasses order is a sale with a deposit (sales.balance = what is still owed) plus a workshop status.
create table optical_orders (
  id uuid primary key default gen_random_uuid(),
  company_id uuid not null references companies(id) on delete cascade,
  branch_id uuid not null,
  customer_id uuid not null,
  prescription_id uuid,
  sale_id uuid not null unique,
  status text not null default 'ordered'
    check (status in ('ordered', 'in_progress', 'ready', 'picked_up', 'cancelled')),
  promised_date date,
  notes text not null default '' check (length(notes) <= 500),
  created_at timestamptz not null default now(),
  created_by uuid not null,
  updated_at timestamptz not null default now(),
  ready_at timestamptz,
  picked_up_at timestamptz,
  cancelled_at timestamptz,
  cancel_reason text,
  unique (company_id, id),
  foreign key (company_id, branch_id) references branches (company_id, id),
  foreign key (company_id, customer_id) references customers (company_id, id),
  foreign key (company_id, customer_id, prescription_id) references prescriptions (company_id, customer_id, id),
  foreign key (company_id, sale_id) references sales (company_id, id),
  foreign key (company_id, created_by) references users (company_id, id),
  check ((status = 'cancelled') = (cancelled_at is not null)),
  check (status <> 'cancelled' or length(trim(cancel_reason)) between 3 and 300),
  check (status <> 'picked_up' or picked_up_at is not null)
);
create index optical_orders_board on optical_orders (company_id, status, promised_date);
create index optical_orders_customer on optical_orders (company_id, customer_id, created_at desc);

-- Status only moves forward (steps may be skipped); picked up and cancelled are final.
create function optical_orders_guard() returns trigger language plpgsql as $$
declare
  rank_old int := array_position(array['ordered', 'in_progress', 'ready', 'picked_up'], old.status);
  rank_new int := array_position(array['ordered', 'in_progress', 'ready', 'picked_up'], new.status);
begin
  if new.company_id <> old.company_id or new.sale_id <> old.sale_id or new.branch_id <> old.branch_id
     or new.customer_id <> old.customer_id or new.created_by <> old.created_by then
    raise exception 'order owner fields cannot change';
  end if;
  if new.status <> old.status then
    if old.status in ('picked_up', 'cancelled') then
      raise exception 'order is closed';
    end if;
    if new.status <> 'cancelled' and rank_new < rank_old then
      raise exception 'order status only moves forward';
    end if;
  end if;
  new.updated_at := now();
  return new;
end $$;
create trigger optical_orders_guard before update on optical_orders
  for each row execute function optical_orders_guard();
"""

TENANT = ("customers", "prescriptions", "optical_orders")


def upgrade() -> None:
    op.execute(SQL)
    for t in TENANT:
        op.execute(f"alter table {t} enable row level security")
        op.execute(f"create policy tenant_isolation on {t} using (company_id = app.current_company_id()) "
                   f"with check (company_id = app.current_company_id())")
    op.execute("grant select, insert, update on customers, optical_orders to app_rw")
    op.execute("grant select, insert on prescriptions to app_rw")


def downgrade() -> None:
    op.execute("drop table if exists optical_orders, prescriptions, customers cascade")
    op.execute("drop function if exists optical_orders_guard(), prescriptions_immutable()")
