-- Arusta Development · Phase 3: scheduling extras.
-- Change Shift (swap / cover), Manpower Movement, Coverage, Store Captains, Meeting QR,
-- sales by hour + Recommended Roster.

-- ═════════════════════════════════════════════════════════════════════════
-- Store captains (5.15)
-- ═════════════════════════════════════════════════════════════════════════
alter table stores add column if not exists captain_employee_id uuid references employees(id) on delete set null;

-- Every store with its captain: the override if one is picked, otherwise the people
-- holding the Captain position there. Picking a captain never changes a position.
create or replace function store_captains()
returns table (store_id uuid, store_name text, is_test boolean, auto_names text, override_id uuid, override_name text,
               captain_name text, source text)
language sql stable security definer set search_path = public as $$
  select s.id, s.name, s.is_test,
    (select string_agg(e.full_name, ', ' order by e.full_name) from employees e
      where e.home_store_id = s.id and e.position = 'Captain' and e.active),
    s.captain_employee_id, o.full_name,
    coalesce(o.full_name, (select string_agg(e.full_name, ', ' order by e.full_name) from employees e
      where e.home_store_id = s.id and e.position = 'Captain' and e.active)),
    case when o.id is not null then 'picked'
         when exists (select 1 from employees e where e.home_store_id = s.id and e.position = 'Captain' and e.active) then 'position'
         else 'none' end
  from stores s
  left join employees o on o.id = s.captain_employee_id
  where s.active and can_store(s.id)
  order by s.is_test, s.name
$$;

create or replace function set_store_captain(p_store uuid, p_emp uuid) returns void
language plpgsql security definer set search_path = public as $$
begin
  if not is_manager() or not can_store(p_store) then raise exception 'This store is not on your list.'; end if;
  if p_emp is not null and not exists (
    select 1 from employees e where e.id = p_emp and e.active and e.kind = 'barista' and (
      e.home_store_id = p_store
      or exists (select 1 from schedule_cells c where c.employee_id = e.id and c.store_id = p_store
                 and c.work_date between wib_today() - 62 and wib_today() + 62))
  ) then raise exception 'Pick someone who works at this store.'; end if;
  update stores set captain_employee_id = p_emp where id = p_store;
end $$;

