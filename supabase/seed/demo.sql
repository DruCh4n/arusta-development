-- Demo data for testing. All people, stores and logins here are made up.
-- Run with scripts/seed.sh, which fills in the demo password. Safe to re-run: it wipes demo rows first.

begin;

-- ── wipe ────────────────────────────────────────────────────────────────
delete from outbox; delete from contract_documents; delete from probation_reviews; delete from onboarding_forms; delete from applications;
update contract_templates set last_number = 0;
delete from approval_log; delete from claims; delete from leave_requests;
delete from certificates; delete from photo_requests; delete from data_change_requests; delete from offboarding;
delete from asset_requests; delete from asset_events; delete from assets;
update warnings set replaced_by = null; delete from warnings; update contracts set replaced_by = null; delete from contracts;
delete from promotions; delete from employee_documents;
delete from shift_changes; delete from manpower_moves; delete from store_sales_hourly;
delete from holidays where name like '%(demo)';
delete from face_checks; delete from punches; delete from meetings; delete from attendance_corrections; delete from clock_codes;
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

-- ── Phase 4: employee lifecycle (all made up) ─────────────────────────
insert into ho_roles (name) values ('People & Talent Lead'), ('Finance Officer'), ('Finance Manager'), ('Operations Lead'), ('Marketing Officer')
on conflict do nothing;

-- Personal details: some filled, some left empty so Data Completeness has work to show.
update employees e set birth_date = v.b::date, phone = v.ph, nik = v.nik, npwp = v.npwp, bpjs_kes = v.kes, bpjs_tk = v.tk,
  bank_name = v.bank, bank_account = v.acct, address = v.addr, emergency_name = v.en, emergency_phone = v.ep
from (values
  ('rina@arusta.demo', '1996-03-14', '0812-1000-0001', '3171000000000001', '11.111.111.1-001.000', '0001000001', '1000000001', 'BCA', '1234500001', 'Jl. Contoh No. 1, Jakarta', 'Ibu Rina', '0812-1000-1001'),
  ('budi@arusta.demo', '1995-07-02', null, null, null, '0001000002', null, 'Mandiri', null, null, null, null),
  ('sari@arusta.demo', '2001-11-20', '0812-1000-0003', '3171000000000003', null, '0001000003', '1000000003', null, null, 'Jl. Contoh No. 3, Jakarta', 'Bapak Sari', '0812-1000-1003'),
  ('dimas@arusta.demo', '1999-01-30', '0812-1000-0004', null, null, null, null, 'BRI', '1234500004', null, null, null),
  ('fajar@arusta.demo', '1993-05-09', '0812-1000-0006', '3171000000000006', '11.111.111.1-006.000', '0001000006', '1000000006', 'BCA', '1234500006', 'Jl. Contoh No. 6, Jakarta', 'Ibu Fajar', '0812-1000-1006'),
  ('lestari@arusta.demo', '1997-09-25', '0812-1000-0007', '3171000000000007', null, '0001000007', '1000000007', 'BNI', '1234500007', 'Jl. Contoh No. 7, Jakarta', null, null),
  ('yoga@arusta.demo', '2002-02-17', '0812-1000-0008', null, null, null, null, null, null, null, null, null),
  ('hendra@arusta.demo', '1994-12-01', '0812-1000-0010', '3171000000000010', '11.111.111.1-010.000', '0001000010', '1000000010', 'BCA', '1234500010', 'Jl. Contoh No. 10, Tangerang', 'Ibu Hendra', '0812-1000-1010'),
  ('putri@arusta.demo', '2000-06-06', '0812-1000-0011', '3171000000000011', null, '0001000011', null, 'Mandiri', '1234500011', null, null, null),
  ('maya@arusta.demo', (extract(year from wib_today()) - 34)::int || to_char(wib_today() + 2, '-MM-DD'), '0812-1000-0014', '3171000000000014', '11.111.111.1-014.000', '0001000014', '1000000014', 'BCA', '1234500014', 'Jl. Contoh No. 14, Jakarta', 'Bapak Maya', '0812-1000-1014'),
  ('andre@arusta.demo', (extract(year from wib_today()) - 29)::int || to_char(wib_today() + 25, '-MM-DD'), '0812-1000-0015', '3171000000000015', null, '0001000015', '1000000015', 'BNI', '1234500015', null, null, null),
  ('dewi@arusta.demo', '1988-02-11', '0812-1000-0016', '3171000000000016', '11.111.111.1-016.000', '0001000016', '1000000016', 'BCA', '1234500016', 'Jl. Contoh No. 16, Jakarta', 'Bapak Dewi', '0812-1000-1016')
) v(email, b, ph, nik, npwp, kes, tk, bank, acct, addr, en, ep)
where e.email = v.email;

