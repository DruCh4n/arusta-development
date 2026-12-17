-- Arusta Development · Phase 4a: employee lifecycle (spec section 7).
-- Employee data & statutory numbers, HO roles, promotions, contracts & probation,
-- disciplinary letters, assets, offboarding, self-service data updates, profile photo
-- requests, certificates and the employee reports.

-- ═════════════════════════════════════════════════════════════════════════
-- Employee data (7.4)
-- ═════════════════════════════════════════════════════════════════════════
alter table employees add column if not exists nik text;              -- KTP number
alter table employees add column if not exists birth_date date;
alter table employees add column if not exists address text;
alter table employees add column if not exists emergency_name text;
alter table employees add column if not exists emergency_phone text;
alter table employees add column if not exists bank_name text;
alter table employees add column if not exists bank_account text;
alter table employees add column if not exists npwp text;
alter table employees add column if not exists bpjs_kes text;
alter table employees add column if not exists bpjs_tk text;

-- Documents: a private bucket. Files sit under the uploader's login folder.
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('documents', 'documents', false, 5242880, array['image/jpeg', 'image/png', 'image/webp', 'application/pdf'])
on conflict (id) do update set public = false, file_size_limit = excluded.file_size_limit,
  allowed_mime_types = excluded.allowed_mime_types;

create table if not exists employee_documents (
  id uuid primary key default gen_random_uuid(),
  employee_id uuid not null references employees(id) on delete cascade,
  kind text not null,
  path text not null,
  uploaded_by uuid default auth.uid(),
  uploaded_at timestamptz not null default now()
);
create index if not exists employee_documents_emp on employee_documents (employee_id, kind);

-- ── HO roles (7.13) ─────────────────────────────────────────────────────
create table if not exists ho_roles (
  id uuid primary key default gen_random_uuid(),
  name text not null unique,
  active boolean not null default true
);
insert into ho_roles (name)
select distinct ho_role from employees where ho_role is not null and ho_role <> ''
on conflict do nothing;

-- ── Position history: also records HO role, and a start date set by promotions ──
alter table position_history add column if not exists ho_role text;

create or replace function track_position() returns trigger
language plpgsql security definer set search_path = public as $$
declare v_from date;
begin
  if coalesce(current_setting('arusta.rename_role', true), '') = 'on' then return new; end if;
  if tg_op = 'INSERT' or new.position is distinct from old.position or new.ho_role is distinct from old.ho_role then
    v_from := coalesce(nullif(current_setting('arusta.position_from', true), '')::date,
                       case when tg_op = 'INSERT' then new.hire_date end, wib_today());
    update position_history set to_date = greatest(from_date, v_from - 1)
      where employee_id = new.id and to_date is null;
    insert into position_history (employee_id, position, ho_role, from_date)
      values (new.id, new.position, new.ho_role, v_from);
  end if;
  return new;
end $$;
drop trigger if exists track_position on employees;
create trigger track_position after insert or update of position, ho_role on employees
  for each row execute function track_position();

-- ── Request history: every new entity ───────────────────────────────────
alter table approval_log drop constraint if exists approval_log_entity_check;
alter table approval_log add constraint approval_log_entity_check check (entity in
  ('leave', 'claim', 'shift_change', 'move', 'promotion', 'contract', 'warning', 'asset', 'asset_request',
   'data_change', 'photo', 'offboarding'));

create or replace function log_action(p_entity text, p_id uuid, p_action text, p_note text default null, p_step text default null)
returns void language sql security definer set search_path = public as $$
  insert into approval_log (entity, entity_id, action, step, note) values (p_entity, p_id, p_action, p_step, p_note)
$$;

-- ═════════════════════════════════════════════════════════════════════════
-- Promotions (7.4)
-- ═════════════════════════════════════════════════════════════════════════
create table if not exists promotions (
  id uuid primary key default gen_random_uuid(),
  employee_id uuid not null references employees(id) on delete cascade,
  from_position position_t not null,
  from_ho_role text,
  to_position position_t not null,
  to_ho_role text,
  effective_date date not null,
  reason text,
  status text not null default 'pending' check (status in ('pending', 'approved', 'rejected', 'cancelled')),
  applied_at timestamptz,
  requested_by uuid default auth.uid(),
  requested_at timestamptz not null default now(),
  decided_by uuid,
  decided_at timestamptz,
  decision_note text
);
create index if not exists promotions_emp on promotions (employee_id, status);

create or replace function position_rank(p position_t) returns integer
language sql immutable as $$
  select case p when 'Intern' then 0 when 'PT' then 1 when 'JB' then 2 when 'FT' then 3 when 'Captain' then 4 else 9 end
$$;

create or replace function request_promotion(p_emp uuid, p_to position_t, p_ho_role text, p_date date, p_reason text)
returns uuid language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare e employees; v_id uuid; v_role text := nullif(trim(coalesce(p_ho_role, '')), '');
begin
  if not (is_manager() and can_employee(p_emp)) then raise exception 'You can only propose promotions for your own people.'; end if;
  select * into e from employees where id = p_emp and active;
  if not found then raise exception 'Employee not found.'; end if;
  if p_date is null then raise exception 'Pick the date the new position starts.'; end if;
  if exists (select 1 from promotions where employee_id = p_emp and status = 'pending') then
    raise exception '% already has a promotion waiting.', e.full_name;
  end if;
  if p_to = 'HO' then
    if v_role is null or not exists (select 1 from ho_roles where name = v_role and active) then
      raise exception 'Pick an HO role from the list.';
    end if;
    if e.position = 'HO' and e.ho_role is not distinct from v_role then raise exception 'That is already their role.'; end if;
  else
    v_role := null;
    if e.position = 'HO' then raise exception 'Head office staff can only move to another HO role.'; end if;
    if position_rank(p_to) <= position_rank(e.position) then
      raise exception 'A promotion moves up the ladder (Intern → PT → JB → FT → Captain). Skipping rungs is fine.';
    end if;
  end if;
  insert into promotions (employee_id, from_position, from_ho_role, to_position, to_ho_role, effective_date, reason)
    values (p_emp, e.position, e.ho_role, p_to, v_role, p_date, nullif(trim(p_reason), ''))
    returning id into v_id;
  perform log_action('promotion', v_id, 'created', p_reason);
  return v_id;
end $$;

-- Apply an approved promotion: the new position counts from its start date.
create or replace function apply_promotion(p_id uuid) returns void
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare p promotions;
begin
  select * into p from promotions where id = p_id and status = 'approved' and applied_at is null for update;
  if not found then return; end if;
  perform set_config('arusta.position_from', p.effective_date::text, true);
  perform set_config('arusta.system_change', 'on', true);
  if p.to_position = 'HO' then
    update employees set position = 'HO', ho_role = p.to_ho_role, kind = 'ho', home_store_id = null where id = p.employee_id;
    -- Head office has no shifts: clear store shifts from the start date.
    delete from schedule_cells where employee_id = p.employee_id and work_date >= greatest(p.effective_date, wib_today());
  else
    update employees set position = p.to_position where id = p.employee_id;
  end if;
  perform set_config('arusta.position_from', '', true);
  perform set_config('arusta.system_change', 'off', true);
  update promotions set applied_at = now() where id = p_id;
  perform log_action('promotion', p_id, 'applied', 'Position changed from ' || to_char(p.effective_date, 'DD Mon YYYY') || '.');
end $$;

create or replace function apply_due_promotions() returns integer
language plpgsql security definer set search_path = public as $$
declare r record; n integer := 0;
begin
  for r in select id from promotions where status = 'approved' and applied_at is null and effective_date <= wib_today()
           order by effective_date loop
    perform apply_promotion(r.id);
    n := n + 1;
  end loop;
  return n;
end $$;

