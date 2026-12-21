"""Remake / warranty jobs on a glasses order: no new sale, a reason, own lab dates, stock still comes off.

Revision ID: 0011
"""
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

SQL = r"""
alter table stock_movements drop constraint stock_movements_kind_check;
alter table stock_movements add constraint stock_movements_kind_check
  check (kind in ('sale', 'void', 'receive', 'transfer_in', 'transfer_out', 'waste', 'adjust', 'remake'));

create table optical_remakes (
  id uuid primary key default gen_random_uuid(),
  company_id uuid not null references companies(id) on delete cascade,
  order_id uuid not null,
  branch_id uuid not null,
  kind text not null check (kind in ('remake', 'warranty')),
  reason text not null check (length(trim(reason)) between 3 and 300),
  status text not null default 'open' check (status in ('open', 'ready', 'done')),
  lab_id uuid,
  lab_sent_on date,
  lab_due_on date,
  lab_received_on date,
  lab_cost bigint check (lab_cost between 0 and 1000000000),
  lab_note text not null default '' check (length(lab_note) <= 300),
  created_at timestamptz not null default now(),
  created_by uuid not null,
  updated_at timestamptz not null default now(),
  ready_at timestamptz,
  done_at timestamptz,
  unique (company_id, id),
  foreign key (company_id, order_id) references optical_orders (company_id, id),
  foreign key (company_id, branch_id) references branches (company_id, id),
  foreign key (company_id, lab_id) references labs (company_id, id),
  foreign key (company_id, created_by) references users (company_id, id),
  check (status <> 'done' or done_at is not null),
  check ((lab_sent_on is null or lab_id is not null)
    and (lab_received_on is null or lab_sent_on is not null)
    and (lab_due_on is null or lab_sent_on is null or lab_due_on >= lab_sent_on)
    and (lab_received_on is null or lab_received_on >= lab_sent_on))
);
create index optical_remakes_order on optical_remakes (company_id, order_id, created_at);
create index optical_remakes_open on optical_remakes (company_id, status) where status <> 'done';

-- What the remake used (a snapshot of the name). Written once with the remake, never changed.
create table optical_remake_lines (
  id uuid primary key default gen_random_uuid(),
  company_id uuid not null references companies(id) on delete cascade,
  remake_id uuid not null,
  product_id uuid not null,
  name text not null,
  quantity numeric(12,3) not null check (quantity > 0 and quantity <= 99),
  foreign key (company_id, remake_id) references optical_remakes (company_id, id) on delete cascade,
  foreign key (company_id, product_id) references products (company_id, id)
);
create index optical_remake_lines_remake on optical_remake_lines (remake_id);

-- Status only moves forward; done is final; who / which order / which branch never change.
create function optical_remakes_guard() returns trigger language plpgsql as $$
declare
  rank_old int := array_position(array['open', 'ready', 'done'], old.status);
  rank_new int := array_position(array['open', 'ready', 'done'], new.status);
begin
  if new.company_id <> old.company_id or new.order_id <> old.order_id or new.branch_id <> old.branch_id
     or new.created_by <> old.created_by or new.kind <> old.kind or new.reason <> old.reason then
    raise exception 'remake owner fields cannot change';
  end if;
  if new.status <> old.status then
    if old.status = 'done' then
      raise exception 'remake is closed';
    end if;
    if rank_new < rank_old then
      raise exception 'remake status only moves forward';
    end if;
  end if;
  new.updated_at := now();
  return new;
end $$;
create trigger optical_remakes_guard before update on optical_remakes
  for each row execute function optical_remakes_guard();
"""


def upgrade() -> None:
    op.execute(SQL)
    for t in ("optical_remakes", "optical_remake_lines"):
        op.execute(f"alter table {t} enable row level security")
        op.execute(f"create policy tenant_isolation on {t} using (company_id = app.current_company_id()) "
                   f"with check (company_id = app.current_company_id())")
    op.execute("grant select, insert, update on optical_remakes to app_rw")
    op.execute("grant select, insert on optical_remake_lines to app_rw")


def downgrade() -> None:
    op.execute("drop table if exists optical_remake_lines, optical_remakes cascade")
    op.execute("drop function if exists optical_remakes_guard()")
    # stock_movements is append-only, so remake rows stay and the wider kind check is kept.
