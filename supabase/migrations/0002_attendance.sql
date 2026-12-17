-- Arusta Development · Phase 1 attendance core
-- Shift templates, work schedule + lock, clock codes, punches, corrections,
-- and THE rules (breaks, statuses, paid hours) that every screen and report reads.

-- ── Shift templates & schedule ──────────────────────────────────────────
create table if not exists shift_templates (
  id uuid primary key default gen_random_uuid(),
  name text not null unique,
  start_time time not null,
  end_time time not null,          -- end <= start means the shift ends the next day
  break_minutes integer not null default 60,  -- length of each break; the count comes from the break rule
  grace_minutes integer not null default 10 check (grace_minutes between 0 and 120),
  color text not null default '#2dd4bf',
  active boolean not null default true
);

create table if not exists schedule_weeks (
  store_id uuid not null references stores(id) on delete cascade,
  week_start date not null check (extract(isodow from week_start) = 1),
  locked_at timestamptz,
  locked_by uuid references auth.users(id),
  primary key (store_id, week_start)
);

-- One person on one day: a template shift, custom times, or a day off.
create table if not exists schedule_cells (
  id uuid primary key default gen_random_uuid(),
  employee_id uuid not null references employees(id) on delete cascade,
  work_date date not null,
  store_id uuid not null references stores(id) on delete cascade,
  template_id uuid references shift_templates(id),
  start_time time,
  end_time time,
  is_day_off boolean not null default false,
  updated_by uuid default auth.uid(),
  updated_at timestamptz not null default now(),
  unique (employee_id, work_date),
  constraint cell_kind check (
    is_day_off
    or template_id is not null
    or (start_time is not null and end_time is not null)
  )
);
create index if not exists schedule_cells_store_date on schedule_cells (store_id, work_date);

-- ── Access helper that needs the schedule ───────────────────────────────
-- Employee the caller may see: themselves, everyone for HR, and for an AM / store device
-- anyone whose home store is in scope or who is rostered at a store in scope.
create or replace function can_employee(p_emp uuid) returns boolean
language sql stable security definer set search_path = public as $$
  select p_emp = my_employee_id() or is_hr() or (
    my_role() in ('am', 'store_device') and (
      exists (select 1 from employees e where e.id = p_emp and can_store(e.home_store_id))
      or exists (
        select 1 from schedule_cells c
        where c.employee_id = p_emp and can_store(c.store_id)
          and c.work_date between wib_today() - 62 and wib_today() + 62
      )
    )
  )
$$;

-- ── Punches ─────────────────────────────────────────────────────────────
create table if not exists clock_codes (
  code text primary key,
  employee_id uuid not null references employees(id) on delete cascade,
  store_id uuid not null references stores(id) on delete cascade,
  issued_by uuid default auth.uid(),
  created_at timestamptz not null default now(),
  expires_at timestamptz not null,
  used_at timestamptz
);

-- The original punch is never edited. Corrections and review decisions sit beside it.
create table if not exists punches (
  id uuid primary key default gen_random_uuid(),
  employee_id uuid not null references employees(id) on delete cascade,
  kind text not null check (kind in ('in', 'out')),
  at timestamptz not null default now(),
  work_date date not null,
  schedule_cell_id uuid references schedule_cells(id) on delete set null,
  store_id uuid references stores(id),               -- rostered store
  location_id uuid references attendance_locations(id),  -- where the phone actually was
  place text not null,                                -- shown name, e.g. "Sudirman" or "Anywhere"
  lat double precision,
  lng double precision,
  accuracy_m double precision,
  distance_m double precision,
  gps_flag boolean not null default false,
  selfie_path text,
  photo_flag boolean not null default false,
  face_result text not null default 'pending' check (face_result in ('pending', 'match', 'no_match', 'skipped')),
  face_score double precision,
  liveness text not null default 'pending' check (liveness in ('pending', 'pass', 'fail', 'skipped')),
  spoof text not null default 'pending' check (spoof in ('pending', 'real', 'spoof', 'skipped')),
  source text not null check (source in ('store_code', 'ho', 'meeting')),
  review_status text not null default 'ok' check (review_status in ('ok', 'flagged', 'reviewed')),
  reviewed_by uuid references auth.users(id),
  reviewed_at timestamptz,
  late_out_status text not null default 'none' check (late_out_status in ('none', 'pending', 'approved', 'rejected')),
  late_out_by uuid references auth.users(id),
  late_out_at timestamptz,
  created_at timestamptz not null default now()
);
create index if not exists punches_emp_date on punches (employee_id, work_date);
create index if not exists punches_review on punches (review_status) where review_status = 'flagged';

