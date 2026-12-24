-- POS step 2: products.
-- Categories (optionally for one shop type), products (menu items, ingredients and supplies),
-- frame models with colour / size versions, recipes, per-store prices and availability, and costs
-- (managers only). Photos sit in a public bucket: product photos are not private.
-- Re-run after 0004 (0004 drops every policy).
set check_function_bodies = off;

create table if not exists pos_categories (
  id uuid primary key default gen_random_uuid(),
  name text not null unique check (length(trim(name)) between 1 and 40),
  shop_type text check (shop_type in ('cafe', 'optical', 'retail')),   -- empty = every shop
  sort_order integer not null default 0,
  active boolean not null default true,
  created_at timestamptz not null default now()
);

create table if not exists pos_products (
  id uuid primary key default gen_random_uuid(),
  category_id uuid references pos_categories(id),
  name text not null check (length(trim(name)) between 1 and 80),
  sku text unique check (sku is null or length(sku) between 1 and 40),
  price bigint check (price >= 0),             -- rupiah; a version with no price uses its model's
  unit text not null default 'pcs' check (unit in ('pcs', 'g', 'ml', 'kg', 'l', 'box', 'pair', 'pack')),
  on_menu boolean not null default true,       -- sold on the till (ingredients and supplies are not)
  tracks_stock boolean not null default false, -- counted in stock (step 5)
  min_stock numeric(14,3) not null default 0 check (min_stock >= 0),
  emoji text check (emoji is null or length(emoji) <= 8),
  photo_path text,
  variant_of uuid references pos_products(id),  -- set on a colour / size version of a frame model
  variant_color text check (variant_color is null or length(variant_color) <= 30),
  variant_size text check (variant_size is null or length(variant_size) <= 20),
  active boolean not null default true,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint pos_products_model_price check (variant_of is not null or price is not null),
  constraint pos_products_variant_shape check (variant_of is null or (variant_color is not null or variant_size is not null)),
  constraint pos_products_not_self check (variant_of is distinct from id)
);
create index if not exists pos_products_cat on pos_products (category_id);
create index if not exists pos_products_variant on pos_products (variant_of);

-- What a sold item uses up. Components are stock-tracked products.
create table if not exists pos_recipe_items (
  product_id uuid not null references pos_products(id) on delete cascade,
  component_id uuid not null references pos_products(id),
  quantity numeric(14,3) not null check (quantity > 0),
  primary key (product_id, component_id),
  check (product_id <> component_id)
);

-- A store's own price and whether it sells the item at all.
create table if not exists pos_store_prices (
  store_id uuid not null references stores(id) on delete cascade,
  product_id uuid not null references pos_products(id) on delete cascade,
  price bigint check (price >= 0),             -- empty = the product's price
  available boolean not null default true,
  primary key (store_id, product_id)
);

-- Purchase cost per unit: managers only (store tablets and staff never read it).
create table if not exists pos_product_costs (
  product_id uuid primary key references pos_products(id) on delete cascade,
  cost bigint not null default 0 check (cost >= 0),
  updated_at timestamptz not null default now()
);

do $$
declare t text;
begin
  foreach t in array array['pos_products', 'pos_product_costs'] loop
    execute format('drop trigger if exists touch on %I', t);
    execute format('create trigger touch before update on %I for each row execute function pos_touch()', t);
  end loop;
  foreach t in array array['pos_categories', 'pos_products', 'pos_store_prices', 'pos_product_costs'] loop
    execute format('drop trigger if exists audit on %I', t);
    execute format('create trigger audit after insert or update or delete on %I for each row execute function pos_audit_row()', t);
  end loop;
end $$;

-- pos_audit_row names a row by employee_id / store_id / id; recipe rows and costs use product_id.
create or replace function pos_audit_row() returns trigger
language plpgsql security definer set search_path = public as $$
declare
  o jsonb := case when tg_op in ('UPDATE', 'DELETE') then to_jsonb(old) - 'pin_hash' - 'failed_pins' - 'updated_at' end;
  n jsonb := case when tg_op in ('INSERT', 'UPDATE') then to_jsonb(new) - 'pin_hash' - 'failed_pins' - 'updated_at' end;
