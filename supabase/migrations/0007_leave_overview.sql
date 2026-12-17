-- Leave balances for everyone the caller may see (one row per person) for the Balances tab.
create or replace function leave_balances_overview(p_year integer default extract(year from wib_today())::int)
returns table (employee_id uuid, full_name text, emp_position position_t, kind emp_kind, store_name text,
               eligible boolean, annual_entitlement numeric, annual_used numeric, annual_pending numeric, annual_remaining numeric,
               other_used numeric, ph_available integer, ph_expired integer, ph_next_use_by date)
language sql stable security definer set search_path = public as $$
  select e.id, e.full_name, e.position, e.kind, s.name,
    b.eligible, b.entitlement, b.used, b.pending, b.remaining,
    (select coalesce(sum(r.days), 0) from leave_requests r join leave_types t on t.id = r.type_id
       where r.employee_id = e.id and r.status = 'approved' and t.code <> 'ANNUAL' and not t.ph
         and extract(year from r.start_date) = p_year),
    p.available, p.expired, p.next_use_by
  from employees e
  left join stores s on s.id = e.home_store_id
  left join lateral (select * from leave_balance(e.id, p_year) x where x.code = 'ANNUAL') b on true
  left join lateral (select * from ph_summary(e.id)) p on true
  where e.active and not e.is_test and can_employee(e.id)
  order by s.name nulls last, e.full_name
$$;
revoke execute on function leave_balances_overview(integer) from public, anon;
grant execute on function leave_balances_overview(integer) to authenticated;