-- Fajar was promoted FT → Captain in mid-2024 (kept in the position history).
update position_history set position = 'FT', to_date = '2024-06-30' where employee_id = (select id from employees where email = 'fajar@arusta.demo');
insert into position_history (employee_id, position, from_date) select id, 'Captain', '2024-07-01' from employees where email = 'fajar@arusta.demo';
insert into promotions (employee_id, from_position, to_position, effective_date, reason, status, applied_at, requested_by, requested_at, decided_by, decided_at)
select e.id, 'FT', 'Captain', '2024-07-01', 'Ran Kemang well during the opening months', 'approved', '2024-07-01', u.user_id, '2024-06-20', m.user_id, '2024-06-24'
from employees e, user_profiles u, user_profiles m
where e.email = 'fajar@arusta.demo' and u.email = 'rudi.am@arusta.demo' and m.email = 'maya@arusta.demo';

-- Contracts: a mix of permanent, fixed-term ending soon, past with no decision, and open probations.
insert into contracts (employee_id, contract_type, start_date, end_date, probation_end, probation_result, status, note)
select e.id, v.t, v.s, v.e, v.p, v.r, v.st, v.note
from (values
  ('rina@arusta.demo', 'permanent', date '2024-02-01', null::date, null::date, null, 'active', null),
  ('fajar@arusta.demo', 'permanent', date '2023-11-07', null, null, null, 'active', null),
  ('hendra@arusta.demo', 'permanent', date '2024-08-21', null, null, null, 'active', null),
  ('budi@arusta.demo', 'permanent', date '2024-06-12', null, null, null, 'active', null),
  ('maya@arusta.demo', 'permanent', date '2022-04-04', null, date '2022-07-04', 'passed', 'active', null),
  ('dewi@arusta.demo', 'permanent', date '2021-09-13', null, null, null, 'active', null),
  ('lestari@arusta.demo', 'fixed', date '2024-01-15', date '2025-01-14', null, null, 'superseded', 'First contract'),
  ('lestari@arusta.demo', 'fixed', date '2025-01-15', wib_today() + 12, null, null, 'active', 'Renewal'),
  ('sari@arusta.demo', 'fixed', date '2024-09-02', wib_today() + 150, date '2024-12-02', 'passed', 'active', null),
  ('dimas@arusta.demo', 'fixed', date '2025-03-18', wib_today() - 3, null, null, 'active', null),
  ('yoga@arusta.demo', 'fixed', date '2025-05-05', wib_today() + 200, wib_today() + 9, null, 'active', 'Probation extended once'),
  ('nadia@arusta.demo', 'fixed', date '2025-02-10', wib_today() + 90, date '2025-05-10', 'passed', 'active', null),
  ('putri@arusta.demo', 'fixed', date '2025-07-01', wib_today() + 14, date '2025-10-01', 'passed', 'active', null),
  ('agus@arusta.demo', 'fixed', date '2025-11-03', wib_today() - 2, wib_today() + 30, 'ended', 'ended', 'Did not pass probation'),
  ('andre@arusta.demo', 'fixed', date '2024-05-20', wib_today() + 160, wib_today() + 20, null, 'active', null)
) v(email, t, s, e, p, r, st, note)
join employees e on e.email = v.email;
update contracts o set replaced_by = n.id from contracts n
where o.status = 'superseded' and n.employee_id = o.employee_id and n.status = 'active';

-- Leavers: Agus left two days ago (still holds his uniform); Putri leaves in two weeks.
update employees set last_work_day = wib_today() - 2 where email = 'agus@arusta.demo';
update employees set last_work_day = wib_today() + 14 where email = 'putri@arusta.demo';
insert into offboarding (employee_id) select id from employees where email in ('agus@arusta.demo', 'putri@arusta.demo');
select set_config('arusta.system_change', 'on', true);
delete from schedule_cells c using employees e where e.id = c.employee_id and c.work_date > e.last_work_day;
select set_config('arusta.system_change', 'off', true);

-- Warning letters.
insert into warnings (employee_id, level, issue_date, reason, created_by)
select e.id, v.l, wib_today() + v.d, v.r, (select user_id from user_profiles where email = 'rudi.am@arusta.demo')
from (values ('yoga@arusta.demo', 'SP1', -40, 'Late four times in one month'),
             ('nadia@arusta.demo', 'VERBAL', -10, 'Uniform not complete on shift'),
             ('putri@arusta.demo', 'SP1', -220, 'No-show without notice')) v(email, l, d, r)
join employees e on e.email = v.email;