begin
  if tg_op = 'UPDATE' and o = n and (to_jsonb(old) ->> 'pin_hash') is not distinct from (to_jsonb(new) ->> 'pin_hash') then return new; end if;
  insert into audit_log (actor, entity, entity_id, action, before, after)
  values (auth.uid(), tg_table_name,
          coalesce(coalesce(n, o) ->> 'employee_id', coalesce(n, o) ->> 'product_id', coalesce(n, o) ->> 'id',
                   coalesce(n, o) ->> 'store_id'),
          lower(tg_op), o, n);
  return coalesce(new, old);
end $$;

-- ── Privacy rules ───────────────────────────────────────────────────────
do $$
declare t text;
begin
  foreach t in array array['pos_categories', 'pos_products', 'pos_recipe_items', 'pos_store_prices', 'pos_product_costs'] loop
    execute format('alter table %I enable row level security', t);
    execute format('revoke all on %I from anon', t);
    execute format('grant select on %I to authenticated', t);
    execute format('revoke insert, update, delete on %I from authenticated', t);
    execute format('drop policy if exists read on %I', t);
  end loop;
end $$;
-- Catalog: everyone signed in can read (the till needs it). Changes only through the functions below.
create policy read on pos_categories for select to authenticated using (true);
create policy read on pos_products for select to authenticated using (true);
create policy read on pos_recipe_items for select to authenticated using (true);
create policy read on pos_store_prices for select to authenticated using (true);
create policy read on pos_product_costs for select to authenticated using (is_manager());

-- ── Saving ──────────────────────────────────────────────────────────────
create or replace function pos_save_category(p_id uuid, p_name text, p_shop_type text, p_sort integer, p_active boolean)
returns uuid language plpgsql security definer set search_path = public as $$
declare v uuid;
begin
  if not is_pos_admin() then raise exception 'Only an Admin or Ops Head can change products.'; end if;
  if nullif(trim(p_name), '') is null then raise exception 'Give the category a name.'; end if;
  if p_id is null then
    insert into pos_categories (name, shop_type, sort_order, active) values (trim(p_name), nullif(p_shop_type, ''), coalesce(p_sort, 0), coalesce(p_active, true))
    returning id into v;
  else
    update pos_categories set name = trim(p_name), shop_type = nullif(p_shop_type, ''), sort_order = coalesce(p_sort, 0),
      active = coalesce(p_active, true) where id = p_id returning id into v;
    if v is null then raise exception 'Category not found.'; end if;
  end if;
  return v;
exception when unique_violation then raise exception 'There is already a category called %.', trim(p_name);
end $$;

-- One product with its cost, recipe and colour / size versions, saved together.
-- p: {id?, category_id, name, sku, price, cost, unit, on_menu, tracks_stock, min_stock, emoji, photo_path, active,
--     recipe: [{component_id, quantity}], variants: [{id?, color, size, sku, price, cost, active}]}
create or replace function pos_save_product(p jsonb)
returns uuid language plpgsql security definer set search_path = public as $$
declare
  v uuid := nullif(p ->> 'id', '')::uuid;
  r jsonb; x jsonb; vid uuid; n int := 0; kept uuid[] := '{}';
  has_variants boolean := jsonb_array_length(coalesce(p -> 'variants', '[]')) > 0;
