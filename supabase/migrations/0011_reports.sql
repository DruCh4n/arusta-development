-- Phase 5: reports. Labor Cost & IPLH, Monthly Payroll Summary, Barista Report.
-- Every number here comes from attendance_days(), the one calculation the Attendance Report
-- also uses, so attendance, labour cost and payroll always agree. Reports never invent data:
-- fixes are made at the source (corrections, leave, schedule, sales) and the reports follow.
set check_function_bodies = off;

-- Hourly wage of a position (the same table the Recommended Roster uses, edited on Sales Data).
create or replace function wage_of(p_position position_t) returns numeric
language sql stable security definer set search_path = public as $$
  select coalesce((select (value->>p_position::text)::numeric from app_settings where key = 'hourly_wage'), 0)
$$;

-- Hours a paid leave day counts for in earnings.
insert into app_settings (key, value) values ('paid_leave_hours', '8') on conflict (key) do nothing;
create or replace function save_setting(p_key text, p_value jsonb) returns void
language plpgsql security definer set search_path = public as $$
begin
  if not is_setup_admin() then raise exception 'Not allowed.'; end if;
  if p_key not in ('roster_items_per_person', 'roster_labour_cap_pct', 'roster_weeks', 'hourly_wage', 'paid_leave_hours') then
    raise exception 'Unknown setting.';
  end if;
  insert into app_settings (key, value) values (p_key, p_value) on conflict (key) do update set value = excluded.value;
end $$;

-- ── One row per barista per day ─────────────────────────────────────────
create or replace function labor_days(p_from date, p_to date, p_store uuid default null)
returns table (employee_id uuid, full_name text, emp_position position_t, store_id uuid, store_name text, work_date date,
               status text, is_late boolean, paid_hours numeric, leave_type text, leave_paid boolean, wage numeric, earnings numeric)
language sql stable security definer set search_path = public as $$
  with lh as (select coalesce((select value::text::numeric from app_settings where key = 'paid_leave_hours'), 8) h)
  select a.employee_id, a.full_name, a.emp_position, a.store_id, a.store_name, a.work_date, a.status, a.is_late,
    round(coalesce(a.paid_minutes, 0) / 60.0, 2), a.leave_type, a.leave_paid, wage_of(a.emp_position),
    round(coalesce(a.paid_minutes, 0) / 60.0 * wage_of(a.emp_position)
      + case when a.leave_paid and coalesce(a.paid_minutes, 0) = 0 then (select h from lh) * wage_of(a.emp_position) else 0 end)
  from attendance_days(p_from, p_to, p_store) a
  where a.kind = 'barista' and is_manager() and (p_to - p_from) <= 92
$$;

-- ── One row per store per day: items, labour hours, IPLH, labour cost ────
create or replace function labor_store_days(p_from date, p_to date, p_store uuid default null)
returns table (store_id uuid, store_name text, work_date date, items numeric, revenue numeric, labour_hours numeric,
               labour_cost numeric, iplh numeric, cost_pct numeric, baristas integer)
language sql stable security definer set search_path = public as $$
  with lab as (
    select d.store_id, d.work_date, sum(d.paid_hours) hrs, sum(d.paid_hours * d.wage) cost, count(*) filter (where d.paid_hours > 0)::int n
    from labor_days(p_from, p_to, p_store) d where d.store_id is not null group by 1, 2
  ), sal as (
    select h.store_id, h.sale_date work_date, sum(h.items)::numeric items, sum(h.revenue) revenue
    from store_sales_hourly h
    where h.sale_date between p_from and p_to and (p_store is null or h.store_id = p_store) and can_store(h.store_id)
    group by 1, 2
  )
  select s.id, s.name, coalesce(l.work_date, x.work_date), coalesce(x.items, 0), coalesce(x.revenue, 0),
    coalesce(l.hrs, 0), round(coalesce(l.cost, 0)),
    case when coalesce(l.hrs, 0) > 0 and x.items is not null then round(x.items / l.hrs, 1) end,
    case when coalesce(x.revenue, 0) > 0 then round(coalesce(l.cost, 0) / x.revenue * 100, 1) end,
    coalesce(l.n, 0)
  from lab l full join sal x on x.store_id = l.store_id and x.work_date = l.work_date
  join stores s on s.id = coalesce(l.store_id, x.store_id)
  where not s.is_test and is_manager()
  order by 2, 3
