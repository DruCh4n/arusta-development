-- POS demo data (test data only). Safe to run again.
-- Usage: DEMO_PIN='……' scripts/seed-pos.sh   (the PIN is never committed)

-- An optical shop next to the coffee stores, so the optical module (step 7) has a home.
insert into stores (code, name, area, is_test) values ('KGO', 'Kelapa Gading Optical', 'Jakarta North', false)
on conflict (code) do nothing;
insert into attendance_locations (name, kind, store_id, lat, lng, radius_m)
select s.name, 'store', s.id, -6.1580, 106.9080, 100 from stores s
where s.code = 'KGO' and not exists (select 1 from attendance_locations l where l.store_id = s.id);
insert into store_hours (store_id, isodow, open_time, close_time, closed)
select s.id, d, '10:00'::time, '21:00'::time, false from stores s cross join generate_series(1, 7) d
where s.code = 'KGO'
on conflict do nothing;

insert into employees (full_name, email, kind, position, home_store_id, hire_date, first_work_day)
select v.name, v.email, 'barista', v.pos::position_t, (select id from stores where code = 'KGO'), v.hired::date, v.hired::date
from (values
  ('Lina Hartono', 'lina@arusta.demo', 'Captain', '2024-03-04'),
  ('Kevin Tanoto', 'kevin@arusta.demo', 'FT', '2025-01-13')
) v(name, email, pos, hired)
on conflict (email) do nothing;

-- POS on for the shops; the practice store stays off until someone switches it on.
insert into pos_store_settings (store_id, enabled, shop_type, receipt_header)
select s.id, s.code <> 'PRC', case when s.code = 'KGO' then 'optical' else 'cafe' end, v.hdr
from stores s join (values
  ('SDR', 'Jl. Jend. Sudirman 21, Jakarta · 021-555-0101'),
  ('KMG', 'Jl. Kemang Raya 8, Jakarta · 021-555-0102'),
  ('BSD', 'BSD Green Office Park, Tangerang · 021-555-0103'),
  ('KGO', 'Jl. Boulevard Raya 12, Kelapa Gading · 021-555-0104'),
  ('PRC', 'Practice store')
) v(code, hdr) on v.code = s.code
on conflict (store_id) do nothing;

-- Optical shops charge VAT rather than restaurant tax.
update pos_store_settings set tax_pct = 11 where shop_type = 'optical' and tax_pct is null;

-- Cashiers: Captains supervise (up to 50% discount), everyone else sells with up to 10%.
-- Interns can't sell yet. Everyone gets the same demo PIN.
insert into pos_cashiers (employee_id, can_sell, is_supervisor, max_discount_pct, pin_hash, pin_set_at)
select e.id, e.position <> 'Intern', e.position = 'Captain', case when e.position = 'Captain' then 50 else 10 end,
  extensions.crypt('__DEMO_PIN__', extensions.gen_salt('bf', 8)), now()
from employees e join stores s on s.id = e.home_store_id
where e.active and e.kind = 'barista' and not s.is_test
on conflict (employee_id) do nothing;

-- ── Step 2: demo catalog ───────────────────────────────────────────────
insert into pos_categories (name, shop_type, sort_order) values
  ('Coffee', 'cafe', 1), ('Non-coffee', 'cafe', 2), ('Food', 'cafe', 3), ('Ingredients', 'cafe', 9),
  ('Frames', 'optical', 1), ('Lenses', 'optical', 2), ('Contact lenses', 'optical', 3), ('Accessories', 'optical', 4)
on conflict (name) do nothing;

-- Ingredients and supplies (counted in stock, not sold on the till).
insert into pos_products (category_id, name, sku, price, unit, on_menu, tracks_stock, min_stock, emoji)
select (select id from pos_categories where name = 'Ingredients'), v.name, v.sku, 0, v.unit, false, true, v.min, v.emoji
from (values
  ('Espresso beans', 'ING-BEAN', 'g', 2000, '🫘'), ('Fresh milk', 'ING-MILK', 'ml', 5000, '🥛'),
  ('Oat milk', 'ING-OAT', 'ml', 2000, '🌾'), ('Palm sugar syrup', 'ING-AREN', 'ml', 1000, '🍯'),
  ('Matcha powder', 'ING-MATCHA', 'g', 300, '🍵'), ('Chocolate powder', 'ING-CHOC', 'g', 500, '🍫'),
  ('Cup 12 oz', 'SUP-CUP12', 'pcs', 200, '🥤')
) v(name, sku, unit, min, emoji)
on conflict (sku) do nothing;

