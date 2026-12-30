-- POS step 3: the till. Shifts, cash in/out, sales with split payments, receipts, cancelled sales and returns.
-- Every sale is priced again here from Products and Store Prices; what the till shows is only a preview.
-- A cashier signs in on the shop tablet with their PIN; that gives a till session the tablet uses until it locks.

alter table pos_settings add column if not exists transfer_note text not null default '';
alter table pos_store_settings add column if not exists qris_path text;

-- ── Till sessions (cashier signed in on a tablet) ──────────────────────
create table if not exists pos_till_sessions (
  id uuid primary key default gen_random_uuid(),
  store_id uuid not null references stores(id),
  employee_id uuid not null references employees(id),
  device_user uuid not null,
  started_at timestamptz not null default now(),
  expires_at timestamptz not null default now() + interval '14 hours',
  ended_at timestamptz
);
alter table pos_till_sessions enable row level security;   -- no policies: only the functions below read it
revoke all on pos_till_sessions from anon, authenticated;

-- ── Shifts and cash moves ──────────────────────────────────────────────
create table if not exists pos_shifts (
  id uuid primary key default gen_random_uuid(),
  store_id uuid not null references stores(id),
  opened_by uuid not null references employees(id),
  opened_at timestamptz not null default now(),
  opening_cash bigint not null check (opening_cash >= 0),
  closed_by uuid references employees(id),
  closed_at timestamptz,
  expected_cash bigint,
  counted_cash bigint check (counted_cash >= 0),
  close_note text not null default ''
);
create unique index if not exists pos_shifts_one_open on pos_shifts (store_id) where closed_at is null;
create index if not exists pos_shifts_store on pos_shifts (store_id, opened_at desc);

create table if not exists pos_cash_moves (
  id uuid primary key default gen_random_uuid(),
  shift_id uuid not null references pos_shifts(id),
  kind text not null check (kind in ('in', 'out')),
  amount bigint not null check (amount > 0),
  reason text not null check (length(trim(reason)) > 0),
  employee_id uuid not null references employees(id),
  created_at timestamptz not null default now()
);
create index if not exists pos_cash_moves_shift on pos_cash_moves (shift_id);

-- ── Sales ──────────────────────────────────────────────────────────────
create table if not exists pos_sale_counters (store_id uuid not null, day date not null, n int not null, primary key (store_id, day));
alter table pos_sale_counters enable row level security;
revoke all on pos_sale_counters from anon, authenticated;

create table if not exists pos_sales (
  id uuid primary key default gen_random_uuid(),
  client_id uuid unique,                 -- made by the till, so saving the same sale twice never makes two
  number text not null unique,           -- SDR-261230-0001
  store_id uuid not null references stores(id),
  shift_id uuid not null references pos_shifts(id),
  cashier_id uuid not null references employees(id),
  status text not null default 'completed' check (status in ('completed', 'voided')),
  subtotal bigint not null,
  discount_pct numeric(5,2) not null default 0,
  discount bigint not null default 0,
  discount_approved_by uuid references employees(id),
  service_pct numeric(5,2) not null default 0,
  service bigint not null default 0,
  tax_name text not null default '',
  tax_pct numeric(5,2) not null default 0,
  prices_include_tax boolean not null,
  tax bigint not null default 0,
  rounding bigint not null default 0,
  total bigint not null,
  paid bigint not null,
  change bigint not null default 0,
  customer_name text not null default '',
  note text not null default '',
  created_at timestamptz not null default now(),
  voided_at timestamptz,
  voided_by uuid references employees(id),
  void_approved_by uuid references employees(id),
  void_reason text
);
create index if not exists pos_sales_store on pos_sales (store_id, created_at desc);
create index if not exists pos_sales_shift on pos_sales (shift_id);

create table if not exists pos_sale_items (
  id uuid primary key default gen_random_uuid(),
  sale_id uuid not null references pos_sales(id) on delete cascade,
  product_id uuid not null references pos_products(id),
  name text not null,
  variant text not null default '',
  sku text,
  quantity int not null check (quantity between 1 and 999),
  unit_price bigint not null check (unit_price >= 0),
  line_total bigint not null,
  returned_qty int not null default 0 check (returned_qty >= 0 and returned_qty <= quantity)
);
create index if not exists pos_sale_items_sale on pos_sale_items (sale_id);
create index if not exists pos_sale_items_product on pos_sale_items (product_id);

