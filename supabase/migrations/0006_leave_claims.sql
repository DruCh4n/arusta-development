-- Arusta Development · Phase 2: leave, public-holiday (PH) days, claims, two-step approvals.

-- ── Departments (for the "direct boss" rule; replaces Lark departments) ──
create table if not exists departments (
  id uuid primary key default gen_random_uuid(),
  name text not null unique,
  parent_id uuid references departments(id) on delete set null,
  leader_employee_id uuid references employees(id) on delete set null
);
alter table employees add column if not exists department_id uuid references departments(id) on delete set null;

-- ── Leave setup ─────────────────────────────────────────────────────────
create table if not exists leave_types (
  id uuid primary key default gen_random_uuid(),
  code text not null unique,
  name text not null,
  yearly_days numeric,                 -- null = no yearly limit
  paid boolean not null default true,
  doc_required boolean not null default false,
  ph boolean not null default false,   -- uses earned PH days instead of a yearly allowance
  active boolean not null default true,
  sort integer not null default 0
);

create table if not exists holidays (
  id uuid primary key default gen_random_uuid(),
  holiday_date date not null,
  name text not null,
  kind text not null default 'national' check (kind in ('national', 'company')),
  unique (holiday_date, name)
);

create table if not exists leave_requests (
  id uuid primary key default gen_random_uuid(),
  employee_id uuid not null references employees(id) on delete cascade,
  type_id uuid not null references leave_types(id),
  start_date date not null,
  end_date date not null,
  days numeric not null default 0,
  reason text,
  doc_paths text[] not null default '{}',
  status text not null default 'draft' check (status in ('draft', 'submitted', 'approved', 'rejected', 'cancelled')),
  step text check (step in ('am', 'boss', 'pt')),
  boss_employee_id uuid references employees(id) on delete set null,
  corrects_id uuid references leave_requests(id) on delete set null,
  created_at timestamptz not null default now(),
  submitted_at timestamptz,
  decided_at timestamptz,
  decided_by uuid references auth.users(id),
  decision_note text,
  constraint leave_dates check (end_date >= start_date)
);
create index if not exists leave_emp_dates on leave_requests (employee_id, start_date, end_date);

-- ── Claims ──────────────────────────────────────────────────────────────
create table if not exists claim_types (
  id uuid primary key default gen_random_uuid(),
  name text not null unique,
  max_amount numeric(14, 0),           -- per receipt; null = no maximum
  receipt_required boolean not null default true,
  approval_required boolean not null default true,
  active boolean not null default true
);

create sequence if not exists claim_no_seq;

create table if not exists claims (
  id uuid primary key default gen_random_uuid(),
  number text unique,
  employee_id uuid not null references employees(id) on delete cascade,
  store_id uuid references stores(id),
  title text,
  status text not null default 'draft' check (status in ('draft', 'submitted', 'approved', 'rejected', 'cancelled', 'store_review')),
  step text check (step in ('am', 'boss', 'pt')),
  boss_employee_id uuid references employees(id) on delete set null,
  created_at timestamptz not null default now(),
  submitted_at timestamptz,
  decided_at timestamptz,
  decided_by uuid references auth.users(id),
  decision_note text
);

create table if not exists claim_receipts (
  id uuid primary key default gen_random_uuid(),
  claim_id uuid not null references claims(id) on delete cascade,
  type_id uuid not null references claim_types(id),
  spent_on date not null,
  amount numeric(14, 0) not null check (amount > 0),
  remark text,
  photo_path text,
  line_status text not null default 'pending' check (line_status in ('pending', 'approved', 'rejected')),
  approved_amount numeric(14, 0),
  sort integer not null default 0
);

-- Who did what, and when, on every request.
create table if not exists approval_log (
  id bigserial primary key,
  entity text not null check (entity in ('leave', 'claim')),
  entity_id uuid not null,
  at timestamptz not null default now(),
  actor uuid default auth.uid(),
  action text not null,
  step text,
  note text
);
create index if not exists approval_log_entity on approval_log (entity, entity_id);

create or replace function claim_number() returns trigger
language plpgsql security definer set search_path = public as $$
begin
  if new.number is null then
    new.number := 'CLM-' || to_char(wib_today(), 'YYYY') || '-' || lpad(nextval('claim_no_seq')::text, 5, '0');
  end if;
  return new;
end $$;
drop trigger if exists claim_number on claims;
create trigger claim_number before insert on claims for each row execute function claim_number();

do $$
declare t text;
begin
  foreach t in array array['departments', 'leave_types', 'holidays', 'leave_requests', 'claim_types', 'claims', 'claim_receipts'] loop
    execute format('drop trigger if exists audit on %I', t);
    execute format('create trigger audit after insert or update or delete on %I for each row execute function audit_row()', t);
  end loop;
end $$;

-- ═════════════════════════════════════════════════════════════════════════
-- Rules
-- ═════════════════════════════════════════════════════════════════════════

-- Who gets leave: Captain, Full-Time and head office. (PH days: every barista.)
create or replace function leave_eligible(p_emp uuid) returns boolean
language sql stable security definer set search_path = public as $$
  select coalesce((select position in ('Captain', 'FT', 'HO') from employees where id = p_emp), false)
$$;