-- Menu items. Croissant and banana bread are counted as they are (no recipe).
insert into pos_products (category_id, name, sku, price, unit, on_menu, tracks_stock, min_stock, emoji)
select (select id from pos_categories where name = v.cat), v.name, v.sku, v.price, 'pcs', true, v.track, v.min, v.emoji
from (values
  ('Coffee', 'Espresso', 'CF-ESP', 22000, false, 0, '☕'), ('Coffee', 'Americano', 'CF-AME', 25000, false, 0, '☕'),
  ('Coffee', 'Cafe Latte', 'CF-LAT', 32000, false, 0, '🥛'), ('Coffee', 'Cappuccino', 'CF-CAP', 32000, false, 0, '☕'),
  ('Coffee', 'Oat Latte', 'CF-OAT', 38000, false, 0, '🌾'), ('Coffee', 'Kopi Susu Gula Aren', 'CF-KSA', 28000, false, 0, '🧋'),
  ('Non-coffee', 'Matcha Latte', 'NC-MAT', 35000, false, 0, '🍵'), ('Non-coffee', 'Chocolate', 'NC-CHO', 30000, false, 0, '🍫'),
  ('Food', 'Butter Croissant', 'FD-CRO', 25000, true, 10, '🥐'), ('Food', 'Banana Bread', 'FD-BAN', 22000, true, 8, '🍌')
) v(cat, name, sku, price, track, min, emoji)
on conflict (sku) do nothing;

insert into pos_recipe_items (product_id, component_id, quantity)
select p.id, c.id, v.qty
from (values
  ('CF-ESP', 'ING-BEAN', 18), ('CF-ESP', 'SUP-CUP12', 1),
  ('CF-AME', 'ING-BEAN', 18), ('CF-AME', 'SUP-CUP12', 1),
  ('CF-LAT', 'ING-BEAN', 18), ('CF-LAT', 'ING-MILK', 200), ('CF-LAT', 'SUP-CUP12', 1),
  ('CF-CAP', 'ING-BEAN', 18), ('CF-CAP', 'ING-MILK', 150), ('CF-CAP', 'SUP-CUP12', 1),
  ('CF-OAT', 'ING-BEAN', 18), ('CF-OAT', 'ING-OAT', 200), ('CF-OAT', 'SUP-CUP12', 1),
  ('CF-KSA', 'ING-BEAN', 18), ('CF-KSA', 'ING-MILK', 150), ('CF-KSA', 'ING-AREN', 25), ('CF-KSA', 'SUP-CUP12', 1),
  ('NC-MAT', 'ING-MATCHA', 5), ('NC-MAT', 'ING-MILK', 200), ('NC-MAT', 'SUP-CUP12', 1),
  ('NC-CHO', 'ING-CHOC', 25), ('NC-CHO', 'ING-MILK', 200), ('NC-CHO', 'SUP-CUP12', 1)
) v(p, c, qty)
join pos_products p on p.sku = v.p join pos_products c on c.sku = v.c
on conflict do nothing;

-- Optical: frame models with colour / size versions, lenses (made to order, no stock), contact lenses, accessories.
insert into pos_products (category_id, name, sku, price, unit, on_menu, tracks_stock, min_stock, emoji)
select (select id from pos_categories where name = v.cat), v.name, v.sku, v.price, v.unit, true, v.track, v.min, v.emoji
from (values
  ('Frames', 'Aero Square', 'FR-AERO', 850000, 'pcs', true, 1, '👓'), ('Frames', 'Classic Round', 'FR-ROUND', 650000, 'pcs', true, 1, '👓'),
  ('Lenses', 'Single vision 1.56', 'LN-SV156', 450000, 'pair', false, 0, '🔍'), ('Lenses', 'Blue-cut 1.60', 'LN-BC160', 750000, 'pair', false, 0, '🔵'),
  ('Lenses', 'Progressive 1.67', 'LN-PR167', 2500000, 'pair', false, 0, '🔭'),
  ('Contact lenses', 'Monthly contact lenses (box of 6)', 'CL-MON6', 185000, 'box', true, 5, '👁️'),
  ('Accessories', 'Lens cleaner spray', 'AC-SPRAY', 35000, 'pcs', true, 5, '🧴'), ('Accessories', 'Hard case', 'AC-CASE', 50000, 'pcs', true, 5, '🧳')
) v(cat, name, sku, price, unit, track, min, emoji)
on conflict (sku) do nothing;

insert into pos_products (category_id, name, sku, price, unit, on_menu, tracks_stock, min_stock, emoji, variant_of, variant_color, variant_size)
select m.category_id, m.name, v.sku, v.price, 'pcs', false, true, 1, m.emoji, m.id, v.color, v.size
from (values
  ('FR-AERO', 'FR-AERO-BK52', 'Black', '52', null::bigint), ('FR-AERO', 'FR-AERO-TT52', 'Tortoise', '52', null),
  ('FR-AERO', 'FR-AERO-BK54', 'Black', '54', 900000),
  ('FR-ROUND', 'FR-ROUND-GD49', 'Gold', '49', null), ('FR-ROUND', 'FR-ROUND-SV49', 'Silver', '49', null)
) v(model, sku, color, size, price)
join pos_products m on m.sku = v.model
on conflict (sku) do nothing;