create table if not exists pos_payments (
  id uuid primary key default gen_random_uuid(),
  sale_id uuid not null references pos_sales(id) on delete cascade,
  method text not null check (method in ('cash', 'qris', 'transfer', 'card')),
  amount bigint not null check (amount > 0),
  reference text not null default ''
);
create index if not exists pos_payments_sale on pos_payments (sale_id);

create table if not exists pos_returns (
  id uuid primary key default gen_random_uuid(),
  sale_id uuid not null references pos_sales(id),
  store_id uuid not null references stores(id),
  shift_id uuid not null references pos_shifts(id),
  employee_id uuid not null references employees(id),
  approved_by uuid not null references employees(id),
  reason text not null,
  method text not null check (method in ('cash', 'qris', 'transfer', 'card')),
  amount bigint not null check (amount >= 0),
  created_at timestamptz not null default now()
);
create index if not exists pos_returns_sale on pos_returns (sale_id);
create index if not exists pos_returns_shift on pos_returns (shift_id);

create table if not exists pos_return_items (
  id uuid primary key default gen_random_uuid(),
  return_id uuid not null references pos_returns(id) on delete cascade,
  sale_item_id uuid not null references pos_sale_items(id),
  quantity int not null check (quantity > 0),
  amount bigint not null
);

-- ── Who can read: the store's managers and its tablet; staff logins see none of it ──
alter table pos_shifts enable row level security;
alter table pos_cash_moves enable row level security;
alter table pos_sales enable row level security;
alter table pos_sale_items enable row level security;
alter table pos_payments enable row level security;
alter table pos_returns enable row level security;
alter table pos_return_items enable row level security;
revoke insert, update, delete on pos_shifts, pos_cash_moves, pos_sales, pos_sale_items, pos_payments, pos_returns, pos_return_items from anon, authenticated;
grant select on pos_shifts, pos_cash_moves, pos_sales, pos_sale_items, pos_payments, pos_returns, pos_return_items to authenticated;

drop policy if exists "pos shifts read" on pos_shifts;
create policy "pos shifts read" on pos_shifts for select to authenticated using (can_store(store_id));
drop policy if exists "pos cash read" on pos_cash_moves;
create policy "pos cash read" on pos_cash_moves for select to authenticated
  using (exists (select 1 from pos_shifts s where s.id = shift_id and can_store(s.store_id)));
drop policy if exists "pos sales read" on pos_sales;
create policy "pos sales read" on pos_sales for select to authenticated using (can_store(store_id));
drop policy if exists "pos items read" on pos_sale_items;
create policy "pos items read" on pos_sale_items for select to authenticated
  using (exists (select 1 from pos_sales s where s.id = sale_id and can_store(s.store_id)));
drop policy if exists "pos payments read" on pos_payments;
create policy "pos payments read" on pos_payments for select to authenticated
  using (exists (select 1 from pos_sales s where s.id = sale_id and can_store(s.store_id)));
drop policy if exists "pos returns read" on pos_returns;
create policy "pos returns read" on pos_returns for select to authenticated using (can_store(store_id));
drop policy if exists "pos return items read" on pos_return_items;
create policy "pos return items read" on pos_return_items for select to authenticated
  using (exists (select 1 from pos_returns r where r.id = return_id and can_store(r.store_id)));

-- ── Helpers ────────────────────────────────────────────────────────────
create or replace function pos_till_allowed(p_store uuid) returns boolean
language sql stable security definer set search_path = public as $$
  select coalesce(my_role() in ('admin', 'ops_head', 'am', 'store_device') and can_store(p_store)
    and exists (select 1 from pos_store_settings where store_id = p_store and enabled), false)
$$;

-- The signed-in cashier for a till session, or an error the till shows before asking for the PIN again.
create or replace function pos_session(p_session uuid) returns pos_till_sessions
language plpgsql security definer set search_path = public as $$
declare s pos_till_sessions;
begin
  select * into s from pos_till_sessions where id = p_session and device_user = auth.uid();
  if not found or s.ended_at is not null or s.expires_at < now() then
    raise exception 'Your till session ended. Sign in with your PIN again.';
  end if;
  if not pos_till_allowed(s.store_id) then raise exception 'Not allowed.'; end if;
  if not exists (select 1 from pos_cashiers where employee_id = s.employee_id and can_sell) then
    raise exception 'This person can no longer sell. Sign in with your PIN again.';
  end if;
  return s;
end $$;