-- Days a leave request takes: baristas skip their rostered days off; head office skips
-- weekends and holidays.
create or replace function leave_days(p_emp uuid, p_from date, p_to date) returns numeric
language sql stable security definer set search_path = public as $$
  select count(*)::numeric from generate_series(p_from, p_to, interval '1 day') g(d)
  join employees e on e.id = p_emp
  where case
    when e.kind = 'ho' then extract(isodow from g.d) < 6
      and not exists (select 1 from holidays h where h.holiday_date = g.d::date)
    else not exists (select 1 from schedule_cells c where c.employee_id = p_emp and c.work_date = g.d::date and c.is_day_off)
  end
$$;

-- The direct boss: leader of the person's department, or of the nearest parent department
-- that has one. A leader's own boss is the next leader up.
create or replace function find_boss(p_emp uuid) returns uuid
language sql stable security definer set search_path = public as $$
  with recursive up as (
    select d.id, d.parent_id, d.leader_employee_id, 0 as lvl
    from departments d where d.id = (select department_id from employees where id = p_emp)
    union all
    select d.id, d.parent_id, d.leader_employee_id, up.lvl + 1
    from departments d join up on d.id = up.parent_id where up.lvl < 20
  )
  select leader_employee_id from up
  where leader_employee_id is not null and leader_employee_id <> p_emp
  order by lvl limit 1
$$;

create or replace function has_login(p_emp uuid) returns boolean
language sql stable security definer set search_path = public as $$
  select exists (select 1 from employees e join user_profiles u on lower(u.email) = e.email and u.active where e.id = p_emp)
$$;

-- Can the caller decide this request at this step?
-- Barista: the Area Manager (or Admin / P&T / Ops Head). Head office: the boss first, then P&T;
-- P&T may give the final approval at either step. Nobody decides their own request.
create or replace function can_decide(p_emp uuid, p_step text, p_boss uuid) returns boolean
language sql stable security definer set search_path = public as $$
  select p_emp is distinct from my_employee_id() and case p_step
    when 'am' then (my_role() = 'am' and can_employee(p_emp)) or my_role() in ('admin', 'pt', 'ops_head')
    when 'boss' then (p_boss is not null and p_boss = my_employee_id()) or my_role() in ('admin', 'pt')
    when 'pt' then my_role() in ('admin', 'pt')
    else false
  end
$$;

-- First approval step for a person, and their boss. Logs when the boss step is skipped.
create or replace function route_request(p_entity text, p_id uuid, p_emp uuid, out o_step text, out o_boss uuid)
language plpgsql security definer set search_path = public as $$
begin
  if (select kind from employees where id = p_emp) = 'barista' then
    o_step := 'am'; o_boss := null; return;
  end if;
  o_boss := find_boss(p_emp);
  if o_boss is not null and has_login(o_boss) then
    o_step := 'boss';
  else
    o_step := 'pt';
    insert into approval_log (entity, entity_id, action, step, note)
      values (p_entity, p_id, 'skipped', 'boss',
        case when o_boss is null then 'No boss found, sent to the People team.' else 'The boss has no login, sent to the People team.' end);
    o_boss := null;
  end if;
end $$;

-- ── PH days ─────────────────────────────────────────────────────────────
-- Each public holiday a barista clocks in on earns 1 PH day, usable within 30 days.
-- Approved (and, with p_pending, waiting) PH leave uses the oldest usable day first.
create or replace function ph_ledger(p_emp uuid, p_pending boolean default false, p_exclude uuid default null)
returns table (holiday_date date, holiday_name text, use_by date, used_on date, state text)
language plpgsql stable security definer set search_path = public as $$
#variable_conflict use_column
declare
  credits record;
  uses date[];
  used date[] := '{}';
  u date;
  c_dates date[]; c_names text[]; c_used date[];
  i int;
begin
  select array_agg(x.d order by x.d), array_agg(x.n order by x.d) into c_dates, c_names from (
    select distinct p.work_date as d, (select min(h.name) from holidays h where h.holiday_date = p.work_date) as n
    from punches p where p.employee_id = p_emp and p.kind = 'in'
      and exists (select 1 from holidays h where h.holiday_date = p.work_date)
  ) x;
  if c_dates is null then return; end if;
  c_used := array_fill(null::date, array[cardinality(c_dates)]);

  select array_agg(g.d::date order by g.d) into uses
  from leave_requests r join leave_types t on t.id = r.type_id and t.ph
  cross join generate_series(r.start_date, r.end_date, interval '1 day') g(d)
  where r.employee_id = p_emp and (r.status = 'approved' or (p_pending and r.status = 'submitted'))
    and r.id is distinct from p_exclude
    and not exists (select 1 from schedule_cells c where c.employee_id = p_emp and c.work_date = g.d::date and c.is_day_off);

  foreach u in array coalesce(uses, '{}') loop
    for i in 1..cardinality(c_dates) loop
      if c_used[i] is null and c_dates[i] <= u and u <= c_dates[i] + 30 then
        c_used[i] := u; exit;
      end if;
    end loop;
  end loop;

  for i in 1..cardinality(c_dates) loop
    holiday_date := c_dates[i]; holiday_name := c_names[i]; use_by := c_dates[i] + 30; used_on := c_used[i];
    state := case when c_used[i] is not null then 'used' when c_dates[i] + 30 < wib_today() then 'expired' else 'available' end;
    return next;
  end loop;