$$;

-- ── One row per barista for the range ───────────────────────────────────
-- A barista's IPLH = the IPLH of the store-days they worked, weighted by their hours there.
create or replace function labor_baristas(p_from date, p_to date, p_store uuid default null)
returns table (employee_id uuid, full_name text, emp_position position_t, home_store text, shifts integer, present integer, late integer,
               absent integer, incomplete integer, leave_paid integer, leave_unpaid integer, paid_hours numeric, earnings numeric, iplh numeric)
language sql stable security definer set search_path = public as $$
  with d as (select * from labor_days(p_from, p_to, p_store)),
  sd as (select * from labor_store_days(p_from, p_to, p_store))
  select d.employee_id, d.full_name, d.emp_position, (select s.name from employees e join stores s on s.id = e.home_store_id where e.id = d.employee_id),
    count(*) filter (where d.status not in ('Day Off', 'On Leave'))::int,
    count(*) filter (where d.status = 'Present')::int,
    count(*) filter (where d.status = 'Late')::int,
    count(*) filter (where d.status = 'Absent')::int,
    count(*) filter (where d.status = 'Incomplete')::int,
    count(*) filter (where d.leave_type is not null and d.leave_paid)::int,
    count(*) filter (where d.leave_type is not null and not d.leave_paid)::int,
    sum(d.paid_hours), sum(d.earnings),
    round(sum(d.paid_hours * sd.iplh) filter (where sd.iplh is not null) / nullif(sum(d.paid_hours) filter (where sd.iplh is not null), 0), 1)
  from d left join sd on sd.store_id = d.store_id and sd.work_date = d.work_date
  group by d.employee_id, d.full_name, d.emp_position
  order by d.full_name
$$;

-- ── Monthly payroll summary with the store incentive ────────────────────
create table if not exists store_incentives (
  store_id uuid not null references stores(id) on delete cascade,
  month date not null check (extract(day from month) = 1),
  amount numeric not null check (amount >= 0),
  note text,
  set_by uuid default auth.uid(),
  set_at timestamptz not null default now(),
  primary key (store_id, month)
);
alter table store_incentives enable row level security;
drop policy if exists read on store_incentives;
create policy read on store_incentives for select to authenticated using (is_hr());

create or replace function set_store_incentive(p_store uuid, p_month date, p_amount numeric, p_note text default null) returns void
language plpgsql security definer set search_path = public as $$
begin
  if not is_hr() then raise exception 'Only the People team sets incentives.'; end if;
  if p_amount is null or p_amount = 0 then
    delete from store_incentives where store_id = p_store and month = date_trunc('month', p_month)::date;
  elsif p_amount < 0 then raise exception 'The incentive cannot be negative.';
  else
    insert into store_incentives (store_id, month, amount, note) values (p_store, date_trunc('month', p_month)::date, p_amount, nullif(trim(p_note), ''))
    on conflict (store_id, month) do update set amount = excluded.amount, note = excluded.note, set_by = auth.uid(), set_at = now();
  end if;
end $$;