create or replace function decide_promotion(p_id uuid, p_approve boolean, p_note text default null)
returns void language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare p promotions;
begin
  if not is_hr() then raise exception 'Only the People team decides promotions.'; end if;
  select * into p from promotions where id = p_id for update;
  if not found or p.status <> 'pending' then raise exception 'This promotion is no longer waiting.'; end if;
  if not p_approve and nullif(trim(coalesce(p_note, '')), '') is null then raise exception 'Give a reason for rejecting.'; end if;
  update promotions set status = case when p_approve then 'approved' else 'rejected' end,
    decided_by = auth.uid(), decided_at = now(), decision_note = nullif(trim(p_note), '') where id = p_id;
  perform log_action('promotion', p_id, case when p_approve then 'approved' else 'rejected' end, p_note);
  if p_approve and p.effective_date <= wib_today() then perform apply_promotion(p_id); end if;
end $$;

create or replace function cancel_promotion(p_id uuid) returns void
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
begin
  update promotions set status = 'cancelled' where id = p_id and status = 'pending' and (requested_by = auth.uid() or is_hr());
  if not found then raise exception 'Only a waiting promotion can be cancelled, by whoever proposed it.'; end if;
  perform log_action('promotion', p_id, 'cancelled');
end $$;

create or replace function promotions_list(p_all boolean default false)
returns table (id uuid, employee_id uuid, full_name text, store_name text, from_position position_t, from_ho_role text,
               to_position position_t, to_ho_role text, effective_date date, reason text, status text, applied boolean,
               requested_by_name text, requested_at timestamptz, decision_note text, can_decide boolean, can_cancel boolean)
language sql stable security definer set search_path = public as $$
  select p.id, p.employee_id, e.full_name, s.name, p.from_position, p.from_ho_role, p.to_position, p.to_ho_role,
    p.effective_date, p.reason, p.status, p.applied_at is not null,
    (select coalesce(x.full_name, u.display_name) from user_profiles u left join employees x on x.email = lower(u.email) where u.user_id = p.requested_by),
    p.requested_at, p.decision_note,
    p.status = 'pending' and is_hr(),
    p.status = 'pending' and (p.requested_by = auth.uid() or is_hr())
  from promotions p join employees e on e.id = p.employee_id left join stores s on s.id = e.home_store_id
  where is_manager() and can_employee(p.employee_id)
    and (p_all or p.status = 'pending' or p.requested_at > now() - interval '60 days')
  order by (p.status = 'pending') desc, p.requested_at desc
$$;

-- ═════════════════════════════════════════════════════════════════════════
-- Contracts & probation (7.7)
-- ═════════════════════════════════════════════════════════════════════════
create table if not exists contracts (
  id uuid primary key default gen_random_uuid(),
  employee_id uuid not null references employees(id) on delete cascade,
  contract_type text not null check (contract_type in ('fixed', 'permanent')),
  start_date date not null,
  end_date date,
  probation_end date,
  probation_result text check (probation_result in ('passed', 'ended')),
  status text not null default 'active' check (status in ('active', 'superseded', 'ended')),
  replaced_by uuid references contracts(id),
  note text,
  created_by uuid default auth.uid(),
  created_at timestamptz not null default now(),
  constraint contracts_fixed_end check (contract_type = 'permanent' or end_date is not null),
  constraint contracts_dates check (end_date is null or end_date >= start_date)
);
create index if not exists contracts_emp on contracts (employee_id, status);
create unique index if not exists contracts_one_active on contracts (employee_id) where status = 'active';

-- Start a contract. Any active contract is kept as "Superseded".
create or replace function add_contract(p_emp uuid, p_type text, p_start date, p_end date, p_probation_end date, p_note text default null)
returns uuid language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare v_id uuid; v_old uuid;
begin
  if not is_hr() then raise exception 'Only the People team manages contracts.'; end if;
  if p_type not in ('fixed', 'permanent') then raise exception 'Pick fixed-term or permanent.'; end if;
  if p_start is null then raise exception 'Pick the start date.'; end if;
  if p_type = 'fixed' and (p_end is null or p_end < p_start) then raise exception 'A fixed-term contract needs an end date after its start.'; end if;
  if p_probation_end is not null and p_probation_end < p_start then raise exception 'Probation must end after the contract starts.'; end if;
  select id into v_old from contracts where employee_id = p_emp and status = 'active' for update;
  if v_old is not null then update contracts set status = 'superseded' where id = v_old; end if;
  insert into contracts (employee_id, contract_type, start_date, end_date, probation_end, note)
    values (p_emp, p_type, p_start, case when p_type = 'fixed' then p_end end, p_probation_end, nullif(trim(p_note), ''))
    returning id into v_id;
  if v_old is not null then
    update contracts set replaced_by = v_id where id = v_old;
    perform log_action('contract', v_old, 'superseded', 'Replaced by a new ' || p_type || ' contract.');
  end if;
  perform log_action('contract', v_id, 'created', p_note);
  return v_id;
end $$;

-- Setting a last working day starts offboarding.
create or replace function set_last_day(p_emp uuid, p_date date) returns void
language plpgsql security definer set search_path = public as $$
begin
  update employees set last_work_day = p_date where id = p_emp;
  insert into offboarding (employee_id) values (p_emp) on conflict (employee_id) do nothing;
end $$;

-- extend | permanent | end | probation_pass | probation_extend | probation_end
create or replace function contract_action(p_id uuid, p_action text, p_date date default null, p_note text default null)
returns uuid language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare c contracts; v_new uuid; v_day date;
begin
  if not is_hr() then raise exception 'Only the People team manages contracts.'; end if;
  select * into c from contracts where id = p_id for update;
  if not found or c.status <> 'active' then raise exception 'Only an active contract can be changed.'; end if;

  if p_action = 'extend' then
    if c.contract_type <> 'fixed' then raise exception 'Only a fixed-term contract can be extended.'; end if;
    if p_date is null or p_date <= c.end_date then raise exception 'The new end date must be after %.', to_char(c.end_date, 'DD Mon YYYY'); end if;
    v_new := add_contract(c.employee_id, 'fixed', c.end_date + 1, p_date, null, coalesce(p_note, 'Extension'));
  elsif p_action = 'permanent' then
    v_new := add_contract(c.employee_id, 'permanent', coalesce(p_date, case when c.end_date >= wib_today() then c.end_date + 1 end, wib_today()),
                          null, null, coalesce(p_note, 'Made permanent'));
  elsif p_action = 'end' then
    v_day := coalesce(p_date, c.end_date, wib_today());
    if v_day < c.start_date then raise exception 'The last working day cannot be before the contract started.'; end if;
    update contracts set status = 'ended', end_date = v_day where id = p_id;
    perform set_last_day(c.employee_id, v_day);
    perform log_action('contract', p_id, 'ended', coalesce(p_note, '') || ' Last working day ' || to_char(v_day, 'DD Mon YYYY') || '.');
  elsif p_action = 'probation_pass' then
    if c.probation_end is null or c.probation_result is not null then raise exception 'There is no open probation on this contract.'; end if;
    update contracts set probation_result = 'passed' where id = p_id;
    perform log_action('contract', p_id, 'probation passed', p_note);
  elsif p_action = 'probation_extend' then
    if c.probation_end is null or c.probation_result is not null then raise exception 'There is no open probation on this contract.'; end if;
    if p_date is null or p_date <= c.probation_end then raise exception 'The new probation end must be after %.', to_char(c.probation_end, 'DD Mon YYYY'); end if;
    update contracts set probation_end = p_date where id = p_id;
    perform log_action('contract', p_id, 'probation extended', 'New end ' || to_char(p_date, 'DD Mon YYYY') || '. ' || coalesce(p_note, ''));
  elsif p_action = 'probation_end' then
    if c.probation_end is null or c.probation_result is not null then raise exception 'There is no open probation on this contract.'; end if;
    v_day := coalesce(p_date, c.probation_end);
    update contracts set probation_result = 'ended', status = 'ended', end_date = v_day where id = p_id;
    perform set_last_day(c.employee_id, v_day);
    perform log_action('contract', p_id, 'probation ended', coalesce(p_note, '') || ' Last working day ' || to_char(v_day, 'DD Mon YYYY') || '.');
  else
    raise exception 'Unknown action.';
  end if;
  return coalesce(v_new, p_id);