end $$;

create or replace function ph_summary(p_emp uuid)
returns table (earned integer, used integer, expired integer, available integer, next_use_by date)
language sql stable security definer set search_path = public as $$
  select count(*)::int, count(*) filter (where state = 'used')::int, count(*) filter (where state = 'expired')::int,
    count(*) filter (where state = 'available')::int, min(use_by) filter (where state = 'available')
  from ph_ledger(p_emp)
  where can_employee(p_emp) or p_emp = my_employee_id()
$$;

-- Could these dates be covered by usable PH days (not already taken by approved or waiting PH leave)?
create or replace function ph_covers(p_emp uuid, p_req uuid, p_from date, p_to date) returns boolean
language plpgsql stable security definer set search_path = public as $$
declare
  free date[];
  d date;
  i int;
begin
  select array_agg(holiday_date order by holiday_date) into free
  from ph_ledger(p_emp, true, p_req) where used_on is null;
  for d in select g.d::date from generate_series(p_from, p_to, interval '1 day') g(d)
           where not exists (select 1 from schedule_cells c where c.employee_id = p_emp and c.work_date = g.d::date and c.is_day_off)
           order by 1 loop
    i := null;
    for j in 1..coalesce(cardinality(free), 0) loop
      if free[j] is not null and free[j] <= d and d <= free[j] + 30 then i := j; exit; end if;
    end loop;
    if i is null then return false; end if;
    free[i] := null;
  end loop;
  return true;
end $$;

-- Leave balance per type for a year: entitlement, used (approved only), pending, remaining.
create or replace function leave_balance(p_emp uuid, p_year integer default extract(year from wib_today())::int)
returns table (type_id uuid, code text, name text, paid boolean, ph boolean, doc_required boolean,
               entitlement numeric, used numeric, pending numeric, remaining numeric, eligible boolean)
language sql stable security definer set search_path = public as $$
  select t.id, t.code, t.name, t.paid, t.ph, t.doc_required,
    case when t.ph then (select count(*) from ph_ledger(p_emp) l where extract(year from l.holiday_date) = p_year)
         when leave_eligible(p_emp) then t.yearly_days else 0 end,
    coalesce(sum(r.days) filter (where r.status = 'approved'), 0),
    coalesce(sum(r.days) filter (where r.status = 'submitted'), 0),
    case when t.ph then (select count(*) from ph_ledger(p_emp) l where l.state = 'available')
         when not leave_eligible(p_emp) then 0
         when t.yearly_days is null then null
         else t.yearly_days - coalesce(sum(r.days) filter (where r.status = 'approved'), 0) end,
    case when t.ph then (select kind = 'barista' from employees where id = p_emp) else leave_eligible(p_emp) end
  from leave_types t
  left join leave_requests r on r.type_id = t.id and r.employee_id = p_emp
    and extract(year from r.start_date) = p_year and r.status in ('approved', 'submitted')
  where t.active and (can_employee(p_emp) or p_emp = my_employee_id())
  group by t.id
  order by t.sort, t.name
$$;

-- ── Leave actions ───────────────────────────────────────────────────────
create or replace function save_leave(
  p_id uuid, p_type uuid, p_start date, p_end date, p_reason text, p_docs text[],
  p_submit boolean default false, p_corrects uuid default null
) returns uuid
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare
  v_emp uuid := my_employee_id();
  t leave_types;
  e employees;
  v_id uuid := p_id;
  v_days numeric;
  ph text;
begin
  if v_emp is null then raise exception 'Your login is not linked to an employee record.'; end if;
  select * into e from employees where id = v_emp;
  select * into t from leave_types where id = p_type;
  if t.id is null or not t.active then raise exception 'This leave type is not available.'; end if;
  if t.ph and e.kind <> 'barista' then raise exception 'PH days are for baristas.'; end if;
  if not t.ph and not leave_eligible(v_emp) then raise exception 'Leave is for Captain, Full-Time and head office staff. You can still use PH days.'; end if;
  if p_end < p_start then raise exception 'The end date is before the start date.'; end if;
  if e.first_work_day is not null and p_start < e.first_work_day then
    raise exception 'Leave can’t start before your first working day (%).', to_char(e.first_work_day, 'DD Mon YYYY');
  end if;
  foreach ph in array coalesce(p_docs, '{}') loop
    if split_part(ph, '/', 1) <> auth.uid()::text then raise exception 'Document upload is not yours.'; end if;
  end loop;
  v_days := leave_days(v_emp, p_start, p_end);
  if v_days = 0 then raise exception 'There are no working days in these dates.'; end if;
  if exists (select 1 from leave_requests r where r.employee_id = v_emp and r.status in ('submitted', 'approved')
             and r.id is distinct from v_id and r.id is distinct from p_corrects
             and r.start_date <= p_end and r.end_date >= p_start) then
    raise exception 'You already have leave on some of these days.';
  end if;
  if p_corrects is not null and not exists (select 1 from leave_requests r where r.id = p_corrects and r.employee_id = v_emp and r.status = 'approved') then
    raise exception 'Only your own approved leave can be corrected.';
  end if;

  if v_id is null then
    insert into leave_requests (employee_id, type_id, start_date, end_date, days, reason, doc_paths, corrects_id)
      values (v_emp, p_type, p_start, p_end, v_days, nullif(trim(p_reason), ''), coalesce(p_docs, '{}'), p_corrects)
      returning id into v_id;
  else
    update leave_requests set type_id = p_type, start_date = p_start, end_date = p_end, days = v_days,
      reason = nullif(trim(p_reason), ''), doc_paths = coalesce(p_docs, '{}')
      where id = v_id and employee_id = v_emp and status = 'draft';
    if not found then raise exception 'Only your own drafts can be edited.'; end if;
  end if;
  if p_submit then perform submit_leave(v_id); end if;
  return v_id;
