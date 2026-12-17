-- Demo data for testing. All people, stores and logins here are made up.
-- Run with scripts/seed.sh, which fills in the demo password. Safe to re-run: it wipes demo rows first.

begin;

-- ── wipe ────────────────────────────────────────────────────────────────
delete from approval_log; delete from claims; delete from leave_requests;
delete from shift_changes; delete from manpower_moves; delete from store_sales_hourly;
delete from holidays where name like '%(demo)';
delete from punches; delete from meetings; delete from attendance_corrections; delete from clock_codes;
delete from schedule_weeks; delete from schedule_cells;
delete from auth.users where email like '%@arusta.demo';
update departments set leader_employee_id = null; delete from departments;
delete from employees where email like '%@arusta.demo';
delete from attendance_locations; delete from store_hours; delete from stores; delete from shift_templates;

-- ── stores & locations ─────────────────────────────────────────────────
insert into stores (code, name, area, is_test) values
  ('SDR', 'Sudirman', 'Jakarta Central', false),
  ('KMG', 'Kemang', 'Jakarta South', false),
  ('BSD', 'BSD City', 'Tangerang', false),
  ('PRC', 'Practice Store', 'Sandbox', true);

insert into attendance_locations (name, kind, store_id, lat, lng, radius_m)
select s.name, 'store', s.id, v.lat, v.lng, 100
from stores s join (values
  ('SDR', -6.2146, 106.8220), ('KMG', -6.2607, 106.8136), ('BSD', -6.3016, 106.6528), ('PRC', -6.1950, 106.8230)
) v(code, lat, lng) on v.code = s.code;
insert into attendance_locations (name, kind, lat, lng, radius_m) values
  ('Head Office', 'office', -6.2250, 106.8090, 150),
  ('Training Room', 'training', -6.2300, 106.8000, 100);

insert into store_hours (store_id, isodow, open_time, close_time, closed)
select s.id, d, case when d >= 6 then '08:00'::time else '07:00'::time end, '22:00'::time, false
from stores s cross join generate_series(1, 7) d;

-- ── shift templates ────────────────────────────────────────────────────
insert into shift_templates (name, start_time, end_time, grace_minutes, color) values
  ('Opening', '06:00', '14:00', 10, '#2dd4bf'),
  ('Middle', '10:00', '18:00', 10, '#60a5fa'),
  ('Closing', '15:00', '23:00', 10, '#f59e0b'),
  ('Short AM', '07:00', '11:00', 10, '#a78bfa'),
  ('Short PM', '18:00', '22:00', 10, '#f472b6');

-- ── employees ──────────────────────────────────────────────────────────
insert into employees (full_name, email, kind, position, ho_role, home_store_id, hire_date, first_work_day, is_test)
select v.name, v.email, v.kind::emp_kind, v.pos::position_t, v.ho_role,
  (select id from stores where code = v.store), v.hired::date, v.hired::date, coalesce(v.store = 'PRC', false)
from (values
  ('Rina Wulandari', 'rina@arusta.demo', 'barista', 'Captain', null, 'SDR', '2023-02-01'),
  ('Budi Santoso', 'budi@arusta.demo', 'barista', 'FT', null, 'SDR', '2023-06-12'),
  ('Sari Indah', 'sari@arusta.demo', 'barista', 'PT', null, 'SDR', '2024-09-02'),
  ('Dimas Pratama', 'dimas@arusta.demo', 'barista', 'JB', null, 'SDR', '2024-03-18'),
  ('Ayu Lestari', 'ayu@arusta.demo', 'barista', 'Intern', null, 'SDR', '2026-10-01'),
  ('Fajar Nugroho', 'fajar@arusta.demo', 'barista', 'Captain', null, 'KMG', '2022-11-07'),
  ('Lestari Putri', 'lestari@arusta.demo', 'barista', 'FT', null, 'KMG', '2024-01-15'),
  ('Yoga Saputra', 'yoga@arusta.demo', 'barista', 'PT', null, 'KMG', '2025-05-05'),
  ('Nadia Rahma', 'nadia@arusta.demo', 'barista', 'JB', null, 'KMG', '2025-02-10'),
  ('Hendra Wijaya', 'hendra@arusta.demo', 'barista', 'FT', null, 'BSD', '2023-08-21'),
  ('Putri Amelia', 'putri@arusta.demo', 'barista', 'PT', null, 'BSD', '2025-07-01'),
  ('Agus Setiawan', 'agus@arusta.demo', 'barista', 'PT', null, 'BSD', '2025-11-03'),
  ('Tester Satu', 'tester@arusta.demo', 'barista', 'PT', null, 'PRC', '2026-01-01'),
  ('Maya Kusuma', 'maya@arusta.demo', 'ho', 'HO', 'People & Talent Lead', null, '2022-04-04'),
  ('Andre Halim', 'andre@arusta.demo', 'ho', 'HO', 'Finance Officer', null, '2024-05-20'),
  ('Dewi Anggraini', 'dewi@arusta.demo', 'ho', 'HO', 'Finance Manager', null, '2021-09-13')
) v(name, email, kind, pos, ho_role, store, hired);

