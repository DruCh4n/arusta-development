"""Stock documents: receive, transfer, waste, count (opname). Posting writes ledger movements.

Documents are immutable once posted (the app can only insert); a mistake is fixed with a new document.

Revision ID: 0004
"""
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

SQL = r"""
create table stock_documents (
  id uuid primary key default gen_random_uuid(),
  company_id uuid not null references companies(id) on delete cascade,
  kind text not null check (kind in ('receive', 'transfer', 'waste', 'count')),
  number text not null,
  branch_id uuid not null,              -- where stock comes in (receive), goes out (transfer, waste) or is counted
  to_branch_id uuid,                    -- transfer destination
  supplier text not null default '' check (length(supplier) <= 80),
  reason text not null default '' check (length(reason) <= 200),
  note text not null default '' check (length(note) <= 300),
  created_at timestamptz not null default now(),
  created_by uuid not null,
  unique (company_id, id),
  unique (company_id, number),
  foreign key (company_id, branch_id) references branches (company_id, id),
  foreign key (company_id, to_branch_id) references branches (company_id, id),
  foreign key (company_id, created_by) references users (company_id, id),
  check ((kind = 'transfer') = (to_branch_id is not null)),
  check (to_branch_id is null or to_branch_id <> branch_id),
  check (kind <> 'waste' or length(trim(reason)) >= 3)
);
create index stock_documents_time on stock_documents (company_id, created_at desc);

create table stock_document_lines (
  id uuid primary key default gen_random_uuid(),
  company_id uuid not null,
  document_id uuid not null,
  line_no integer not null,
  product_id uuid not null,
  quantity numeric(14, 3),              -- receive / transfer / waste: amount moved (> 0)
  unit_cost bigint check (unit_cost between 0 and 1000000000),   -- receive: optional buying price per unit
  system_qty numeric(14, 3),            -- count: what the ledger said when posted
  counted_qty numeric(14, 3) check (counted_qty >= 0),           -- count: what was on the shelf
  unique (document_id, line_no),
  unique (document_id, product_id),
  foreign key (company_id, document_id) references stock_documents (company_id, id) on delete cascade,
  foreign key (company_id, product_id) references products (company_id, id),
  check ((quantity is not null and quantity > 0) or (counted_qty is not null and system_qty is not null))
);

create table doc_counters (
  company_id uuid not null references companies(id) on delete cascade,
  prefix text not null,
  day date not null,
  last_no integer not null,
  primary key (company_id, prefix, day)
);

-- RCV/TRF/WST/OPN-BRANCH-YYYYMMDD-01
create function next_doc_number(p_kind text, p_branch uuid, p_at timestamptz) returns text
language plpgsql security invoker set search_path = public, pg_temp as $$
declare
  d date := (p_at at time zone 'Asia/Jakarta')::date;
  pre text := case p_kind when 'receive' then 'RCV' when 'transfer' then 'TRF' when 'waste' then 'WST' when 'count' then 'OPN' end;
  b_code text;
  n integer;
begin
  select code into b_code from branches where id = p_branch;
  if b_code is null or pre is null then
    raise exception 'unknown branch or kind';
  end if;
  pre := pre || '-' || b_code;
  insert into doc_counters as c (company_id, prefix, day, last_no) values (app.current_company_id(), pre, d, 1)
  on conflict (company_id, prefix, day) do update set last_no = c.last_no + 1
  returning last_no into n;
  return pre || '-' || to_char(d, 'YYYYMMDD') || '-' || lpad(n::text, 2, '0');
end $$;
"""

TENANT = ("stock_documents", "stock_document_lines", "doc_counters")


def upgrade() -> None:
    op.execute(SQL)
    for t in TENANT:
        op.execute(f"alter table {t} enable row level security")
        op.execute(f"create policy tenant_isolation on {t} using (company_id = app.current_company_id()) "
                   f"with check (company_id = app.current_company_id())")
    op.execute("grant select, insert on stock_documents, stock_document_lines to app_rw")
    op.execute("grant select, insert, update on doc_counters to app_rw")
    op.execute("grant execute on function next_doc_number(text, uuid, timestamptz) to app_rw")


def downgrade() -> None:
    op.execute("drop table if exists stock_document_lines, stock_documents, doc_counters cascade")
    op.execute("drop function if exists next_doc_number(text, uuid, timestamptz)")