-- Checks a supervisor's PIN. Returns an error text instead of raising, so wrong tries are still counted.
create or replace function pos_approve(p_approver uuid, p_pin text, p_discount numeric) returns text
language plpgsql security definer set search_path = public as $$
declare c pos_cashiers;
begin
  if p_approver is null or coalesce(p_pin, '') = '' then return 'A supervisor must approve this with their PIN.'; end if;
  select * into c from pos_cashiers where employee_id = p_approver;
  if not found or not c.is_supervisor or not c.can_sell then return 'Only a supervisor can approve this.'; end if;
  if p_discount > c.max_discount_pct then return format('This supervisor can approve up to %s%% discount.', trim(to_char(c.max_discount_pct, 'FM990.##'))); end if;
  if not pos_check_pin(p_approver, p_pin) then return 'Wrong supervisor PIN.'; end if;
  return null;
end $$;

create or replace function pos_open_shift_id(p_store uuid) returns uuid
language sql stable security definer set search_path = public as $$
  select id from pos_shifts where store_id = p_store and closed_at is null
$$;

-- ── Sign in / out on the till ──────────────────────────────────────────
create or replace function pos_till_login(p_store uuid, p_employee uuid, p_pin text) returns jsonb
language plpgsql security definer set search_path = public as $$
declare c pos_cashiers; sid uuid; left_tries int;
begin
  if not pos_till_allowed(p_store) then raise exception 'This login cannot use the till for this shop.'; end if;
  if not pos_check_pin(p_employee, p_pin) then
    select * into c from pos_cashiers where employee_id = p_employee;
    left_tries := greatest(0, 5 - coalesce(c.failed_pins, 0));
    return jsonb_build_object('error', case when c.locked_until > now() then 'Too many wrong PINs. Locked for 15 minutes.'
      else format('Wrong PIN. %s %s left.', left_tries, case when left_tries = 1 then 'try' else 'tries' end) end);
  end if;
  update pos_till_sessions set ended_at = now() where device_user = auth.uid() and store_id = p_store and ended_at is null;
  insert into pos_till_sessions (store_id, employee_id, device_user) values (p_store, p_employee, auth.uid()) returning id into sid;
  select * into c from pos_cashiers where employee_id = p_employee;
  return jsonb_build_object('session', sid, 'employee_id', p_employee,
    'name', (select full_name from employees where id = p_employee),
    'is_supervisor', c.is_supervisor, 'max_discount_pct', c.max_discount_pct);
end $$;

create or replace function pos_till_logout(p_session uuid) returns void
language sql security definer set search_path = public as $$
  update pos_till_sessions set ended_at = now() where id = p_session and device_user = auth.uid() and ended_at is null
$$;

-- ── Shifts ─────────────────────────────────────────────────────────────
create or replace function pos_open_shift(p_session uuid, p_cash bigint) returns uuid
language plpgsql security definer set search_path = public as $$
declare s pos_till_sessions := pos_session(p_session); sid uuid;
begin
  if coalesce(p_cash, -1) < 0 then raise exception 'Enter the cash in the drawer (0 if empty).'; end if;
  if pos_open_shift_id(s.store_id) is not null then raise exception 'A shift is already open at this shop.'; end if;
  insert into pos_shifts (store_id, opened_by, opening_cash) values (s.store_id, s.employee_id, p_cash) returning id into sid;
  return sid;
end $$;

create or replace function pos_cash_move(p_session uuid, p_kind text, p_amount bigint, p_reason text) returns void
language plpgsql security definer set search_path = public as $$
declare s pos_till_sessions := pos_session(p_session); sh uuid := pos_open_shift_id(s.store_id);
begin
  if sh is null then raise exception 'Open a shift first.'; end if;
  if p_kind not in ('in', 'out') then raise exception 'Choose cash in or cash out.'; end if;
  if coalesce(p_amount, 0) <= 0 then raise exception 'Enter an amount above zero.'; end if;
  if length(trim(coalesce(p_reason, ''))) = 0 then raise exception 'Write the reason.'; end if;
  insert into pos_cash_moves (shift_id, kind, amount, reason, employee_id) values (sh, p_kind, p_amount, trim(p_reason), s.employee_id);
end $$;