-- ═════════════════════════════════════════════════════════════════════════
-- Approved changes may edit a locked week (5.4: "An approved Change Shift updates the
-- sheet automatically"). Only the server functions below set this flag.
-- ═════════════════════════════════════════════════════════════════════════
create or replace function guard_locked_week() returns trigger
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
begin
  if coalesce(current_setting('arusta.system_change', true), '') <> 'on' then
    if tg_op in ('UPDATE', 'DELETE') and exists (
      select 1 from schedule_weeks w where w.store_id = old.store_id and w.week_start = week_of(old.work_date) and w.locked_at is not null
    ) then raise exception 'This week is locked. A manager must unlock it first.'; end if;
    if tg_op in ('INSERT', 'UPDATE') and exists (
      select 1 from schedule_weeks w where w.store_id = new.store_id and w.week_start = week_of(new.work_date) and w.locked_at is not null
    ) then raise exception 'This week is locked. A manager must unlock it first.'; end if;
  end if;
  if tg_op in ('INSERT', 'UPDATE') then new.updated_by := auth.uid(); new.updated_at := now(); end if;
  return coalesce(new, old);
end $$;

-- ═════════════════════════════════════════════════════════════════════════
-- Manpower Movement (5.13)
-- ═════════════════════════════════════════════════════════════════════════
create table if not exists manpower_moves (
  id uuid primary key default gen_random_uuid(),
  employee_id uuid not null references employees(id) on delete cascade,
  kind text not null check (kind in ('temporary', 'permanent')),
  from_store_id uuid references stores(id),
  to_store_id uuid not null references stores(id),
  start_date date not null,
  end_date date,
  status text not null default 'active' check (status in ('active', 'cancelled')),
  note text,
  created_by uuid default auth.uid(),
  created_at timestamptz not null default now(),
  cancelled_by uuid references auth.users(id),
  cancelled_at timestamptz,
  constraint move_dates check (kind = 'permanent' or (end_date is not null and end_date >= start_date))
);
create index if not exists moves_emp on manpower_moves (employee_id, start_date);

-- Where a temporary move puts someone on a day (null = at their home store).
create or replace function lent_to(p_emp uuid, p_date date) returns uuid
language sql stable security definer set search_path = public as $$
  select m.to_store_id from manpower_moves m
  where m.employee_id = p_emp and m.kind = 'temporary' and m.status = 'active'
    and p_date between m.start_date and m.end_date
  order by m.created_at desc limit 1
$$;

create or replace function move_person(
  p_emp uuid, p_kind text, p_to uuid, p_start date, p_end date default null, p_note text default null
) returns uuid
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare e employees; v_id uuid; v_from uuid;
begin
  if not is_manager() then raise exception 'Not allowed.'; end if;
  select * into e from employees where id = p_emp;
  if e.id is null or not e.active or e.kind <> 'barista' then raise exception 'Pick an active barista.'; end if;
  v_from := e.home_store_id;
  if v_from is null or not can_store(v_from) then raise exception '% is not at one of your stores.', e.full_name; end if;
  if not can_store(p_to) then raise exception 'The new store is not on your list.'; end if;
  if p_to = v_from then raise exception 'That is already % ’s home store.', e.full_name; end if;
  if p_start is null then raise exception 'Pick a start date.'; end if;
  if p_start < wib_today() then raise exception 'A move can’t start in the past.'; end if;

  perform set_config('arusta.system_change', 'on', true);
  if p_kind = 'temporary' then
    if p_end is null or p_end < p_start then raise exception 'Pick an end date on or after the start.'; end if;
    if exists (select 1 from manpower_moves m where m.employee_id = p_emp and m.kind = 'temporary' and m.status = 'active'
               and m.start_date <= p_end and m.end_date >= p_start) then
      raise exception '% is already lent to another store on some of these days.', e.full_name;
    end if;
    insert into manpower_moves (employee_id, kind, from_store_id, to_store_id, start_date, end_date, note)
      values (p_emp, 'temporary', v_from, p_to, p_start, p_end, nullif(trim(p_note), '')) returning id into v_id;
    -- Shifts already planned for those days move with the person.
    update schedule_cells set store_id = p_to
      where employee_id = p_emp and work_date between p_start and p_end and store_id = v_from;
  elsif p_kind = 'permanent' then
    insert into manpower_moves (employee_id, kind, from_store_id, to_store_id, start_date, note)
      values (p_emp, 'permanent', v_from, p_to, p_start, nullif(trim(p_note), '')) returning id into v_id;
    update employees set home_store_id = p_to where id = p_emp;
    update schedule_cells set store_id = p_to where employee_id = p_emp and work_date >= p_start and store_id = v_from;
  else
    raise exception 'Unknown move type.';
  end if;
  insert into approval_log (entity, entity_id, action, note) values ('move', v_id, 'created', nullif(trim(p_note), ''));
  return v_id;
end $$;

-- Cancel a temporary move before it ends: shifts from tomorrow go back to the home store.
create or replace function cancel_move(p_id uuid) returns void
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare m manpower_moves; v_from date;
begin
  select * into m from manpower_moves where id = p_id;
  if m.id is null or not is_manager() or not (can_store(m.to_store_id) or can_store(m.from_store_id)) then raise exception 'Not allowed.'; end if;
  if m.kind <> 'temporary' then raise exception 'A permanent move can’t be cancelled. Make a new move back instead.'; end if;
  if m.status <> 'active' or m.end_date < wib_today() then raise exception 'This move has already ended.'; end if;
  v_from := greatest(m.start_date, wib_today() + 1);
  perform set_config('arusta.system_change', 'on', true);
  update schedule_cells set store_id = m.from_store_id
    where employee_id = m.employee_id and work_date between v_from and m.end_date and store_id = m.to_store_id;
  update manpower_moves set status = 'cancelled', cancelled_by = auth.uid(), cancelled_at = now(),
    end_date = case when m.start_date > wib_today() then m.end_date else wib_today() end
    where id = p_id;
  insert into approval_log (entity, entity_id, action) values ('move', p_id, 'cancelled');
end $$;

create or replace function moves_list(p_all boolean default false)
returns table (id uuid, employee_id uuid, full_name text, emp_position position_t, kind text,
               from_store text, to_store text, start_date date, end_date date, status text, state text,
               note text, created_at timestamptz, created_by_name text, can_cancel boolean)
language sql stable security definer set search_path = public as $$
  select m.id, m.employee_id, e.full_name, e.position, m.kind, f.name, t.name, m.start_date, m.end_date, m.status,
    case when m.status = 'cancelled' then 'Cancelled'
         when m.kind = 'permanent' then case when m.start_date > wib_today() then 'Starts soon' else 'Done' end
         when m.start_date > wib_today() then 'Starts soon'
         when m.end_date < wib_today() then 'Returned'
         else 'Away now' end,
    m.note, m.created_at, (select coalesce(u.display_name, u.email) from user_profiles u where u.user_id = m.created_by),
    m.kind = 'temporary' and m.status = 'active' and m.end_date >= wib_today() and is_manager()
      and (can_store(m.to_store_id) or can_store(m.from_store_id))
  from manpower_moves m
  join employees e on e.id = m.employee_id
  left join stores f on f.id = m.from_store_id
  left join stores t on t.id = m.to_store_id
  where (can_store(m.to_store_id) or can_store(m.from_store_id) or can_employee(m.employee_id))
    and (p_all or m.status = 'active' and (m.kind = 'permanent' and m.start_date >= wib_today() - 30
         or m.kind = 'temporary' and m.end_date >= wib_today() - 7))
  order by m.start_date desc, m.created_at desc
$$;

-- An AM sees the people lent to their stores (lists, attendance, approvals).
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
      or exists (
        select 1 from manpower_moves m
        where m.employee_id = p_emp and m.status = 'active' and can_store(m.to_store_id)
          and coalesce(m.end_date, m.start_date) >= wib_today() - 62
      )
    )
  ) or (
    my_employee_id() is not null and find_boss(p_emp) = my_employee_id()
  )
$$;

-- ═════════════════════════════════════════════════════════════════════════
-- Change Shift: swap / cover (5.12)
-- ═════════════════════════════════════════════════════════════════════════
create table if not exists shift_changes (
  id uuid primary key default gen_random_uuid(),
  kind text not null check (kind in ('swap', 'cover')),
  requester_id uuid not null references employees(id) on delete cascade,
  colleague_id uuid not null references employees(id) on delete cascade,
  store_id uuid not null references stores(id),
  work_date date not null,
  req_cell_id uuid references schedule_cells(id) on delete set null,
  col_cell_id uuid references schedule_cells(id) on delete set null,
  req_sig text not null,          -- the shifts as they were when asked; approval needs them unchanged
  col_sig text not null,
  req_label text not null,
  col_label text,
  reason text,
  status text not null default 'waiting_am'
    check (status in ('waiting_am', 'waiting_colleague', 'approved', 'rejected', 'declined', 'cancelled')),
  am_by uuid references auth.users(id),
  am_at timestamptz,
  am_note text,
  colleague_at timestamptz,
  colleague_note text,
  created_at timestamptz not null default now()
);
create index if not exists shift_changes_date on shift_changes (work_date, status);