-- Costs (managers see these; used for profit later).
insert into pos_product_costs (product_id, cost)
select p.id, v.cost from (values
  ('ING-BEAN', 250), ('ING-MILK', 22), ('ING-OAT', 45), ('ING-AREN', 40), ('ING-MATCHA', 900), ('ING-CHOC', 120), ('SUP-CUP12', 1500),
  ('FD-CRO', 11000), ('FD-BAN', 8000),
  ('FR-AERO-BK52', 320000), ('FR-AERO-TT52', 320000), ('FR-AERO-BK54', 340000), ('FR-ROUND-GD49', 240000), ('FR-ROUND-SV49', 240000),
  ('LN-SV156', 150000), ('LN-BC160', 280000), ('LN-PR167', 1100000), ('CL-MON6', 95000), ('AC-SPRAY', 12000), ('AC-CASE', 18000)
) v(sku, cost) join pos_products p on p.sku = v.sku
on conflict (product_id) do nothing;

-- BSD City charges a little more for milk drinks; Kemang has no banana bread.
insert into pos_store_prices (store_id, product_id, price, available)
select s.id, p.id, v.price, v.avail from (values
  ('BSD', 'CF-LAT', 34000::bigint, true), ('BSD', 'CF-CAP', 34000, true), ('BSD', 'CF-OAT', 40000, true),
  ('KMG', 'FD-BAN', null, false)
) v(store, sku, price, avail)
join stores s on s.code = v.store join pos_products p on p.sku = v.sku
on conflict do nothing;

-- ── Step 5: opening stock (test data) ──────────────────────────────────
-- One "opening" document per shop, only when the shop has no stock yet. A few items start low to show the alerts.
do $$
declare s record; d uuid; r record; v_val bigint;
begin
  for s in select st.id, st.code, ps.shop_type from stores st join pos_store_settings ps on ps.store_id = st.id
           where ps.enabled and not exists (select 1 from pos_stock where store_id = st.id) loop
    insert into pos_stock_docs (number, kind, store_id, note)
    values (pos_next_number('OPN-' || s.code), 'opening', s.id, 'Opening stock (demo)') returning id into d;
    for r in select p.id, v.qty from (values
        ('cafe', 'ING-BEAN', 6000), ('cafe', 'ING-MILK', 24000), ('cafe', 'ING-OAT', 6000), ('cafe', 'ING-AREN', 3000),
        ('cafe', 'ING-CHOC', 2000), ('cafe', 'ING-MATCHA', 1000), ('cafe', 'SUP-CUP12', 600),
        ('cafe', 'FD-CRO', case when s.code = 'SDR' then 6 else 24 end), ('cafe', 'FD-BAN', 12),
        ('optical', 'FR-AERO-BK52', 3), ('optical', 'FR-AERO-TT52', 2), ('optical', 'FR-AERO-BK54', 1),
        ('optical', 'FR-ROUND-GD49', 2), ('optical', 'FR-ROUND-SV49', 3),
        ('optical', 'CL-MON6', 10), ('optical', 'AC-CASE', 15), ('optical', 'AC-SPRAY', 4)
      ) v(shop, sku, qty) join pos_products p on p.sku = v.sku where v.shop = s.shop_type loop
      insert into pos_stock_doc_items (doc_id, product_id, quantity, cost)
      values (d, r.id, r.qty, coalesce((select cost from pos_product_costs where product_id = r.id), 0));
      perform pos_stock_apply(s.id, r.id, r.qty, 'opening', null, d, true);
    end loop;
    select coalesce(sum(round(quantity * cost)), 0) into v_val from pos_stock_doc_items where doc_id = d;
    update pos_stock_docs set value = v_val where id = d;
  end loop;
  insert into pos_suppliers (name, phone, note) values
    ('Kopi Nusantara Roastery', '0812-0000-1101', 'Beans, weekly'),
    ('Susu Segar Lembang', '0812-0000-1102', 'Fresh and oat milk, twice a week'),
    ('Bakery Mentari', '0812-0000-1103', 'Croissant and banana bread, daily'),
    ('Kemasan Jaya', '0812-0000-1104', 'Cups and lids'),
    ('Optik Supply Indonesia', '0812-0000-1105', 'Frames, contact lenses, accessories')
  on conflict (name) do nothing;
end $$;