end $$;

create or replace function submit_leave(p_id uuid) returns void
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare
  r leave_requests; t leave_types; v_left numeric; rt record;
begin
  select * into r from leave_requests where id = p_id;
  if r.id is null or r.employee_id <> my_employee_id() or r.status <> 'draft' then raise exception 'Only your own drafts can be sent.'; end if;
  select * into t from leave_types where id = r.type_id;
  if t.doc_required and cardinality(r.doc_paths) = 0 then raise exception '% needs a document (e.g. a doctor’s note).', t.name; end if;
  if t.ph then
    if not ph_covers(r.employee_id, r.id, r.start_date, r.end_date) then
      raise exception 'Not enough PH days for these dates. Each PH day must be used within 30 days of the holiday.';
    end if;
  elsif t.yearly_days is not null then
    select remaining - pending into v_left from leave_balance(r.employee_id, extract(year from r.start_date)::int) b where b.type_id = r.type_id;
    if coalesce(v_left, 0) + coalesce((select days from leave_requests where id = r.corrects_id and type_id = r.type_id), 0) < r.days then
      raise exception 'Not enough % left: % day(s) available.', t.name, greatest(coalesce(v_left, 0), 0);
    end if;
  end if;
  select * into rt from route_request('leave', r.id, r.employee_id);
  update leave_requests set status = 'submitted', submitted_at = now(), step = rt.o_step, boss_employee_id = rt.o_boss,
    decided_at = null, decided_by = null, decision_note = null where id = p_id;
  insert into approval_log (entity, entity_id, action, step) values ('leave', p_id, 'submitted', rt.o_step);
end $$;

create or replace function cancel_leave(p_id uuid) returns void
language plpgsql security definer set search_path = public as $$
begin
  update leave_requests set status = 'cancelled', decided_at = now()
    where id = p_id and employee_id = my_employee_id() and status in ('draft', 'submitted');
  if not found then raise exception 'Only your own drafts and waiting requests can be cancelled.'; end if;
  insert into approval_log (entity, entity_id, action) values ('leave', p_id, 'cancelled');
end $$;

create or replace function decide_leave(p_id uuid, p_approve boolean, p_note text) returns void
language plpgsql security definer set search_path = public as $$
declare r leave_requests; v_boss_me boolean;
begin
  select * into r from leave_requests where id = p_id;
  if r.id is null or r.status <> 'submitted' or not can_decide(r.employee_id, r.step, r.boss_employee_id) then
    raise exception 'You can’t decide this request.';
  end if;
  if not p_approve then
    if coalesce(trim(p_note), '') = '' then raise exception 'A rejection needs a note.'; end if;
    update leave_requests set status = 'rejected', decided_at = now(), decided_by = auth.uid(), decision_note = trim(p_note) where id = p_id;
    insert into approval_log (entity, entity_id, action, step, note) values ('leave', p_id, 'rejected', r.step, trim(p_note));
    return;
  end if;
  v_boss_me := r.step = 'boss' and r.boss_employee_id = my_employee_id();
  if v_boss_me and my_role() not in ('admin', 'pt') then
    update leave_requests set step = 'pt' where id = p_id;
    insert into approval_log (entity, entity_id, action, step, note) values ('leave', p_id, 'approved', 'boss', nullif(trim(p_note), ''));
    return;
  end if;
  if r.step = 'boss' and not v_boss_me then
    insert into approval_log (entity, entity_id, action, step, note) values ('leave', p_id, 'skipped', 'boss', 'Final approval given by the People team at the boss step.');
  end if;
  update leave_requests set status = 'approved', decided_at = now(), decided_by = auth.uid(), decision_note = nullif(trim(p_note), '') where id = p_id;
  insert into approval_log (entity, entity_id, action, step, note) values ('leave', p_id, 'approved', r.step, nullif(trim(p_note), ''));
  if r.corrects_id is not null then
    update leave_requests set status = 'cancelled', decision_note = 'Replaced by a correction' where id = r.corrects_id;
    insert into approval_log (entity, entity_id, action, note) values ('leave', r.corrects_id, 'replaced', 'Replaced by a correction');
  end if;
end $$;

-- ── Claim actions ───────────────────────────────────────────────────────
-- Saves the claim and replaces its receipts. p_receipts: [{type_id, spent_on, amount, remark, photo_path}]
create or replace function save_claim(p_id uuid, p_store uuid, p_title text, p_receipts jsonb, p_submit boolean default false)
returns uuid
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare
  v_emp uuid := my_employee_id();
  v_id uuid := p_id;
  x jsonb; t claim_types; n int := 0;
