-- Arusta Development · read helpers for screens (they reuse the rule functions in 0002).

-- Planned paid minutes of a scheduled shift (shift length minus breaks by the break rule).
create or replace function planned_minutes(p_position position_t, p_start timestamptz, p_end timestamptz)
returns integer language sql immutable as $$
  select greatest(0, (extract(epoch from p_end - p_start) / 60)::int
    - break_count(p_position, (extract(epoch from p_end - p_start) / 60)::int) * 60)
$$;

-- Work Schedule grid for one store and week (Monday), with labels and breaks from the rules.
create or replace function schedule_week(p_store uuid, p_week date)
returns table (cell_id uuid, employee_id uuid, full_name text, emp_position position_t, home_store_id uuid,
               work_date date, template_id uuid, template_name text, color text,
               start_time time, end_time time, is_day_off boolean,
               label text, break_count integer, break_label text, planned_minutes integer)
language sql stable security definer set search_path = public as $$
  select r.cell_id, e.id, e.full_name, e.position, e.home_store_id, r.work_date, r.template_id, r.template_name,
    coalesce(t.color, '#94a3b8'), r.start_time, r.end_time, r.is_day_off,
    case when r.is_day_off then 'Off' else hhmm(r.sched_start) || '–' || hhmm(r.sched_end) end,
    case when r.is_day_off then 0 else break_count(e.position, (extract(epoch from r.sched_end - r.sched_start) / 60)::int) end,
    case when r.is_day_off then null else break_label(r.sched_start, r.sched_end,
      break_count(e.position, (extract(epoch from r.sched_end - r.sched_start) / 60)::int)) end,
    case when r.is_day_off then 0 else planned_minutes(e.position, r.sched_start, r.sched_end) end
  from schedule_resolved r
  join employees e on e.id = r.employee_id
  left join shift_templates t on t.id = r.template_id
  where can_store(p_store) and r.store_id = p_store
    and r.work_date between week_of(p_week) and week_of(p_week) + 6
$$;

-- Store roster screen for staff: who works when this week at my home store (read only).
create or replace function my_store_roster(p_week date)
returns table (full_name text, emp_position position_t, work_date date, label text, is_me boolean)
language sql stable security definer set search_path = public as $$
  select e.full_name, e.position, r.work_date,
    case when r.is_day_off then 'Off' else hhmm(r.sched_start) || '–' || hhmm(r.sched_end) end,
    e.id = my_employee_id()
  from schedule_resolved r
  join employees e on e.id = r.employee_id
  where r.store_id = (select home_store_id from employees where id = my_employee_id())
    and r.work_date between week_of(p_week) and week_of(p_week) + 6
  order by r.work_date, r.sched_start nulls last, e.full_name
$$;

-- Profile photo: the first one is set directly. Changing it later needs approval (Phase 4).
create or replace function set_first_profile_photo(p_path text) returns void
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
begin
  if split_part(p_path, '/', 1) <> auth.uid()::text then raise exception 'Photo upload is not yours.'; end if;
  update employees set profile_photo_path = p_path
    where id = my_employee_id() and profile_photo_path is null;
  if not found then raise exception 'You already have a profile photo. Changing it needs approval from the People team.'; end if;
end $$;

-- Menu badges: what is waiting for the signed-in manager.
create or replace function my_badges() returns table (review integer, corrections integer)
language sql stable security definer set search_path = public as $$
  select
    (select count(*)::int from punches p where is_manager() and can_employee(p.employee_id)
       and (p.review_status = 'flagged' or p.late_out_status = 'pending')),
    (select count(*)::int from attendance_corrections k where is_manager() and can_employee(k.employee_id)
       and k.status = 'waiting' and k.employee_id is distinct from my_employee_id())
$$;

do $$
declare f text;
begin
  foreach f in array array['planned_minutes(position_t,timestamptz,timestamptz)', 'schedule_week(uuid,date)',
    'my_store_roster(date)', 'set_first_profile_photo(text)', 'my_badges()'] loop
    execute format('revoke execute on function %s from public, anon', f);
    execute format('grant execute on function %s to authenticated', f);
  end loop;
end $$;