do $$ begin
  alter table approval_log drop constraint if exists approval_log_entity_check;
  alter table approval_log add constraint approval_log_entity_check check (entity in ('leave', 'claim', 'shift_change', 'move'));
end $$;

-- A person's shift on a day, as one comparable string (store, template, times, day off).
create or replace function cell_sig(p_emp uuid, p_date date) returns text
language sql stable security definer set search_path = public as $$
  select coalesce((select concat_ws('|', c.store_id, c.template_id, c.start_time, c.end_time, c.is_day_off)
    from schedule_cells c where c.employee_id = p_emp and c.work_date = p_date), 'none')
$$;

create or replace function shift_label_of(p_emp uuid, p_date date) returns text
language sql stable security definer set search_path = public as $$
  select case when r.is_day_off then 'Day off' else coalesce(r.template_name || ' ', '') || hhmm(r.sched_start) || '–' || hhmm(r.sched_end) end
  from schedule_resolved r where r.employee_id = p_emp and r.work_date = p_date
$$;

-- Colleagues I can ask for one of my shifts. Swap: same store, working that day.
-- Cover: same store, not working anywhere that day and not on leave.
create or replace function change_candidates(p_date date)
returns table (employee_id uuid, full_name text, emp_position position_t, working boolean, shift_label text)
language sql stable security definer set search_path = public as $$
  with me as (
    select c.store_id from schedule_cells c
    where c.employee_id = my_employee_id() and c.work_date = p_date and not c.is_day_off
  )
  select e.id, e.full_name, e.position,
    exists (select 1 from schedule_cells c where c.employee_id = e.id and c.work_date = p_date and not c.is_day_off),
    shift_label_of(e.id, p_date)
  from employees e, me
  where e.active and e.kind = 'barista' and e.id <> my_employee_id() and not e.is_test
    and (coalesce(lent_to(e.id, p_date), e.home_store_id) = me.store_id
         or exists (select 1 from schedule_cells c where c.employee_id = e.id and c.work_date = p_date and c.store_id = me.store_id))
    and (
      exists (select 1 from schedule_cells c where c.employee_id = e.id and c.work_date = p_date and not c.is_day_off and c.store_id = me.store_id)
      or (not exists (select 1 from schedule_cells c where c.employee_id = e.id and c.work_date = p_date and not c.is_day_off)
          and not on_leave(e.id, p_date))
    )
  order by 4 desc, e.full_name
$$;

create or replace function request_shift_change(p_date date, p_kind text, p_colleague uuid, p_reason text default null)
returns uuid
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare
  v_me uuid := my_employee_id();
  mine schedule_cells; theirs schedule_cells; v_id uuid;
begin
  if v_me is null then raise exception 'Your login is not linked to an employee record.'; end if;
  if p_date <= wib_today() then raise exception 'Only shifts from tomorrow onward can be changed.'; end if;
  select * into mine from schedule_cells c where c.employee_id = v_me and c.work_date = p_date;
  if mine.id is null or mine.is_day_off then raise exception 'You have no shift that day.'; end if;
  if exists (select 1 from shift_changes s where s.work_date = p_date and s.status in ('waiting_am', 'waiting_colleague')
             and (s.requester_id in (v_me, p_colleague) or s.colleague_id in (v_me, p_colleague))) then
    raise exception 'There is already an open change for one of you on that day.';
  end if;
  select * into theirs from schedule_cells c where c.employee_id = p_colleague and c.work_date = p_date;
  if not exists (select 1 from change_candidates(p_date) x where x.employee_id = p_colleague
                 and x.working = (p_kind = 'swap')) then
    raise exception '%', case when p_kind = 'swap' then 'For a swap, pick a colleague at your store who works that day.'
                              else 'For a cover, pick a colleague at your store who is free that day.' end;
  end if;
  if p_kind = 'swap' and theirs.store_id <> mine.store_id then raise exception 'Swaps are only within the same store.'; end if;
  insert into shift_changes (kind, requester_id, colleague_id, store_id, work_date, req_cell_id, col_cell_id,
                             req_sig, col_sig, req_label, col_label, reason)
  values (p_kind, v_me, p_colleague, mine.store_id, p_date, mine.id, theirs.id,
          cell_sig(v_me, p_date), cell_sig(p_colleague, p_date),
          shift_label_of(v_me, p_date), case when p_kind = 'swap' then shift_label_of(p_colleague, p_date) end,
          nullif(trim(p_reason), ''))
  returning id into v_id;
  insert into approval_log (entity, entity_id, action, step) values ('shift_change', v_id, 'submitted', 'am');
  return v_id;
end $$;

create or replace function cancel_shift_change(p_id uuid) returns void
language plpgsql security definer set search_path = public as $$
begin
  update shift_changes set status = 'cancelled'
    where id = p_id and requester_id = my_employee_id() and status = 'waiting_am';
  if not found then raise exception 'Only your own request, while it waits for the area manager, can be cancelled.'; end if;
  insert into approval_log (entity, entity_id, action) values ('shift_change', p_id, 'cancelled');
end $$;

-- Shared check before any approval: the day hasn't passed and nothing changed since asking.
create or replace function shift_change_still_valid(s shift_changes) returns void
language plpgsql stable security definer set search_path = public as $$
begin
  if s.work_date < wib_today() then raise exception 'This day has passed, so the change can’t be approved.'; end if;
  if cell_sig(s.requester_id, s.work_date) <> s.req_sig or cell_sig(s.colleague_id, s.work_date) <> s.col_sig then
    raise exception 'The shifts changed since this was asked, so it can’t be approved. Reject it and ask again.';
  end if;
  if s.kind = 'cover' and on_leave(s.colleague_id, s.work_date) then raise exception 'The colleague is on leave that day.'; end if;