-- Assets.
insert into assets (tag, name, category, serial, status, holder_id)
select v.tag, v.name, v.cat, v.serial, v.st, (select id from employees where email = v.holder)
from (values ('LAP-001', 'Laptop Lenovo ThinkPad', 'Laptop', 'LNV-88231', 'assigned', 'maya@arusta.demo'),
             ('LAP-002', 'Laptop Lenovo ThinkPad', 'Laptop', 'LNV-88232', 'available', null),
             ('PH-001', 'Store phone Samsung A15', 'Phone', 'SMA15-0091', 'assigned', 'rina@arusta.demo'),
             ('PH-002', 'Store phone Samsung A15', 'Phone', 'SMA15-0092', 'available', null),
             ('TAB-001', 'Tablet for the clock screen', 'Tablet', 'TB-5521', 'in_repair', null),
             ('KEY-SDR-1', 'Sudirman store key', 'Key', null, 'assigned', 'budi@arusta.demo'),
             ('UNI-014', 'Uniform set (2 shirts, apron)', 'Uniform', null, 'assigned', 'agus@arusta.demo'),
             ('UNI-015', 'Uniform set (2 shirts, apron)', 'Uniform', null, 'available', null)) v(tag, name, cat, serial, st, holder);
insert into asset_events (asset_id, at, action, employee_id, note)
select a.id, now() - interval '30 days', case when a.holder_id is null then 'added' else 'assigned' end, a.holder_id, null from assets a;

-- Certificates.
insert into certificates (employee_id, name, issuer, issued_on, expires_on)
select e.id, v.n, v.i, wib_today() + v.a, wib_today() + v.b
from (values ('rina@arusta.demo', 'Food handling', 'Dinas Kesehatan (demo)', -345, 20),
             ('hendra@arusta.demo', 'Food handling', 'Dinas Kesehatan (demo)', -370, -5),
             ('fajar@arusta.demo', 'Barista level 2', 'Arusta Academy (demo)', -200, 165),
             ('maya@arusta.demo', 'First aid', 'PMI (demo)', -100, 265)) v(email, n, i, a, b)
join employees e on e.email = v.email;

do $$
begin
  -- Rudi proposes Dimas JB → FT from next Monday (waiting for P&T).
  perform pg_temp.as_user('rudi.am@arusta.demo');
  perform request_promotion((select id from employees where email = 'dimas@arusta.demo'), 'FT', null, week_of(wib_today()) + 7, 'Covers opening shifts on his own');
  -- Budi and Sari update their own data (waiting for P&T).
  perform pg_temp.as_user('budi@arusta.demo');
  perform request_data_change('{"phone": "0812-2000-0002", "address": "Jl. Contoh No. 2, Jakarta"}');
  perform pg_temp.as_user('sari@arusta.demo');
  perform request_data_change('{"bank_name": "BCA", "bank_account": "1234500003"}');
  -- Sari asks for the spare store phone.
  perform request_asset((select id from assets where tag = 'PH-002'), 'take', 'My own phone broke; need one for the store group chat');
  perform set_config('request.jwt.claims', '', true);
end $$;

-- ── Phase 4b: hiring (all made up) ──────────────────────────────────────
-- Applicants. Demo applicants have no CV file; real ones upload it on the apply page.
insert into applications (opening_id, full_name, email, phone, birth_date, address, lat, lng, education, last_job, experience, availability,
  expected_salary, status, submitted_at, status_at, notes)
select j.id, a.name, a.email, a.phone, a.bd::date, a.addr, a.lat, a.lng, a.edu, a.last_job, a.exp, a.avail, a.pay, a.status,
  now() - (a.ago || ' hours')::interval, now() - (a.ago || ' hours')::interval, a.notes