-- What the drawer should hold, and the shift's totals per payment method.
create or replace function pos_shift_summary(p_shift uuid) returns jsonb
language plpgsql stable security definer set search_path = public as $$
declare sh pos_shifts; r jsonb;
begin
  select * into sh from pos_shifts where id = p_shift;
  if not found or not can_store(sh.store_id) then raise exception 'Not allowed.'; end if;
  with sales as (select * from pos_sales where shift_id = p_shift),
  pay as (select p.method, sum(p.amount) amount from pos_payments p join sales s on s.id = p.sale_id where s.status = 'completed' group by p.method),
  ret as (select method, sum(amount) amount from pos_returns where shift_id = p_shift group by method),
  mv as (select coalesce(sum(amount) filter (where kind = 'in'), 0) cin, coalesce(sum(amount) filter (where kind = 'out'), 0) cout from pos_cash_moves where shift_id = p_shift)
  select jsonb_build_object(
    'opening_cash', sh.opening_cash,
    'sales_count', (select count(*) from sales where status = 'completed'),
    'voided_count', (select count(*) from sales where status = 'voided'),
    'sales_total', (select coalesce(sum(total), 0) from sales where status = 'completed'),
    'by_method', coalesce((select jsonb_object_agg(method, amount) from pay), '{}'::jsonb),
    'change_given', (select coalesce(sum(change), 0) from sales where status = 'completed'),
    'returns', coalesce((select jsonb_object_agg(method, amount) from ret), '{}'::jsonb),
    'cash_in', mv.cin, 'cash_out', mv.cout,
    'expected_cash', sh.opening_cash
      + coalesce((select amount from pay where method = 'cash'), 0)
      - (select coalesce(sum(change), 0) from sales where status = 'completed')
      + mv.cin - mv.cout
      - coalesce((select amount from ret where method = 'cash'), 0))
  into r from mv;
  return r;
end $$;

create or replace function pos_close_shift(p_session uuid, p_counted bigint, p_note text) returns jsonb
language plpgsql security definer set search_path = public as $$
declare s pos_till_sessions := pos_session(p_session); sh uuid := pos_open_shift_id(s.store_id); sm jsonb;
begin
  if sh is null then raise exception 'No shift is open.'; end if;
  if coalesce(p_counted, -1) < 0 then raise exception 'Count the cash in the drawer and enter it.'; end if;
  sm := pos_shift_summary(sh);
  update pos_shifts set closed_at = now(), closed_by = s.employee_id, counted_cash = p_counted,
    expected_cash = (sm ->> 'expected_cash')::bigint, close_note = coalesce(trim(p_note), '')
  where id = sh;
  update pos_till_sessions set ended_at = now() where id = p_session;
  return sm || jsonb_build_object('counted_cash', p_counted, 'difference', p_counted - (sm ->> 'expected_cash')::bigint);
end $$;

-- ── Sales ──────────────────────────────────────────────────────────────
create or replace function pos_sale_result(p_sale uuid) returns jsonb
language sql stable security definer set search_path = public as $$
  select jsonb_build_object('id', id, 'number', number, 'total', total, 'paid', paid, 'change', change) from pos_sales where id = p_sale
$$;

create or replace function pos_create_sale(p_session uuid, p jsonb) returns jsonb
language plpgsql security definer set search_path = public as $$
declare
  s pos_till_sessions := pos_session(p_session);
  sh uuid; g pos_settings; ss pos_store_settings; me pos_cashiers;
  it jsonb; pr pos_products; model pos_products; cat pos_categories; sp pos_store_prices;
  v_price bigint; v_qty int; v_sub bigint := 0;
  v_pct numeric := coalesce((p ->> 'discount_pct')::numeric, 0);
  v_approver uuid; v_err text; v_tax_pct numeric;
  v_disc bigint; v_net bigint; v_service bigint; v_tax bigint; v_pre bigint; v_total bigint; v_round bigint;
  v_paid bigint := 0; v_cash bigint := 0; v_noncash bigint := 0; pay jsonb;
  v_day date := (now() at time zone 'Asia/Jakarta')::date; v_n int; v_number text; v_sale uuid; v_existing uuid;
  lines jsonb := '[]'::jsonb;