begin
  if v_emp is null then raise exception 'Your login is not linked to an employee record.'; end if;
  if coalesce(jsonb_array_length(p_receipts), 0) = 0 then raise exception 'Add at least one receipt.'; end if;
  if v_id is null then
    insert into claims (employee_id, store_id, title) values (v_emp, coalesce(p_store, (select home_store_id from employees where id = v_emp)), nullif(trim(p_title), ''))
      returning id into v_id;
  else
    update claims set store_id = coalesce(p_store, store_id), title = nullif(trim(p_title), '')
      where id = v_id and employee_id = v_emp and status in ('draft', 'store_review');
    if not found then raise exception 'Only your own drafts (or claims sent back) can be edited.'; end if;
    delete from claim_receipts where claim_id = v_id;
  end if;
  for x in select * from jsonb_array_elements(p_receipts) loop
    n := n + 1;
    select * into t from claim_types where id = (x ->> 'type_id')::uuid;
    if t.id is null then raise exception 'Receipt %: pick a claim type.', n; end if;
    if not t.active then raise exception 'Receipt %: % is switched off for new claims.', n, t.name; end if;
    if coalesce((x ->> 'amount')::numeric, 0) <= 0 then raise exception 'Receipt %: enter the amount.', n; end if;
    if t.max_amount is not null and (x ->> 'amount')::numeric > t.max_amount then
      raise exception 'Receipt %: % allows at most Rp %.', n, t.name, to_char(t.max_amount, 'FM999G999G999');
    end if;
    if (x ->> 'spent_on') is null or (x ->> 'spent_on')::date > wib_today() then raise exception 'Receipt %: enter the date spent (not in the future).', n; end if;
    if nullif(x ->> 'photo_path', '') is not null and split_part(x ->> 'photo_path', '/', 1) <> auth.uid()::text then
      raise exception 'Receipt %: photo upload is not yours.', n;
    end if;
    insert into claim_receipts (claim_id, type_id, spent_on, amount, remark, photo_path, sort)
      values (v_id, t.id, (x ->> 'spent_on')::date, (x ->> 'amount')::numeric, nullif(trim(x ->> 'remark'), ''), nullif(x ->> 'photo_path', ''), n);
  end loop;
  if p_submit then perform submit_claim(v_id); end if;
  return v_id;
end $$;

create or replace function submit_claim(p_id uuid) returns void
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare c claims; rt record; v_missing int;
begin
  select * into c from claims where id = p_id;
  if c.id is null or c.employee_id <> my_employee_id() or c.status not in ('draft', 'store_review') then
    raise exception 'Only your own drafts (or claims sent back) can be sent.';
  end if;
  if not exists (select 1 from claim_receipts where claim_id = p_id) then raise exception 'Add at least one receipt.'; end if;
  select count(*) into v_missing from claim_receipts r join claim_types t on t.id = r.type_id
    where r.claim_id = p_id and t.receipt_required and r.photo_path is null;
  if v_missing > 0 then raise exception 'Every receipt needs its photo before sending (% missing).', v_missing; end if;
  update claim_receipts set line_status = 'pending', approved_amount = null where claim_id = p_id;
  insert into approval_log (entity, entity_id, action) values ('claim', p_id, 'submitted');
  -- Claim types that need no approval are approved on submit.
  if not exists (select 1 from claim_receipts r join claim_types t on t.id = r.type_id where r.claim_id = p_id and t.approval_required) then
    update claim_receipts set line_status = 'approved', approved_amount = amount where claim_id = p_id;
    update claims set status = 'approved', step = null, submitted_at = now(), decided_at = now(), decision_note = 'Approved automatically (no approval needed for these claim types).' where id = p_id;
    insert into approval_log (entity, entity_id, action, note) values ('claim', p_id, 'approved', 'Automatic: no approval needed for these claim types.');
    return;
  end if;
  select * into rt from route_request('claim', p_id, c.employee_id);
  update claims set status = 'submitted', submitted_at = now(), step = rt.o_step, boss_employee_id = rt.o_boss,
    decided_at = null, decided_by = null where id = p_id;
end $$;

create or replace function cancel_claim(p_id uuid) returns void
language plpgsql security definer set search_path = public as $$
begin
  update claims set status = 'cancelled', decided_at = now()
    where id = p_id and employee_id = my_employee_id() and status in ('draft', 'store_review', 'submitted');
  if not found then raise exception 'Only your own drafts, sent-back or waiting claims can be cancelled.'; end if;
  insert into approval_log (entity, entity_id, action) values ('claim', p_id, 'cancelled');
end $$;