-- ── logins ─────────────────────────────────────────────────────────────
create or replace function pg_temp.login(p_email text, p_name text, p_role people_role, p_stores text[])
returns void language plpgsql as $$
declare v_id uuid := gen_random_uuid();
begin
  insert into auth.users (instance_id, id, aud, role, email, encrypted_password, email_confirmed_at,
    raw_app_meta_data, raw_user_meta_data, created_at, updated_at,
    confirmation_token, recovery_token, email_change, email_change_token_new, email_change_token_current,
    phone_change, phone_change_token, reauthentication_token)
  values ('00000000-0000-0000-0000-000000000000', v_id, 'authenticated', 'authenticated', p_email,
    extensions.crypt('__DEMO_PASSWORD__', extensions.gen_salt('bf')), now(),
    '{"provider":"email","providers":["email"]}', jsonb_build_object('name', p_name), now(), now(),
    '', '', '', '', '', '', '', '');
  insert into auth.identities (id, provider_id, user_id, identity_data, provider, last_sign_in_at, created_at, updated_at)
  values (gen_random_uuid(), v_id::text, v_id,
    jsonb_build_object('sub', v_id::text, 'email', p_email, 'email_verified', true), 'email', now(), now(), now());
  insert into user_profiles (user_id, email, display_name, people_role) values (v_id, p_email, p_name, p_role);
  insert into user_store_scopes (user_id, store_id) select v_id, id from stores where code = any(p_stores);
end $$;

select pg_temp.login('admin@arusta.demo', 'Demo Admin', 'admin', '{}');
select pg_temp.login('maya@arusta.demo', 'Maya Kusuma', 'pt', '{}');
select pg_temp.login('rudi.am@arusta.demo', 'Rudi (Area Manager)', 'am', '{SDR,KMG}');
select pg_temp.login('device.sudirman@arusta.demo', 'Sudirman counter', 'store_device', '{SDR}');
select pg_temp.login('rina@arusta.demo', 'Rina Wulandari', 'staff', '{}');
select pg_temp.login('budi@arusta.demo', 'Budi Santoso', 'staff', '{}');
select pg_temp.login('sari@arusta.demo', 'Sari Indah', 'staff', '{}');
select pg_temp.login('andre@arusta.demo', 'Andre Halim', 'staff', '{}');
select pg_temp.login('dewi@arusta.demo', 'Dewi Anggraini', 'staff', '{}');

-- ── schedule: last week, this week, next week ─────────────────────────
-- Each person gets a rotating pattern; one day off per week.
insert into schedule_cells (employee_id, work_date, store_id, template_id, is_day_off)
select e.id, d::date, e.home_store_id,
  case when (extract(isodow from d)::int + e.rn) % 7 = 0 then null
       else (select id from shift_templates t where t.name = (
         case when e.position in ('PT', 'JB', 'Intern') and e.rn % 2 = 0
              then (array['Short AM', 'Short PM'])[1 + (extract(doy from d)::int % 2)]
              else (array['Opening', 'Middle', 'Closing'])[1 + ((extract(doy from d)::int + e.rn) % 3)] end)) end,
  (extract(isodow from d)::int + e.rn) % 7 = 0
from (select *, row_number() over (order by email)::int as rn from employees where kind = 'barista') e
cross join generate_series(week_of(wib_today()) - 7, week_of(wib_today()) + 13, interval '1 day') d;

-- Today: make sure the demo login baristas have a shift around now, so clock-in can be tried.
update schedule_cells set template_id = null, is_day_off = false,
  start_time = date_trunc('hour', (now() at time zone 'Asia/Jakarta')::time + interval '30 minutes')::time,
  end_time = date_trunc('hour', (now() at time zone 'Asia/Jakarta')::time + interval '30 minutes')::time + interval '6 hours'
where work_date = wib_today()
  and employee_id in (select id from employees where email in ('rina@arusta.demo', 'budi@arusta.demo', 'sari@arusta.demo'))
  and date_trunc('hour', (now() at time zone 'Asia/Jakarta')::time + interval '30 minutes')::time < '17:00';

-- Lock last week (final).
insert into schedule_weeks (store_id, week_start, locked_at)
select id, week_of(wib_today()) - 7, now() from stores;

-- ── punches for past days (so reports have something to show) ────────
-- Mostly on time; a few late, one GPS issue, one missing clock-out, one absent.
insert into punches (employee_id, kind, at, work_date, schedule_cell_id, store_id, location_id, place, lat, lng,
                     distance_m, gps_flag, selfie_path, photo_flag, source, review_status, face_result, liveness, spoof)
