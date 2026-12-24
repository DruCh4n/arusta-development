-- Access fix: can_employee() returned NULL (not false) for a login with no employee record
-- (an Area Manager or store device) asking about someone outside their stores. Policies treat NULL
-- as "no", but functions that check `not can_employee(...)` let it through (review_punch,
-- decide_correction, apply_roster_day). Same rule as 0008, now always true or false.
create or replace function can_employee(p_emp uuid) returns boolean
language sql stable security definer set search_path = public as $$
  select coalesce(p_emp = my_employee_id(), false) or is_hr() or coalesce(
    my_role() in ('am', 'store_device') and (
      exists (select 1 from employees e where e.id = p_emp and can_store(e.home_store_id))
      or exists (
        select 1 from schedule_cells c
        where c.employee_id = p_emp and can_store(c.store_id)
          and c.work_date between wib_today() - 62 and wib_today() + 62
      )
      or exists (
        select 1 from manpower_moves m
        where m.employee_id = p_emp and m.status = 'active' and can_store(m.to_store_id)
          and coalesce(m.end_date, m.start_date) >= wib_today() - 62
      )
    ), false
  ) or coalesce(my_employee_id() is not null and find_boss(p_emp) = my_employee_id(), false)
$$;