from (values
  ('Barista (Part-Time)', 'Gilang Saputra', 'gilang.apply@arusta.demo', '0813-3000-0001', '2003-04-12', 'Jl. Contoh Kebon Sirih No. 4, Jakarta Pusat', -6.1850, 106.8250, 'SMA / SMK', 'Crew at a burger restaurant, 8 months', 'Cashier and kitchen. Learning latte art at home.', 'Part-time', 2800000, 'new', 5, null),
  ('Barista (Full-Time)', 'Intan Permata', 'intan.apply@arusta.demo', '0813-3000-0002', '2000-09-30', 'Jl. Contoh Tebet No. 9, Jakarta Selatan', -6.2260, 106.8530, 'D3', 'Barista at a café, 2 years', 'Espresso bar, opening and closing, stock counts.', 'Full-time', 5200000, 'new', 20, null),
  ('Barista (Full-Time)', 'Yoga Pratama', 'yoga.apply@arusta.demo', '0813-3000-0003', '1999-01-05', 'Jl. Contoh Bekasi No. 1, Bekasi', -6.2380, 107.0010, 'SMA / SMK', 'Barista, 1 year', 'Manual brew and espresso.', 'Full-time', 5000000, 'shortlisted', 50, 'Good phone screen. Lives far from the stores.'),
  ('Barista (Part-Time)', 'Citra Lestari', 'citra.apply@arusta.demo', '0813-3000-0004', '2004-06-18', 'Jl. Contoh Kemang No. 3, Jakarta Selatan', -6.2610, 106.8130, 'S1', null, 'Student; weekend availability.', 'Weekends only', 2500000, 'interview', 70, 'Interview on Saturday 10:00 at SDR.'),
  ('People & Talent Officer', 'Rizky Hidayat', 'rizky.apply@arusta.demo', '0813-3000-0005', '1997-11-02', 'Jl. Contoh Cikini No. 7, Jakarta Pusat', -6.1900, 106.8400, 'S1', 'HR admin, 3 years', 'Payroll input and recruitment.', 'Full-time', 8000000, 'rejected', 120, 'Asked for more than the budget.')
) a(job, name, email, phone, bd, addr, lat, lng, edu, last_job, exp, avail, pay, status, ago, notes)
join job_openings j on j.title = a.job;
update applications a set (nearest_store_id, distance_km) = (select n.store_id, n.km from nearest_store(a.lat, a.lng) n) where a.lat is not null;

do $$
declare v_id uuid; v_review uuid;
begin
  perform pg_temp.as_user('maya@arusta.demo');
  -- Hired applicant: onboarding link sent, not filled in yet.
  update applications set status = 'interview' where email = 'intan.apply@arusta.demo';
  perform create_onboarding('new', null, (select id from applications where email = 'intan.apply@arusta.demo'), 'intan.apply@arusta.demo', 'Intan Permata',
    'barista', 'FT', null, (select id from stores where code = 'SDR'), wib_today() + 7);
  -- A new hire who already sent the form back (waiting for review).
  v_id := create_onboarding('new', null, null, 'eka.new@arusta.demo', 'Eka Wulandari', 'barista', 'PT', null, (select id from stores where code = 'KMG'), wib_today() + 3);
  update onboarding_forms set status = 'submitted', submitted_at = now() - interval '3 hours', distance_km = 3.4,
    data = '{"full_name": "Eka Wulandari", "phone": "0813-3000-0010", "birth_date": "2002-03-14", "nik": "3174000000000010", "address": "Jl. Contoh Kemang Raya No. 10, Jakarta Selatan", "emergency_name": "Ibu Ratna (mother)", "emergency_phone": "0813-3000-1010", "bank_name": "BCA", "bank_account": "1234500010", "npwp": "", "bpjs_kes": "", "bpjs_tk": ""}'
  where token = v_id;
  -- Contract documents: one draft and one waiting for signature.
  perform save_contract_doc(null, (select id from contract_templates where code = 'PKWT'), (select id from employees where email = 'putri@arusta.demo'),
    '{"full_name": "Putri Amelia", "email": "putri@arusta.demo", "nik": "3171000000000011", "address": "Jl. Contoh No. 11, Tangerang", "position": "Barista (PT)", "store": "BSD City", "start_date": "1 July 2025", "end_date": "30 June 2026", "salary": "Rp 3.100.000"}');
  v_id := save_contract_doc(null, (select id from contract_templates where code = 'PKWT'), (select id from employees where email = 'budi@arusta.demo'),
    '{"full_name": "Budi Santoso", "email": "budi@arusta.demo", "nik": "3171000000000002", "address": "Jl. Contoh No. 2, Jakarta", "position": "Barista (FT)", "store": "Sudirman", "start_date": "1 January 2027", "end_date": "31 December 2027", "salary": "Rp 5.400.000"}');
  perform send_contract_doc(v_id);
  -- Andre's probation review (made by his contract): Dewi has set the objectives.
  select id into v_review from probation_reviews where employee_id = (select id from employees where email = 'andre@arusta.demo');
  if v_review is not null then
    perform assess_save_objectives((select boss_token from probation_reviews where id = v_review),
      '[{"objective": "Close the monthly books by working day 5", "how": "Use the closing checklist"}, {"objective": "Reconcile all store petty cash every week", "how": ""}, {"objective": "Cut supplier payment errors to zero", "how": "Two-person check before transfer"}]');
  end if;
  perform set_config('request.jwt.claims', '', true);
end $$;

-- ── Phase 5: store incentives for this month and last (made up) ─────────
insert into store_incentives (store_id, month, amount, note)
select s.id, date_trunc('month', wib_today())::date - m.back, v.amount, 'Demo incentive'
from (values ('SDR', 1500000), ('KMG', 1200000), ('BSD', 800000)) v(code, amount)
join stores s on s.code = v.code
cross join (values (interval '0 month'), (interval '1 month')) m(back);

commit;
