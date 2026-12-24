-- POS inside Arusta Development · step 1: base.
-- Company POS settings, per-store POS settings (stores are the HR stores), cashiers (HR employees)
-- with a hashed 6-digit PIN and a lockout. Staff clock in with the HR clock-in; the POS has none.
-- Re-run this file after 0004 (0004 drops every policy).
set check_function_bodies = off;

-- Admin and Ops Head run the POS setup. Area Managers manage cashiers of their own stores.
create or replace function is_pos_admin() returns boolean
language sql stable security definer set search_path = public as $$
  select coalesce(my_role() in ('admin', 'ops_head'), false)
$$;

-- ── Company POS settings (one row) ─────────────────────────────────────
create table if not exists pos_settings (
  id boolean primary key default true check (id),
  business_name text not null default 'Arusta',
  tax_name text not null default 'PB1',
  tax_pct numeric(5,2) not null default 10 check (tax_pct between 0 and 30),
  prices_include_tax boolean not null default true,
  service_pct numeric(5,2) not null default 0 check (service_pct between 0 and 20),
  rounding integer not null default 100 check (rounding in (1, 100, 500, 1000)),
  pay_cash boolean not null default true,
  pay_qris boolean not null default true,
  pay_transfer boolean not null default true,
  pay_card boolean not null default true,
  receipt_footer text not null default 'Thank you, see you again!' check (length(receipt_footer) <= 200),
  updated_at timestamptz not null default now()
);
insert into pos_settings default values on conflict do nothing;

-- ── Per-store POS settings ─────────────────────────────────────────────
create table if not exists pos_store_settings (
  store_id uuid primary key references stores(id) on delete cascade,
  enabled boolean not null default false,
  shop_type text not null default 'cafe' check (shop_type in ('cafe', 'optical', 'retail')),
  receipt_header text check (length(receipt_header) <= 200),  -- address / phone line on receipts
  tax_pct numeric(5,2) check (tax_pct between 0 and 30),       -- empty = company setting
  updated_at timestamptz not null default now()
);

