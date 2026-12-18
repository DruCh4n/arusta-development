"""Billing: plans, subscription dates on companies, invoices, bank details, platform-admin functions.

There is no payment gateway. The owner makes an invoice and says "I have paid"; the platform admin confirms it.
Only SECURITY DEFINER functions that check a live platform-admin session can change billing fields, mark a
company exempt, suspend it, confirm a payment, or edit plans and bank details. The app login cannot,
even with a bug in the app: triggers keep those columns fixed for it.

Revision ID: 0007
"""
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

SQL = r"""
-- ── Plans (not a tenant table: the same for everyone). Prices are placeholders the admin can edit. ──
create table plans (
  code text primary key check (code ~ '^[a-z]{2,20}$'),
  name text not null,
  price_month bigint not null check (price_month >= 0),
  max_branches integer not null check (max_branches between 1 and 1000),
  max_users integer not null check (max_users between 1 and 10000),
  sort integer not null default 0
);
insert into plans (code, name, price_month, max_branches, max_users, sort) values
  ('basic', 'Basic', 99000, 1, 5, 1),
  ('pro', 'Pro', 249000, 3, 20, 2),
  ('business', 'Business', 499000, 10, 80, 3);
grant select on plans to app_rw;

-- ── Bank details shown on invoices. One row; the admin fills it in (starts empty, never real data here). ──
create table platform_settings (
  id boolean primary key default true check (id),
  bank_name text not null default '' check (length(bank_name) <= 60),
  account_no text not null default '' check (length(account_no) <= 40),
  account_holder text not null default '' check (length(account_holder) <= 80),
  note text not null default '' check (length(note) <= 300),
  updated_at timestamptz not null default now()
);
insert into platform_settings default values;
grant select on platform_settings to app_rw;

-- ── Subscription on the company. A new company gets a 14-day trial with the Pro limits. ──
alter table companies
  add column plan_code text not null default 'pro' references plans(code),
  add column trial_ends_at timestamptz not null default (now() + interval '14 days'),
  add column paid_until timestamptz,
  add column suspended_at timestamptz;

create function app.is_table_owner() returns boolean language sql stable as $$
  select current_user::text = (select pg_get_userbyid(relowner)::text from pg_class where oid = 'public.companies'::regclass)
      or coalesce((select rolsuper from pg_roles where rolname = current_user), false)
$$;

-- The app login may create a company (always as a fresh trial) and change its settings, never its billing.
create function companies_billing_guard() returns trigger language plpgsql as $$
begin
  if app.is_table_owner() then return new; end if;
  if tg_op = 'INSERT' then
    new.plan_code := 'pro'; new.trial_ends_at := now() + interval '14 days'; new.paid_until := null;
    new.billing_exempt := false; new.status := 'active'; new.suspended_at := null;
  else
    new.plan_code := old.plan_code; new.trial_ends_at := old.trial_ends_at; new.paid_until := old.paid_until;
    new.billing_exempt := old.billing_exempt; new.status := old.status; new.suspended_at := old.suspended_at;
    new.code := old.code;
  end if;
  return new;
end $$;
create trigger companies_billing_guard before insert or update on companies
  for each row execute function companies_billing_guard();

-- ── Invoices (tenant table). Amount and number are set by the database, never by the app. ──
create table invoices (
  id uuid primary key default gen_random_uuid(),
  company_id uuid not null references companies(id) on delete cascade,
  number text not null,
  plan_code text not null references plans(code),
  months integer not null check (months in (1, 3, 12)),
  amount bigint not null check (amount >= 0),
  status text not null default 'open' check (status in ('open', 'claimed', 'paid', 'cancelled')),
  created_at timestamptz not null default now(),
  created_by uuid,
  claimed_at timestamptz,
  claimed_by uuid,
  claim_reference text not null default '' check (length(claim_reference) <= 80),
  paid_at timestamptz,
  confirmed_by_admin uuid,
  period_start timestamptz,
  period_end timestamptz,
  cancelled_at timestamptz,
  unique (company_id, number),
  unique (company_id, id),
  foreign key (company_id, created_by) references users (company_id, id),
  foreign key (company_id, claimed_by) references users (company_id, id),
  check ((status = 'paid') = (paid_at is not null))
);
create index invoices_status on invoices (status, created_at desc);
alter table invoices enable row level security;
create policy tenant_isolation on invoices using (company_id = app.current_company_id())
  with check (company_id = app.current_company_id());
grant select, insert, update on invoices to app_rw;

-- 12 months cost 10 (two months free).
create function app.invoice_factor(p_months integer) returns integer language sql immutable as $$
  select case p_months when 12 then 10 else p_months end
$$;

-- Runs as the caller (not SECURITY DEFINER), so it can tell the app login from the platform-admin functions.
create function invoices_guard() returns trigger language plpgsql set search_path = public, pg_temp as $$
declare n integer; c text;
begin
  if tg_op = 'INSERT' then
    perform pg_advisory_xact_lock(hashtext('invoice:' || new.company_id::text));
    select count(*) + 1 into n from invoices where company_id = new.company_id;
    select upper(code::text) into c from companies where id = new.company_id;
    new.number := 'INV-' || c || '-' || lpad(n::text, 4, '0');
    new.amount := (select price_month from plans where code = new.plan_code) * app.invoice_factor(new.months);
    new.status := 'open'; new.created_at := now();
    new.claimed_at := null; new.claimed_by := null; new.paid_at := null; new.confirmed_by_admin := null;
    new.period_start := null; new.period_end := null; new.cancelled_at := null;
    return new;
  end if;
  -- updates: the owner may only claim an open invoice, or cancel an open/claimed one
  if new.company_id <> old.company_id or new.number <> old.number or new.plan_code <> old.plan_code
     or new.months <> old.months or new.amount <> old.amount or new.created_at <> old.created_at then
    raise exception 'invoice fields are fixed' using errcode = '42501';
  end if;
  if app.is_table_owner() then return new; end if;  -- inside the platform-admin functions
  if not ((old.status = 'open' and new.status in ('claimed', 'cancelled'))
       or (old.status = 'claimed' and new.status = 'cancelled')
       or (old.status = new.status and old.status in ('open', 'claimed'))) then
    raise exception 'invoice status change not allowed' using errcode = '42501';
  end if;
  if new.paid_at is not null or new.confirmed_by_admin is not null or new.period_start is not null
     or new.period_end is not null then
    raise exception 'only the platform admin confirms payments' using errcode = '42501';
  end if;
  return new;
end $$;
create trigger invoices_guard before insert or update on invoices for each row execute function invoices_guard();
create function invoices_no_delete() returns trigger language plpgsql as $$
begin raise exception 'invoices are never deleted' using errcode = '42501'; end $$;
create trigger invoices_no_delete before delete on invoices for each row execute function invoices_no_delete();

-- ── Platform-admin functions. Each one checks for a live platform-admin session first. ──
create function app.admin_of(p_token_hash text) returns uuid
language plpgsql stable security definer set search_path = public, pg_temp as $$
declare v uuid;
begin
  select admin_id into v from sessions where token_hash = p_token_hash and admin_id is not null
    and revoked_at is null and expires_at > now();
  if v is null then raise exception 'not a platform admin' using errcode = '42501'; end if;
  return v;
end $$;

drop function platform_list_companies(text);
create function platform_list_companies(p_token_hash text)
returns table (id uuid, name text, code text, status text, business_type text, billing_exempt boolean,
               created_at timestamptz, branches bigint, users bigint, plan_code text, trial_ends_at timestamptz,
               paid_until timestamptz, sales_today bigint, sales_30d bigint, last_sale_at timestamptz, claims bigint)
language plpgsql stable security definer set search_path = public, pg_temp as $$
declare day0 timestamptz := date_trunc('day', now() at time zone 'Asia/Jakarta') at time zone 'Asia/Jakarta';
begin
  perform app.admin_of(p_token_hash);
  return query
  with s as (
    select sa.company_id,
      coalesce(sum(sa.total) filter (where sa.sold_at >= day0), 0)::bigint as today,
      coalesce(sum(sa.total), 0)::bigint as d30
    from sales sa where sa.status = 'completed' and sa.sold_at >= day0 - interval '29 days' group by sa.company_id),
  l as (select sa.company_id, max(sa.sold_at) as last_at from sales sa where sa.status = 'completed' group by sa.company_id),
  b as (select br.company_id, count(*) as n from branches br where br.active group by br.company_id),
  u as (select us.company_id, count(*) as n from users us where us.active group by us.company_id),
  i as (select inv.company_id, count(*) as n from invoices inv where inv.status = 'claimed' group by inv.company_id)
  select c.id, c.name, c.code::text, c.status, c.business_type, c.billing_exempt, c.created_at,
    coalesce(b.n, 0), coalesce(u.n, 0), c.plan_code, c.trial_ends_at, c.paid_until,
    coalesce(s.today, 0), coalesce(s.d30, 0), l.last_at, coalesce(i.n, 0)
  from companies c left join s on s.company_id = c.id left join l on l.company_id = c.id
    left join b on b.company_id = c.id left join u on u.company_id = c.id left join i on i.company_id = c.id
  order by c.created_at desc;
end $$;

create function platform_list_invoices(p_token_hash text, p_company_id uuid default null)
returns table (id uuid, company_id uuid, company_name text, company_code text, number text, plan_code text,
               months integer, amount bigint, status text, created_at timestamptz, claimed_at timestamptz,
               claim_reference text, paid_at timestamptz, period_start timestamptz, period_end timestamptz)
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  perform app.admin_of(p_token_hash);
  return query select v.id, v.company_id, c.name, c.code::text, v.number, v.plan_code, v.months, v.amount, v.status,
    v.created_at, v.claimed_at, v.claim_reference, v.paid_at, v.period_start, v.period_end
  from invoices v join companies c on c.id = v.company_id
  where p_company_id is null or v.company_id = p_company_id
  order by (v.status = 'claimed') desc, v.created_at desc limit 300;
end $$;

-- Confirm a payment: the subscription runs on from the later of now and the current end date.
create function platform_confirm_invoice(p_token_hash text, p_invoice_id uuid)
returns timestamptz language plpgsql security definer set search_path = public, pg_temp as $$
declare a uuid := app.admin_of(p_token_hash); v invoices; c companies; s timestamptz; e timestamptz;
begin
  select * into v from invoices where id = p_invoice_id for update;
  if not found or v.status not in ('open', 'claimed') then
    raise exception 'invoice cannot be confirmed' using errcode = '22023';
  end if;
  select * into c from companies where id = v.company_id for update;
  s := greatest(now(), coalesce(c.paid_until, c.trial_ends_at));
  e := s + make_interval(months => v.months);
  update invoices set status = 'paid', paid_at = now(), confirmed_by_admin = a, period_start = s, period_end = e
    where id = v.id;
  update companies set paid_until = e, plan_code = v.plan_code where id = c.id;
  return e;
end $$;

-- A claim that did not arrive goes back to "open" so the owner can try again.
create function platform_reject_claim(p_token_hash text, p_invoice_id uuid) returns boolean
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  perform app.admin_of(p_token_hash);
  update invoices set status = 'open', claimed_at = null, claimed_by = null
    where id = p_invoice_id and status = 'claimed';
  return found;
end $$;

create function platform_update_company(p_token_hash text, p_company_id uuid, p_plan_code text,
                                        p_exempt boolean, p_suspended boolean) returns boolean
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  perform app.admin_of(p_token_hash);
  update companies set plan_code = p_plan_code, billing_exempt = p_exempt,
    status = case when p_suspended then 'suspended' else 'active' end,
    suspended_at = case when p_suspended then coalesce(suspended_at, now()) else null end
  where id = p_company_id;
  return found;
end $$;

create function platform_update_plan(p_token_hash text, p_code text, p_name text, p_price bigint,
                                     p_branches integer, p_users integer) returns boolean
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  perform app.admin_of(p_token_hash);
  update plans set name = p_name, price_month = p_price, max_branches = p_branches, max_users = p_users
    where code = p_code;
  return found;
end $$;

create function platform_set_bank(p_token_hash text, p_bank text, p_account text, p_holder text, p_note text)
returns void language plpgsql security definer set search_path = public, pg_temp as $$
begin
  perform app.admin_of(p_token_hash);
  update platform_settings set bank_name = p_bank, account_no = p_account, account_holder = p_holder,
    note = p_note, updated_at = now();
end $$;

revoke all on function app.admin_of(text), platform_list_companies(text), platform_list_invoices(text, uuid),
  platform_confirm_invoice(text, uuid), platform_reject_claim(text, uuid),
  platform_update_company(text, uuid, text, boolean, boolean),
  platform_update_plan(text, text, text, bigint, integer, integer),
  platform_set_bank(text, text, text, text, text) from public;
grant execute on function platform_list_companies(text), platform_list_invoices(text, uuid),
  platform_confirm_invoice(text, uuid), platform_reject_claim(text, uuid),
  platform_update_company(text, uuid, text, boolean, boolean),
  platform_update_plan(text, text, text, bigint, integer, integer),
  platform_set_bank(text, text, text, text, text) to app_rw;
grant execute on function app.invoice_factor(integer), app.is_table_owner() to app_rw;
"""