begin
  -- The same sale sent twice (a retry after a lost connection) gives back the first one.
  if p ? 'client_id' then
    select id into v_existing from pos_sales where client_id = (p ->> 'client_id')::uuid;
    if found then return pos_sale_result(v_existing); end if;
  end if;
  sh := pos_open_shift_id(s.store_id);
  if sh is null then raise exception 'Open a shift first.'; end if;
  select * into g from pos_settings;
  select * into ss from pos_store_settings where store_id = s.store_id;
  select * into me from pos_cashiers where employee_id = s.employee_id;
  if jsonb_array_length(coalesce(p -> 'items', '[]'::jsonb)) = 0 then raise exception 'The cart is empty.'; end if;

  -- Price every line from the catalogue, never from the till.
  for it in select * from jsonb_array_elements(p -> 'items') loop
    select * into pr from pos_products where id = (it ->> 'product_id')::uuid;
    if not found or not pr.active then raise exception 'An item in the cart is no longer sold. Remove it and try again.'; end if;
    model := null;
    if pr.variant_of is not null then
      select * into model from pos_products where id = pr.variant_of;
      if not model.active or not model.on_menu then raise exception '% is no longer sold.', pr.name; end if;
    else
      if not pr.on_menu then raise exception '% is not sold on the till.', pr.name; end if;
      if exists (select 1 from pos_products where variant_of = pr.id and active) then raise exception 'Pick a version (colour / size) of %.', pr.name; end if;
    end if;
    select * into cat from pos_categories where id = coalesce(model.category_id, pr.category_id);
    if found and (not cat.active or (cat.shop_type is not null and cat.shop_type <> ss.shop_type)) then
      raise exception '% is not sold at this shop.', pr.name;
    end if;
    select * into sp from pos_store_prices where store_id = s.store_id and product_id = pr.id;
    if found and not sp.available then raise exception '% is not sold at this shop.', pr.name; end if;
    v_price := coalesce(sp.price, pr.price, model.price);
    v_qty := (it ->> 'quantity')::int;
    if v_qty is null or v_qty < 1 or v_qty > 999 then raise exception 'Check the quantity of %.', pr.name; end if;
    v_sub := v_sub + v_price * v_qty;
    lines := lines || jsonb_build_object('product_id', pr.id, 'name', pr.name,
      'variant', trim(concat_ws(' ', pr.variant_color, pr.variant_size)), 'sku', pr.sku,
      'quantity', v_qty, 'unit_price', v_price, 'line_total', v_price * v_qty);
  end loop;

  -- Discount: above the cashier's own limit needs a supervisor's PIN.
  if v_pct < 0 or v_pct > 100 then raise exception 'The discount must be between 0 and 100%%.'; end if;
  if v_pct > coalesce(me.max_discount_pct, 0) then
    v_approver := nullif(p ->> 'approver_id', '')::uuid;
    v_err := pos_approve(v_approver, p ->> 'approver_pin', v_pct);
    if v_err is not null then return jsonb_build_object('error', v_err, 'need_approval', true); end if;
  end if;

  v_tax_pct := coalesce(ss.tax_pct, g.tax_pct, 0);
  v_disc := round(v_sub * v_pct / 100);
  v_net := v_sub - v_disc;
  v_service := round(v_net * g.service_pct / 100);
  if g.prices_include_tax then
    v_tax := round((v_net + v_service) * v_tax_pct / (100 + v_tax_pct));
    v_pre := v_net + v_service;
  else
    v_tax := round((v_net + v_service) * v_tax_pct / 100);
    v_pre := v_net + v_service + v_tax;
  end if;
  v_total := round(v_pre::numeric / g.rounding) * g.rounding;
  v_round := v_total - v_pre;

  -- The till showed a different total: prices changed since it loaded. Nothing is saved.
  if p ? 'expected_total' and (p ->> 'expected_total')::bigint <> v_total then
    return jsonb_build_object('error', 'Prices changed since the till loaded. The cart now shows the new prices: check the total and pay again.',
      'price_changed', true, 'total', v_total);
  end if;

  for pay in select * from jsonb_array_elements(coalesce(p -> 'payments', '[]'::jsonb)) loop
    if (pay ->> 'amount')::bigint is null or (pay ->> 'amount')::bigint <= 0 then raise exception 'Each payment needs an amount.'; end if;
    case pay ->> 'method'
      when 'cash' then if not g.pay_cash then raise exception 'Cash is switched off in Shop Settings.'; end if;
                       v_cash := v_cash + (pay ->> 'amount')::bigint;
      when 'qris' then if not g.pay_qris then raise exception 'QRIS is switched off in Shop Settings.'; end if;
                       v_noncash := v_noncash + (pay ->> 'amount')::bigint;
      when 'transfer' then if not g.pay_transfer then raise exception 'Transfer is switched off in Shop Settings.'; end if;
                       v_noncash := v_noncash + (pay ->> 'amount')::bigint;
      when 'card' then if not g.pay_card then raise exception 'Card is switched off in Shop Settings.'; end if;
                       v_noncash := v_noncash + (pay ->> 'amount')::bigint;
      else raise exception 'Unknown payment method.';
    end case;
  end loop;
  v_paid := v_cash + v_noncash;
  if v_noncash > v_total then raise exception 'QRIS, transfer and card cannot be more than the total (only cash gives change).'; end if;
  if v_paid < v_total then raise exception 'Payment is Rp % short.', replace(to_char(v_total - v_paid, 'FM999,999,999,999'), ',', '.'); end if;

  insert into pos_sale_counters (store_id, day, n) values (s.store_id, v_day, 1)
  on conflict (store_id, day) do update set n = pos_sale_counters.n + 1 returning n into v_n;
  v_number := (select code from stores where id = s.store_id) || '-' || to_char(v_day, 'YYMMDD') || '-' || lpad(v_n::text, 4, '0');

  insert into pos_sales (client_id, number, store_id, shift_id, cashier_id, subtotal, discount_pct, discount, discount_approved_by,
    service_pct, service, tax_name, tax_pct, prices_include_tax, tax, rounding, total, paid, change, customer_name, note)
  values ((p ->> 'client_id')::uuid, v_number, s.store_id, sh, s.employee_id, v_sub, v_pct, v_disc, v_approver,
    g.service_pct, v_service, g.tax_name, v_tax_pct, g.prices_include_tax, v_tax, v_round, v_total, v_paid, v_paid - v_total,
    left(coalesce(trim(p ->> 'customer_name'), ''), 80), left(coalesce(trim(p ->> 'note'), ''), 200))
  returning id into v_sale;

  insert into pos_sale_items (sale_id, product_id, name, variant, sku, quantity, unit_price, line_total)
  select v_sale, (l ->> 'product_id')::uuid, l ->> 'name', l ->> 'variant', l ->> 'sku', (l ->> 'quantity')::int,
         (l ->> 'unit_price')::bigint, (l ->> 'line_total')::bigint
  from jsonb_array_elements(lines) l;

  insert into pos_payments (sale_id, method, amount, reference)
  select v_sale, x ->> 'method', (x ->> 'amount')::bigint, left(coalesce(trim(x ->> 'reference'), ''), 60)
  from jsonb_array_elements(p -> 'payments') x;

  return pos_sale_result(v_sale);