-- ── Cashiers ────────────────────────────────────────────────────────────
create table if not exists pos_cashiers (
  employee_id uuid primary key references employees(id) on delete cascade,
  can_sell boolean not null default true,
  is_supervisor boolean not null default false,   -- approves discounts, cancels and returns with their PIN
  max_discount_pct numeric(5,2) not null default 0 check (max_discount_pct between 0 and 100),
  pin_hash text,                                   -- never readable by the app (see grants below)
  pin_set_at timestamptz,
  failed_pins integer not null default 0,
  locked_until timestamptz,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create or replace function pos_touch() returns trigger
language plpgsql as $$ begin new.updated_at := now(); return new; end $$;
do $$
declare t text;
begin
  foreach t in array array['pos_settings', 'pos_store_settings', 'pos_cashiers'] loop
    execute format('drop trigger if exists touch on %I', t);
    execute format('create trigger touch before update on %I for each row execute function pos_touch()', t);
  end loop;
end $$;

-- Audit like the HR tables, but the PIN hash and lockout counters never reach the audit log.
create or replace function pos_audit_row() returns trigger
language plpgsql security definer set search_path = public as $$
declare
  o jsonb := case when tg_op in ('UPDATE', 'DELETE') then to_jsonb(old) - 'pin_hash' - 'failed_pins' - 'updated_at' end;
  n jsonb := case when tg_op in ('INSERT', 'UPDATE') then to_jsonb(new) - 'pin_hash' - 'failed_pins' - 'updated_at' end;
begin
  if tg_op = 'UPDATE' and o = n and (to_jsonb(old) ->> 'pin_hash') is not distinct from (to_jsonb(new) ->> 'pin_hash') then return new; end if;
  insert into audit_log (actor, entity, entity_id, action, before, after)
  values (auth.uid(), tg_table_name,
          coalesce(coalesce(n, o) ->> 'employee_id', coalesce(n, o) ->> 'store_id', coalesce(n, o) ->> 'id'),
          lower(tg_op), o, n);
  return coalesce(new, old);
end $$;
do $$
declare t text;
begin
  foreach t in array array['pos_settings', 'pos_store_settings', 'pos_cashiers'] loop
    execute format('drop trigger if exists audit on %I', t);
    execute format('create trigger audit after insert or update or delete on %I for each row execute function pos_audit_row()', t);
  end loop;
end $$;

-- ── Privacy rules ───────────────────────────────────────────────────────
alter table pos_settings enable row level security;
alter table pos_store_settings enable row level security;
alter table pos_cashiers enable row level security;
revoke all on pos_settings, pos_store_settings, pos_cashiers from anon;
grant select, insert, update, delete on pos_settings, pos_store_settings to authenticated;
-- Cashiers change only through the functions below; the PIN hash and counters are never readable.
revoke all on pos_cashiers from authenticated;
grant select (employee_id, can_sell, is_supervisor, max_discount_pct, pin_set_at, locked_until, created_at, updated_at)
  on pos_cashiers to authenticated;

drop policy if exists read on pos_settings;
drop policy if exists write on pos_settings;
create policy read on pos_settings for select to authenticated using (true);
create policy write on pos_settings for update to authenticated using (is_pos_admin()) with check (is_pos_admin());

drop policy if exists read on pos_store_settings;
drop policy if exists write on pos_store_settings;
create policy read on pos_store_settings for select to authenticated using (true);
create policy write on pos_store_settings for all to authenticated using (is_pos_admin()) with check (is_pos_admin());

drop policy if exists read on pos_cashiers;
create policy read on pos_cashiers for select to authenticated using (
  employee_id = my_employee_id() or (my_role() in ('admin', 'ops_head', 'am', 'store_device') and can_employee(employee_id)));

-- Who may set up a cashier: Admin / Ops Head for anyone, an Area Manager for people of their stores.
create or replace function pos_can_manage_cashier(p_emp uuid) returns boolean
language sql stable security definer set search_path = public as $$
  select is_pos_admin() or (
    my_role() = 'am' and exists (select 1 from employees e where e.id = p_emp and e.active and can_store(e.home_store_id)))
$$;

create or replace function pos_save_cashier(p_employee uuid, p_can_sell boolean, p_is_supervisor boolean, p_max_discount numeric)
returns void language plpgsql security definer set search_path = public as $$
begin
  if not pos_can_manage_cashier(p_employee) then raise exception 'Not allowed.'; end if;
  if p_max_discount is null or p_max_discount < 0 or p_max_discount > 100 then raise exception 'Discount limit must be 0–100%%.'; end if;
  if p_is_supervisor and not is_pos_admin() then
    if not exists (select 1 from pos_cashiers where employee_id = p_employee and is_supervisor) then
      raise exception 'Only an Admin or Ops Head can make someone a supervisor.';
    end if;
  end if;
  insert into pos_cashiers (employee_id, can_sell, is_supervisor, max_discount_pct)
  values (p_employee, p_can_sell, p_is_supervisor, p_max_discount)
  on conflict (employee_id) do update set can_sell = excluded.can_sell, is_supervisor = excluded.is_supervisor,
    max_discount_pct = excluded.max_discount_pct;
end $$;

-- A 6-digit PIN. Weak PINs (one repeated digit, a straight run) are refused. Stored as a bcrypt hash.
create or replace function pos_set_pin(p_employee uuid, p_pin text)
returns void language plpgsql security definer set search_path = public as $$
begin
  if not pos_can_manage_cashier(p_employee) then raise exception 'Not allowed.'; end if;
  if p_pin !~ '^[0-9]{6}$' then raise exception 'The PIN must be exactly 6 digits.'; end if;
  if p_pin ~ '^(.)\1{5}$' or p_pin in ('012345', '123456', '234567', '345678', '456789', '987654', '876543', '765432', '654321', '543210') then
    raise exception 'That PIN is too easy to guess. Pick another.';
  end if;
  insert into pos_cashiers (employee_id) values (p_employee) on conflict do nothing;
  update pos_cashiers set pin_hash = extensions.crypt(p_pin, extensions.gen_salt('bf', 8)), pin_set_at = now(),
    failed_pins = 0, locked_until = null
  where employee_id = p_employee;
end $$;

create or replace function pos_unlock_cashier(p_employee uuid)
returns void language plpgsql security definer set search_path = public as $$
begin
  if not pos_can_manage_cashier(p_employee) then raise exception 'Not allowed.'; end if;
  update pos_cashiers set failed_pins = 0, locked_until = null where employee_id = p_employee;
end $$;

-- Used by the till (step 3): 5 wrong PINs lock that cashier for 15 minutes.
create or replace function pos_check_pin(p_employee uuid, p_pin text)
returns boolean language plpgsql security definer set search_path = public as $$
declare c pos_cashiers;
begin
  if my_role() is null or not can_employee(p_employee) then raise exception 'Not allowed.'; end if;
  select * into c from pos_cashiers where employee_id = p_employee for update;
  if not found or c.pin_hash is null or not c.can_sell then raise exception 'This person has no cashier PIN yet.'; end if;
  if c.locked_until > now() then raise exception 'Too many wrong PINs. Try again after %.', to_char(c.locked_until at time zone 'Asia/Jakarta', 'HH24:MI'); end if;
  if c.pin_hash = extensions.crypt(coalesce(p_pin, ''), c.pin_hash) then
    update pos_cashiers set failed_pins = 0, locked_until = null where employee_id = p_employee;
    return true;
  end if;
  update pos_cashiers set failed_pins = failed_pins + 1,
    locked_until = case when failed_pins + 1 >= 5 then now() + interval '15 minutes' end
  where employee_id = p_employee;
  return false;
end $$;

revoke all on function pos_save_cashier(uuid, boolean, boolean, numeric), pos_set_pin(uuid, text),
  pos_unlock_cashier(uuid), pos_check_pin(uuid, text) from public, anon;
grant execute on function pos_save_cashier(uuid, boolean, boolean, numeric), pos_set_pin(uuid, text),
  pos_unlock_cashier(uuid), pos_check_pin(uuid, text) to authenticated;

-- ── Role Access defaults (editable on the Role Access page) ────────────
insert into role_page_access (role, page)
select r::people_role, p from (values
  ('admin', 'pos-home'), ('admin', 'pos-cashiers'), ('admin', 'pos-settings'),
  ('ops_head', 'pos-home'), ('ops_head', 'pos-cashiers'), ('ops_head', 'pos-settings'),
  ('am', 'pos-home'), ('am', 'pos-cashiers')
) v(r, p)
on conflict do nothing;