end $$;

create or replace function decide_shift_change(p_id uuid, p_approve boolean, p_note text default null) returns void
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare s shift_changes;
begin
  select * into s from shift_changes where id = p_id for update;
  if s.id is null or not is_manager() or not can_store(s.store_id) then raise exception 'Not allowed.'; end if;
  if s.status <> 'waiting_am' then raise exception 'This request is no longer waiting for the area manager.'; end if;
  if s.requester_id = my_employee_id() then raise exception 'You can’t decide your own request.'; end if;
  if not p_approve then
    if coalesce(trim(p_note), '') = '' then raise exception 'A rejection needs a note for the barista.'; end if;
    update shift_changes set status = 'rejected', am_by = auth.uid(), am_at = now(), am_note = trim(p_note) where id = p_id;
    insert into approval_log (entity, entity_id, action, step, note) values ('shift_change', p_id, 'rejected', 'am', trim(p_note));
    return;
  end if;
  perform shift_change_still_valid(s);
  update shift_changes set status = 'waiting_colleague', am_by = auth.uid(), am_at = now(), am_note = nullif(trim(p_note), '') where id = p_id;
  insert into approval_log (entity, entity_id, action, step, note) values ('shift_change', p_id, 'approved', 'am', nullif(trim(p_note), ''));
end $$;

-- The colleague's answer. Accepting exchanges the two schedules for that day.
create or replace function answer_shift_change(p_id uuid, p_accept boolean, p_note text default null) returns void
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare s shift_changes; a schedule_cells; b schedule_cells;
begin
  select * into s from shift_changes where id = p_id for update;
  if s.id is null or s.colleague_id is distinct from my_employee_id() then raise exception 'This request is not for you.'; end if;
  if s.status <> 'waiting_colleague' then raise exception 'This request is not waiting for you.'; end if;
  if not p_accept then
    update shift_changes set status = 'declined', colleague_at = now(), colleague_note = nullif(trim(p_note), '') where id = p_id;
    insert into approval_log (entity, entity_id, action, step, note) values ('shift_change', p_id, 'declined', 'colleague', nullif(trim(p_note), ''));
    return;
  end if;
  perform shift_change_still_valid(s);
  perform set_config('arusta.system_change', 'on', true);
  select * into a from schedule_cells where employee_id = s.requester_id and work_date = s.work_date;
  select * into b from schedule_cells where employee_id = s.colleague_id and work_date = s.work_date;
  if s.kind = 'swap' then
    update schedule_cells set template_id = b.template_id, start_time = b.start_time, end_time = b.end_time where id = a.id;
    update schedule_cells set template_id = a.template_id, start_time = a.start_time, end_time = a.end_time where id = b.id;
  else
    if b.id is null then
      insert into schedule_cells (employee_id, work_date, store_id, template_id, start_time, end_time, is_day_off)
        values (s.colleague_id, s.work_date, a.store_id, a.template_id, a.start_time, a.end_time, false);
    else
      update schedule_cells set store_id = a.store_id, template_id = a.template_id, start_time = a.start_time,
        end_time = a.end_time, is_day_off = false where id = b.id;
    end if;
    update schedule_cells set template_id = null, start_time = null, end_time = null, is_day_off = true where id = a.id;
  end if;
  update shift_changes set status = 'approved', colleague_at = now(), colleague_note = nullif(trim(p_note), '') where id = p_id;
  insert into approval_log (entity, entity_id, action, step) values ('shift_change', p_id, 'accepted', 'colleague');
end $$;

-- Shift changes the caller may see, with names (staff can't read other people's records directly).
create or replace function shift_changes_list(p_scope text default 'mine')
returns table (id uuid, kind text, status text, work_date date, store_name text,
               requester_id uuid, requester_name text, colleague_id uuid, colleague_name text,
               req_label text, col_label text, reason text, am_note text, colleague_note text, created_at timestamptz,
               is_mine boolean, for_me boolean, can_decide boolean, can_cancel boolean)
language sql stable security definer set search_path = public as $$
  select s.id, s.kind, s.status, s.work_date, st.name, s.requester_id, r.full_name, s.colleague_id, c.full_name,
    s.req_label, s.col_label, s.reason, s.am_note, s.colleague_note, s.created_at,
    s.requester_id = my_employee_id(), s.colleague_id = my_employee_id(),
    s.status = 'waiting_am' and is_manager() and can_store(s.store_id) and s.requester_id is distinct from my_employee_id(),
    s.status = 'waiting_am' and s.requester_id = my_employee_id()
  from shift_changes s
  join employees r on r.id = s.requester_id
  join employees c on c.id = s.colleague_id
  join stores st on st.id = s.store_id
  where case p_scope
    when 'mine' then my_employee_id() in (s.requester_id, s.colleague_id)
    when 'waiting' then s.status = 'waiting_am' and is_manager() and can_store(s.store_id)
    else is_manager() and can_store(s.store_id)
  end
  order by case when s.status in ('waiting_am', 'waiting_colleague') then 0 else 1 end, s.work_date desc, s.created_at desc
  limit 300
$$;