end $$;

-- Cancel a whole sale: only in the shift it was made in, before any return, with a supervisor's PIN.
create or replace function pos_void_sale(p_session uuid, p_sale uuid, p_reason text, p_approver uuid, p_pin text) returns jsonb
language plpgsql security definer set search_path = public as $$
declare s pos_till_sessions := pos_session(p_session); sa pos_sales; v_err text;
begin
  select * into sa from pos_sales where id = p_sale for update;
  if not found or sa.store_id <> s.store_id then raise exception 'Sale not found at this shop.'; end if;
  if sa.status <> 'completed' then raise exception 'This sale is already cancelled.'; end if;
  if sa.shift_id is distinct from pos_open_shift_id(s.store_id) then raise exception 'Only sales of the open shift can be cancelled. Use a return instead.'; end if;
  if exists (select 1 from pos_returns where sale_id = p_sale) then raise exception 'This sale has a return already: it cannot be cancelled.'; end if;
  if length(trim(coalesce(p_reason, ''))) = 0 then raise exception 'Write the reason.'; end if;
  v_err := pos_approve(p_approver, p_pin, 0);
  if v_err is not null then return jsonb_build_object('error', v_err); end if;
  update pos_sales set status = 'voided', voided_at = now(), voided_by = s.employee_id, void_approved_by = p_approver, void_reason = trim(p_reason)
  where id = p_sale;
  return jsonb_build_object('ok', true);
end $$;

-- Return some items. The refund is the items' share of what the customer paid (discount and rounding included),
-- paid out of the open shift.
create or replace function pos_return_sale(p_session uuid, p_sale uuid, p_items jsonb, p_method text, p_reason text, p_approver uuid, p_pin text) returns jsonb
language plpgsql security definer set search_path = public as $$
declare s pos_till_sessions := pos_session(p_session); sa pos_sales; sh uuid; v_err text;
  it jsonb; li pos_sale_items; v_qty int; v_amt bigint; v_total bigint := 0; rid uuid; rows jsonb := '[]'::jsonb;