select r.employee_id, k.kind,
  case when k.kind = 'in' then r.sched_start + make_interval(mins => m.in_off)
       else r.sched_end + make_interval(mins => m.out_off) end,
  r.work_date, r.cell_id, r.store_id,
  case when m.gps then null else l.id end, l.name,
  l.lat + case when m.gps then 0.01 else 0.0002 end, l.lng,
  case when m.gps then 1100 else 25 end, m.gps,
  null, false, 'store_code', case when m.gps then 'flagged' else 'ok' end, 'skipped', 'skipped', 'skipped'
from schedule_resolved r
join attendance_locations l on l.store_id = r.store_id
cross join lateral (select
  abs(hashtext(r.cell_id::text)) % 20 as h) hh
cross join lateral (select
  case when hh.h = 0 then 35 when hh.h = 1 then 12 when hh.h = 2 then 80 else -8 + hh.h % 7 end as in_off,
  case when hh.h = 3 then 40 else 2 + hh.h % 9 end as out_off,
  hh.h = 4 as gps,
  hh.h = 5 as no_out,
  hh.h = 6 as absent) m
cross join (values ('in'), ('out')) k(kind)
where not r.is_day_off and r.work_date < wib_today()
  and not m.absent and not (k.kind = 'out' and m.no_out);

-- Late clock-outs (more than 15 min after the end) wait for a review decision.
update punches p set late_out_status = 'pending'
from schedule_resolved r
where r.cell_id = p.schedule_cell_id and p.kind = 'out' and p.at > r.sched_end + interval '15 minutes';

-- ── departments: the "direct boss" rule ───────────────────────────────
insert into departments (name) values ('Head Office');
insert into departments (name, parent_id, leader_employee_id) values
  ('People & Talent', (select id from departments where name = 'Head Office'), (select id from employees where email = 'maya@arusta.demo')),
  ('Finance', (select id from departments where name = 'Head Office'), (select id from employees where email = 'dewi@arusta.demo'));
update employees set department_id = (select id from departments where name = 'People & Talent') where email = 'maya@arusta.demo';
update employees set department_id = (select id from departments where name = 'Finance') where email in ('andre@arusta.demo', 'dewi@arusta.demo');

-- ── a company holiday 6 days ago: baristas who clocked in earn a PH day ──
insert into holidays (holiday_date, name, kind) values (wib_today() - 6, 'Company anniversary (demo)', 'company');

-- ── leave ──────────────────────────────────────────────────────────────
-- Fajar was on approved leave yesterday (his punches that day are removed so it shows On Leave).
delete from punches where work_date = wib_today() - 1 and employee_id = (select id from employees where email = 'fajar@arusta.demo');
insert into leave_requests (employee_id, type_id, start_date, end_date, days, reason, status, step, boss_employee_id, submitted_at, decided_at)
select e.id, (select id from leave_types where code = v.code), v.f, v.t, leave_days(e.id, v.f, v.t), v.reason, v.status, v.step,
  (select id from employees where email = v.boss), now() - interval '2 days', case when v.status = 'approved' then now() - interval '1 day' end
from (values
  ('fajar@arusta.demo', 'ANNUAL', wib_today() - 1, wib_today() - 1, 'Family event', 'approved', 'am', null),
  ('budi@arusta.demo', 'ANNUAL', week_of(wib_today()) + 7, week_of(wib_today()) + 8, 'Going home to Bandung', 'approved', 'am', null),
  ('lestari@arusta.demo', 'ANNUAL', wib_today() + 10, wib_today() + 11, 'Short holiday', 'submitted', 'am', null),
  ('rina@arusta.demo', 'ANNUAL', wib_today() + 3, wib_today() + 3, 'Personal matter', 'submitted', 'am', null),
  ('andre@arusta.demo', 'ANNUAL', wib_today() + 14, wib_today() + 15, 'Wedding of a friend', 'submitted', 'boss', 'dewi@arusta.demo')
) v(email, code, f, t, reason, status, step, boss)
join employees e on e.email = v.email;
insert into approval_log (entity, entity_id, at, actor, action, step)
select 'leave', r.id, r.submitted_at, (select user_id from user_profiles u where u.email = e.email), 'submitted', r.step
from leave_requests r join employees e on e.id = r.employee_id;
insert into approval_log (entity, entity_id, at, actor, action, step)
select 'leave', r.id, r.decided_at, (select user_id from user_profiles where email = 'rudi.am@arusta.demo'), 'approved', r.step
from leave_requests r where r.status = 'approved';

-- ── claims ─────────────────────────────────────────────────────────────
insert into claims (employee_id, store_id, title, status, step, boss_employee_id, submitted_at, decided_at)
select e.id, e.home_store_id, v.title, v.status, v.step, (select id from employees where email = v.boss),
  now() - interval '1 day', case when v.status = 'approved' then now() end