end $$;

-- Every active person with their current contract and what is due.
create or replace function contracts_overview()
returns table (employee_id uuid, full_name text, kind emp_kind, emp_position position_t, store_name text, hire_date date,
               last_work_day date, contract_id uuid, contract_type text, start_date date, end_date date, probation_end date,
               probation_result text, contract_due boolean, probation_due boolean, past_due boolean, history_count integer)
language sql stable security definer set search_path = public as $$
  select e.id, e.full_name, e.kind, e.position, s.name, e.hire_date, e.last_work_day,
    c.id, c.contract_type, c.start_date, c.end_date, c.probation_end, c.probation_result,
    coalesce(c.contract_type = 'fixed' and c.end_date <= wib_today() + 30, false),
    coalesce(c.probation_end is not null and c.probation_result is null and c.probation_end <= wib_today() + 30, false),
    coalesce((c.contract_type = 'fixed' and c.end_date < wib_today())
          or (c.probation_end is not null and c.probation_result is null and c.probation_end < wib_today()), false),
    (select count(*)::int from contracts x where x.employee_id = e.id)
  from employees e
  left join contracts c on c.employee_id = e.id and c.status = 'active'
  left join stores s on s.id = e.home_store_id
  where e.active and is_manager() and can_employee(e.id) and not e.is_test
  order by e.full_name
$$;

-- ═════════════════════════════════════════════════════════════════════════
-- Disciplinary (7.10)
-- ═════════════════════════════════════════════════════════════════════════
create table if not exists warnings (
  id uuid primary key default gen_random_uuid(),
  employee_id uuid not null references employees(id) on delete cascade,
  level text not null check (level in ('VERBAL', 'SP1', 'SP2', 'SP3')),
  issue_date date not null,
  reason text not null,
  created_by uuid default auth.uid(),
  created_at timestamptz not null default now(),
  revoked_at timestamptz,
  revoked_reason text,
  replaced_by uuid references warnings(id)
);
create index if not exists warnings_emp on warnings (employee_id, issue_date);

create or replace function warning_state(w warnings) returns text
language sql stable set search_path = public as $$
  select case when w.revoked_at is not null then 'Revoked'
              when w.issue_date + interval '6 months' <= wib_today() then 'Expired'
              else 'Active' end
$$;

-- The SP letter in force, and what the next letter would be.
create or replace function next_sp(p_emp uuid) returns table (in_force text, in_force_until date, next_level text)
language sql stable security definer set search_path = public as $$
  with f as (
    select w.level, (w.issue_date + interval '6 months')::date - 1 as until
    from warnings w where w.employee_id = p_emp and w.level <> 'VERBAL' and warning_state(w) = 'Active'
      and (is_manager() and can_employee(p_emp) or p_emp = my_employee_id())
    order by w.level desc, w.issue_date desc limit 1
  )
  select (select level from f), (select until from f),
    case (select level from f) when 'SP1' then 'SP2' when 'SP2' then 'SP3' when 'SP3' then null else 'SP1' end
$$;

create or replace function issue_warning(p_emp uuid, p_verbal boolean, p_date date, p_reason text)
returns uuid language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare v_level text; v_old uuid; v_id uuid; v_in text;
begin
  if not (is_manager() and can_employee(p_emp)) then raise exception 'You can only warn your own people.'; end if;
  if nullif(trim(coalesce(p_reason, '')), '') is null then raise exception 'Write the reason.'; end if;
  p_date := coalesce(p_date, wib_today());
  if p_date > wib_today() then raise exception 'The issue date cannot be in the future.'; end if;
  if p_date < wib_today() - 30 then raise exception 'The issue date can be at most 30 days back.'; end if;
  if p_verbal then
    v_level := 'VERBAL';
  else
    select in_force, next_level into v_in, v_level from next_sp(p_emp);
    if v_level is null then raise exception 'SP3 is already in force. The next step is ending the contract.'; end if;
    select w.id into v_old from warnings w where w.employee_id = p_emp and w.level = v_in and warning_state(w) = 'Active'
      order by w.issue_date desc limit 1;
  end if;
  insert into warnings (employee_id, level, issue_date, reason) values (p_emp, v_level, p_date, trim(p_reason)) returning id into v_id;
  if v_old is not null then
    update warnings set revoked_at = now(), revoked_reason = 'Revoked – replaced by ' || v_level, replaced_by = v_id where id = v_old;
    perform log_action('warning', v_old, 'revoked', 'Replaced by ' || v_level);
  end if;
  perform log_action('warning', v_id, 'created', v_level);
  return v_id;
end $$;

create or replace function revoke_warning(p_id uuid, p_reason text) returns void
language plpgsql security definer set search_path = public as $$
declare v_back uuid;
begin
  if not is_hr() then raise exception 'Only the People team can revoke a letter.'; end if;
  if nullif(trim(coalesce(p_reason, '')), '') is null then raise exception 'Say why the letter was given in error.'; end if;
  update warnings set revoked_at = now(), revoked_reason = 'Revoked by hand: ' || trim(p_reason) where id = p_id and revoked_at is null;
  if not found then raise exception 'This letter is already revoked.'; end if;
  perform log_action('warning', p_id, 'revoked', p_reason);
  -- A letter given in error never happened: the one it replaced is back in force (if still within its 6 months).
  update warnings w set revoked_at = null, revoked_reason = null, replaced_by = null
    where w.replaced_by = p_id and w.issue_date + interval '6 months' > wib_today()
    returning w.id into v_back;
  if v_back is not null then perform log_action('warning', v_back, 'restored', 'The letter that replaced it was revoked.'); end if;
end $$;

create or replace function warnings_list()
returns table (id uuid, employee_id uuid, full_name text, store_name text, level text, issue_date date, valid_until date,
               reason text, state text, revoked_reason text, issued_by text)
language sql stable security definer set search_path = public as $$
  select w.id, w.employee_id, e.full_name, s.name, w.level, w.issue_date, (w.issue_date + interval '6 months')::date - 1,
    w.reason, warning_state(w), w.revoked_reason,
    (select coalesce(x.full_name, u.display_name) from user_profiles u left join employees x on x.email = lower(u.email) where u.user_id = w.created_by)
  from warnings w join employees e on e.id = w.employee_id left join stores s on s.id = e.home_store_id
  where is_manager() and can_employee(w.employee_id)
  order by w.issue_date desc, w.created_at desc
$$;

-- ═════════════════════════════════════════════════════════════════════════
-- Assets (7.11)
-- ═════════════════════════════════════════════════════════════════════════
create table if not exists assets (
  id uuid primary key default gen_random_uuid(),
  tag text not null unique,
  name text not null,
  category text not null default 'Other',
  serial text,
  status text not null default 'available' check (status in ('available', 'assigned', 'in_repair', 'lost', 'retired')),
  holder_id uuid references employees(id),
  note text,
  created_at timestamptz not null default now(),
  constraint assets_holder check ((status = 'assigned') = (holder_id is not null))
);
create table if not exists asset_events (
  id bigserial primary key,
  asset_id uuid not null references assets(id) on delete cascade,
  at timestamptz not null default now(),
  actor uuid default auth.uid(),
  action text not null,
  employee_id uuid references employees(id),
  condition text,
  note text
);
create table if not exists asset_requests (
  id uuid primary key default gen_random_uuid(),
  asset_id uuid not null references assets(id) on delete cascade,
  employee_id uuid not null references employees(id) on delete cascade,
  kind text not null check (kind in ('take', 'return')),
  note text,
  status text not null default 'pending' check (status in ('pending', 'approved', 'rejected', 'cancelled')),
  created_at timestamptz not null default now(),
  decided_by uuid,
  decided_at timestamptz,
  decision_note text
);
create unique index if not exists asset_requests_one_pending on asset_requests (asset_id) where status = 'pending';