create table if not exists attendance_corrections (
  id uuid primary key default gen_random_uuid(),
  employee_id uuid not null references employees(id) on delete cascade,
  work_date date not null,
  req_in time,
  req_out time,
  reason text not null,
  photo_paths text[] not null,
  status text not null default 'waiting' check (status in ('waiting', 'approved', 'rejected', 'withdrawn')),
  decided_by uuid references auth.users(id),
  decided_at timestamptz,
  decision_note text,
  created_at timestamptz not null default now(),
  constraint correction_has_time check (req_in is not null or req_out is not null),
  constraint correction_has_photo check (cardinality(photo_paths) >= 1)
);

do $$
declare t text;
begin
  foreach t in array array['shift_templates', 'schedule_weeks', 'schedule_cells', 'punches', 'attendance_corrections'] loop
    execute format('drop trigger if exists audit on %I', t);
    execute format('create trigger audit after insert or update or delete on %I for each row execute function audit_row()', t);
  end loop;
end $$;

-- ═════════════════════════════════════════════════════════════════════════
-- THE RULES. Every screen, export and report calls these, so they always agree.
-- ═════════════════════════════════════════════════════════════════════════

-- Break rule (5.3): FT, Captain (and HO): ≤ 5 h → no break. PT, JB, Intern: ≤ 4 h → no break.
-- Longer → one unpaid 1-hour break. 16 h or more → two breaks.
create or replace function break_count(p_position position_t, p_minutes integer) returns integer
language sql immutable as $$
  select case
    when p_minutes >= 16 * 60 then 2
    when p_position in ('PT', 'JB', 'Intern') and p_minutes <= 4 * 60 then 0
    when p_position in ('FT', 'Captain', 'HO') and p_minutes <= 5 * 60 then 0
    else 1
  end
$$;

-- Where the breaks sit: one break at the middle hour; two breaks at start + 5 h and end − 4 h.
create or replace function break_label(p_start timestamptz, p_end timestamptz, p_count integer) returns text
language sql immutable as $$
  select case p_count
    when 0 then null
    when 1 then 'Break ' || to_char(date_trunc('hour', (p_start + (p_end - p_start) / 2) at time zone 'Asia/Jakarta'), 'HH24:MI')
    else 'Break ' || to_char((p_start + interval '5 hours') at time zone 'Asia/Jakarta', 'HH24:MI')
      || ' · ' || to_char(date_trunc('hour', (p_end - interval '4 hours') at time zone 'Asia/Jakarta'), 'HH24:MI')
  end
$$;

-- A schedule cell with its template resolved into real WIB timestamps.
create or replace view schedule_resolved with (security_invoker = true) as
select
  c.id as cell_id, c.employee_id, c.work_date, c.store_id, c.is_day_off, c.template_id,
  t.name as template_name,
  coalesce(c.start_time, t.start_time) as start_time,
  coalesce(c.end_time, t.end_time) as end_time,
  wib_ts(c.work_date, coalesce(c.start_time, t.start_time)) as sched_start,
  wib_ts(c.work_date + case when coalesce(c.end_time, t.end_time) <= coalesce(c.start_time, t.start_time) then 1 else 0 end,
         coalesce(c.end_time, t.end_time)) as sched_end,
  coalesce(t.grace_minutes, 10) as grace_minutes,
  coalesce(t.break_minutes, 60) as break_minutes
