-- Arusta Development · Phase 0 foundation
-- People, roles, store scopes, stores, locations, opening hours, settings, audit log.
-- All times are WIB (Asia/Jakarta). Timestamps are stored as timestamptz and always
-- converted with `at time zone 'Asia/Jakarta'` for dates and display.

create extension if not exists pgcrypto with schema extensions;

-- ── Types ────────────────────────────────────────────────────────────────
do $$ begin
  create type people_role as enum ('admin', 'pt', 'ops_head', 'am', 'store_device', 'staff');
exception when duplicate_object then null; end $$;
do $$ begin
  create type position_t as enum ('PT', 'JB', 'FT', 'Captain', 'Intern', 'HO');
exception when duplicate_object then null; end $$;
do $$ begin
  create type emp_kind as enum ('barista', 'ho');
exception when duplicate_object then null; end $$;

-- ── Time helpers ─────────────────────────────────────────────────────────
create or replace function wib_today() returns date
language sql stable as $$ select (now() at time zone 'Asia/Jakarta')::date $$;

-- A local WIB date + time → timestamptz.
create or replace function wib_ts(d date, t time) returns timestamptz
language sql immutable as $$ select (d + t) at time zone 'Asia/Jakarta' $$;

-- ── Stores & locations ──────────────────────────────────────────────────
create table if not exists stores (
  id uuid primary key default gen_random_uuid(),
  code text not null unique,
  name text not null,
  area text,
  is_test boolean not null default false,   -- practice store: never in real reports
  active boolean not null default true,
  created_at timestamptz not null default now()
);

create table if not exists attendance_locations (
  id uuid primary key default gen_random_uuid(),
  name text not null,
  kind text not null default 'store' check (kind in ('store', 'office', 'training', 'event')),
  store_id uuid references stores(id) on delete cascade,
  lat double precision not null,
  lng double precision not null,
  radius_m integer not null default 100 check (radius_m between 10 and 5000),
  active boolean not null default true
);

-- isodow: 1 = Monday … 7 = Sunday
create table if not exists store_hours (
  store_id uuid not null references stores(id) on delete cascade,
  isodow smallint not null check (isodow between 1 and 7),
  open_time time,
  close_time time,
  closed boolean not null default false,
  primary key (store_id, isodow)
);

-- ── People ──────────────────────────────────────────────────────────────
-- A login's People role. It can differ from any other system role.
create table if not exists user_profiles (
  user_id uuid primary key references auth.users(id) on delete cascade,
  email text not null,
  display_name text,
  people_role people_role not null default 'staff',
  active boolean not null default true,
  created_at timestamptz not null default now()
);

-- Which stores an Area Manager (or a store device) looks after.
create table if not exists user_store_scopes (
  user_id uuid not null references auth.users(id) on delete cascade,
  store_id uuid not null references stores(id) on delete cascade,
  primary key (user_id, store_id)
);

-- Role Access page: which pages each role can open.
create table if not exists role_page_access (
  role people_role not null,
  page text not null,
  primary key (role, page)
);

create table if not exists employees (
  id uuid primary key default gen_random_uuid(),
  full_name text not null,
  email text not null unique,               -- must equal the login email
  kind emp_kind not null default 'barista',
  position position_t not null default 'PT',
  ho_role text,
  home_store_id uuid references stores(id),
  hire_date date,
  first_work_day date,
  last_work_day date,
  phone text,
  profile_photo_path text,
  is_test boolean not null default false,
  active boolean not null default true,
  created_at timestamptz not null default now(),
  constraint employees_email_lower check (email = lower(email))
);

create table if not exists position_history (
  id uuid primary key default gen_random_uuid(),
  employee_id uuid not null references employees(id) on delete cascade,
  position position_t not null,
  from_date date not null,
  to_date date
);

create table if not exists app_settings (
  key text primary key,
  value jsonb not null
);

create table if not exists audit_log (
  id bigserial primary key,
  at timestamptz not null default now(),
  actor uuid,
  entity text not null,
  entity_id text,
  action text not null,
  before jsonb,
  after jsonb
);
create index if not exists audit_log_entity on audit_log (entity, entity_id);

-- ── Access helpers (used by every policy and rule) ──────────────────────
create or replace function my_role() returns people_role
language sql stable security definer set search_path = public as $$
  select people_role from user_profiles where user_id = auth.uid() and active
$$;

-- Admin, P&T and Ops Head see every store.
create or replace function is_hr() returns boolean
language sql stable security definer set search_path = public as $$
  select coalesce(my_role() in ('admin', 'pt', 'ops_head'), false)
$$;

-- Admin and P&T change setup (stores, templates, people, logins).
create or replace function is_setup_admin() returns boolean
language sql stable security definer set search_path = public as $$
  select coalesce(my_role() in ('admin', 'pt'), false)
$$;

create or replace function is_manager() returns boolean
language sql stable security definer set search_path = public as $$
  select coalesce(my_role() in ('admin', 'pt', 'ops_head', 'am'), false)
$$;

create or replace function my_employee_id() returns uuid
language sql stable security definer set search_path = public as $$
  select e.id from employees e
  join user_profiles u on u.user_id = auth.uid() and u.active
  where e.email = lower(u.email) and e.active
$$;

-- Store in the caller's scope (all stores for HR roles, assigned stores for AM / device).
create or replace function can_store(p_store uuid) returns boolean
language sql stable security definer set search_path = public as $$
  select is_hr() or exists (
    select 1 from user_store_scopes s
    where s.user_id = auth.uid() and s.store_id = p_store
      and my_role() in ('am', 'store_device')
  )
$$;

-- ── Audit trigger ────────────────────────────────────────────────────────
create or replace function audit_row() returns trigger
language plpgsql security definer set search_path = public as $$
begin
  insert into audit_log (actor, entity, entity_id, action, before, after)
  values (
    auth.uid(), tg_table_name,
    coalesce((case when tg_op = 'DELETE' then to_jsonb(old) else to_jsonb(new) end) ->> 'id',
             (case when tg_op = 'DELETE' then to_jsonb(old) else to_jsonb(new) end) ->> 'user_id'),
    lower(tg_op),
    case when tg_op in ('UPDATE', 'DELETE') then to_jsonb(old) end,
    case when tg_op in ('INSERT', 'UPDATE') then to_jsonb(new) end
  );
  return coalesce(new, old);
end $$;

do $$
declare t text;
begin
  foreach t in array array['stores', 'attendance_locations', 'employees', 'user_profiles', 'app_settings'] loop
    execute format('drop trigger if exists audit on %I', t);
    execute format('create trigger audit after insert or update or delete on %I for each row execute function audit_row()', t);
  end loop;
end $$;

-- Position changes keep history (a promotion never loses the old position).
create or replace function track_position() returns trigger
language plpgsql security definer set search_path = public as $$
begin
  if tg_op = 'INSERT' or new.position is distinct from old.position then
    update position_history set to_date = wib_today() - 1
      where employee_id = new.id and to_date is null;
    insert into position_history (employee_id, position, from_date)
      values (new.id, new.position, coalesce(case when tg_op = 'INSERT' then new.hire_date end, wib_today()));
  end if;
  return new;
end $$;
drop trigger if exists track_position on employees;
create trigger track_position after insert or update of position on employees
  for each row execute function track_position();