create or replace function save_asset(p_id uuid, p_tag text, p_name text, p_category text, p_serial text, p_note text)
returns uuid language plpgsql security definer set search_path = public as $$
declare v_id uuid;
begin
  if not is_hr() then raise exception 'Only the People team manages assets.'; end if;
  if nullif(trim(p_tag), '') is null or nullif(trim(p_name), '') is null then raise exception 'Tag and name are needed.'; end if;
  if p_id is null then
    insert into assets (tag, name, category, serial, note) values (upper(trim(p_tag)), trim(p_name), coalesce(nullif(trim(p_category), ''), 'Other'),
      nullif(trim(p_serial), ''), nullif(trim(p_note), '')) returning id into v_id;
    insert into asset_events (asset_id, action) values (v_id, 'added');
  else
    update assets set tag = upper(trim(p_tag)), name = trim(p_name), category = coalesce(nullif(trim(p_category), ''), 'Other'),
      serial = nullif(trim(p_serial), ''), note = nullif(trim(p_note), '') where id = p_id returning id into v_id;
  end if;
  return v_id;
end $$;

create or replace function asset_assign(p_asset uuid, p_emp uuid, p_note text default null) returns void
language plpgsql security definer set search_path = public as $$
begin
  if not (is_hr() or (is_manager() and can_employee(p_emp))) then raise exception 'You cannot hand out assets to this person.'; end if;
  if not exists (select 1 from employees where id = p_emp and active) then raise exception 'Employee not found.'; end if;
  update assets set status = 'assigned', holder_id = p_emp where id = p_asset and status = 'available';
  if not found then raise exception 'Only an available asset can be assigned.'; end if;
  insert into asset_events (asset_id, action, employee_id, note) values (p_asset, 'assigned', p_emp, nullif(trim(p_note), ''));
end $$;

-- Return: record the condition; the asset goes back to Available, In Repair or Lost.
create or replace function asset_return(p_asset uuid, p_condition text, p_status text default 'available', p_note text default null) returns void
language plpgsql security definer set search_path = public as $$
declare a assets;
begin
  select * into a from assets where id = p_asset for update;
  if not found or a.status <> 'assigned' then raise exception 'This asset is not with anyone.'; end if;
  if not (is_hr() or (is_manager() and can_employee(a.holder_id))) then raise exception 'You cannot take back this asset.'; end if;
  if p_status not in ('available', 'in_repair', 'lost') then raise exception 'After a return the asset is Available, In Repair or Lost.'; end if;
  if nullif(trim(coalesce(p_condition, '')), '') is null then raise exception 'Record the condition on return.'; end if;
  update assets set status = p_status, holder_id = null where id = p_asset;
  insert into asset_events (asset_id, action, employee_id, condition, note) values (p_asset, 'returned', a.holder_id, trim(p_condition), nullif(trim(p_note), ''));
  update asset_requests set status = 'cancelled', decision_note = 'Returned directly.' where asset_id = p_asset and status = 'pending';
end $$;

create or replace function asset_set_status(p_asset uuid, p_status text, p_note text default null) returns void
language plpgsql security definer set search_path = public as $$
begin
  if not is_hr() then raise exception 'Only the People team manages assets.'; end if;
  if p_status not in ('available', 'in_repair', 'lost', 'retired') then raise exception 'Unknown status.'; end if;
  update assets set status = p_status where id = p_asset and status <> 'assigned';
  if not found then raise exception 'Take the asset back first (Return), then change its status.'; end if;
  insert into asset_events (asset_id, action, note) values (p_asset, p_status, nullif(trim(p_note), ''));
end $$;

create or replace function request_asset(p_asset uuid, p_kind text, p_note text default null) returns uuid
language plpgsql security definer set search_path = public as $$
declare a assets; v_id uuid; v_me uuid := my_employee_id();
begin
  if v_me is null then raise exception 'Only employees can request assets.'; end if;
  select * into a from assets where id = p_asset;
  if not found then raise exception 'Asset not found.'; end if;
  if p_kind = 'take' and a.status <> 'available' then raise exception 'This item is not available.'; end if;
  if p_kind = 'return' and a.holder_id is distinct from v_me then raise exception 'You can only return items you hold.'; end if;
  if p_kind not in ('take', 'return') then raise exception 'Unknown request.'; end if;
  if exists (select 1 from asset_requests where asset_id = p_asset and status = 'pending') then
    raise exception 'Someone already has a request waiting for this item.';
  end if;
  insert into asset_requests (asset_id, employee_id, kind, note) values (p_asset, v_me, p_kind, nullif(trim(p_note), '')) returning id into v_id;
  perform log_action('asset_request', v_id, 'created', p_note);
  return v_id;
end $$;

create or replace function cancel_asset_request(p_id uuid) returns void
language plpgsql security definer set search_path = public as $$
begin
  update asset_requests set status = 'cancelled' where id = p_id and status = 'pending' and employee_id = my_employee_id();
  if not found then raise exception 'Only your own waiting request can be cancelled.'; end if;
  perform log_action('asset_request', p_id, 'cancelled');
end $$;

create or replace function decide_asset_request(p_id uuid, p_approve boolean, p_note text default null, p_condition text default null)
returns void language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare r asset_requests;
begin
  select * into r from asset_requests where id = p_id for update;
  if not found or r.status <> 'pending' then raise exception 'This request is no longer waiting.'; end if;
  if not (is_hr() or (is_manager() and can_employee(r.employee_id))) then raise exception 'You cannot decide this request.'; end if;
  if not p_approve and nullif(trim(coalesce(p_note, '')), '') is null then raise exception 'Give a reason for rejecting.'; end if;
  update asset_requests set status = case when p_approve then 'approved' else 'rejected' end, decided_by = auth.uid(), decided_at = now(),
    decision_note = nullif(trim(p_note), '') where id = p_id;
  if p_approve then
    if r.kind = 'take' then perform asset_assign(r.asset_id, r.employee_id, 'Requested on the phone.');
    else perform asset_return(r.asset_id, coalesce(nullif(trim(p_condition), ''), 'Good'), 'available', 'Requested on the phone.');
    end if;
  end if;
  perform log_action('asset_request', p_id, case when p_approve then 'approved' else 'rejected' end, p_note);
end $$;

create or replace function asset_requests_list(p_mine boolean default false)
returns table (id uuid, asset_id uuid, tag text, asset_name text, employee_id uuid, full_name text, kind text, note text,
               status text, created_at timestamptz, decision_note text, can_decide boolean)
language sql stable security definer set search_path = public as $$
  select r.id, r.asset_id, a.tag, a.name, r.employee_id, e.full_name, r.kind, r.note, r.status, r.created_at, r.decision_note,
    r.status = 'pending' and (is_hr() or (is_manager() and can_employee(r.employee_id)))
  from asset_requests r join assets a on a.id = r.asset_id join employees e on e.id = r.employee_id
  where (case when p_mine then r.employee_id = my_employee_id() else is_manager() and can_employee(r.employee_id) end)
    and (r.status = 'pending' or r.created_at > now() - interval '60 days')
  order by (r.status = 'pending') desc, r.created_at desc
$$;