-- History for every kind of request.
create or replace function request_history(p_entity text, p_id uuid)
returns table (at timestamptz, action text, step text, note text, actor_name text)
language sql stable security definer set search_path = public as $$
  select l.at, l.action, l.step, l.note,
    coalesce((select coalesce(e.full_name, u.display_name) from user_profiles u left join employees e on e.email = lower(u.email) where u.user_id = l.actor), 'System')
  from approval_log l
  where l.entity = p_entity and l.entity_id = p_id
    and (
      (p_entity = 'leave' and exists (select 1 from leave_requests r where r.id = p_id and (r.employee_id = my_employee_id() or can_employee(r.employee_id) or r.boss_employee_id = my_employee_id())))
      or (p_entity = 'claim' and exists (select 1 from claims c where c.id = p_id and (c.employee_id = my_employee_id() or can_employee(c.employee_id) or c.boss_employee_id = my_employee_id())))
      or (p_entity = 'shift_change' and exists (select 1 from shift_changes s where s.id = p_id
            and (my_employee_id() in (s.requester_id, s.colleague_id) or (is_manager() and can_store(s.store_id)))))
      or (p_entity = 'move' and exists (select 1 from manpower_moves m where m.id = p_id
            and (can_store(m.to_store_id) or can_store(m.from_store_id) or can_employee(m.employee_id))))
    )
  order by l.at
$$;

-- ═════════════════════════════════════════════════════════════════════════
-- Coverage (5.14)
-- ═════════════════════════════════════════════════════════════════════════
-- Per store per day: headcount, hours and the hours of the planned window nobody covers.
create or replace function store_coverage(p_from date, p_to date, p_include_test boolean default false)
returns table (store_id uuid, store_name text, work_date date, closed boolean, plan_from text, plan_to text,
               headcount integer, planned_minutes integer, on_leave integer, gap_hours integer, gap_text text)
language sql stable security definer set search_path = public as $$
  with d as (select g::date as work_date from generate_series(p_from, p_to, interval '1 day') g),
  s as (select * from stores where active and can_store(id) and (p_include_test or not is_test)),
  w as (
    select s.id as store_id, s.name, d.work_date, coalesce(h.closed, false) as closed,
      case when h.open_time is not null and not h.closed then wib_ts(d.work_date, h.open_time) - interval '1 hour' end as w_from,
      case when h.close_time is not null and not h.closed then wib_ts(d.work_date + case when h.close_time <= h.open_time then 1 else 0 end, h.close_time) + interval '1 hour' end as w_to
    from s cross join d
    left join store_hours h on h.store_id = s.id and h.isodow = extract(isodow from d.work_date)
  ),
  shifts as (
    select r.store_id, r.work_date, r.sched_start, r.sched_end, e.position, r.employee_id
    from schedule_resolved r join employees e on e.id = r.employee_id
    where r.work_date between p_from and p_to and not r.is_day_off and not on_leave(r.employee_id, r.work_date)
  ),
  gaps as (
    select w.store_id, w.work_date,
      array_agg(hhmm(x) order by x) filter (where not exists (
        select 1 from shifts sh where sh.store_id = w.store_id and sh.work_date = w.work_date
          and sh.sched_start <= x and sh.sched_end >= x + interval '1 hour')) as gap
    from w cross join lateral generate_series(w.w_from, w.w_to - interval '1 hour', interval '1 hour') x
    where w.w_from is not null
    group by 1, 2
  )
  select w.store_id, w.name, w.work_date, w.closed or w.w_from is null, hhmm(w.w_from), hhmm(w.w_to),
    (select count(distinct sh.employee_id)::int from shifts sh where sh.store_id = w.store_id and sh.work_date = w.work_date),
    (select coalesce(sum(planned_minutes(sh.position, sh.sched_start, sh.sched_end)), 0)::int from shifts sh where sh.store_id = w.store_id and sh.work_date = w.work_date),
    (select count(*)::int from schedule_cells c where c.store_id = w.store_id and c.work_date = w.work_date and not c.is_day_off and on_leave(c.employee_id, c.work_date)),
    coalesce(cardinality(g.gap), 0), array_to_string(g.gap, ', ')
  from w left join gaps g on g.store_id = w.store_id and g.work_date = w.work_date
  order by w.name, w.work_date
$$;

-- Per barista: their days, hours and the label for each day.
create or replace function barista_coverage(p_from date, p_to date, p_store uuid default null, p_include_test boolean default false)
returns table (employee_id uuid, full_name text, emp_position position_t, home_store text,
               shifts integer, days_off integer, leave_days integer, planned_minutes integer, days jsonb)
language sql stable security definer set search_path = public as $$
  with e as (
    select e.* from employees e
    where e.active and e.kind = 'barista' and can_employee(e.id) and (p_include_test or not e.is_test)
      and (p_store is null or e.home_store_id = p_store
           or exists (select 1 from schedule_cells c where c.employee_id = e.id and c.store_id = p_store and c.work_date between p_from and p_to))
  ),
  x as (
    select e.id, d::date as work_date, r.is_day_off, r.sched_start, r.sched_end, r.store_id, on_leave(e.id, d::date) as leave
    from e cross join generate_series(p_from, p_to, interval '1 day') d
    left join schedule_resolved r on r.employee_id = e.id and r.work_date = d::date
  )
  select e.id, e.full_name, e.position, s.name,
    count(*) filter (where x.sched_start is not null and not x.is_day_off and not x.leave)::int,
    count(*) filter (where x.is_day_off)::int,
    count(*) filter (where x.leave)::int,
    coalesce(sum(planned_minutes(e.position, x.sched_start, x.sched_end)) filter (where x.sched_start is not null and not x.is_day_off and not x.leave), 0)::int,
    jsonb_agg(jsonb_build_object('d', x.work_date,
      'l', case when x.leave then 'Leave' when x.is_day_off then 'Off' when x.sched_start is null then null
                else hhmm(x.sched_start) || '–' || hhmm(x.sched_end) end,
      'away', case when x.store_id is not null and x.store_id is distinct from e.home_store_id then (select code from stores where id = x.store_id) end
    ) order by x.work_date)
  from e join x on x.id = e.id
  left join stores s on s.id = e.home_store_id
  group by e.id, e.full_name, e.position, s.name
  order by s.name, e.full_name