def upgrade() -> None:
    op.execute(SQL)


def downgrade() -> None:
    op.execute("""
      drop function if exists platform_set_bank(text, text, text, text, text),
        platform_update_plan(text, text, text, bigint, integer, integer),
        platform_update_company(text, uuid, text, boolean, boolean), platform_reject_claim(text, uuid),
        platform_confirm_invoice(text, uuid), platform_list_invoices(text, uuid);
      drop function if exists platform_list_companies(text);
      drop function if exists app.admin_of(text);
      drop table if exists invoices;
      drop function if exists invoices_guard(), invoices_no_delete(), app.invoice_factor(integer);
      drop trigger if exists companies_billing_guard on companies;
      drop function if exists companies_billing_guard(), app.is_table_owner();
      alter table companies drop column if exists suspended_at, drop column if exists paid_until,
        drop column if exists trial_ends_at, drop column if exists plan_code;
      drop table if exists platform_settings, plans;
      create function platform_list_companies(p_token_hash text)
      returns table (id uuid, name text, code text, status text, business_type text, billing_exempt boolean,
                     created_at timestamptz, branches bigint, users bigint)
      language plpgsql stable security definer set search_path = public, pg_temp as $f$
      begin
        if not exists (select 1 from sessions where token_hash = p_token_hash and admin_id is not null
                       and revoked_at is null and expires_at > now()) then
          raise exception 'not a platform admin' using errcode = '42501';
        end if;
        return query select c.id, c.name, c.code::text, c.status, c.business_type, c.billing_exempt, c.created_at,
          (select count(*) from branches b where b.company_id = c.id),
          (select count(*) from users u where u.company_id = c.id)
        from companies c order by c.created_at desc;
      end $f$;
      revoke all on function platform_list_companies(text) from public;
      grant execute on function platform_list_companies(text) to app_rw;
    """)