-- ═════════════════════════════════════════════════════════════════════════
-- Offboarding (7.12)
-- ═════════════════════════════════════════════════════════════════════════
create table if not exists offboarding (
  employee_id uuid primary key references employees(id) on delete cascade,
  leave_settled boolean not null default false,
  leave_settled_by uuid,
  attendance_checked boolean not null default false,
  attendance_checked_by uuid,
  cleared_at timestamptz,
  cleared_by uuid
);

create or replace function offboarding_list()
returns table (employee_id uuid, full_name text, kind emp_kind, emp_position position_t, store_name text, last_work_day date,
               stage text, assets_held integer, asset_names text, login_off boolean, leave_settled boolean, attendance_checked boolean,
               cleared_at timestamptz, cleared_by_name text)
language sql stable security definer set search_path = public as $$
  select e.id, e.full_name, e.kind, e.position, s.name, e.last_work_day,
    case when o.cleared_at is not null then 'Cleared' when e.last_work_day >= wib_today() then 'Pre-offboarding' else 'Offboarding' end,
    (select count(*)::int from assets a where a.holder_id = e.id),
    (select string_agg(a.tag || ' ' || a.name, ', ') from assets a where a.holder_id = e.id),
    not exists (select 1 from user_profiles u where lower(u.email) = e.email and u.active),
    coalesce(o.leave_settled, false), coalesce(o.attendance_checked, false), o.cleared_at,
    (select coalesce(x.full_name, u.display_name) from user_profiles u left join employees x on x.email = lower(u.email) where u.user_id = o.cleared_by)
  from employees e left join offboarding o on o.employee_id = e.id left join stores s on s.id = e.home_store_id
  where e.last_work_day is not null and is_manager() and can_employee(e.id)
  order by o.cleared_at is not null, e.last_work_day
$$;

-- Tick or untick an HR item. Unticking reopens the clearance.
create or replace function offboarding_tick(p_emp uuid, p_item text, p_value boolean) returns void
language plpgsql security definer set search_path = public as $$
begin
  if not is_hr() then raise exception 'Only the People team ticks the clearance.'; end if;
  if not exists (select 1 from employees where id = p_emp and last_work_day is not null) then raise exception 'This person has no last working day.'; end if;
  insert into offboarding (employee_id) values (p_emp) on conflict do nothing;
  if p_item = 'leave' then
    update offboarding set leave_settled = p_value, leave_settled_by = auth.uid() where employee_id = p_emp;
  elsif p_item = 'attendance' then
    update offboarding set attendance_checked = p_value, attendance_checked_by = auth.uid() where employee_id = p_emp;
  else raise exception 'Unknown item.'; end if;
  if not p_value then
    update offboarding set cleared_at = null, cleared_by = null where employee_id = p_emp and cleared_at is not null;
    if found then perform log_action('offboarding', p_emp, 'reopened', 'Unticked: ' || p_item); end if;
  end if;
  perform log_action('offboarding', p_emp, case when p_value then 'ticked' else 'unticked' end, p_item);
end $$;

create or replace function offboarding_clear(p_emp uuid) returns void
language plpgsql security definer set search_path = public as $$
declare r record;
begin
  if not is_hr() then raise exception 'Only the People team signs off a clearance.'; end if;
  select * into r from offboarding_list() l where l.employee_id = p_emp;
  if not found then raise exception 'Not found.'; end if;
  if r.stage = 'Pre-offboarding' then raise exception 'Clearance opens after the last working day.'; end if;
  if r.assets_held > 0 then raise exception 'Still holding: %.', r.asset_names; end if;
  if not r.login_off then raise exception 'The login is still on. It switches off by itself the day after the last day.'; end if;
  if not (r.leave_settled and r.attendance_checked) then raise exception 'Tick leave settled and final attendance first.'; end if;
  update offboarding set cleared_at = now(), cleared_by = auth.uid() where employee_id = p_emp;
  perform log_action('offboarding', p_emp, 'cleared');
end $$;

-- ═════════════════════════════════════════════════════════════════════════
-- Data updates (7.5) and documents
-- ═════════════════════════════════════════════════════════════════════════
create table if not exists data_change_requests (
  id uuid primary key default gen_random_uuid(),
  employee_id uuid not null references employees(id) on delete cascade,
  field text not null,
  old_value text,
  new_value text,
  status text not null default 'pending' check (status in ('pending', 'approved', 'rejected', 'cancelled')),
  created_at timestamptz not null default now(),
  decided_by uuid,
  decided_at timestamptz,
  decision_note text
);
create index if not exists dcr_emp on data_change_requests (employee_id, status);

create or replace function self_fields() returns text[]
language sql immutable as $$
  select array['phone', 'address', 'birth_date', 'nik', 'emergency_name', 'emergency_phone', 'bank_name', 'bank_account', 'npwp', 'bpjs_kes', 'bpjs_tk']
$$;
create or replace function doc_kinds() returns text[]
language sql immutable as $$
  select array['KTP', 'KK', 'NPWP card', 'BPJS card', 'Bank book', 'Diploma', 'Health certificate', 'Other']
$$;

-- p_changes: {"field": "new value", ...}. One request per changed field; a newer one replaces a waiting one.
create or replace function request_data_change(p_changes jsonb) returns integer
language plpgsql security definer set search_path = public as $$
declare v_me uuid := my_employee_id(); k text; v text; v_old text; n integer := 0;
begin
  if v_me is null then raise exception 'Only employees can update their data.'; end if;
  for k, v in select key, nullif(trim(value), '') from jsonb_each_text(p_changes) loop
    if not k = any (self_fields()) then raise exception 'Field % cannot be changed here.', k; end if;
    if k = 'birth_date' and v is not null then perform v::date; end if;
    execute format('select %I::text from employees where id = $1', k) into v_old using v_me;
    if v is not distinct from v_old then continue; end if;
    update data_change_requests set status = 'cancelled', decision_note = 'Replaced by a newer request.'
      where employee_id = v_me and field = k and status = 'pending';
    insert into data_change_requests (employee_id, field, old_value, new_value) values (v_me, k, v_old, v);
    n := n + 1;
  end loop;
  return n;
end $$;

-- A document kind never uploaded before goes in straight away; a replacement needs approval.
create or replace function add_my_document(p_kind text, p_path text) returns text
language plpgsql security definer set search_path = public as $$
declare v_me uuid := my_employee_id(); v_old text;
begin
  if v_me is null then raise exception 'Only employees can upload documents.'; end if;
  if not p_kind = any (doc_kinds()) then raise exception 'Unknown document type.'; end if;
  if split_part(p_path, '/', 1) <> auth.uid()::text then raise exception 'Upload is not yours.'; end if;
  select path into v_old from employee_documents where employee_id = v_me and kind = p_kind order by uploaded_at desc limit 1;
  if v_old is null or p_kind = 'Other' then
    insert into employee_documents (employee_id, kind, path) values (v_me, p_kind, p_path);
    return 'saved';
  end if;
  update data_change_requests set status = 'cancelled', decision_note = 'Replaced by a newer upload.'
    where employee_id = v_me and field = 'doc:' || p_kind and status = 'pending';
  insert into data_change_requests (employee_id, field, old_value, new_value) values (v_me, 'doc:' || p_kind, v_old, p_path);
  return 'waiting';
end $$;

create or replace function cancel_data_change(p_id uuid) returns void
language plpgsql security definer set search_path = public as $$
begin
  update data_change_requests set status = 'cancelled' where id = p_id and status = 'pending' and employee_id = my_employee_id();
  if not found then raise exception 'Only your own waiting change can be cancelled.'; end if;
end $$;