begin
  if not is_pos_admin() then raise exception 'Only an Admin or Ops Head can change products.'; end if;
  if nullif(trim(p ->> 'name'), '') is null then raise exception 'Give the product a name.'; end if;
  if (p ->> 'price') is null or (p ->> 'price')::bigint < 0 then raise exception 'Give the product a price (0 or more).'; end if;
  if v is not null and exists (select 1 from pos_products where id = v and variant_of is not null) then
    raise exception 'Open the frame model to change one of its versions.';
  end if;

  if v is null then
    insert into pos_products (category_id, name, sku, price, unit, on_menu, tracks_stock, min_stock, emoji, photo_path, active)
    values (nullif(p ->> 'category_id', '')::uuid, trim(p ->> 'name'), nullif(trim(p ->> 'sku'), ''), (p ->> 'price')::bigint,
      coalesce(p ->> 'unit', 'pcs'), coalesce((p ->> 'on_menu')::boolean, true), coalesce((p ->> 'tracks_stock')::boolean, false),
      coalesce((p ->> 'min_stock')::numeric, 0), nullif(p ->> 'emoji', ''), nullif(p ->> 'photo_path', ''), coalesce((p ->> 'active')::boolean, true))
    returning id into v;
  else
    update pos_products set category_id = nullif(p ->> 'category_id', '')::uuid, name = trim(p ->> 'name'),
      sku = nullif(trim(p ->> 'sku'), ''), price = (p ->> 'price')::bigint, unit = coalesce(p ->> 'unit', 'pcs'),
      on_menu = coalesce((p ->> 'on_menu')::boolean, true), tracks_stock = coalesce((p ->> 'tracks_stock')::boolean, false),
      min_stock = coalesce((p ->> 'min_stock')::numeric, 0), emoji = nullif(p ->> 'emoji', ''),
      photo_path = nullif(p ->> 'photo_path', ''), active = coalesce((p ->> 'active')::boolean, true)
    where id = v;
    if not found then raise exception 'Product not found.'; end if;
  end if;

  insert into pos_product_costs (product_id, cost) values (v, coalesce((p ->> 'cost')::bigint, 0))
  on conflict (product_id) do update set cost = excluded.cost;

  -- Recipe: replaced as a whole. A frame model with versions has no recipe (each version is its own stock).
  delete from pos_recipe_items where product_id = v;
  if not has_variants then
    for r in select * from jsonb_array_elements(coalesce(p -> 'recipe', '[]')) loop
      if not exists (select 1 from pos_products c where c.id = (r ->> 'component_id')::uuid and c.tracks_stock and c.variant_of is null) then
        raise exception 'Recipe items must be stock-counted products (ingredients or supplies).';
      end if;
      if (r ->> 'component_id')::uuid = v then raise exception 'A product cannot use itself.'; end if;
      if exists (select 1 from pos_recipe_items i where i.product_id = (r ->> 'component_id')::uuid) then
        raise exception 'A recipe item cannot have its own recipe.';
      end if;
      insert into pos_recipe_items (product_id, component_id, quantity) values (v, (r ->> 'component_id')::uuid, (r ->> 'quantity')::numeric)
      on conflict (product_id, component_id) do update set quantity = pos_recipe_items.quantity + excluded.quantity;
    end loop;
  end if;
  if exists (select 1 from pos_recipe_items where component_id = v) and exists (select 1 from pos_recipe_items where product_id = v) then
    raise exception 'This product is used in another recipe, so it cannot have a recipe of its own.';
  end if;

  -- Versions: kept (never deleted, they will have sales and stock); a removed one is switched off.
  for x in select * from jsonb_array_elements(coalesce(p -> 'variants', '[]')) loop
    n := n + 1;
    if nullif(trim(x ->> 'color'), '') is null and nullif(trim(x ->> 'size'), '') is null then
      raise exception 'Version % needs a colour or a size.', n;
    end if;
    vid := nullif(x ->> 'id', '')::uuid;
    if vid is null then
      insert into pos_products (category_id, name, sku, price, unit, on_menu, tracks_stock, min_stock, emoji, variant_of, variant_color, variant_size, active)
      values (nullif(p ->> 'category_id', '')::uuid, trim(p ->> 'name'), nullif(trim(x ->> 'sku'), ''), nullif(x ->> 'price', '')::bigint,
        coalesce(p ->> 'unit', 'pcs'), false, coalesce((p ->> 'tracks_stock')::boolean, false), coalesce((p ->> 'min_stock')::numeric, 0),
        nullif(p ->> 'emoji', ''), v, nullif(trim(x ->> 'color'), ''), nullif(trim(x ->> 'size'), ''), coalesce((x ->> 'active')::boolean, true))
      returning id into vid;
    else
      update pos_products set category_id = nullif(p ->> 'category_id', '')::uuid, name = trim(p ->> 'name'),
        sku = nullif(trim(x ->> 'sku'), ''), price = nullif(x ->> 'price', '')::bigint, unit = coalesce(p ->> 'unit', 'pcs'),
        tracks_stock = coalesce((p ->> 'tracks_stock')::boolean, false), min_stock = coalesce((p ->> 'min_stock')::numeric, 0),
        emoji = nullif(p ->> 'emoji', ''), variant_color = nullif(trim(x ->> 'color'), ''), variant_size = nullif(trim(x ->> 'size'), ''),
        active = coalesce((x ->> 'active')::boolean, true)
      where id = vid and variant_of = v;
      if not found then raise exception 'Version % does not belong to this model.', n; end if;
    end if;
    kept := kept || vid;
    insert into pos_product_costs (product_id, cost) values (vid, coalesce(nullif(x ->> 'cost', '')::bigint, (p ->> 'cost')::bigint, 0))
    on conflict (product_id) do update set cost = excluded.cost;
  end loop;
  -- Versions left out of the list are switched off.
  update pos_products set active = false where variant_of = v and active and id <> all (kept);
  return v;