-- p_action: 'approve' (p_lines: [{id, approve:bool, amount}] or null for everything in full),
--           'reject' (note required), 'send_back' (note required).
create or replace function decide_claim(p_id uuid, p_action text, p_lines jsonb, p_note text) returns void
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare c claims; x jsonb; v_amt numeric; v_ok int; v_boss_me boolean;
begin
  select * into c from claims where id = p_id;
  if c.id is null or c.status <> 'submitted' or not can_decide(c.employee_id, c.step, c.boss_employee_id) then
    raise exception 'You can’t decide this claim.';
  end if;
  if p_action in ('reject', 'send_back') and coalesce(trim(p_note), '') = '' then
    raise exception 'Add a note for the person.';
  end if;
  if p_action = 'send_back' then
    update claims set status = 'store_review', step = null, decision_note = trim(p_note), decided_by = auth.uid(), decided_at = now() where id = p_id;
    insert into approval_log (entity, entity_id, action, step, note) values ('claim', p_id, 'sent_back', c.step, trim(p_note));
    return;
  end if;
  if p_action = 'reject' then
    update claim_receipts set line_status = 'rejected', approved_amount = 0 where claim_id = p_id;
    update claims set status = 'rejected', decision_note = trim(p_note), decided_by = auth.uid(), decided_at = now() where id = p_id;
    insert into approval_log (entity, entity_id, action, step, note) values ('claim', p_id, 'rejected', c.step, trim(p_note));
    return;
  end if;
  if p_action <> 'approve' then raise exception 'Unknown action %.', p_action; end if;

  if p_lines is null then
    update claim_receipts set line_status = 'approved', approved_amount = amount where claim_id = p_id;
  else
    for x in select * from jsonb_array_elements(p_lines) loop
      if (x ->> 'approve')::boolean then
        v_amt := coalesce((x ->> 'amount')::numeric, (select amount from claim_receipts where id = (x ->> 'id')::uuid));
        if v_amt <= 0 then raise exception 'An approved amount must be more than 0. Untick the receipt to reject it.'; end if;
        update claim_receipts set line_status = 'approved', approved_amount = least(v_amt, amount)
          where id = (x ->> 'id')::uuid and claim_id = p_id;
      else
        update claim_receipts set line_status = 'rejected', approved_amount = 0 where id = (x ->> 'id')::uuid and claim_id = p_id;
      end if;
    end loop;
  end if;
  select count(*) into v_ok from claim_receipts where claim_id = p_id and line_status = 'approved';
  if v_ok = 0 then
    if coalesce(trim(p_note), '') = '' then raise exception 'Every receipt is rejected: add a note for the person.'; end if;
    update claims set status = 'rejected', decision_note = trim(p_note), decided_by = auth.uid(), decided_at = now() where id = p_id;
    insert into approval_log (entity, entity_id, action, step, note) values ('claim', p_id, 'rejected', c.step, trim(p_note));
    return;
  end if;

  v_boss_me := c.step = 'boss' and c.boss_employee_id = my_employee_id();
  if v_boss_me and my_role() not in ('admin', 'pt') then
    update claims set step = 'pt' where id = p_id;
    insert into approval_log (entity, entity_id, action, step, note) values ('claim', p_id, 'approved', 'boss', nullif(trim(p_note), ''));
    return;
  end if;
  if c.step = 'boss' and not v_boss_me then
    insert into approval_log (entity, entity_id, action, step, note) values ('claim', p_id, 'skipped', 'boss', 'Final approval given by the People team at the boss step.');
  end if;
  update claims set status = 'approved', decision_note = nullif(trim(p_note), ''), decided_by = auth.uid(), decided_at = now() where id = p_id;
  insert into approval_log (entity, entity_id, action, step, note) values ('claim', p_id, 'approved', c.step, nullif(trim(p_note), ''));
end $$;

-- Claims with totals (claimed, approved), for lists.
create or replace view claims_view with (security_invoker = true) as
select c.*, e.full_name, e.position as emp_position, e.kind as emp_kind, s.name as store_name,
  coalesce((select sum(amount) from claim_receipts r where r.claim_id = c.id), 0) as total_claimed,
  coalesce((select sum(approved_amount) from claim_receipts r where r.claim_id = c.id and r.line_status = 'approved'), 0) as total_approved,
  (select count(*) from claim_receipts r where r.claim_id = c.id) as receipts,
  can_decide(c.employee_id, c.step, c.boss_employee_id) and c.status = 'submitted' as can_decide
from claims c
join employees e on e.id = c.employee_id
left join stores s on s.id = c.store_id;

create or replace view leave_view with (security_invoker = true) as
select r.*, e.full_name, e.position as emp_position, e.kind as emp_kind, e.home_store_id, t.name as type_name, t.paid, t.ph,
  s.name as store_name, b.full_name as boss_name,
  can_decide(r.employee_id, r.step, r.boss_employee_id) and r.status = 'submitted' as can_decide
from leave_requests r
join employees e on e.id = r.employee_id
join leave_types t on t.id = r.type_id
left join stores s on s.id = e.home_store_id
left join employees b on b.id = r.boss_employee_id;

-- History of a request with names.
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
    )
  order by l.at
$$;

-- Am I someone's boss? (shows the phone Approvals page)
create or replace function i_am_boss() returns boolean
language sql stable security definer set search_path = public as $$
  select exists (select 1 from departments d where d.leader_employee_id = my_employee_id())
$$;