create or replace function decide_data_change(p_id uuid, p_approve boolean, p_note text default null) returns void
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare r data_change_requests;
begin
  if not is_hr() then raise exception 'Only the People team approves data changes.'; end if;
  select * into r from data_change_requests where id = p_id for update;
  if not found or r.status <> 'pending' then raise exception 'This change is no longer waiting.'; end if;
  if not p_approve and nullif(trim(coalesce(p_note, '')), '') is null then raise exception 'Give a reason for rejecting.'; end if;
  if p_approve then
    if r.field like 'doc:%' then
      insert into employee_documents (employee_id, kind, path, uploaded_by)
        values (r.employee_id, substr(r.field, 5), r.new_value, (select u.user_id from user_profiles u join employees e on e.email = lower(u.email) where e.id = r.employee_id limit 1));
    elsif r.field = any (self_fields()) then
      execute format('update employees set %I = $1::%s where id = $2', r.field, case when r.field = 'birth_date' then 'date' else 'text' end)
        using r.new_value, r.employee_id;
    else raise exception 'Unknown field.'; end if;
  end if;
  update data_change_requests set status = case when p_approve then 'approved' else 'rejected' end,
    decided_by = auth.uid(), decided_at = now(), decision_note = nullif(trim(p_note), '') where id = p_id;
  perform log_action('data_change', p_id, case when p_approve then 'approved' else 'rejected' end, p_note);
end $$;

create or replace function data_changes_list(p_mine boolean default false)
returns table (id uuid, employee_id uuid, full_name text, store_name text, field text, old_value text, new_value text,
               status text, created_at timestamptz, decision_note text)
language sql stable security definer set search_path = public as $$
  select r.id, r.employee_id, e.full_name, s.name, r.field, r.old_value, r.new_value, r.status, r.created_at, r.decision_note
  from data_change_requests r join employees e on e.id = r.employee_id left join stores s on s.id = e.home_store_id
  where (case when p_mine then r.employee_id = my_employee_id() else is_hr() end)
    and (r.status = 'pending' or r.created_at > now() - interval '60 days')
  order by (r.status = 'pending') desc, r.created_at desc
$$;

-- ═════════════════════════════════════════════════════════════════════════
-- Profile photo requests (7.6)
-- ═════════════════════════════════════════════════════════════════════════
create table if not exists photo_requests (
  id uuid primary key default gen_random_uuid(),
  employee_id uuid not null references employees(id) on delete cascade,
  path text not null,
  old_path text,
  status text not null default 'pending' check (status in ('pending', 'approved', 'rejected', 'cancelled')),
  created_at timestamptz not null default now(),
  decided_by uuid,
  decided_at timestamptz,
  decision_note text
);

create or replace function request_profile_photo(p_path text) returns uuid
language plpgsql security definer set search_path = public as $$
declare v_me uuid := my_employee_id(); v_old text; v_id uuid;
begin
  if v_me is null then raise exception 'Only employees have a profile photo.'; end if;
  if split_part(p_path, '/', 1) <> auth.uid()::text then raise exception 'Photo upload is not yours.'; end if;
  select profile_photo_path into v_old from employees where id = v_me;
  if v_old is null then raise exception 'You have no profile photo yet; set it directly.'; end if;
  update photo_requests set status = 'cancelled', decision_note = 'Replaced by a newer photo.' where employee_id = v_me and status = 'pending';
  insert into photo_requests (employee_id, path, old_path) values (v_me, p_path, v_old) returning id into v_id;
  return v_id;
end $$;

create or replace function decide_photo(p_id uuid, p_approve boolean, p_note text default null) returns void
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare r photo_requests;
begin
  if not is_hr() then raise exception 'Only the People team approves profile photos.'; end if;
  select * into r from photo_requests where id = p_id for update;
  if not found or r.status <> 'pending' then raise exception 'This photo is no longer waiting.'; end if;
  if not p_approve and nullif(trim(coalesce(p_note, '')), '') is null then raise exception 'Give a reason for rejecting.'; end if;
  if p_approve then update employees set profile_photo_path = r.path where id = r.employee_id; end if;
  update photo_requests set status = case when p_approve then 'approved' else 'rejected' end,
    decided_by = auth.uid(), decided_at = now(), decision_note = nullif(trim(p_note), '') where id = p_id;
  perform log_action('photo', p_id, case when p_approve then 'approved' else 'rejected' end, p_note);
end $$;

-- ═════════════════════════════════════════════════════════════════════════
-- Training & certificates (7.13)
-- ═════════════════════════════════════════════════════════════════════════
create table if not exists certificates (
  id uuid primary key default gen_random_uuid(),
  employee_id uuid not null references employees(id) on delete cascade,
  name text not null,
  issuer text,
  issued_on date,
  expires_on date,
  path text,
  created_by uuid default auth.uid(),
  created_at timestamptz not null default now()
);

-- ═════════════════════════════════════════════════════════════════════════
-- Bulk updates (statutory numbers, service dates)
-- ═════════════════════════════════════════════════════════════════════════
-- p_rows: [{"email": "...", "hire_date": "2024-01-02", "npwp": "...", ...}]. Empty cells are skipped.
create or replace function bulk_update_employees(p_rows jsonb)
returns table (updated integer, unknown text[])
language plpgsql security definer set search_path = public as $$
declare r jsonb; k text; v text; v_id uuid; n integer := 0; bad text[] := '{}';
  allowed text[] := array['hire_date', 'first_work_day', 'birth_date', 'nik', 'npwp', 'bpjs_kes', 'bpjs_tk', 'bank_name', 'bank_account'];
begin
  if not is_setup_admin() then raise exception 'Only Admin and P&T can bulk update.'; end if;
  for r in select * from jsonb_array_elements(p_rows) loop
    select id into v_id from employees where email = lower(trim(r->>'email'));
    if v_id is null then bad := bad || coalesce(r->>'email', '(no email)'); continue; end if;
    for k, v in select key, nullif(trim(value), '') from jsonb_each_text(r) loop
      continue when k = 'email' or v is null;
      if not k = any (allowed) then raise exception 'Column % is not allowed. Allowed: email, %.', k, array_to_string(allowed, ', '); end if;
      execute format('update employees set %I = $1::%s where id = $2', k, case when k in ('hire_date', 'first_work_day', 'birth_date') then 'date' else 'text' end)
        using v, v_id;
    end loop;
    n := n + 1;
  end loop;
  return query select n, bad;
end $$;

-- ═════════════════════════════════════════════════════════════════════════
-- Reports (7.13)
-- ═════════════════════════════════════════════════════════════════════════
-- Service: tenure from hire date (never resets); time in position restarts at each promotion or permanent move.
create or replace function service_record()
returns table (employee_id uuid, full_name text, kind emp_kind, emp_position position_t, ho_role text, store_name text,
               hire_date date, tenure_days integer, position_since date, position_days integer, last_change text)
language sql stable security definer set search_path = public as $$
  with x as (
    select e.*, s.name as store_name,
      (select max(h.from_date) from position_history h where h.employee_id = e.id and h.to_date is null) as pos_from,
      (select max(m.start_date) from manpower_moves m where m.employee_id = e.id and m.kind = 'permanent'
         and m.status = 'active' and m.start_date <= wib_today()) as move_from
    from employees e left join stores s on s.id = e.home_store_id
    where e.active and not e.is_test and is_manager() and can_employee(e.id)
  )
  select x.id, x.full_name, x.kind, x.position, x.ho_role, x.store_name, x.hire_date,
    case when x.hire_date is not null then (wib_today() - x.hire_date) end,
    greatest(x.pos_from, x.move_from, x.hire_date),
    case when coalesce(x.pos_from, x.move_from, x.hire_date) is not null then wib_today() - greatest(x.pos_from, x.move_from, x.hire_date) end,
    case when x.move_from is not null and x.move_from >= coalesce(x.pos_from, x.move_from) then 'Moved store'
         when x.pos_from is not null and x.pos_from > coalesce(x.hire_date, x.pos_from - 1) then 'Promotion' else 'Hired' end
  from x order by x.full_name