$$;

-- ═════════════════════════════════════════════════════════════════════════
-- Meeting QR (5.8)
-- ═════════════════════════════════════════════════════════════════════════
create table if not exists meetings (
  id uuid primary key default gen_random_uuid(),
  started_by uuid not null default auth.uid() references auth.users(id),
  title text,
  started_at timestamptz not null default now(),
  ended_at timestamptz,
  lat double precision not null,
  lng double precision not null,
  code text,
  code_expires timestamptz,
  prev_code text,
  prev_expires timestamptz
);
alter table punches add column if not exists meeting_id uuid references meetings(id);

create or replace function start_meeting(p_lat double precision, p_lng double precision, p_title text default null) returns uuid
language plpgsql security definer set search_path = public as $$
declare v_id uuid;
begin
  if not is_manager() then raise exception 'Meetings are started by an Area Manager or the People team.'; end if;
  if p_lat is null or p_lng is null then raise exception 'Your location is needed to start a meeting.'; end if;
  update meetings set ended_at = now(), code = null, prev_code = null where started_by = auth.uid() and ended_at is null;
  insert into meetings (lat, lng, title) values (p_lat, p_lng, nullif(trim(p_title), '')) returning id into v_id;
  return v_id;
end $$;

-- The current code; it rotates every 30 seconds. The previous code is still accepted for 30 seconds.
create or replace function meeting_code(p_id uuid)
returns table (code text, expires_at timestamptz, ins integer, outs integer)
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare m meetings; v_code text; alphabet constant text := 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
begin
  select * into m from meetings where id = p_id for update;
  if m.id is null or m.started_by <> auth.uid() then raise exception 'Not your meeting.'; end if;
  if m.ended_at is not null then raise exception 'This meeting has ended.'; end if;
  if m.code is null or m.code_expires <= now() then
    loop
      v_code := '';
      for i in 1..6 loop v_code := v_code || substr(alphabet, 1 + floor(random() * length(alphabet))::int, 1); end loop;
      exit when not exists (select 1 from meetings x where v_code in (x.code, x.prev_code));
    end loop;
    update meetings set prev_code = m.code, prev_expires = now() + interval '30 seconds',
      code = v_code, code_expires = now() + interval '30 seconds' where id = p_id
      returning * into m;
  end if;
  return query select m.code, m.code_expires,
    (select count(*)::int from punches p where p.meeting_id = p_id and p.kind = 'in'),
    (select count(*)::int from punches p where p.meeting_id = p_id and p.kind = 'out');
end $$;

create or replace function end_meeting(p_id uuid) returns void
language plpgsql security definer set search_path = public as $$
begin
  update meetings set ended_at = now(), code = null, prev_code = null where id = p_id and started_by = auth.uid() and ended_at is null;
  if not found then raise exception 'No open meeting to end.'; end if;
end $$;

create or replace function meeting_people(p_id uuid)
returns table (full_name text, emp_position position_t, store_name text, in_at timestamptz, out_at timestamptz)
language sql stable security definer set search_path = public as $$
  select e.full_name, e.position, s.name,
    min(p.at) filter (where p.kind = 'in'), max(p.at) filter (where p.kind = 'out')
  from punches p join employees e on e.id = p.employee_id left join stores s on s.id = e.home_store_id
  where p.meeting_id = p_id and exists (select 1 from meetings m where m.id = p_id and (m.started_by = auth.uid() or is_hr()))
  group by e.full_name, e.position, s.name
  order by 4
$$;

-- The barista's phone: meeting code + GPS + selfie. Within 200 m of where the meeting started,
-- and from one of the meeting owner's stores. No shift needed.
create or replace function meeting_punch(
  p_code text, p_lat double precision, p_lng double precision, p_accuracy double precision, p_selfie text
) returns table (kind text, at timestamptz, place text, message text)
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare
  v_emp uuid := my_employee_id(); e employees; m meetings; v_kind text; v_dist double precision; v_owner people_role; v_place text;
