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
