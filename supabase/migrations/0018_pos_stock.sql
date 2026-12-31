-- POS step 5: stock.
-- Stock on hand per shop, a ledger of every change, and documents for receiving, transfers between shops,
-- waste and stock counts, plus suppliers and purchase orders.
-- Sales take stock automatically (the item itself and its recipe ingredients). Online, a sale that would take
-- stock below zero is refused; an offline sale sent later is kept (the customer already paid) and may go below zero.
-- Only managers record stock: Admin, Ops Head, and an Area Manager for their own shops. Shop tablets only read it.

-- ── Tables ──────────────────────────────────────────────────────────────
create table if not exists pos_stock (
  store_id uuid not null references stores(id) on delete cascade,
  product_id uuid not null references pos_products(id) on delete cascade,
  quantity numeric(14,3) not null default 0,
  updated_at timestamptz not null default now(),
  primary key (store_id, product_id)
);

create table if not exists pos_suppliers (
  id uuid primary key default gen_random_uuid(),
  name text not null unique check (length(trim(name)) between 1 and 80),
  phone text check (phone is null or length(phone) <= 30),
  note text check (note is null or length(note) <= 300),
  active boolean not null default true,
  created_at timestamptz not null default now()
);

create table if not exists pos_purchase_orders (
  id uuid primary key default gen_random_uuid(),
  number text not null unique,
  store_id uuid not null references stores(id),
  supplier_id uuid not null references pos_suppliers(id),
  status text not null default 'ordered' check (status in ('draft', 'ordered', 'partly_received', 'received', 'cancelled')),
  expected_date date,
  note text check (note is null or length(note) <= 300),
  created_by uuid references auth.users(id),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create index if not exists pos_po_store on pos_purchase_orders (store_id, created_at desc);

create table if not exists pos_po_items (
  id uuid primary key default gen_random_uuid(),
  po_id uuid not null references pos_purchase_orders(id) on delete cascade,
  product_id uuid not null references pos_products(id),
  quantity numeric(14,3) not null check (quantity > 0),
  cost bigint not null default 0 check (cost >= 0),
  received_qty numeric(14,3) not null default 0 check (received_qty >= 0),
  unique (po_id, product_id)
);

create table if not exists pos_stock_docs (
  id uuid primary key default gen_random_uuid(),
  number text not null unique,
  kind text not null check (kind in ('receive', 'transfer', 'waste', 'count', 'opening')),
  store_id uuid not null references stores(id),
  to_store_id uuid references stores(id),
  status text not null default 'done' check (status in ('done', 'sent', 'received', 'cancelled')),
  supplier_id uuid references pos_suppliers(id),
  po_id uuid references pos_purchase_orders(id),
  note text check (note is null or length(note) <= 300),
  value bigint not null default 0,            -- rupiah at cost (count: value of the difference)
  created_by uuid references auth.users(id),
  created_at timestamptz not null default now(),
  received_by uuid references auth.users(id),
  received_at timestamptz,
  check ((kind = 'transfer') = (to_store_id is not null)),
  check (to_store_id is distinct from store_id)
);
create index if not exists pos_stock_docs_store on pos_stock_docs (store_id, created_at desc);
create index if not exists pos_stock_docs_to on pos_stock_docs (to_store_id, status);

create table if not exists pos_stock_doc_items (
  id uuid primary key default gen_random_uuid(),
  doc_id uuid not null references pos_stock_docs(id) on delete cascade,
  product_id uuid not null references pos_products(id),
  quantity numeric(14,3) not null,            -- received / sent / wasted; for a count: what was counted
  expected numeric(14,3),                     -- count only: what the system had
  cost bigint not null default 0,
  reason text check (reason is null or length(reason) <= 120),
  unique (doc_id, product_id)
);

-- Every change to stock, with its cause.
create table if not exists pos_stock_moves (
  id bigint generated always as identity primary key,
  store_id uuid not null references stores(id),
  product_id uuid not null references pos_products(id),
  change numeric(14,3) not null,
  balance numeric(14,3) not null,
  kind text not null check (kind in ('sale', 'void', 'return', 'receive', 'transfer_out', 'transfer_in', 'transfer_back', 'waste', 'count', 'opening')),
  sale_id uuid references pos_sales(id),
  doc_id uuid references pos_stock_docs(id),
  cost bigint not null default 0,             -- per unit at the time
  created_by uuid,
  created_at timestamptz not null default now()
);
create index if not exists pos_stock_moves_item on pos_stock_moves (store_id, product_id, created_at desc);
create index if not exists pos_stock_moves_sale on pos_stock_moves (sale_id);

create table if not exists pos_stock_counters (prefix text primary key, n int not null default 0);

-- ── Who can read ────────────────────────────────────────────────────────
-- Stock on hand: the shop's managers and its tablet. Everything with costs and history: managers only.
create or replace function pos_stock_reader(p_store uuid) returns boolean
language sql stable security definer set search_path = public as $$
  select coalesce(my_role() in ('admin', 'ops_head', 'pt') or (my_role() = 'am' and can_store(p_store)), false)
$$;
create or replace function pos_stock_manager(p_store uuid) returns boolean
language sql stable security definer set search_path = public as $$
  select coalesce(my_role() in ('admin', 'ops_head') or (my_role() = 'am' and can_store(p_store)), false)
$$;

do $$
declare t text;
begin
  foreach t in array array['pos_stock', 'pos_suppliers', 'pos_purchase_orders', 'pos_po_items', 'pos_stock_docs', 'pos_stock_doc_items', 'pos_stock_moves'] loop
    execute format('alter table %I enable row level security', t);
    execute format('revoke all on %I from anon', t);
    execute format('grant select on %I to authenticated', t);
    execute format('revoke insert, update, delete on %I from authenticated', t);
    execute format('drop policy if exists read on %I', t);
  end loop;
end $$;
alter table pos_stock_counters enable row level security;
revoke all on pos_stock_counters from anon, authenticated;

create policy read on pos_stock for select to authenticated
  using (pos_stock_reader(store_id) or (my_role() = 'store_device' and can_store(store_id)));
create policy read on pos_suppliers for select to authenticated using (my_role() in ('admin', 'ops_head', 'pt', 'am'));
create policy read on pos_purchase_orders for select to authenticated using (pos_stock_reader(store_id));
create policy read on pos_po_items for select to authenticated
  using (exists (select 1 from pos_purchase_orders o where o.id = po_id and pos_stock_reader(o.store_id)));
create policy read on pos_stock_docs for select to authenticated
  using (pos_stock_reader(store_id) or (to_store_id is not null and pos_stock_reader(to_store_id)));
create policy read on pos_stock_doc_items for select to authenticated
  using (exists (select 1 from pos_stock_docs d where d.id = doc_id and (pos_stock_reader(d.store_id) or (d.to_store_id is not null and pos_stock_reader(d.to_store_id)))));
create policy read on pos_stock_moves for select to authenticated using (pos_stock_reader(store_id));

-- ── Helpers (not callable from the app) ────────────────────────────────
-- Counted in stock: marked "tracks stock" and not a frame model that has colour / size versions.
create or replace function pos_stockable(p_product uuid) returns boolean
language sql stable security definer set search_path = public as $$
  select exists (select 1 from pos_products p where p.id = p_product and p.tracks_stock
    and not exists (select 1 from pos_products v where v.variant_of = p.id))
$$;

create or replace function pos_item_name(p_product uuid) returns text
language sql stable security definer set search_path = public as $$
  select p.name || coalesce(' (' || nullif(concat_ws(' ', p.variant_color, p.variant_size), '') || ')', '') from pos_products p where p.id = p_product
$$;

create or replace function pos_fmt_qty(n numeric) returns text
language sql immutable as $$ select rtrim(rtrim(to_char(n, 'FM999999990.999'), '0'), '.') $$;

/** Changes stock and writes the ledger. Refuses to go below zero unless p_allow_negative. Returns the new balance. */
create or replace function pos_stock_apply(p_store uuid, p_product uuid, p_change numeric, p_kind text,
  p_sale uuid, p_doc uuid, p_allow_negative boolean, p_for text default null) returns numeric
language plpgsql security definer set search_path = public as $$
declare v_bal numeric; v_cost bigint; v_unit text;
begin
  if p_change = 0 then return null; end if;
  insert into pos_stock (store_id, product_id, quantity) values (p_store, p_product, p_change)
  on conflict (store_id, product_id) do update set quantity = pos_stock.quantity + excluded.quantity, updated_at = now()
  returning quantity into v_bal;
  if v_bal < 0 and p_change < 0 and not p_allow_negative then
    select unit into v_unit from pos_products where id = p_product;
    if p_for is not null then
      raise exception 'Not enough % for % (% % left). Record the delivery in Stock first.',
        pos_item_name(p_product), p_for, pos_fmt_qty(v_bal - p_change), v_unit;
    end if;
    raise exception 'Not enough stock of % (% % left).', pos_item_name(p_product), pos_fmt_qty(v_bal - p_change), v_unit;
  end if;
  select coalesce((select cost from pos_product_costs where product_id = p_product), 0) into v_cost;
  insert into pos_stock_moves (store_id, product_id, change, balance, kind, sale_id, doc_id, cost, created_by)
  values (p_store, p_product, p_change, v_bal, p_kind, p_sale, p_doc, v_cost, auth.uid());
  return v_bal;
end $$;

create or replace function pos_next_number(p_prefix text) returns text
language plpgsql security definer set search_path = public as $$
declare v int;
begin
  insert into pos_stock_counters (prefix, n) values (p_prefix, 1)
  on conflict (prefix) do update set n = pos_stock_counters.n + 1 returning n into v;
  return p_prefix || '-' || lpad(v::text, 4, '0');
end $$;

do $$
declare f text;
begin
  foreach f in array array['pos_stockable(uuid)', 'pos_item_name(uuid)', 'pos_stock_apply(uuid,uuid,numeric,text,uuid,uuid,boolean,text)', 'pos_next_number(text)'] loop
    execute format('revoke all on function %s from public, anon, authenticated', f);
  end loop;
end $$;

-- ── Sales take stock ───────────────────────────────────────────────────
create or replace function pos_sale_item_stock() returns trigger
language plpgsql security definer set search_path = public as $$
declare s pos_sales; r record; v_name text;
begin
  select * into s from pos_sales where id = new.sale_id;
  v_name := new.name || coalesce(' (' || nullif(new.variant, '') || ')', '');
  if pos_stockable(new.product_id) then
    perform pos_stock_apply(s.store_id, new.product_id, -new.quantity, 'sale', s.id, null, s.sold_offline);
  end if;
  for r in select ri.component_id, ri.quantity from pos_recipe_items ri where ri.product_id = new.product_id loop
    if pos_stockable(r.component_id) then
      perform pos_stock_apply(s.store_id, r.component_id, -(r.quantity * new.quantity), 'sale', s.id, null, s.sold_offline, v_name);
    end if;
  end loop;
  return new;
end $$;
drop trigger if exists stock on pos_sale_items;
create trigger stock after insert on pos_sale_items for each row execute function pos_sale_item_stock();

-- A cancelled sale puts back everything it took.
create or replace function pos_sale_void_stock() returns trigger
language plpgsql security definer set search_path = public as $$
declare m record;
begin
  if new.status = 'voided' and old.status <> 'voided' then
    for m in select product_id, sum(change) as taken from pos_stock_moves where sale_id = new.id and kind = 'sale' group by product_id loop
      perform pos_stock_apply(new.store_id, m.product_id, -m.taken, 'void', new.id, null, true);
    end loop;
  end if;
  return new;
end $$;
drop trigger if exists stock on pos_sales;
create trigger stock after update of status on pos_sales for each row execute function pos_sale_void_stock();

-- A returned item goes back on the shelf. Recipe ingredients already used do not come back.
create or replace function pos_return_item_stock() returns trigger
language plpgsql security definer set search_path = public as $$
declare li pos_sale_items; v_store uuid;
begin
  select * into li from pos_sale_items where id = new.sale_item_id;
  select store_id into v_store from pos_sales where id = li.sale_id;
  if pos_stockable(li.product_id) then
    perform pos_stock_apply(v_store, li.product_id, new.quantity, 'return', li.sale_id, null, true);
  end if;
  return new;
end $$;
drop trigger if exists stock on pos_return_items;
create trigger stock after insert on pos_return_items for each row execute function pos_return_item_stock();

-- ── Documents ──────────────────────────────────────────────────────────
create or replace function pos_store_code(p_store uuid) returns text
language sql stable security definer set search_path = public as $$ select code from stores where id = p_store $$;

/** Checks the lines of a stock document and returns them merged per product. */
create or replace function pos_doc_lines(p_items jsonb, p_allow_zero boolean) returns table (product_id uuid, qty numeric, cost bigint, reason text)
language plpgsql stable security definer set search_path = public as $$
declare r jsonb;
begin
  if jsonb_typeof(p_items) <> 'array' or jsonb_array_length(p_items) = 0 then raise exception 'Add at least one item.'; end if;
  if jsonb_array_length(p_items) > 300 then raise exception 'Too many lines (300 at most).'; end if;
  for r in select * from jsonb_array_elements(p_items) loop
    if not pos_stockable((r ->> 'product_id')::uuid) then raise exception 'Only stock-counted items can be used here.'; end if;
    if (r ->> 'qty') is null or (r ->> 'qty')::numeric < 0 or (not p_allow_zero and (r ->> 'qty')::numeric = 0) then
      raise exception 'Enter a quantity for %.', pos_item_name((r ->> 'product_id')::uuid);
    end if;
    if (r ->> 'qty')::numeric > 1000000 then raise exception 'The quantity for % is too large.', pos_item_name((r ->> 'product_id')::uuid); end if;
  end loop;
  if (select count(distinct x ->> 'product_id') from jsonb_array_elements(p_items) x) <> jsonb_array_length(p_items) then
    raise exception 'An item is listed twice. Put it on one line.';
  end if;
  return query select (x ->> 'product_id')::uuid, (x ->> 'qty')::numeric, greatest(0, coalesce(nullif(x ->> 'cost', '')::bigint, 0)),
    nullif(left(trim(coalesce(x ->> 'reason', '')), 120), '') from jsonb_array_elements(p_items) x;
end $$;
revoke all on function pos_doc_lines(jsonb, boolean) from public, anon, authenticated;

/** Goods in from a supplier (optionally against a purchase order). The cost entered becomes the item's cost. */
create or replace function pos_stock_receive(p jsonb) returns jsonb
language plpgsql security definer set search_path = public as $$
declare v_store uuid := (p ->> 'store_id')::uuid; v_po pos_purchase_orders; d uuid; v_num text; l record; v_val bigint := 0;
begin
  if not pos_stock_manager(v_store) then raise exception 'Only a manager of this shop can record stock.'; end if;
  if nullif(p ->> 'po_id', '') is not null then
    select * into v_po from pos_purchase_orders where id = (p ->> 'po_id')::uuid for update;
    if not found or v_po.store_id <> v_store then raise exception 'This purchase order is for another shop.'; end if;
    if v_po.status not in ('ordered', 'partly_received') then raise exception 'This purchase order is not open.'; end if;
  end if;
  v_num := pos_next_number('RCV-' || pos_store_code(v_store));
  insert into pos_stock_docs (number, kind, store_id, supplier_id, po_id, note, created_by)
  values (v_num, 'receive', v_store, coalesce(nullif(p ->> 'supplier_id', '')::uuid, v_po.supplier_id), v_po.id,
          nullif(left(trim(coalesce(p ->> 'note', '')), 300), ''), auth.uid())
  returning id into d;
  for l in select * from pos_doc_lines(p -> 'items', false) loop
    if l.cost > 0 then
      insert into pos_product_costs (product_id, cost) values (l.product_id, l.cost)
      on conflict (product_id) do update set cost = excluded.cost;
    end if;
    insert into pos_stock_doc_items (doc_id, product_id, quantity, cost)
    values (d, l.product_id, l.qty, coalesce(nullif(l.cost, 0), (select cost from pos_product_costs where product_id = l.product_id), 0));
    perform pos_stock_apply(v_store, l.product_id, l.qty, 'receive', null, d, true);
    if v_po.id is not null then
      update pos_po_items set received_qty = received_qty + l.qty where po_id = v_po.id and product_id = l.product_id;
    end if;
  end loop;
  select coalesce(sum(round(quantity * cost)), 0) into v_val from pos_stock_doc_items where doc_id = d;
  update pos_stock_docs set value = v_val where id = d;
  if v_po.id is not null then
    update pos_purchase_orders set updated_at = now(),
      status = case when not exists (select 1 from pos_po_items where po_id = v_po.id and received_qty < quantity) then 'received' else 'partly_received' end
    where id = v_po.id;
  end if;
  return jsonb_build_object('id', d, 'number', v_num, 'value', v_val);
end $$;

/** Broken, expired or used for testing. Every line needs a reason. */
create or replace function pos_stock_waste(p jsonb) returns jsonb
language plpgsql security definer set search_path = public as $$
declare v_store uuid := (p ->> 'store_id')::uuid; d uuid; v_num text; l record; v_val bigint;
begin
  if not pos_stock_manager(v_store) then raise exception 'Only a manager of this shop can record stock.'; end if;
  v_num := pos_next_number('WST-' || pos_store_code(v_store));
  insert into pos_stock_docs (number, kind, store_id, note, created_by)
  values (v_num, 'waste', v_store, nullif(left(trim(coalesce(p ->> 'note', '')), 300), ''), auth.uid()) returning id into d;
  for l in select * from pos_doc_lines(p -> 'items', false) loop
    if l.reason is null then raise exception 'Give a reason for %.', pos_item_name(l.product_id); end if;
    insert into pos_stock_doc_items (doc_id, product_id, quantity, cost, reason)
    values (d, l.product_id, l.qty, coalesce((select cost from pos_product_costs where product_id = l.product_id), 0), l.reason);
    perform pos_stock_apply(v_store, l.product_id, -l.qty, 'waste', null, d, false);
  end loop;
  select coalesce(sum(round(quantity * cost)), 0) into v_val from pos_stock_doc_items where doc_id = d;
  update pos_stock_docs set value = v_val where id = d;
  return jsonb_build_object('id', d, 'number', v_num, 'value', v_val);
end $$;

/** A stock count: what was counted replaces what the system had. Items not listed stay as they are. */
create or replace function pos_stock_count(p jsonb) returns jsonb
language plpgsql security definer set search_path = public as $$
declare v_store uuid := (p ->> 'store_id')::uuid; d uuid; v_num text; l record; v_have numeric; v_val bigint;
begin
  if not pos_stock_manager(v_store) then raise exception 'Only a manager of this shop can record stock.'; end if;
  v_num := pos_next_number('CNT-' || pos_store_code(v_store));
  insert into pos_stock_docs (number, kind, store_id, note, created_by)
  values (v_num, 'count', v_store, nullif(left(trim(coalesce(p ->> 'note', '')), 300), ''), auth.uid()) returning id into d;
  for l in select * from pos_doc_lines(p -> 'items', true) loop
    select quantity into v_have from pos_stock where store_id = v_store and product_id = l.product_id for update;
    v_have := coalesce(v_have, 0);
    insert into pos_stock_doc_items (doc_id, product_id, quantity, expected, cost)
    values (d, l.product_id, l.qty, v_have, coalesce((select cost from pos_product_costs where product_id = l.product_id), 0));
    perform pos_stock_apply(v_store, l.product_id, l.qty - v_have, 'count', null, d, true);
  end loop;
  select coalesce(sum(round((quantity - expected) * cost)), 0) into v_val from pos_stock_doc_items where doc_id = d;
  update pos_stock_docs set value = v_val where id = d;
  return jsonb_build_object('id', d, 'number', v_num, 'value', v_val,
    'lines', (select count(*) from pos_stock_doc_items where doc_id = d and quantity <> expected));
end $$;

/** Sends stock to another shop. It leaves this shop now and arrives when the other shop confirms. */
create or replace function pos_stock_transfer(p jsonb) returns jsonb
language plpgsql security definer set search_path = public as $$
declare v_store uuid := (p ->> 'store_id')::uuid; v_to uuid := (p ->> 'to_store_id')::uuid; d uuid; v_num text; l record; v_val bigint;
begin
  if not pos_stock_manager(v_store) then raise exception 'Only a manager of this shop can record stock.'; end if;
  if v_to is null or v_to = v_store or not exists (select 1 from stores where id = v_to and active) then raise exception 'Choose the shop to send to.'; end if;
  v_num := pos_next_number('TRF-' || pos_store_code(v_store));
  insert into pos_stock_docs (number, kind, store_id, to_store_id, status, note, created_by)
  values (v_num, 'transfer', v_store, v_to, 'sent', nullif(left(trim(coalesce(p ->> 'note', '')), 300), ''), auth.uid()) returning id into d;
  for l in select * from pos_doc_lines(p -> 'items', false) loop
    insert into pos_stock_doc_items (doc_id, product_id, quantity, cost)
    values (d, l.product_id, l.qty, coalesce((select cost from pos_product_costs where product_id = l.product_id), 0));
    perform pos_stock_apply(v_store, l.product_id, -l.qty, 'transfer_out', null, d, false);
  end loop;
  select coalesce(sum(round(quantity * cost)), 0) into v_val from pos_stock_doc_items where doc_id = d;
  update pos_stock_docs set value = v_val where id = d;
  return jsonb_build_object('id', d, 'number', v_num, 'value', v_val);
end $$;

/** The receiving shop confirms a transfer arrived (stock goes in), or the sender takes it back before that. */
create or replace function pos_stock_transfer_finish(p_doc uuid, p_action text) returns jsonb
language plpgsql security definer set search_path = public as $$
declare d pos_stock_docs; l record;
begin
  select * into d from pos_stock_docs where id = p_doc and kind = 'transfer' for update;
  if not found then raise exception 'Transfer not found.'; end if;
  if d.status <> 'sent' then raise exception 'This transfer was already %.', d.status; end if;
  if p_action = 'receive' then
    if not pos_stock_manager(d.to_store_id) then raise exception 'Only a manager of the receiving shop can confirm it.'; end if;
    for l in select product_id, quantity from pos_stock_doc_items where doc_id = d.id loop
      perform pos_stock_apply(d.to_store_id, l.product_id, l.quantity, 'transfer_in', null, d.id, true);
    end loop;
    update pos_stock_docs set status = 'received', received_by = auth.uid(), received_at = now() where id = d.id;
  elsif p_action = 'cancel' then
    if not pos_stock_manager(d.store_id) then raise exception 'Only a manager of the sending shop can take it back.'; end if;
    for l in select product_id, quantity from pos_stock_doc_items where doc_id = d.id loop
      perform pos_stock_apply(d.store_id, l.product_id, l.quantity, 'transfer_back', null, d.id, true);
    end loop;
    update pos_stock_docs set status = 'cancelled', received_by = auth.uid(), received_at = now() where id = d.id;
  else raise exception 'Unknown action.';
  end if;
  return jsonb_build_object('id', d.id, 'number', d.number);
end $$;

-- ── Suppliers and purchase orders ──────────────────────────────────────
create or replace function pos_save_supplier(p_id uuid, p_name text, p_phone text, p_note text, p_active boolean) returns uuid
language plpgsql security definer set search_path = public as $$
declare v uuid;
begin
  if not is_pos_admin() then raise exception 'Only an Admin or Ops Head can change suppliers.'; end if;
  if exists (select 1 from pos_suppliers where lower(name) = lower(trim(p_name)) and id is distinct from p_id) then
    raise exception 'A supplier with this name already exists.';
  end if;
  if p_id is null then
    insert into pos_suppliers (name, phone, note, active) values (trim(p_name), nullif(trim(p_phone), ''), nullif(trim(p_note), ''), coalesce(p_active, true)) returning id into v;
  else
    update pos_suppliers set name = trim(p_name), phone = nullif(trim(p_phone), ''), note = nullif(trim(p_note), ''), active = coalesce(p_active, true)
    where id = p_id returning id into v;
    if v is null then raise exception 'Supplier not found.'; end if;
  end if;
  return v;
end $$;

/** Creates or edits a purchase order. It can be edited until goods start arriving. */
create or replace function pos_save_po(p jsonb) returns jsonb
language plpgsql security definer set search_path = public as $$
declare v_store uuid := (p ->> 'store_id')::uuid; o pos_purchase_orders; v uuid; v_num text; r jsonb;
  v_status text := coalesce(p ->> 'status', 'ordered');
begin
  if not pos_stock_manager(v_store) then raise exception 'Only a manager of this shop can make purchase orders.'; end if;
  if v_status not in ('draft', 'ordered') then raise exception 'Unknown status.'; end if;
  if not exists (select 1 from pos_suppliers where id = (p ->> 'supplier_id')::uuid and active) then raise exception 'Choose a supplier.'; end if;
  perform 1 from pos_doc_lines(p -> 'items', false);
  if nullif(p ->> 'id', '') is not null then
    select * into o from pos_purchase_orders where id = (p ->> 'id')::uuid for update;
    if not found then raise exception 'Purchase order not found.'; end if;
    if not pos_stock_manager(o.store_id) then raise exception 'Only a manager of this shop can change it.'; end if;
    if o.status not in ('draft', 'ordered') or exists (select 1 from pos_po_items where po_id = o.id and received_qty > 0) then
      raise exception 'Goods already arrived for this order: it cannot be changed.';
    end if;
    update pos_purchase_orders set store_id = v_store, supplier_id = (p ->> 'supplier_id')::uuid, status = v_status,
      expected_date = nullif(p ->> 'expected_date', '')::date, note = nullif(left(trim(coalesce(p ->> 'note', '')), 300), ''), updated_at = now()
    where id = o.id;
    delete from pos_po_items where po_id = o.id;
    v := o.id; v_num := o.number;
  else
    v_num := pos_next_number('PO-' || pos_store_code(v_store));
    insert into pos_purchase_orders (number, store_id, supplier_id, status, expected_date, note, created_by)
    values (v_num, v_store, (p ->> 'supplier_id')::uuid, v_status, nullif(p ->> 'expected_date', '')::date,
            nullif(left(trim(coalesce(p ->> 'note', '')), 300), ''), auth.uid())
    returning id into v;
  end if;
  for r in select * from jsonb_array_elements(p -> 'items') loop
    insert into pos_po_items (po_id, product_id, quantity, cost)
    values (v, (r ->> 'product_id')::uuid, (r ->> 'qty')::numeric, greatest(0, coalesce(nullif(r ->> 'cost', '')::bigint, 0)));
  end loop;
  return jsonb_build_object('id', v, 'number', v_num);
end $$;

create or replace function pos_cancel_po(p_id uuid) returns void
language plpgsql security definer set search_path = public as $$
declare o pos_purchase_orders;
begin
  select * into o from pos_purchase_orders where id = p_id for update;
  if not found then raise exception 'Purchase order not found.'; end if;
  if not pos_stock_manager(o.store_id) then raise exception 'Only a manager of this shop can change it.'; end if;
  if o.status in ('received', 'cancelled') then raise exception 'This order is already %.', o.status; end if;
  -- An order that partly arrived is closed: what arrived stays.
  update pos_purchase_orders set status = case when o.status = 'partly_received' then 'received' else 'cancelled' end, updated_at = now() where id = p_id;
end $$;

-- Audit trail for suppliers and orders (stock documents and moves are themselves the record).
do $$
declare t text;
begin
  foreach t in array array['pos_suppliers', 'pos_purchase_orders'] loop
    execute format('drop trigger if exists audit on %I', t);
    execute format('create trigger audit after insert or update or delete on %I for each row execute function pos_audit_row()', t);
  end loop;
end $$;

revoke all on function pos_stock_receive(jsonb), pos_stock_waste(jsonb), pos_stock_count(jsonb), pos_stock_transfer(jsonb),
  pos_stock_transfer_finish(uuid, text), pos_save_supplier(uuid, text, text, text, boolean), pos_save_po(jsonb), pos_cancel_po(uuid) from public, anon;
grant execute on function pos_stock_receive(jsonb), pos_stock_waste(jsonb), pos_stock_count(jsonb), pos_stock_transfer(jsonb),
  pos_stock_transfer_finish(uuid, text), pos_save_supplier(uuid, text, text, text, boolean), pos_save_po(jsonb), pos_cancel_po(uuid) to authenticated;

-- ── Pages ──────────────────────────────────────────────────────────────
insert into role_page_access (role, page)
select r::people_role, p from (values
  ('admin', 'pos-stock'), ('admin', 'pos-stock-docs'), ('admin', 'pos-purchase'),
  ('ops_head', 'pos-stock'), ('ops_head', 'pos-stock-docs'), ('ops_head', 'pos-purchase'),
  ('am', 'pos-stock'), ('am', 'pos-stock-docs'), ('am', 'pos-purchase'),
  ('store_device', 'pos-stock')
) v(r, p)
on conflict do nothing;