from (values
  ('rina@arusta.demo', 'Milk and cups restock', 'submitted', 'am', null),
  ('hendra@arusta.demo', 'Deep clean after flooding', 'approved', null, null),
  ('andre@arusta.demo', 'Taxi to the tax office', 'submitted', 'boss', 'dewi@arusta.demo')
) v(email, title, status, step, boss)
join employees e on e.email = v.email;
insert into claim_receipts (claim_id, type_id, spent_on, amount, remark, line_status, approved_amount, sort)
select c.id, (select id from claim_types where name = v.type), wib_today() - v.ago, v.amount, v.remark,
  case when c.status = 'approved' then 'approved' else 'pending' end, case when c.status = 'approved' then v.amount end, v.n
from (values
  ('Milk and cups restock', 1, 'Store supplies', 2, 350000, 'Fresh milk 12 L, emergency'),
  ('Milk and cups restock', 2, 'Transport', 2, 45000, 'Ojek to the supplier'),
  ('Deep clean after flooding', 1, 'Cleaning', 5, 120000, 'Cleaning service 2 hours'),
  ('Taxi to the tax office', 1, 'Transport', 3, 150000, 'Return trip')
) v(title, n, type, ago, amount, remark)
join claims c on c.title = v.title;
insert into approval_log (entity, entity_id, at, actor, action)
select 'claim', c.id, c.submitted_at, (select user_id from user_profiles u where u.email = e.email), 'submitted'
from claims c join employees e on e.id = c.employee_id;

-- ── Phase 3: sales by hour (made up), a temporary move, shift changes ──
insert into store_sales_hourly (store_id, sale_date, hour, items, revenue)
select s.id, d::date, c.h,
  greatest(0, round(f.k * c.v * case when extract(isodow from d) >= 6 then 1.25 else 1 end * (0.85 + random() * 0.3)))::int, 0
from stores s
join (values ('SDR', 1.2), ('KMG', 1.0), ('BSD', 0.7)) f(code, k) on f.code = s.code
cross join generate_series(wib_today() - 28, wib_today() - 1, interval '1 day') d
cross join (values (7, 10), (8, 22), (9, 18), (10, 12), (11, 14), (12, 24), (13, 22), (14, 12), (15, 11),
                   (16, 15), (17, 20), (18, 16), (19, 12), (20, 8), (21, 5)) c(h, v)
where not (extract(isodow from d) >= 6 and c.h < 8);
update store_sales_hourly set revenue = items * (26000 + (hour % 3) * 2000);

-- Yoga (Kemang) is lent to Sudirman for Wednesday–Friday next week.
insert into manpower_moves (employee_id, kind, from_store_id, to_store_id, start_date, end_date, note, created_by)
select e.id, 'temporary', e.home_store_id, (select id from stores where code = 'SDR'),
  week_of(wib_today()) + 9, week_of(wib_today()) + 11, 'Sudirman short-staffed during the bazaar',
  (select user_id from user_profiles where email = 'rudi.am@arusta.demo')
from employees e where e.email = 'yoga@arusta.demo';
update schedule_cells c set store_id = m.to_store_id
from manpower_moves m where m.employee_id = c.employee_id and c.work_date between m.start_date and m.end_date;

create function pg_temp.as_user(p_email text) returns void language sql as $f$
  select set_config('request.jwt.claims', json_build_object('sub', (select id from auth.users where email = p_email), 'role', 'authenticated')::text, true)
$f$;
do $$
declare d date; c uuid; v_id uuid;
begin
  -- Rina asks to swap with Budi (waiting for the area manager).
  perform pg_temp.as_user('rina@arusta.demo');
  for d in select g::date from generate_series(wib_today() + 2, wib_today() + 10, interval '1 day') g loop
    select x.employee_id into c from change_candidates(d) x join employees e on e.id = x.employee_id
      where x.working and e.email = 'budi@arusta.demo';
    if c is not null then perform request_shift_change(d, 'swap', c, 'Family event in the morning'); exit; end if;
  end loop;
  -- Sari asks Budi to cover; the area manager said yes, now it waits for Budi.
  c := null;
  perform pg_temp.as_user('sari@arusta.demo');
  for d in select g::date from generate_series(wib_today() + 2, wib_today() + 12, interval '1 day') g loop
    select x.employee_id into c from change_candidates(d) x join employees e on e.id = x.employee_id
      where not x.working and e.email = 'budi@arusta.demo';
    if c is not null then
      v_id := request_shift_change(d, 'cover', c, 'Exam at campus');
      perform pg_temp.as_user('rudi.am@arusta.demo');
      perform decide_shift_change(v_id, true, null);
      exit;
    end if;
  end loop;
  perform set_config('request.jwt.claims', '', true);
end $$;

commit;
