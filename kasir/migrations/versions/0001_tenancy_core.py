"""Tenancy core: companies, branches, users, sessions, audit log, RLS and the auth functions.

Revision ID: 0001
"""
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

SQL = r"""
create extension if not exists citext;
create schema if not exists app;
grant usage on schema app to app_rw;

-- The company of the current request, set per transaction with set_config('app.company_id', id, true).
create or replace function app.current_company_id() returns uuid
language sql stable as $$ select nullif(current_setting('app.company_id', true), '')::uuid $$;

-- ── Companies ─────────────────────────────────────────────────────────────
create table companies (
  id uuid primary key default gen_random_uuid(),
  name text not null check (length(trim(name)) between 2 and 80),
  code citext not null unique check (code ~ '^[a-z0-9][a-z0-9-]{2,19}$'),
  status text not null default 'active' check (status in ('active', 'suspended')),
  business_type text not null default 'general' check (business_type in ('general', 'coffee', 'restaurant', 'optical')),
  tax_mode text not null default 'none' check (tax_mode in ('none', 'exclusive', 'inclusive')),
  tax_rate numeric(5, 2) not null default 0 check (tax_rate between 0 and 100),
  tax_name text not null default '',
  grace_minutes integer not null default 10 check (grace_minutes between 0 and 120),
  feature_optical boolean not null default false,
  receipt_header text not null default '',
  receipt_footer text not null default '',
  billing_exempt boolean not null default false,
  created_at timestamptz not null default now()
);

-- ── Branches ──────────────────────────────────────────────────────────────
create table branches (
  id uuid primary key default gen_random_uuid(),
  company_id uuid not null references companies(id) on delete cascade,
  name text not null check (length(trim(name)) between 2 and 80),
  code text not null check (code ~ '^[A-Z0-9]{2,8}$'),
  address text not null default '',
  lat numeric(9, 6) check (lat between -90 and 90),
  lng numeric(9, 6) check (lng between -180 and 180),
  radius_m integer not null default 100 check (radius_m between 10 and 5000),
  active boolean not null default true,
  created_at timestamptz not null default now(),
  unique (company_id, id),
  unique (company_id, code)
);

-- ── Users (accounts). One person may have accounts in several companies. ───
create table users (
  id uuid primary key default gen_random_uuid(),
  company_id uuid not null references companies(id) on delete cascade,
  role text not null check (role in ('owner', 'manager', 'cashier', 'staff')),
  name text not null check (length(trim(name)) between 2 and 80),
  email citext check (email ~ '^[^@\s]+@[^@\s]+\.[^@\s]+$'),
  password_hash text,
  username citext check (username ~ '^[a-z0-9._-]{3,30}$'),
  pin_hash text,
  active boolean not null default true,
  lang text not null default 'id' check (lang in ('id', 'en')),
  failed_count integer not null default 0,
  locked_until timestamptz,
  last_login_at timestamptz,
  created_at timestamptz not null default now(),
  unique (company_id, id),
  unique (company_id, email),
  unique (company_id, username),
  check ((email is not null and password_hash is not null) or (username is not null and pin_hash is not null))
);

create table user_branches (
  company_id uuid not null,
  user_id uuid not null,
  branch_id uuid not null,
  primary key (user_id, branch_id),
  foreign key (company_id, user_id) references users (company_id, id) on delete cascade,
  foreign key (company_id, branch_id) references branches (company_id, id) on delete cascade
);
create index user_branches_branch on user_branches (company_id, branch_id);

-- ── Platform admins (the SaaS operator). Not a tenant table: the app login has no grants. ──
create table platform_admins (
  id uuid primary key default gen_random_uuid(),
  email citext not null unique,
  name text not null,
  password_hash text not null,
  failed_count integer not null default 0,
  locked_until timestamptz,
  last_login_at timestamptz,
  created_at timestamptz not null default now()
);

-- ── Sessions: only a SHA-256 hash of the token is stored. No grants: functions only. ──
create table sessions (
  id uuid primary key default gen_random_uuid(),
  token_hash text not null unique,
  user_id uuid references users(id) on delete cascade,
  admin_id uuid references platform_admins(id) on delete cascade,
  acting_company_id uuid references companies(id) on delete set null,  -- support mode
  created_at timestamptz not null default now(),
  expires_at timestamptz not null,
  last_seen_at timestamptz not null default now(),
  revoked_at timestamptz,
  ip text,
  user_agent text,
  check (num_nonnulls(user_id, admin_id) = 1)
);

-- ── Audit log: append-only. ───────────────────────────────────────────────
create table audit_log (
  id bigint generated always as identity primary key,
  company_id uuid not null references companies(id) on delete cascade,
  at timestamptz not null default now(),
  actor_user_id uuid,
  actor_admin_id uuid,
  actor_name text not null,
  action text not null,
  entity text not null,
  entity_id text,
  before jsonb,
  after jsonb,
  ip text
);
create index audit_log_company_at on audit_log (company_id, at desc);
create index audit_log_entity on audit_log (company_id, entity, entity_id);

-- ── Row-Level Security ───────────────────────────────────────────────────
alter table companies enable row level security;
create policy tenant_isolation on companies using (id = app.current_company_id()) with check (id = app.current_company_id());
alter table branches enable row level security;
create policy tenant_isolation on branches using (company_id = app.current_company_id()) with check (company_id = app.current_company_id());
alter table users enable row level security;
create policy tenant_isolation on users using (company_id = app.current_company_id()) with check (company_id = app.current_company_id());
alter table user_branches enable row level security;
create policy tenant_isolation on user_branches using (company_id = app.current_company_id()) with check (company_id = app.current_company_id());
alter table audit_log enable row level security;
create policy tenant_isolation on audit_log using (company_id = app.current_company_id()) with check (company_id = app.current_company_id());
alter table sessions enable row level security;
alter table platform_admins enable row level security;

grant select, insert, update on companies to app_rw;
grant select, insert, update, delete on branches, users, user_branches to app_rw;
grant select, insert on audit_log to app_rw;

-- ── Auth functions (SECURITY DEFINER): lookups before the company is known. ──
create function auth_find_user_by_email(p_email text)
returns table (kind text, id uuid, company_id uuid, company_name text, company_code text, company_status text,
               role text, name text, secret_hash text, active boolean, locked_until timestamptz)
language sql stable security definer set search_path = public, pg_temp as $$
  select 'user', u.id, c.id, c.name, c.code::text, c.status, u.role, u.name, u.password_hash, u.active, u.locked_until
  from users u join companies c on c.id = u.company_id
  where u.email = p_email::citext and u.password_hash is not null
  union all
  select 'admin', a.id, null, null, null, null, 'platform_admin', a.name, a.password_hash, true, a.locked_until
  from platform_admins a where a.email = p_email::citext
$$;

create function auth_find_user_by_username(p_company_code text, p_username text)
returns table (kind text, id uuid, company_id uuid, company_name text, company_code text, company_status text,
               role text, name text, secret_hash text, active boolean, locked_until timestamptz)
language sql stable security definer set search_path = public, pg_temp as $$
  select 'user', u.id, c.id, c.name, c.code::text, c.status, u.role, u.name, u.pin_hash, u.active, u.locked_until
  from users u join companies c on c.id = u.company_id
  where c.code = p_company_code::citext and u.username = p_username::citext and u.pin_hash is not null
$$;

-- 5 failures lock the account for 15 minutes. Returns the lock time (or null).
create function auth_register_failure(p_kind text, p_id uuid) returns timestamptz
language plpgsql security definer set search_path = public, pg_temp as $$
declare v timestamptz;
begin
  if p_kind = 'admin' then
    update platform_admins set failed_count = failed_count + 1,
      locked_until = case when failed_count + 1 >= 5 then now() + interval '15 minutes' else locked_until end
    where id = p_id returning locked_until into v;
    update platform_admins set failed_count = 0 where id = p_id and failed_count >= 5;
  else
    update users set failed_count = failed_count + 1,
      locked_until = case when failed_count + 1 >= 5 then now() + interval '15 minutes' else locked_until end
    where id = p_id returning locked_until into v;
    update users set failed_count = 0 where id = p_id and failed_count >= 5;
  end if;
  return v;
end $$;

create function auth_create_session(p_kind text, p_id uuid, p_token_hash text, p_days integer, p_ip text, p_user_agent text)
returns uuid
language plpgsql security definer set search_path = public, pg_temp as $$
declare v uuid;
begin
  if p_kind = 'admin' then
    if not exists (select 1 from platform_admins where id = p_id and (locked_until is null or locked_until < now())) then
      raise exception 'account locked' using errcode = '42501';
    end if;
    update platform_admins set failed_count = 0, locked_until = null, last_login_at = now() where id = p_id;
    insert into sessions (token_hash, admin_id, expires_at, ip, user_agent)
    values (p_token_hash, p_id, now() + make_interval(days => p_days), p_ip, left(p_user_agent, 300)) returning id into v;
  else
    if not exists (select 1 from users u join companies c on c.id = u.company_id
                   where u.id = p_id and u.active and (u.locked_until is null or u.locked_until < now())) then
      raise exception 'account locked or inactive' using errcode = '42501';
    end if;
    update users set failed_count = 0, locked_until = null, last_login_at = now() where id = p_id;
    insert into sessions (token_hash, user_id, expires_at, ip, user_agent)
    values (p_token_hash, p_id, now() + make_interval(days => p_days), p_ip, left(p_user_agent, 300)) returning id into v;
  end if;
  return v;
end $$;

-- Who is behind a session token. For users: their company. For admins: the company they act in (support mode).
create function auth_resolve_session(p_token_hash text)
returns table (session_id uuid, kind text, actor_id uuid, company_id uuid, company_status text, role text,
               name text, email text, username text, lang text)
language plpgsql security definer set search_path = public, pg_temp as $$
declare s sessions;
begin
  select * into s from sessions where token_hash = p_token_hash and revoked_at is null and expires_at > now();
  if not found then return; end if;
  if s.last_seen_at < now() - interval '5 minutes' then
    update sessions set last_seen_at = now() where id = s.id;
  end if;
  if s.admin_id is not null then
    return query select s.id, 'admin'::text, a.id, s.acting_company_id, c.status, 'platform_admin'::text,
      a.name, a.email::text, null::text, 'id'::text
      from platform_admins a left join companies c on c.id = s.acting_company_id where a.id = s.admin_id;
  else
    return query select s.id, 'user'::text, u.id, u.company_id, c.status, u.role, u.name, u.email::text, u.username::text, u.lang
      from users u join companies c on c.id = u.company_id where u.id = s.user_id and u.active;
  end if;
end $$;

create function auth_revoke_session(p_token_hash text) returns void
language sql security definer set search_path = public, pg_temp as $$
  update sessions set revoked_at = now() where token_hash = p_token_hash and revoked_at is null
$$;

-- Support mode: only a platform admin session can act in a company (null = leave).
create function auth_set_acting_company(p_token_hash text, p_company_id uuid) returns boolean
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  update sessions set acting_company_id = p_company_id
  where token_hash = p_token_hash and admin_id is not null and revoked_at is null and expires_at > now()
    and (p_company_id is null or exists (select 1 from companies where id = p_company_id));
  return found;
end $$;

-- Every company with its numbers. Only for a live platform-admin session.
create function platform_list_companies(p_token_hash text)
returns table (id uuid, name text, code text, status text, business_type text, billing_exempt boolean,
               created_at timestamptz, branches bigint, users bigint)
language plpgsql stable security definer set search_path = public, pg_temp as $$
begin
  if not exists (select 1 from sessions where token_hash = p_token_hash and admin_id is not null
                 and revoked_at is null and expires_at > now()) then
    raise exception 'not a platform admin' using errcode = '42501';
  end if;
  return query select c.id, c.name, c.code::text, c.status, c.business_type, c.billing_exempt, c.created_at,
    (select count(*) from branches b where b.company_id = c.id),
    (select count(*) from users u where u.company_id = c.id)
  from companies c order by c.created_at desc;
end $$;

-- Is a company code free? (Sign-up needs this before any company is chosen.)
create function signup_check(p_code text) returns boolean
language sql stable security definer set search_path = public, pg_temp as $$
  select p_code ~ '^[a-z0-9][a-z0-9-]{2,19}$' and not exists (select 1 from companies where code = p_code::citext)
$$;

revoke all on function auth_find_user_by_email(text), auth_find_user_by_username(text, text),
  auth_register_failure(text, uuid), auth_create_session(text, uuid, text, integer, text, text),
  auth_resolve_session(text), auth_revoke_session(text), auth_set_acting_company(text, uuid),
  platform_list_companies(text), signup_check(text) from public;
grant execute on function auth_find_user_by_email(text), auth_find_user_by_username(text, text),
  auth_register_failure(text, uuid), auth_create_session(text, uuid, text, integer, text, text),
  auth_resolve_session(text), auth_revoke_session(text), auth_set_acting_company(text, uuid),
  platform_list_companies(text), signup_check(text) to app_rw;
"""


def upgrade() -> None:
    op.execute(SQL)


def downgrade() -> None:
    op.execute("""
      drop function if exists signup_check(text), platform_list_companies(text), auth_set_acting_company(text, uuid),
        auth_revoke_session(text), auth_resolve_session(text), auth_create_session(text, uuid, text, integer, text, text),
        auth_register_failure(text, uuid), auth_find_user_by_username(text, text), auth_find_user_by_email(text);
      drop table if exists audit_log, sessions, platform_admins, user_branches, users, branches, companies;
      drop function if exists app.current_company_id();
    """)