$$;

-- Headcount at each month end, joiners and leavers per month (test people excluded).
create or replace function headcount_monthly(p_months integer default 12)
returns table (month date, headcount integer, baristas integer, ho integer, joiners integer, leavers integer, turnover_pct numeric)
language sql stable security definer set search_path = public as $$
  with m as (
    select (date_trunc('month', wib_today()) - make_interval(months => g))::date as m0
    from generate_series(0, greatest(1, least(p_months, 36)) - 1) g
  ),
  e as (select * from employees where not is_test and hire_date is not null and is_manager() and can_employee(id)),
  c as (
    select m.m0, (m.m0 + interval '1 month')::date - 1 as m1 from m
  )
  select c.m0,
    (select count(*)::int from e where e.hire_date <= c.m1 and (e.last_work_day is null or e.last_work_day >= least(c.m1, wib_today()))),
    (select count(*)::int from e where e.kind = 'barista' and e.hire_date <= c.m1 and (e.last_work_day is null or e.last_work_day >= least(c.m1, wib_today()))),
    (select count(*)::int from e where e.kind = 'ho' and e.hire_date <= c.m1 and (e.last_work_day is null or e.last_work_day >= least(c.m1, wib_today()))),
    (select count(*)::int from e where e.hire_date between c.m0 and c.m1),
    (select count(*)::int from e where e.last_work_day between c.m0 and c.m1 and e.last_work_day < wib_today()),
    round(100.0 * (select count(*) from e where e.last_work_day between c.m0 and c.m1 and e.last_work_day < wib_today())
      / nullif(((select count(*) from e where e.hire_date < c.m0 and (e.last_work_day is null or e.last_work_day >= c.m0))
              + (select count(*) from e where e.hire_date <= c.m1 and (e.last_work_day is null or e.last_work_day >= least(c.m1, wib_today())))) / 2.0, 0), 1)
  from c order by c.m0
$$;

-- How complete each active record is. Missing items are named so the page can link to the fix.
create or replace function data_completeness()
returns table (employee_id uuid, full_name text, kind emp_kind, store_id uuid, store_name text, am_names text,
               filled integer, total integer, missing text[])
language sql stable security definer set search_path = public as $$
  with x as (
    select e.*, s.name as store_name,
      array_remove(array[
        case when e.phone is null then 'Phone' end,
        case when e.birth_date is null then 'Birth date' end,
        case when e.nik is null then 'NIK' end,
        case when e.address is null then 'Address' end,
        case when e.emergency_name is null or e.emergency_phone is null then 'Emergency contact' end,
        case when e.bank_account is null then 'Bank account' end,
        case when e.npwp is null then 'NPWP' end,
        case when e.bpjs_kes is null then 'BPJS Kesehatan' end,
        case when e.bpjs_tk is null then 'BPJS Ketenagakerjaan' end,
        case when e.hire_date is null then 'Hire date' end,
        case when e.profile_photo_path is null then 'Profile photo' end,
        case when not exists (select 1 from contracts c where c.employee_id = e.id and c.status = 'active') then 'Contract' end,
        case when not exists (select 1 from employee_documents d where d.employee_id = e.id and d.kind = 'KTP') then 'KTP document' end,
        case when e.kind = 'ho' and e.department_id is null then 'Department' end
      ], null) as miss,
      case when e.kind = 'ho' then 14 else 13 end as tot
    from employees e left join stores s on s.id = e.home_store_id
    where e.active and not e.is_test and is_manager() and can_employee(e.id)
  )
  select x.id, x.full_name, x.kind, x.home_store_id, x.store_name,
    (select string_agg(coalesce(u.display_name, u.email), ', ' order by u.display_name) from user_store_scopes us
       join user_profiles u on u.user_id = us.user_id and u.people_role = 'am' and u.active where us.store_id = x.home_store_id),
    x.tot - coalesce(array_length(x.miss, 1), 0), x.tot, x.miss
  from x order by x.full_name
$$;

-- Home: what needs attention.
create or replace function needs_attention()
returns table (contracts_due integer, probations_due integer, certificates_expiring integer, leavers_open integer)
language sql stable security definer set search_path = public as $$
  select
    (select count(*)::int from contracts_overview() o where o.contract_due),
    (select count(*)::int from contracts_overview() o where o.probation_due),
    (select count(*)::int from certificates c join employees e on e.id = c.employee_id
       where e.active and c.expires_on <= wib_today() + 30 and is_manager() and can_employee(c.employee_id)),
    (select count(*)::int from offboarding_list() l where l.stage = 'Offboarding')
$$;

drop function if exists my_badges();
create function my_badges() returns table (review integer, corrections integer, leave integer, claims integer, shifts integer, swaps integer,
  promotions integer, data_changes integer, photos integer, asset_requests integer)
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
    (select count(*)::int from shift_changes s where s.status = 'waiting_colleague' and s.colleague_id = my_employee_id()),
    (select count(*)::int from promotions p where p.status = 'pending' and is_hr()),
    (select count(*)::int from data_change_requests r where r.status = 'pending' and is_hr()),
    (select count(*)::int from photo_requests r where r.status = 'pending' and is_hr()),
    (select count(*)::int from asset_requests r where r.status = 'pending'
       and (is_hr() or (is_manager() and can_employee(r.employee_id))))
$$;

create or replace function rename_ho_role(p_id uuid, p_name text) returns void
language plpgsql security definer set search_path = public as $$
declare v_old text; v_new text := nullif(trim(p_name), '');
begin
  if not is_setup_admin() then raise exception 'Only Admin and P&T manage HO roles.'; end if;
  if v_new is null then raise exception 'Give the role a name.'; end if;
  select name into v_old from ho_roles where id = p_id;
  if v_old is null then raise exception 'Role not found.'; end if;
  update ho_roles set name = v_new where id = p_id;
  -- A rename is not a promotion: keep the history rows, just rename them.
  perform set_config('arusta.rename_role', 'on', true);
  update employees set ho_role = v_new where ho_role = v_old;
  perform set_config('arusta.rename_role', 'off', true);
  update position_history set ho_role = v_new where ho_role = v_old;
  update promotions set to_ho_role = v_new where to_ho_role = v_old;
  update promotions set from_ho_role = v_new where from_ho_role = v_old;
end $$;

-- request_history: the new entities.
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
      or (p_entity = 'promotion' and exists (select 1 from promotions x where x.id = p_id and is_manager() and can_employee(x.employee_id)))
      or (p_entity = 'contract' and exists (select 1 from contracts x where x.id = p_id and is_manager() and can_employee(x.employee_id)))
      or (p_entity = 'warning' and exists (select 1 from warnings x where x.id = p_id and is_manager() and can_employee(x.employee_id)))
      or (p_entity = 'asset_request' and exists (select 1 from asset_requests x where x.id = p_id
            and (x.employee_id = my_employee_id() or (is_manager() and can_employee(x.employee_id)))))
      or (p_entity in ('data_change', 'photo') and is_hr())
      or (p_entity = 'offboarding' and is_manager() and can_employee(p_id))
    )
  order by l.at
$$;

-- ═════════════════════════════════════════════════════════════════════════
-- Privacy rules and grants
-- ═════════════════════════════════════════════════════════════════════════
do $$
declare t text;
begin
  foreach t in array array['employee_documents', 'ho_roles', 'promotions', 'contracts', 'warnings', 'assets', 'asset_events',
                           'asset_requests', 'offboarding', 'data_change_requests', 'photo_requests', 'certificates'] loop
    execute format('alter table %I enable row level security', t);
    execute format('drop policy if exists read on %I', t);
    execute format('drop policy if exists write on %I', t);
    execute format('revoke all on %I from anon', t);
    execute format('grant select on %I to authenticated', t);
    execute format('drop trigger if exists audit on %I', t);
    execute format('create trigger audit after insert or update or delete on %I for each row execute function audit_row()', t);
  end loop;