begin
  if v_emp is null then raise exception 'Your login is not linked to an employee record.'; end if;
  select * into e from employees where id = v_emp;
  if e.kind <> 'barista' then raise exception 'Meeting check-in is for baristas.'; end if;
  select * into m from meetings x
    where x.ended_at is null and ((x.code = upper(trim(p_code)) and x.code_expires > now())
                                  or (x.prev_code = upper(trim(p_code)) and x.prev_expires > now()));
  if m.id is null then raise exception 'This meeting code has expired or the meeting has ended. Scan the code again.'; end if;
  select people_role into v_owner from user_profiles where user_id = m.started_by;
  if v_owner = 'am' and not exists (select 1 from user_store_scopes s where s.user_id = m.started_by
                                    and s.store_id = coalesce(lent_to(v_emp, wib_today()), e.home_store_id)) then
    raise exception 'This meeting is for another area’s stores.';
  end if;
  if p_lat is null then raise exception 'Your location is needed. Allow location and try again.'; end if;
  v_dist := distance_m(p_lat, p_lng, m.lat, m.lng);
  if v_dist > 200 then raise exception 'You are % m from the meeting. Come within 200 m and try again.', round(v_dist); end if;
  if on_leave(v_emp, wib_today()) then raise exception 'You are on approved leave today.'; end if;
  if p_selfie is not null and split_part(p_selfie, '/', 1) <> auth.uid()::text then raise exception 'Selfie upload is not yours.'; end if;
  if exists (select 1 from schedule_cells c where c.employee_id = v_emp and c.work_date = wib_today() and not c.is_day_off) then
    raise exception 'You have a shift today. Clock in for it with the store code instead.';
  end if;
  if not exists (select 1 from punches p where p.meeting_id = m.id and p.employee_id = v_emp and p.kind = 'in') then v_kind := 'in';
  elsif not exists (select 1 from punches p where p.meeting_id = m.id and p.employee_id = v_emp and p.kind = 'out') then v_kind := 'out';
  else raise exception 'You already clocked out of this meeting.';
  end if;
  v_place := 'Meeting' || coalesce(' · ' || m.title, '');
  insert into punches (employee_id, kind, work_date, store_id, place, lat, lng, accuracy_m, distance_m, gps_flag,
                       selfie_path, photo_flag, source, review_status, meeting_id)
  values (v_emp, v_kind, wib_today(), e.home_store_id, v_place, p_lat, p_lng, p_accuracy, v_dist, false,
          p_selfie, p_selfie is null, 'meeting', case when p_selfie is null then 'flagged' else 'ok' end, m.id);
  return query select v_kind, now(), v_place,
    case when v_kind = 'in' then 'Checked in to the meeting. Scan again to clock out when it ends.' else 'Clocked out of the meeting. Thank you!' end;
end $$;

-- ═════════════════════════════════════════════════════════════════════════
-- Sales by hour + Recommended Roster (5.5)
-- ═════════════════════════════════════════════════════════════════════════
create table if not exists store_sales_hourly (
  store_id uuid not null references stores(id) on delete cascade,
  sale_date date not null,
  hour smallint not null check (hour between 0 and 23),
  items integer not null default 0 check (items >= 0),
  revenue numeric(14, 0) not null default 0 check (revenue >= 0),
  primary key (store_id, sale_date, hour)
);

insert into app_settings (key, value) values
  ('roster_items_per_person', '8'),
  ('roster_labour_cap_pct', '25'),
  ('roster_weeks', '4'),
  ('hourly_wage', '{"PT": 22000, "JB": 23000, "Intern": 18000, "FT": 26000, "Captain": 30000}')
on conflict (key) do nothing;

-- People & Talent (not only admins) keep the roster settings.
create or replace function save_setting(p_key text, p_value jsonb) returns void
language plpgsql security definer set search_path = public as $$
begin
  if not is_setup_admin() then raise exception 'Not allowed.'; end if;
  if p_key not in ('roster_items_per_person', 'roster_labour_cap_pct', 'roster_weeks', 'hourly_wage') then
    raise exception 'Unknown setting.';
  end if;
  insert into app_settings (key, value) values (p_key, p_value) on conflict (key) do update set value = excluded.value;
end $$;

-- Average items and revenue per hour for one weekday, over the last N weeks that have data.
create or replace function sales_profile(p_store uuid, p_isodow integer, p_weeks integer default null)
returns table (hour integer, items numeric, revenue numeric, days integer)
language sql stable security definer set search_path = public as $$
  with d as (
    select distinct sale_date from store_sales_hourly
    where store_id = p_store and extract(isodow from sale_date) = p_isodow and sale_date < wib_today() and can_store(p_store)
    order by sale_date desc
    limit coalesce(p_weeks, (setting('roster_weeks', '4'))::text::int)
  )
  select h.hour::int, round(sum(h.items)::numeric / (select count(*) from d), 1),
    round(sum(h.revenue) / (select count(*) from d)), (select count(*)::int from d)
  from store_sales_hourly h join d on d.sale_date = h.sale_date
  where h.store_id = p_store
  group by h.hour order by h.hour
$$;

create or replace function sales_overview()
returns table (store_id uuid, store_name text, days integer, first_date date, last_date date, items bigint, revenue numeric)
language sql stable security definer set search_path = public as $$
  select s.id, s.name, count(distinct h.sale_date)::int, min(h.sale_date), max(h.sale_date), sum(h.items), sum(h.revenue)
  from stores s left join store_sales_hourly h on h.store_id = s.id and h.sale_date >= wib_today() - 90
  where s.active and can_store(s.id)
  group by s.id, s.name order by s.name
$$;

-- "Send to work schedule": writes the day's shifts as custom-time cells. Still editable afterwards.
create or replace function apply_roster_day(p_store uuid, p_date date, p_shifts jsonb) returns integer
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare x jsonb; n int := 0; v_tpl uuid; v_start time; v_end time; v_emp uuid;
begin
  if not is_manager() or not can_store(p_store) then raise exception 'This store is not on your list.'; end if;
  if p_date < wib_today() then raise exception 'Pick today or a later day.'; end if;
  for x in select * from jsonb_array_elements(p_shifts) loop
    v_emp := (x ->> 'employee_id')::uuid;
    if v_emp is null then continue; end if;
    if not can_employee(v_emp) then raise exception 'One of the people is not on your list.'; end if;
    if on_leave(v_emp, p_date) then
      raise exception '% is on leave that day.', (select full_name from employees where id = v_emp);
    end if;
    v_start := (x ->> 'start')::time; v_end := (x ->> 'end')::time;
    select id into v_tpl from shift_templates t where t.active and t.start_time = v_start and t.end_time = v_end limit 1;
    insert into schedule_cells (employee_id, work_date, store_id, template_id, start_time, end_time, is_day_off)
      values (v_emp, p_date, p_store, v_tpl, case when v_tpl is null then v_start end, case when v_tpl is null then v_end end, false)
    on conflict (employee_id, work_date) do update
      set store_id = excluded.store_id, template_id = excluded.template_id, start_time = excluded.start_time,
          end_time = excluded.end_time, is_day_off = false;
    n := n + 1;
  end loop;
  return n;