-- One row per barista per store worked that month. The store incentive is shared out by
-- the hours each barista worked at that store (leave hours don't count).
create or replace function payroll_month(p_month date)
returns table (employee_id uuid, full_name text, emp_position position_t, store_id uuid, store_name text, hours numeric,
               store_hours numeric, incentive numeric, incentive_share numeric, earnings numeric, leave_paid integer, leave_unpaid integer)
language sql stable security definer set search_path = public as $$
  with m as (select date_trunc('month', p_month)::date f, (date_trunc('month', p_month) + interval '1 month - 1 day')::date t),
  d as (select l.* from m, labor_days(m.f, m.t) l),
  per as (
    select d.employee_id, d.full_name, d.emp_position, d.store_id, d.store_name, sum(d.paid_hours) hrs, sum(d.earnings) earn,
      count(*) filter (where d.leave_type is not null and d.leave_paid)::int lp, count(*) filter (where d.leave_type is not null and not d.leave_paid)::int lu
    from d group by 1, 2, 3, 4, 5
  ),
  tot as (select store_id, sum(hrs) h from per group by 1),
  ex as (
    select p.*, t.h, i.amount, case when t.h > 0 and i.amount is not null then i.amount * p.hrs / t.h else 0 end exact
    from per p join tot t on t.store_id is not distinct from p.store_id
    left join store_incentives i on i.store_id = p.store_id and i.month = (select f from m)
  ),
  -- Whole rupiah that add up exactly to the incentive: round down, then the leftover rupiah
  -- go one each to the largest remainders.
  rk as (
    select ex.*, floor(exact) fl,
      row_number() over (partition by store_id order by exact - floor(exact) desc, employee_id) rn,
      coalesce(amount, 0) - sum(floor(exact)) over (partition by store_id) left_over
    from ex
  )
  select r.employee_id, r.full_name, r.emp_position, r.store_id, r.store_name, r.hrs, r.h, coalesce(r.amount, 0),
    case when r.h > 0 and r.amount is not null then r.fl + case when r.rn <= r.left_over then 1 else 0 end else 0 end,
    r.earn, r.lp, r.lu
  from rk r
  where is_hr()
  order by r.full_name, r.store_name
$$;

-- ── Barista Report: every active barista, parent store and that store's AM ──
create or replace function barista_report()
returns table (employee_id uuid, full_name text, email text, emp_position position_t, store_name text, area text,
               area_managers text, captain boolean, hire_date date, phone text)
language sql stable security definer set search_path = public as $$
  select e.id, e.full_name, e.email, e.position, s.name, s.area,
    (select string_agg(coalesce(x.full_name, u.display_name), ', ' order by coalesce(x.full_name, u.display_name))
       from user_store_scopes sc join user_profiles u on u.user_id = sc.user_id and u.active and u.people_role = 'am'
       left join employees x on x.email = lower(u.email)
       where sc.store_id = e.home_store_id),
    coalesce(s.captain_employee_id = e.id, false), e.hire_date, e.phone
  from employees e left join stores s on s.id = e.home_store_id
  where e.kind = 'barista' and e.active and not e.is_test and is_manager() and can_employee(e.id)
  order by s.name nulls last, e.full_name
$$;

do $$
declare f text;
begin
  foreach f in array array['labor_days(date,date,uuid)', 'labor_store_days(date,date,uuid)', 'labor_baristas(date,date,uuid)',
    'set_store_incentive(uuid,date,numeric,text)', 'payroll_month(date)', 'barista_report()', 'save_setting(text,jsonb)'] loop
    execute format('revoke execute on function %s from public, anon', f);
    execute format('grant execute on function %s to authenticated', f);
  end loop;
  revoke execute on function wage_of(position_t) from public, anon, authenticated;
end $$;

insert into role_page_access (role, page)
select r::people_role, p from (values
  ('admin', 'labor'), ('admin', 'payroll'), ('admin', 'barista-report'),
  ('pt', 'labor'), ('pt', 'payroll'), ('pt', 'barista-report'),
  ('ops_head', 'labor'), ('ops_head', 'payroll'), ('ops_head', 'barista-report'),
  ('am', 'labor'), ('am', 'barista-report')
) v(r, p)
on conflict do nothing;