end $$;

create policy read on employee_documents for select to authenticated
  using (employee_id = my_employee_id() or (is_manager() and can_employee(employee_id)));
create policy write on employee_documents for all to authenticated using (is_hr()) with check (is_hr());
grant insert, update, delete on employee_documents to authenticated;

create policy read on ho_roles for select to authenticated using (true);
create policy write on ho_roles for all to authenticated using (is_setup_admin()) with check (is_setup_admin());
grant insert, update, delete on ho_roles to authenticated;

create policy read on promotions for select to authenticated using (is_manager() and can_employee(employee_id));
create policy read on contracts for select to authenticated
  using (employee_id = my_employee_id() or (is_manager() and can_employee(employee_id)));
create policy read on warnings for select to authenticated
  using (employee_id = my_employee_id() or (is_manager() and can_employee(employee_id)));
create policy read on assets for select to authenticated using (true);
create policy read on asset_events for select to authenticated
  using (is_manager() or employee_id = my_employee_id());
create policy read on asset_requests for select to authenticated
  using (employee_id = my_employee_id() or (is_manager() and can_employee(employee_id)));
create policy read on offboarding for select to authenticated using (is_manager() and can_employee(employee_id));
create policy read on data_change_requests for select to authenticated using (employee_id = my_employee_id() or is_hr());
create policy read on photo_requests for select to authenticated using (employee_id = my_employee_id() or is_hr());
create policy read on certificates for select to authenticated
  using (employee_id = my_employee_id() or (is_manager() and can_employee(employee_id)));
create policy write on certificates for all to authenticated
  using (is_manager() and can_employee(employee_id)) with check (is_manager() and can_employee(employee_id));
grant insert, update, delete on certificates to authenticated;

-- Documents bucket: upload into your own folder; read your own uploads, or files filed on a record you may see.
drop policy if exists "arusta docs upload" on storage.objects;
drop policy if exists "arusta docs read" on storage.objects;
create policy "arusta docs upload" on storage.objects for insert to authenticated with check (
  bucket_id = 'documents' and (storage.foldername(name))[1] = auth.uid()::text
);
create policy "arusta docs read" on storage.objects for select to authenticated using (
  bucket_id = 'documents' and (
    (storage.foldername(name))[1] = auth.uid()::text
    or is_hr()
    or exists (select 1 from employee_documents d where d.path = name and (d.employee_id = my_employee_id() or (is_manager() and can_employee(d.employee_id))))
    or exists (select 1 from certificates c where c.path = name and (c.employee_id = my_employee_id() or (is_manager() and can_employee(c.employee_id))))
  )
);
-- Profile photo requests: P&T must see the new photo.
drop policy if exists "arusta photo requests read" on storage.objects;
create policy "arusta photo requests read" on storage.objects for select to authenticated using (
  bucket_id = 'profiles' and is_hr() and exists (select 1 from photo_requests r where r.path = name)
);

do $$
declare f text;
begin
  foreach f in array array[
    'request_promotion(uuid,position_t,text,date,text)', 'decide_promotion(uuid,boolean,text)', 'cancel_promotion(uuid)',
    'promotions_list(boolean)', 'add_contract(uuid,text,date,date,date,text)', 'contract_action(uuid,text,date,text)',
    'contracts_overview()', 'next_sp(uuid)', 'issue_warning(uuid,boolean,date,text)', 'revoke_warning(uuid,text)', 'warnings_list()',
    'save_asset(uuid,text,text,text,text,text)', 'asset_assign(uuid,uuid,text)', 'asset_return(uuid,text,text,text)',
    'asset_set_status(uuid,text,text)', 'request_asset(uuid,text,text)', 'cancel_asset_request(uuid)',
    'decide_asset_request(uuid,boolean,text,text)', 'asset_requests_list(boolean)',
    'offboarding_list()', 'offboarding_tick(uuid,text,boolean)', 'offboarding_clear(uuid)',
    'request_data_change(jsonb)', 'add_my_document(text,text)', 'cancel_data_change(uuid)', 'decide_data_change(uuid,boolean,text)',
    'data_changes_list(boolean)', 'request_profile_photo(text)', 'decide_photo(uuid,boolean,text)',
    'bulk_update_employees(jsonb)', 'service_record()', 'headcount_monthly(integer)', 'data_completeness()',
    'needs_attention()', 'my_badges()', 'rename_ho_role(uuid,text)', 'request_history(text,uuid)',
    'self_fields()', 'doc_kinds()', 'position_rank(position_t)'
  ] loop
    execute format('revoke execute on function %s from public, anon', f);
    execute format('grant execute on function %s to authenticated', f);
  end loop;
  foreach f in array array['apply_promotion(uuid)', 'apply_due_promotions()', 'log_action(text,uuid,text,text,text)',
                           'set_last_day(uuid,date)', 'warning_state(warnings)'] loop
    execute format('revoke execute on function %s from public, anon, authenticated', f);
  end loop;
end $$;

-- Promotions dated in the future apply on their day (00:01 WIB).
select cron.unschedule('apply-promotions') where exists (select 1 from cron.job where jobname = 'apply-promotions');
select cron.schedule('apply-promotions', '1 17 * * *', $$select public.apply_due_promotions()$$);

-- Role Access: new pages.
insert into role_page_access (role, page)
select r::people_role, p from (values
  ('admin', 'promotions'), ('admin', 'contracts'), ('admin', 'disciplinary'), ('admin', 'assets'), ('admin', 'offboarding'),
  ('admin', 'data-updates'), ('admin', 'photo-requests'), ('admin', 'service-record'), ('admin', 'certificates'), ('admin', 'birthdays'),
  ('admin', 'barista-emails'), ('admin', 'headcount'), ('admin', 'completeness'), ('admin', 'ho-roles'),
  ('pt', 'promotions'), ('pt', 'contracts'), ('pt', 'disciplinary'), ('pt', 'assets'), ('pt', 'offboarding'),
  ('pt', 'data-updates'), ('pt', 'photo-requests'), ('pt', 'service-record'), ('pt', 'certificates'), ('pt', 'birthdays'),
  ('pt', 'barista-emails'), ('pt', 'headcount'), ('pt', 'completeness'), ('pt', 'ho-roles'),
  ('ops_head', 'promotions'), ('ops_head', 'contracts'), ('ops_head', 'disciplinary'), ('ops_head', 'assets'), ('ops_head', 'offboarding'),
  ('ops_head', 'data-updates'), ('ops_head', 'photo-requests'), ('ops_head', 'service-record'), ('ops_head', 'certificates'), ('ops_head', 'birthdays'),
  ('ops_head', 'barista-emails'), ('ops_head', 'headcount'), ('ops_head', 'completeness'),
  ('am', 'promotions'), ('am', 'disciplinary'), ('am', 'assets'), ('am', 'offboarding'), ('am', 'service-record'),
  ('am', 'certificates'), ('am', 'barista-emails'), ('am', 'completeness')
) v(r, p)
on conflict do nothing;

-- Barista emails: every active barista and whether a working login uses that email.
create or replace function barista_emails()
returns table (employee_id uuid, full_name text, email text, emp_position position_t, store_name text, login_state text)
language sql stable security definer set search_path = public as $$
  select e.id, e.full_name, e.email, e.position, s.name,
    coalesce((select case when u.active then 'yes' else 'off' end from user_profiles u where lower(u.email) = e.email limit 1), 'none')
  from employees e left join stores s on s.id = e.home_store_id
  where e.kind = 'barista' and e.active and not e.is_test and is_manager() and can_employee(e.id)
  order by e.full_name
$$;
revoke execute on function barista_emails() from public, anon;
grant execute on function barista_emails() to authenticated;