exception when unique_violation then raise exception 'That product code (SKU) is already used.';
end $$;

-- Store prices for one store: [{product_id, price (empty = product price), available}].
create or replace function pos_save_store_prices(p_store uuid, p_rows jsonb)
returns integer language plpgsql security definer set search_path = public as $$
declare x jsonb; n int := 0;
begin
  if not is_pos_admin() then raise exception 'Only an Admin or Ops Head can change prices.'; end if;
  if not exists (select 1 from stores where id = p_store) then raise exception 'Store not found.'; end if;
  for x in select * from jsonb_array_elements(coalesce(p_rows, '[]')) loop
    if nullif(x ->> 'price', '') is null and coalesce((x ->> 'available')::boolean, true) then
      delete from pos_store_prices where store_id = p_store and product_id = (x ->> 'product_id')::uuid;
    else
      insert into pos_store_prices (store_id, product_id, price, available)
      values (p_store, (x ->> 'product_id')::uuid, nullif(x ->> 'price', '')::bigint, coalesce((x ->> 'available')::boolean, true))
      on conflict (store_id, product_id) do update set price = excluded.price, available = excluded.available;
    end if;
    n := n + 1;
  end loop;
  return n;
end $$;

revoke all on function pos_save_category(uuid, text, text, integer, boolean), pos_save_product(jsonb), pos_save_store_prices(uuid, jsonb) from public, anon;
grant execute on function pos_save_category(uuid, text, text, integer, boolean), pos_save_product(jsonb), pos_save_store_prices(uuid, jsonb) to authenticated;

-- ── Product photos (public bucket; only POS admins upload or remove) ────
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('pos-products', 'pos-products', true, 1048576, array['image/jpeg', 'image/png', 'image/webp'])
on conflict (id) do update set public = true, file_size_limit = excluded.file_size_limit, allowed_mime_types = excluded.allowed_mime_types;
drop policy if exists "pos photos upload" on storage.objects;
drop policy if exists "pos photos remove" on storage.objects;
create policy "pos photos upload" on storage.objects for insert to authenticated with check (bucket_id = 'pos-products' and is_pos_admin());
create policy "pos photos remove" on storage.objects for delete to authenticated using (bucket_id = 'pos-products' and is_pos_admin());
-- Removing a file needs read access to it too (the bucket is public anyway).
drop policy if exists "pos photos read" on storage.objects;
create policy "pos photos read" on storage.objects for select to authenticated using (bucket_id = 'pos-products');

-- ── Role Access defaults ───────────────────────────────────────────────
insert into role_page_access (role, page)
select r::people_role, p from (values
  ('admin', 'pos-products'), ('admin', 'pos-categories'), ('admin', 'pos-prices'),
  ('ops_head', 'pos-products'), ('ops_head', 'pos-categories'), ('ops_head', 'pos-prices'),
  ('am', 'pos-products'), ('am', 'pos-prices')
) v(r, p)
on conflict do nothing;