end $$;

-- ═════════════════════════════════════════════════════════════════════════
-- Badges
-- ═════════════════════════════════════════════════════════════════════════
drop function if exists my_badges();
create function my_badges() returns table (review integer, corrections integer, leave integer, claims integer, shifts integer, swaps integer)
language sql stable security definer set search_path = public as $$
  select
    (select count(*)::int from punches p where is_manager() and can_employee(p.employee_id)
       and (p.review_status = 'flagged' or p.late_out_status = 'pending')),
    (select count(*)::int from attendance_corrections k where is_manager() and can_employee(k.employee_id)
       and k.status = 'waiting' and k.employee_id is distinct from my_employee_id()),
    (select count(*)::int from leave_requests r where r.status = 'submitted' and can_decide(r.employee_id, r.step, r.boss_employee_id)),
    (select count(*)::int from claims c where c.status = 'submitted' and can_decide(c.employee_id, c.step, c.boss_employee_id)),
    (select count(*)::int from shift_changes s where s.status = 'waiting_am' and is_manager() and can_store(s.store_id)
       and s.requester_id is distinct from my_employee_id()),
    (select count(*)::int from shift_changes s where s.status = 'waiting_colleague' and s.colleague_id = my_employee_id())
$$;

-- ═════════════════════════════════════════════════════════════════════════
-- Privacy rules and grants
-- ═════════════════════════════════════════════════════════════════════════
alter table manpower_moves enable row level security;
alter table shift_changes enable row level security;
alter table meetings enable row level security;
alter table store_sales_hourly enable row level security;

drop policy if exists read on manpower_moves;
create policy read on manpower_moves for select to authenticated
  using (can_store(to_store_id) or can_store(from_store_id) or can_employee(employee_id));
drop policy if exists read on shift_changes;
create policy read on shift_changes for select to authenticated
  using (my_employee_id() in (requester_id, colleague_id) or (is_manager() and can_store(store_id)));
drop policy if exists read on meetings;
create policy read on meetings for select to authenticated using (started_by = auth.uid() or is_hr());
drop policy if exists read on store_sales_hourly;
drop policy if exists write on store_sales_hourly;
create policy read on store_sales_hourly for select to authenticated using (can_store(store_id));
create policy write on store_sales_hourly for all to authenticated
  using (is_manager() and can_store(store_id)) with check (is_manager() and can_store(store_id));

grant select on manpower_moves, shift_changes, meetings to authenticated;
grant select, insert, update, delete on store_sales_hourly to authenticated;

do $$
declare t text;
begin
  foreach t in array array['manpower_moves', 'shift_changes', 'meetings', 'store_sales_hourly'] loop
    execute format('revoke all on %I from anon', t);
  end loop;
  foreach t in array array['manpower_moves', 'shift_changes', 'meetings'] loop
    execute format('drop trigger if exists audit on %I', t);
    execute format('create trigger audit after insert or update or delete on %I for each row execute function audit_row()', t);
  end loop;
end $$;

do $$
declare f text;
begin
  foreach f in array array[
    'store_captains()', 'set_store_captain(uuid,uuid)', 'lent_to(uuid,date)',
    'move_person(uuid,text,uuid,date,date,text)', 'cancel_move(uuid)', 'moves_list(boolean)',
    'cell_sig(uuid,date)', 'shift_label_of(uuid,date)', 'change_candidates(date)',
    'request_shift_change(date,text,uuid,text)', 'cancel_shift_change(uuid)',
    'decide_shift_change(uuid,boolean,text)', 'answer_shift_change(uuid,boolean,text)', 'shift_changes_list(text)',
    'request_history(text,uuid)', 'store_coverage(date,date,boolean)', 'barista_coverage(date,date,uuid,boolean)',
    'start_meeting(double precision,double precision,text)', 'meeting_code(uuid)', 'end_meeting(uuid)',
    'meeting_people(uuid)', 'meeting_punch(text,double precision,double precision,double precision,text)',
    'save_setting(text,jsonb)', 'sales_profile(uuid,integer,integer)', 'sales_overview()',
    'apply_roster_day(uuid,date,jsonb)', 'my_badges()', 'can_employee(uuid)'
  ] loop
    execute format('revoke execute on function %s from public, anon', f);
    execute format('grant execute on function %s to authenticated', f);
  end loop;
  revoke execute on function shift_change_still_valid(shift_changes) from public, anon, authenticated;
end $$;

-- Role Access: new pages.
insert into role_page_access (role, page)
select r::people_role, p from (values
  ('admin', 'shift-changes'), ('admin', 'moves'), ('admin', 'coverage'), ('admin', 'captains'), ('admin', 'meeting'), ('admin', 'roster'), ('admin', 'sales'),
  ('pt', 'shift-changes'), ('pt', 'moves'), ('pt', 'coverage'), ('pt', 'captains'), ('pt', 'meeting'), ('pt', 'roster'), ('pt', 'sales'),
  ('ops_head', 'shift-changes'), ('ops_head', 'moves'), ('ops_head', 'coverage'), ('ops_head', 'captains'), ('ops_head', 'meeting'), ('ops_head', 'roster'), ('ops_head', 'sales'),
  ('am', 'shift-changes'), ('am', 'moves'), ('am', 'coverage'), ('am', 'captains'), ('am', 'meeting'), ('am', 'roster')
) v(r, p)
on conflict do nothing;