-- ── Attendance now knows about leave ────────────────────────────────────
-- Approved leave shows as On Leave. If the person clocked in anyway, the punch wins
-- and the day is flagged (leave_conflict).
drop function if exists attendance_days(date, date, uuid, boolean);
create function attendance_days(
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
  gps_issue boolean, photo_issue boolean, corrected boolean, late_out_status text,
  leave_type text, leave_paid boolean, leave_conflict boolean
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
ldays as (
  select distinct on (l.employee_id, g.d::date) l.employee_id, g.d::date as work_date, t.name as leave_type, t.paid
  from leave_requests l join emp on emp.id = l.employee_id
  join leave_types t on t.id = l.type_id
  cross join generate_series(greatest(l.start_date, p_from), least(l.end_date, p_to), interval '1 day') g(d)
  where l.status = 'approved' and l.start_date <= p_to and l.end_date >= p_from
    and (emp.kind = 'barista' or extract(isodow from g.d) < 6)
  order by l.employee_id, g.d::date, l.decided_at desc
),
days as (
  select employee_id, work_date from cells
  union
  select employee_id, work_date from pdays
  union
  select employee_id, work_date from ldays
),
base as (
  select d.employee_id, d.work_date, e.full_name, e.position, e.kind, e.home_store_id,
    c.cell_id, coalesce(c.is_day_off, false) as is_day_off, c.template_name, c.sched_start, c.sched_end, c.grace_minutes, c.break_minutes,
    coalesce(c.store_id, pin.store_id, e.home_store_id) as store_id,
    pin.id as in_id, pin.at as in_raw, pin.place as in_place,
    pout.id as out_id, pout.at as out_raw, pout.place as out_place, pout.late_out_status,
    cor.req_in, cor.req_out,
    lv.leave_type, lv.paid as leave_paid,
    exists (select 1 from punches x where x.employee_id = d.employee_id and x.work_date = d.work_date
            and x.gps_flag and x.review_status = 'flagged') as gps_issue,
    exists (select 1 from punches x where x.employee_id = d.employee_id and x.work_date = d.work_date
            and x.photo_flag and x.review_status = 'flagged') as photo_issue
  from days d
  join emp e on e.id = d.employee_id
  left join cells c on c.employee_id = d.employee_id and c.work_date = d.work_date
  left join ldays lv on lv.employee_id = d.employee_id and lv.work_date = d.work_date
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
    when p.leave_type is not null and p.in_eff is null then 'On Leave'
    when p.is_day_off and p.in_eff is null then 'Day Off'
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
  p.gps_issue, p.photo_issue, p.corrected, coalesce(p.late_out_status, 'none'),
  p.leave_type, p.leave_paid, (p.leave_type is not null and p.in_eff is not null)
from pay p
left join stores s on s.id = p.store_id
where (p_store is null or p.store_id = p_store)
  and (p_include_test or not coalesce(s.is_test, false))
order by p.work_date, s.name, p.sched_start nulls last, p.full_name
$$;

-- Approved leave blocks clocking in (server side).
create or replace function on_leave(p_emp uuid, p_date date) returns boolean
language sql stable security definer set search_path = public as $$
  select exists (select 1 from leave_requests r where r.employee_id = p_emp and r.status = 'approved'
                 and p_date between r.start_date and r.end_date)
$$;

-- Menu badges, now with leave and claims waiting for the caller.
drop function if exists my_badges();
create function my_badges() returns table (review integer, corrections integer, leave integer, claims integer)
language sql stable security definer set search_path = public as $$
  select
    (select count(*)::int from punches p where is_manager() and can_employee(p.employee_id)
       and (p.review_status = 'flagged' or p.late_out_status = 'pending')),
    (select count(*)::int from attendance_corrections k where is_manager() and can_employee(k.employee_id)
       and k.status = 'waiting' and k.employee_id is distinct from my_employee_id()),
    (select count(*)::int from leave_requests r where r.status = 'submitted' and can_decide(r.employee_id, r.step, r.boss_employee_id)),
    (select count(*)::int from claims c where c.status = 'submitted' and can_decide(c.employee_id, c.step, c.boss_employee_id))
$$;

-- ── Privacy rules for the new tables ────────────────────────────────────
do $$
declare t text;
begin
  foreach t in array array['departments', 'leave_types', 'holidays', 'leave_requests', 'claim_types', 'claims', 'claim_receipts', 'approval_log'] loop
    execute format('alter table %I enable row level security', t);
    execute format('revoke all on %I from anon', t);
    execute format('grant select, insert, update, delete on %I to authenticated', t);
  end loop;
end $$;
revoke all on leave_view, claims_view from anon;
grant select on leave_view, claims_view to authenticated;

drop policy if exists read on departments;   drop policy if exists write on departments;
drop policy if exists read on leave_types;   drop policy if exists write on leave_types;
drop policy if exists read on holidays;      drop policy if exists write on holidays;
drop policy if exists read on claim_types;   drop policy if exists write on claim_types;
drop policy if exists read on leave_requests;
drop policy if exists read on claims;
drop policy if exists read on claim_receipts;
create policy read on departments for select to authenticated using (true);
create policy write on departments for all to authenticated using (is_setup_admin()) with check (is_setup_admin());
create policy read on leave_types for select to authenticated using (true);
create policy write on leave_types for all to authenticated using (is_setup_admin()) with check (is_setup_admin());
create policy read on holidays for select to authenticated using (true);
create policy write on holidays for all to authenticated using (is_setup_admin()) with check (is_setup_admin());
create policy read on claim_types for select to authenticated using (true);
create policy write on claim_types for all to authenticated using (is_setup_admin()) with check (is_setup_admin());
-- Drafts are visible only to their author. Requests change only through the functions above.
create policy read on leave_requests for select to authenticated using (
  employee_id = my_employee_id()
  or (status <> 'draft' and (can_employee(employee_id) or boss_employee_id = my_employee_id()))
);
create policy read on claims for select to authenticated using (
  employee_id = my_employee_id()
  or (status <> 'draft' and (can_employee(employee_id) or boss_employee_id = my_employee_id()))
);
create policy read on claim_receipts for select to authenticated using (
  exists (select 1 from claims c where c.id = claim_id)
);
-- approval_log: no direct reads; use request_history().

-- Bosses may open their team's files (leave documents, receipt photos).
create or replace function can_see_user_files(p_folder text) returns boolean
language sql stable security definer set search_path = public as $$
  select p_folder = auth.uid()::text or exists (
    select 1 from user_profiles u join employees e on e.email = lower(u.email)
    where u.user_id::text = p_folder
      and ((is_manager() and can_employee(e.id)) or find_boss(e.id) = my_employee_id())
  )
$$;

-- Function permissions: only signed-in users.
do $$
declare f record;
begin
  for f in
    select p.oid::regprocedure as sig from pg_proc p join pg_namespace n on n.oid = p.pronamespace
    where n.nspname = 'public' and p.prokind = 'f'
  loop
    execute format('revoke execute on function %s from public, anon', f.sig);
    execute format('grant execute on function %s to authenticated', f.sig);
  end loop;
end $$;
revoke execute on function deactivate_leavers() from authenticated;
revoke execute on function route_request(text, uuid, uuid) from authenticated;

-- ── Defaults (editable in Setup) ────────────────────────────────────────
insert into leave_types (code, name, yearly_days, paid, doc_required, ph, sort) values
  ('ANNUAL', 'Annual leave', 12, true, false, false, 1),
  ('SICK', 'Sick leave (doctor''s note)', null, true, true, false, 2),
  ('PH', 'PH day (public holiday worked)', null, true, false, true, 3),
  ('MARRIAGE', 'Own marriage', 3, true, true, false, 4),
  ('CHILD_MARRIAGE', 'Child''s marriage', 2, true, true, false, 5),
  ('CHILD_RITE', 'Child''s circumcision or baptism', 2, true, true, false, 6),
  ('BIRTH', 'Wife gives birth or miscarries', 2, true, true, false, 7),
  ('BEREAVE_FAMILY', 'Death of spouse, parent, child or in-law', 2, true, true, false, 8),
  ('BEREAVE_HOUSE', 'Death of a household member', 1, true, true, false, 9),
  ('MATERNITY', 'Maternity leave', 90, true, true, false, 10),
  ('MISCARRIAGE', 'Miscarriage leave', 45, true, true, false, 11),
  ('UNPAID', 'Unpaid leave', null, false, false, false, 12)
on conflict (code) do nothing;

insert into claim_types (name, max_amount, receipt_required, approval_required) values
  ('Store supplies', 500000, true, true),
  ('Transport', 200000, true, true),
  ('Cleaning', 300000, true, true),
  ('Training meals', 100000, true, true),
  ('Parking', 50000, false, false),
  ('Other', 1000000, true, true)
on conflict (name) do nothing;

-- Indonesia national holidays 2026 (verify with "Sync holidays" on the Holidays page).
insert into holidays (holiday_date, name, kind) values
  ('2026-01-01', 'New Year''s Day', 'national'),
  ('2026-01-16', 'Isra Mi''raj', 'national'),
  ('2026-02-17', 'Chinese New Year', 'national'),
  ('2026-03-19', 'Nyepi (Day of Silence)', 'national'),
  ('2026-03-20', 'Eid al-Fitr', 'national'),
  ('2026-03-21', 'Eid al-Fitr (2nd day)', 'national'),
  ('2026-04-03', 'Good Friday', 'national'),
  ('2026-04-05', 'Easter Sunday', 'national'),
  ('2026-05-01', 'Labour Day', 'national'),
  ('2026-05-14', 'Ascension of Jesus Christ', 'national'),
  ('2026-05-27', 'Eid al-Adha', 'national'),
  ('2026-05-31', 'Vesak Day', 'national'),
  ('2026-06-01', 'Pancasila Day', 'national'),
  ('2026-06-16', 'Islamic New Year', 'national'),
  ('2026-08-17', 'Independence Day', 'national'),
  ('2026-08-25', 'Prophet Muhammad''s Birthday', 'national'),
  ('2026-12-25', 'Christmas Day', 'national')
on conflict do nothing;

-- Role Access: new pages.
insert into role_page_access (role, page)
select r::people_role, p from (values
  ('admin', 'leave'), ('admin', 'claims'), ('admin', 'leave-types'), ('admin', 'claim-types'), ('admin', 'holidays'), ('admin', 'departments'),
  ('pt', 'leave'), ('pt', 'claims'), ('pt', 'leave-types'), ('pt', 'claim-types'), ('pt', 'holidays'), ('pt', 'departments'),
  ('ops_head', 'leave'), ('ops_head', 'claims'),
  ('am', 'leave'), ('am', 'claims')
) v(r, p)
on conflict do nothing;

-- A boss can see their own team (their requests, attendance and files).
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
  ) or (
    my_employee_id() is not null and find_boss(p_emp) = my_employee_id()
  )
$$;