begin
  select * into sa from pos_sales where id = p_sale for update;
  if not found or sa.store_id <> s.store_id then raise exception 'Sale not found at this shop.'; end if;
  if sa.status <> 'completed' then raise exception 'This sale was cancelled.'; end if;
  sh := pos_open_shift_id(s.store_id);
  if sh is null then raise exception 'Open a shift first.'; end if;
  if p_method not in ('cash', 'qris', 'transfer', 'card') then raise exception 'Choose how the money goes back.'; end if;
  if length(trim(coalesce(p_reason, ''))) = 0 then raise exception 'Write the reason.'; end if;
  for it in select * from jsonb_array_elements(coalesce(p_items, '[]'::jsonb)) loop
    v_qty := coalesce((it ->> 'quantity')::int, 0);
    continue when v_qty = 0;
    select * into li from pos_sale_items where id = (it ->> 'sale_item_id')::uuid and sale_id = p_sale for update;
    if not found then raise exception 'Item not found on this sale.'; end if;
    if v_qty < 0 or li.returned_qty + v_qty > li.quantity then raise exception 'Only % of % can still be returned.', li.quantity - li.returned_qty, li.name; end if;
    v_amt := round(li.line_total::numeric * v_qty / li.quantity * sa.total / nullif(sa.subtotal, 0));
    v_total := v_total + coalesce(v_amt, 0);
    rows := rows || jsonb_build_object('id', li.id, 'quantity', v_qty, 'amount', coalesce(v_amt, 0));
  end loop;
  if jsonb_array_length(rows) = 0 then raise exception 'Choose at least one item to return.'; end if;
  v_err := pos_approve(p_approver, p_pin, 0);
  if v_err is not null then return jsonb_build_object('error', v_err); end if;
  insert into pos_returns (sale_id, store_id, shift_id, employee_id, approved_by, reason, method, amount)
  values (p_sale, s.store_id, sh, s.employee_id, p_approver, trim(p_reason), p_method, v_total) returning id into rid;
  insert into pos_return_items (return_id, sale_item_id, quantity, amount)
  select rid, (r ->> 'id')::uuid, (r ->> 'quantity')::int, (r ->> 'amount')::bigint from jsonb_array_elements(rows) r;
  update pos_sale_items t set returned_qty = t.returned_qty + (r ->> 'quantity')::int
  from jsonb_array_elements(rows) r where t.id = (r ->> 'id')::uuid;
  return jsonb_build_object('ok', true, 'amount', v_total);
end $$;

revoke all on function pos_till_allowed(uuid), pos_session(uuid), pos_approve(uuid, text, numeric), pos_open_shift_id(uuid),
  pos_sale_result(uuid) from public, anon, authenticated;
revoke all on function pos_till_login(uuid, uuid, text), pos_till_logout(uuid), pos_open_shift(uuid, bigint),
  pos_cash_move(uuid, text, bigint, text), pos_shift_summary(uuid), pos_close_shift(uuid, bigint, text),
  pos_create_sale(uuid, jsonb), pos_void_sale(uuid, uuid, text, uuid, text),
  pos_return_sale(uuid, uuid, jsonb, text, text, uuid, text) from public, anon;
grant execute on function pos_till_login(uuid, uuid, text), pos_till_logout(uuid), pos_open_shift(uuid, bigint),
  pos_cash_move(uuid, text, bigint, text), pos_shift_summary(uuid), pos_close_shift(uuid, bigint, text),
  pos_create_sale(uuid, jsonb), pos_void_sale(uuid, uuid, text, uuid, text),
  pos_return_sale(uuid, uuid, jsonb, text, text, uuid, text) to authenticated;

-- QRIS pictures live in the public product-photo bucket (a QRIS code is shown to customers anyway).

-- ── Role Access defaults ───────────────────────────────────────────────
insert into role_page_access (role, page)
select r::people_role, p from (values
  ('admin', 'pos-till'), ('admin', 'pos-sales'), ('admin', 'pos-shifts'),
  ('ops_head', 'pos-till'), ('ops_head', 'pos-sales'), ('ops_head', 'pos-shifts'),
  ('am', 'pos-till'), ('am', 'pos-sales'), ('am', 'pos-shifts'),
  ('store_device', 'pos-till')
) v(r, p)
on conflict do nothing;