from schedule_cells c
left join shift_templates t on t.id = c.template_id;

-- Attendance for a date range: one row per person per day that has a shift, a day off or a punch.
-- Statuses (5.9): Scheduled, Not in yet, Clocked In, Present, Late, Incomplete, Absent, Day Off, GPS Issue.
-- Paid hours: from the rostered start (or the next whole hour after it when Late) to the rostered end
-- (or the actual clock-out in whole extra hours when a late clock-out is approved), minus breaks.
create or replace function attendance_days(
  p_from date, p_to date, p_store uuid default null, p_include_test boolean default false
) returns table (
  employee_id uuid, full_name text, emp_position position_t, kind emp_kind,
  store_id uuid, store_name text, work_date date,
  shift_label text, sched_start timestamptz, sched_end timestamptz,
  break_count integer, break_label text,
  in_at timestamptz, out_at timestamptz, in_place text, out_place text,
  in_punch_id uuid, out_punch_id uuid,
  status text, is_late boolean, late_minutes integer,
  paid_from timestamptz, paid_to timestamptz, paid_minutes integer, overtime_minutes integer,
  gps_issue boolean, photo_issue boolean, corrected boolean, late_out_status text
)
language sql stable security definer set search_path = public as $$
with emp as (
  select e.* from employees e
  where can_employee(e.id) and (p_include_test or not e.is_test)
),
cells as (
  select r.* from schedule_resolved r
  join emp on emp.id = r.employee_id
  where r.work_date between p_from and p_to
),
pdays as (
  select p.employee_id, p.work_date from punches p
  join emp on emp.id = p.employee_id
  where p.work_date between p_from and p_to
),
days as (
  select employee_id, work_date from cells
  union
  select employee_id, work_date from pdays
),
base as (
  select d.employee_id, d.work_date, e.full_name, e.position, e.kind, e.home_store_id,
    c.cell_id, c.is_day_off, c.template_name, c.sched_start, c.sched_end, c.grace_minutes, c.break_minutes,
    coalesce(c.store_id, pin.store_id, e.home_store_id) as store_id,
    pin.id as in_id, pin.at as in_raw, pin.place as in_place,
    pout.id as out_id, pout.at as out_raw, pout.place as out_place, pout.late_out_status,
    cor.req_in, cor.req_out,
    exists (select 1 from punches x where x.employee_id = d.employee_id and x.work_date = d.work_date
            and x.gps_flag and x.review_status = 'flagged') as gps_issue,
    exists (select 1 from punches x where x.employee_id = d.employee_id and x.work_date = d.work_date
            and x.photo_flag and x.review_status = 'flagged') as photo_issue
  from days d
  join emp e on e.id = d.employee_id
  left join cells c on c.employee_id = d.employee_id and c.work_date = d.work_date
  left join lateral (select * from punches p where p.employee_id = d.employee_id and p.work_date = d.work_date
                     and p.kind = 'in' order by p.at limit 1) pin on true
  left join lateral (select * from punches p where p.employee_id = d.employee_id and p.work_date = d.work_date
                     and p.kind = 'out' order by p.at desc limit 1) pout on true
  left join lateral (select * from attendance_corrections k where k.employee_id = d.employee_id
                     and k.work_date = d.work_date and k.status = 'approved'
                     order by k.decided_at desc limit 1) cor on true
),
eff as (
  select b.*,
    coalesce(wib_ts(b.work_date, b.req_in), b.in_raw) as in_eff,
    case
      when b.req_out is null then b.out_raw
      when wib_ts(b.work_date, b.req_out) <= coalesce(wib_ts(b.work_date, b.req_in), b.in_raw, b.sched_start)
        then wib_ts(b.work_date + 1, b.req_out)
      else wib_ts(b.work_date, b.req_out)
    end as out_eff,
    (b.req_in is not null or b.req_out is not null) as corrected,
    case when b.sched_start is not null and not b.is_day_off
      then break_count(b.position, (extract(epoch from b.sched_end - b.sched_start) / 60)::int) else 0 end as breaks
  from base b
),
calc as (
  select f.*,
    (f.in_eff is not null and f.sched_start is not null
      and f.in_eff > f.sched_start + make_interval(mins => f.grace_minutes)) as late,
    -- late clock-out counts when approved on the punch, or when HR approved corrected times
    (f.late_out_status = 'approved' or f.req_out is not null) as out_ok
  from eff f
),
pay as (
  select c.*,
    case
      when c.sched_start is null or c.in_eff is null or c.out_eff is null then null
      when c.late then c.sched_start
        + make_interval(hours => ceil(extract(epoch from c.in_eff - c.sched_start) / 3600)::int)
      else c.sched_start
    end as p_from,
    case
      when c.sched_start is null or c.in_eff is null or c.out_eff is null then null
      when c.out_eff <= c.sched_end then c.out_eff
      when c.out_ok then c.sched_end
        + make_interval(hours => floor(extract(epoch from c.out_eff - c.sched_end) / 3600)::int)
      else c.sched_end
    end as p_to
  from calc c
)
select
  p.employee_id, p.full_name, p.position, p.kind,
  p.store_id, s.name, p.work_date,
  case when p.is_day_off then 'Day off'
       when p.sched_start is null then null
       else coalesce(p.template_name || ' ', '')
         || to_char(p.sched_start at time zone 'Asia/Jakarta', 'HH24:MI') || '–'
         || to_char(p.sched_end at time zone 'Asia/Jakarta', 'HH24:MI') end,
  p.sched_start, p.sched_end,
  p.breaks, break_label(p.sched_start, p.sched_end, p.breaks),
  p.in_eff, p.out_eff, p.in_place, p.out_place, p.in_id, p.out_id,
  case
    when p.is_day_off then 'Day Off'
    when p.sched_start is null then case when p.out_eff is null then 'Clocked In' else 'Present' end
    when p.in_eff is null and now() < p.sched_start then 'Scheduled'
    when p.in_eff is null and now() < p.sched_end then 'Not in yet'
    when p.in_eff is null then 'Absent'
    when p.gps_issue then 'GPS Issue'
    when p.out_eff is null and now() <= p.sched_end + interval '60 minutes' then 'Clocked In'
    when p.out_eff is null then 'Incomplete'
    when p.late then 'Late'
    else 'Present'
  end,
  p.late,
  case when p.late then (extract(epoch from p.in_eff - p.sched_start) / 60)::int else 0 end,
  p.p_from, p.p_to,
  case when p.p_from is null then null
       else greatest(0, (extract(epoch from p.p_to - p.p_from) / 60)::int - p.breaks * p.break_minutes) end,
  case when p.p_to is null or p.p_to <= p.sched_end then 0
       else (extract(epoch from p.p_to - p.sched_end) / 60)::int end,
  p.gps_issue, p.photo_issue, p.corrected, coalesce(p.late_out_status, 'none')
from pay p
left join stores s on s.id = p.store_id
where (p_store is null or p.store_id = p_store)
  and (p_include_test or not coalesce(s.is_test, false))
order by p.work_date, s.name, p.sched_start nulls last, p.full_name
$$;

-- ── Geo ─────────────────────────────────────────────────────────────────
create or replace function distance_m(lat1 double precision, lng1 double precision,
                                      lat2 double precision, lng2 double precision)
returns double precision language sql immutable as $$
  select 2 * 6371000 * asin(sqrt(
    power(sin(radians(lat2 - lat1) / 2), 2)
    + cos(radians(lat1)) * cos(radians(lat2)) * power(sin(radians(lng2 - lng1) / 2), 2)
  ))
$$;
