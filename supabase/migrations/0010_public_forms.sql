-- Arusta Development · Phase 4b: public (no-login) forms.
-- Recruitment apply wizard (7.2), onboarding form (7.3), HO probation assessment (7.8),
-- contract documents with e-sign (7.9) and an outbox for the messages they send.
--
-- Public pages use the anon key. They can only call the functions granted to anon below,
-- each of which needs a random link token, and upload into one folder per token.

set check_function_bodies = off;

-- ═════════════════════════════════════════════════════════════════════════
-- Shared
-- ═════════════════════════════════════════════════════════════════════════
alter table approval_log drop constraint if exists approval_log_entity_check;
alter table approval_log add constraint approval_log_entity_check check (entity in
  ('leave', 'claim', 'shift_change', 'move', 'promotion', 'contract', 'warning', 'asset', 'asset_request',
   'data_change', 'photo', 'offboarding', 'application', 'onboarding', 'probation_review', 'contract_doc'));

-- Straight-line distance in km.
create or replace function km_between(lat1 double precision, lng1 double precision, lat2 double precision, lng2 double precision)
returns numeric language sql immutable as $$
  select round((6371 * 2 * asin(sqrt(power(sin(radians(lat2 - lat1) / 2), 2)
    + cos(radians(lat1)) * cos(radians(lat2)) * power(sin(radians(lng2 - lng1) / 2), 2))))::numeric, 1)
$$;

-- A store's map point = its first active store location.
create or replace function store_point(p_store uuid) returns table (lat double precision, lng double precision)
language sql stable security definer set search_path = public as $$
  select l.lat, l.lng from attendance_locations l where l.store_id = p_store and l.active order by (l.kind = 'store') desc limit 1
$$;

create or replace function nearest_store(p_lat double precision, p_lng double precision)
returns table (store_id uuid, store_name text, km numeric)
language sql stable security definer set search_path = public as $$
  select s.id, s.name, km_between(p_lat, p_lng, p.lat, p.lng)
  from stores s cross join lateral store_point(s.id) p
  where s.active and not s.is_test and p_lat is not null and p_lng is not null
  order by 3 limit 1
$$;

-- ── Outbox: every message the system would email ────────────────────────
-- No email service is connected in this test build: the People team sends each one
-- from the Outbox page (email app, WhatsApp or copy link) and marks it sent.
create table if not exists outbox (
  id uuid primary key default gen_random_uuid(),
  kind text not null,
  to_email text,
  to_name text,
  subject text not null,
  body text not null,
  link_path text,
  due_at timestamptz not null default now(),
  status text not null default 'queued' check (status in ('queued', 'sent', 'cancelled')),
  sent_at timestamptz,
  sent_by uuid,
  ref_entity text,
  ref_id uuid,
  created_at timestamptz not null default now()
);
create index if not exists outbox_due on outbox (status, due_at);

-- Messages go out between 08:00 and 20:00 WIB: anything due outside that moves to the next 08:00.
create or replace function send_window(p_at timestamptz) returns timestamptz
language sql immutable as $$
  select case
    when extract(hour from p_at at time zone 'Asia/Jakarta') >= 20
      then ((date_trunc('day', p_at at time zone 'Asia/Jakarta') + interval '1 day 8 hours') at time zone 'Asia/Jakarta')
    when extract(hour from p_at at time zone 'Asia/Jakarta') < 8
      then ((date_trunc('day', p_at at time zone 'Asia/Jakarta') + interval '8 hours') at time zone 'Asia/Jakarta')
    else p_at end
$$;

create or replace function queue_message(p_kind text, p_email text, p_name text, p_subject text, p_body text, p_link text,
                                         p_due timestamptz, p_entity text, p_id uuid) returns uuid
language plpgsql security definer set search_path = public as $$
declare v_id uuid;
begin
  -- "Once each": a message of the same kind for the same record is not queued twice.
  if exists (select 1 from outbox where kind = p_kind and ref_id = p_id and status = 'queued') then return null; end if;
  insert into outbox (kind, to_email, to_name, subject, body, link_path, due_at, ref_entity, ref_id)
    values (p_kind, nullif(lower(trim(p_email)), ''), p_name, p_subject, p_body, p_link, send_window(coalesce(p_due, now())), p_entity, p_id)
    returning id into v_id;
  return v_id;
end $$;

create or replace function outbox_list(p_all boolean default false)
returns table (id uuid, kind text, to_email text, to_name text, subject text, body text, link_path text, due_at timestamptz,
               status text, sent_at timestamptz, sent_by_name text, due boolean)
language sql stable security definer set search_path = public as $$
  select o.id, o.kind, o.to_email, o.to_name, o.subject, o.body, o.link_path, o.due_at, o.status, o.sent_at,
    (select coalesce(e.full_name, u.display_name) from user_profiles u left join employees e on e.email = lower(u.email) where u.user_id = o.sent_by),
    o.due_at <= now()
  from outbox o
  where is_hr() and (p_all or o.status = 'queued')
  order by (o.status = 'queued') desc, o.due_at
$$;

create or replace function outbox_mark(p_id uuid, p_status text) returns void
language plpgsql security definer set search_path = public as $$
begin
  if not is_hr() then raise exception 'Only the People team sends messages.'; end if;
  if p_status not in ('sent', 'cancelled', 'queued') then raise exception 'Unknown status.'; end if;
  update outbox set status = p_status, sent_at = case when p_status = 'sent' then now() end,
    sent_by = case when p_status = 'sent' then auth.uid() end where id = p_id;
end $$;

-- ═════════════════════════════════════════════════════════════════════════
-- Recruitment (7.2)
-- ═════════════════════════════════════════════════════════════════════════
create table if not exists job_openings (
  id uuid primary key default gen_random_uuid(),
  title text not null,
  kind emp_kind not null default 'barista',
  location_note text,
  description text not null default '',
  requirements text not null default '',
  active boolean not null default true,
  sort integer not null default 0,
  created_at timestamptz not null default now()
);

create table if not exists applications (
  id uuid primary key default gen_random_uuid(),
  token uuid not null unique default gen_random_uuid(),
  opening_id uuid references job_openings(id),
  full_name text,
  email text,
  phone text,
  birth_date date,
  address text,
  lat double precision,
  lng double precision,
  nearest_store_id uuid references stores(id),
  distance_km numeric,
  education text,
  last_job text,
  experience text,
  availability text,
  expected_salary bigint,
  cv_path text,
  payslip_path text,
  source text not null default 'web',
  status text not null default 'draft' check (status in ('draft', 'new', 'shortlisted', 'interview', 'hired', 'rejected')),
  notes text,
  created_at timestamptz not null default now(),
  submitted_at timestamptz,
  status_at timestamptz
);
create index if not exists applications_status on applications (status, submitted_at);

create or replace function open_jobs()
returns table (id uuid, title text, kind emp_kind, location_note text, description text, requirements text)
language sql stable security definer set search_path = public as $$
  select id, title, kind, location_note, description, requirements from job_openings where active order by sort, title
$$;

-- Step 1 of the wizard: a draft with its own upload folder.
create or replace function start_application(p_opening uuid) returns uuid
language plpgsql security definer set search_path = public as $$
declare v_token uuid;
begin
  if not exists (select 1 from job_openings where id = p_opening and active) then raise exception 'This job is no longer open.'; end if;
  insert into applications (opening_id) values (p_opening) returning token into v_token;
  return v_token;
end $$;

create or replace function file_exists(p_path text) returns boolean
language sql stable security definer set search_path = public, storage as $$
  select p_path is not null and exists (select 1 from storage.objects where bucket_id = 'documents' and name = p_path)
$$;

create or replace function submit_application(p_token uuid, p jsonb) returns text
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare a applications; v_email text := lower(trim(coalesce(p->>'email', ''))); v_lat double precision; v_lng double precision;
  n record; v_folder text := 'app-' || p_token::text || '/';
begin
  select * into a from applications where token = p_token for update;
  if not found or a.status <> 'draft' then raise exception 'This application link has expired. Please start again.'; end if;
  if nullif(trim(coalesce(p->>'full_name', '')), '') is null then raise exception 'Fill in your full name.'; end if;
  if v_email !~ '^[^@\s]+@[^@\s]+\.[^@\s]+$' then raise exception 'Fill in a valid email address.'; end if;
  if nullif(trim(coalesce(p->>'phone', '')), '') is null then raise exception 'Fill in your phone (WhatsApp) number.'; end if;
  if nullif(trim(coalesce(p->>'address', '')), '') is null then raise exception 'Fill in your address.'; end if;
  if coalesce(p->>'cv_path', '') not like v_folder || '%' or not file_exists(p->>'cv_path') then raise exception 'Upload your CV.'; end if;
  if coalesce(p->>'payslip_path', '') <> '' and (p->>'payslip_path' not like v_folder || '%' or not file_exists(p->>'payslip_path')) then
    raise exception 'The payslip upload did not finish. Please upload it again.';
  end if;
  if exists (select 1 from applications x where lower(x.email) = v_email and x.opening_id = a.opening_id
             and x.status in ('new', 'shortlisted', 'interview') and x.id <> a.id) then
    raise exception 'You already applied for this job. The People team will contact you.';
  end if;
  v_lat := nullif(p->>'lat', '')::double precision;
  v_lng := nullif(p->>'lng', '')::double precision;
  select * into n from nearest_store(v_lat, v_lng);
  update applications set full_name = trim(p->>'full_name'), email = v_email, phone = trim(p->>'phone'),
    birth_date = nullif(p->>'birth_date', '')::date, address = trim(p->>'address'), lat = v_lat, lng = v_lng,
    nearest_store_id = n.store_id, distance_km = n.km,
    education = nullif(trim(coalesce(p->>'education', '')), ''), last_job = nullif(trim(coalesce(p->>'last_job', '')), ''),
    experience = nullif(trim(coalesce(p->>'experience', '')), ''), availability = nullif(trim(coalesce(p->>'availability', '')), ''),
    expected_salary = nullif(regexp_replace(coalesce(p->>'expected_salary', ''), '\D', '', 'g'), '')::bigint,
    cv_path = p->>'cv_path', payslip_path = nullif(p->>'payslip_path', ''),
    status = 'new', submitted_at = now(), status_at = now()
  where id = a.id;
  insert into approval_log (entity, entity_id, action, note) values ('application', a.id, 'submitted', 'Applied on the website.');
  return 'APP-' || upper(substr(replace(a.id::text, '-', ''), 1, 6));
end $$;

create or replace function applications_list()
returns table (id uuid, opening_id uuid, job_title text, full_name text, email text, phone text, birth_date date, address text,
               nearest_store text, distance_km numeric, near boolean, education text, last_job text, experience text, availability text,
               expected_salary bigint, cv_path text, payslip_path text, source text, status text, notes text, submitted_at timestamptz,
               status_at timestamptz, onboarding_status text)
language sql stable security definer set search_path = public as $$
  select a.id, a.opening_id, j.title, a.full_name, a.email, a.phone, a.birth_date, a.address, s.name, a.distance_km,
    coalesce(a.distance_km <= 10, false), a.education, a.last_job, a.experience, a.availability, a.expected_salary,
    a.cv_path, a.payslip_path, a.source, a.status, a.notes, a.submitted_at, a.status_at,
    (select f.status from onboarding_forms f where f.application_id = a.id order by f.created_at desc limit 1)
  from applications a left join job_openings j on j.id = a.opening_id left join stores s on s.id = a.nearest_store_id
  where is_hr() and a.status <> 'draft'
  order by a.submitted_at desc
$$;

create or replace function set_application_status(p_id uuid, p_status text, p_note text default null) returns void
language plpgsql security definer set search_path = public as $$
declare v_old text;
begin
  if not is_hr() then raise exception 'Only the People team manages recruitment.'; end if;
  if p_status not in ('new', 'shortlisted', 'interview', 'hired', 'rejected') then raise exception 'Unknown status.'; end if;
  select status into v_old from applications where id = p_id for update;
  if v_old is null or v_old = 'draft' then raise exception 'Application not found.'; end if;
  if v_old = p_status then return; end if;
  update applications set status = p_status, status_at = now(),
    notes = case when nullif(trim(coalesce(p_note, '')), '') is null then notes
                 else coalesce(notes || E'\n', '') || to_char(now() at time zone 'Asia/Jakarta', 'DD Mon HH24:MI') || ' · ' || trim(p_note) end
  where id = p_id;
  insert into approval_log (entity, entity_id, action, note) values ('application', p_id, p_status, p_note);
end $$;

-- Delete drafts nobody finished (their uploads stay private and unused).
create or replace function purge_application_drafts() returns integer
language sql security definer set search_path = public as $$
  with d as (delete from applications where status = 'draft' and created_at < now() - interval '3 days' returning 1)
  select count(*)::int from d
$$;

-- ═════════════════════════════════════════════════════════════════════════
-- Onboarding (7.3)
-- ═════════════════════════════════════════════════════════════════════════
create table if not exists onboarding_forms (
  id uuid primary key default gen_random_uuid(),
  token uuid not null unique default gen_random_uuid(),
  kind text not null check (kind in ('new', 'existing')),
  application_id uuid references applications(id) on delete set null,
  employee_id uuid references employees(id) on delete cascade,
  email text not null,
  full_name text not null,
  emp_kind emp_kind not null default 'barista',
  position position_t not null default 'PT',
  ho_role text,
  store_id uuid references stores(id),
  start_date date,
  status text not null default 'invited' check (status in ('invited', 'submitted', 'approved', 'rejected', 'cancelled')),
  data jsonb not null default '{}',
  docs jsonb not null default '{}',
  lat double precision,
  lng double precision,
  distance_km numeric,
  submitted_at timestamptz,
  decided_by uuid,
  decided_at timestamptz,
  note text,
  created_by uuid default auth.uid(),
  created_at timestamptz not null default now()
);
create index if not exists onboarding_status on onboarding_forms (status);

create or replace function can_onboarding(f onboarding_forms) returns boolean
language sql stable security definer set search_path = public as $$
  select is_hr() or (f.kind = 'existing' and is_manager() and can_employee(f.employee_id))
$$;

-- New hire (from an application or typed in) or an existing barista completing their record.
create or replace function create_onboarding(p_kind text, p_employee uuid, p_application uuid, p_email text, p_name text,
  p_emp_kind emp_kind, p_position position_t, p_ho_role text, p_store uuid, p_start date) returns uuid
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare e employees; v_id uuid; v_token uuid; v_email text := lower(trim(coalesce(p_email, ''))); v_name text := trim(coalesce(p_name, ''));
begin
  if p_kind = 'existing' then
    select * into e from employees where id = p_employee and active;
    if not found then raise exception 'Pick the person.'; end if;
    if not (is_hr() or (is_manager() and can_employee(e.id))) then raise exception 'You can only send forms to your own people.'; end if;
    v_email := e.email; v_name := e.full_name;
    update onboarding_forms set status = 'cancelled' where employee_id = e.id and status = 'invited';
    insert into onboarding_forms (kind, employee_id, email, full_name, emp_kind, position, ho_role, store_id, start_date)
      values ('existing', e.id, e.email, e.full_name, e.kind, e.position, e.ho_role, e.home_store_id, e.hire_date)
      returning id, token into v_id, v_token;
  elsif p_kind = 'new' then
    if not is_hr() then raise exception 'Only the People team sends new-hire forms.'; end if;
    if p_application is not null then
      select coalesce(nullif(v_email, ''), a.email), coalesce(nullif(v_name, ''), a.full_name) into v_email, v_name from applications a where a.id = p_application;
    end if;
    if v_email !~ '^[^@\s]+@[^@\s]+\.[^@\s]+$' then raise exception 'Fill in a valid email.'; end if;
    if v_name = '' then raise exception 'Fill in the name.'; end if;
    if p_emp_kind = 'barista' and p_store is null then raise exception 'Pick the store they will join.'; end if;
    if p_emp_kind = 'ho' and (p_position <> 'HO' or nullif(trim(coalesce(p_ho_role, '')), '') is null) then raise exception 'Head office: position HO and an HO role.'; end if;
    if p_emp_kind = 'barista' and p_position = 'HO' then raise exception 'Pick a barista position.'; end if;
    if exists (select 1 from employees where email = v_email and active) then raise exception 'An active employee already uses this email. Use “Existing person” instead.'; end if;
    update onboarding_forms set status = 'cancelled' where lower(email) = v_email and status = 'invited';
    insert into onboarding_forms (kind, application_id, email, full_name, emp_kind, position, ho_role, store_id, start_date)
      values ('new', p_application, v_email, v_name, p_emp_kind, p_position, nullif(trim(coalesce(p_ho_role, '')), ''),
              case when p_emp_kind = 'barista' then p_store end, p_start)
      returning id, token into v_id, v_token;
    if p_application is not null then perform set_application_status(p_application, 'hired', 'Onboarding form sent.'); end if;
  else
    raise exception 'Unknown form type.';
  end if;
  perform queue_message('onboarding', v_email, v_name,
    case when p_kind = 'new' then 'Welcome to Arusta – please complete your onboarding form' else 'Please complete your employee data' end,
    'Halo ' || v_name || E',\n\nPlease fill in your details and upload your documents using this link. It takes about 10 minutes.\n\nTerima kasih,\nPeople team',
    '#/join?t=' || v_token, now(), 'onboarding', v_id);
  insert into approval_log (entity, entity_id, action) values ('onboarding', v_id, 'created');
  return v_token;
end $$;

-- Public: what the form shows.
create or replace function onboarding_get(p_token uuid)
returns table (kind text, status text, full_name text, email text, emp_kind emp_kind, emp_position position_t, ho_role text,
               store_name text, store_lat double precision, store_lng double precision, start_date date, prefill jsonb, note text)
language sql stable security definer set search_path = public as $$
  select f.kind, f.status, f.full_name, f.email, f.emp_kind, f.position, f.ho_role, s.name, p.lat, p.lng, f.start_date,
    case when f.status = 'invited' then
      coalesce((select jsonb_strip_nulls(jsonb_build_object('phone', e.phone, 'address', e.address, 'birth_date', e.birth_date, 'nik', e.nik,
        'emergency_name', e.emergency_name, 'emergency_phone', e.emergency_phone, 'bank_name', e.bank_name, 'bank_account', e.bank_account,
        'npwp', e.npwp, 'bpjs_kes', e.bpjs_kes, 'bpjs_tk', e.bpjs_tk)) from employees e where e.id = f.employee_id),
      (select jsonb_strip_nulls(jsonb_build_object('phone', a.phone, 'address', a.address, 'birth_date', a.birth_date)) from applications a where a.id = f.application_id),
      '{}') end,
    case when f.status = 'invited' then f.note end
  from onboarding_forms f left join stores s on s.id = f.store_id left join lateral store_point(f.store_id) p on true
  where f.token = p_token and f.status <> 'cancelled'
$$;

create or replace function onboarding_submit(p_token uuid, p_data jsonb, p_docs jsonb, p_lat double precision, p_lng double precision) returns void
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare f onboarding_forms; k text; v text; p record; v_folder text := 'onb-' || p_token::text || '/';
  req text[] := array['full_name', 'phone', 'birth_date', 'nik', 'address', 'emergency_name', 'emergency_phone', 'bank_name', 'bank_account'];
  lbl jsonb := '{"full_name":"full name","phone":"phone","birth_date":"birth date","nik":"NIK","address":"address","emergency_name":"emergency contact name","emergency_phone":"emergency contact phone","bank_name":"bank","bank_account":"bank account"}';
begin
  select * into f from onboarding_forms where token = p_token for update;
  if not found or f.status <> 'invited' then raise exception 'This link is no longer open. Ask the People team for a new one.'; end if;
  foreach k in array req loop
    if nullif(trim(coalesce(p_data->>k, '')), '') is null then raise exception 'Fill in your %.', lbl->>k; end if;
  end loop;
  perform (p_data->>'birth_date')::date;
  if (p_data->>'nik') !~ '^\d{16}$' then raise exception 'NIK is the 16-digit number on your KTP.'; end if;
  if not (p_docs ? 'KTP') then raise exception 'Upload a photo of your KTP.'; end if;
  for k, v in select key, value from jsonb_each_text(p_docs) loop
    if not k = any (doc_kinds()) then raise exception 'Unknown document type %.', k; end if;
    if v not like v_folder || '%' or not file_exists(v) then raise exception 'The % upload did not finish. Please upload it again.', k; end if;
  end loop;
  select * into p from store_point(f.store_id);
  update onboarding_forms set data = p_data, docs = p_docs, lat = p_lat, lng = p_lng,
    distance_km = case when p_lat is not null and p.lat is not null then km_between(p_lat, p_lng, p.lat, p.lng) end,
    status = 'submitted', submitted_at = now()
  where id = f.id;
  insert into approval_log (entity, entity_id, action) values ('onboarding', f.id, 'submitted');
end $$;

create or replace function onboarding_list(p_all boolean default false)
returns table (id uuid, token uuid, kind text, full_name text, email text, emp_kind emp_kind, emp_position position_t, ho_role text,
               store_id uuid, store_name text, start_date date, status text, data jsonb, docs jsonb, distance_km numeric,
               submitted_at timestamptz, created_at timestamptz, note text, employee_id uuid, has_login boolean, can_decide boolean)
language sql stable security definer set search_path = public as $$
  select f.id, f.token, f.kind, coalesce(f.data->>'full_name', f.full_name), f.email, f.emp_kind, f.position, f.ho_role,
    f.store_id, s.name, f.start_date, f.status, f.data, f.docs, f.distance_km, f.submitted_at, f.created_at, f.note, f.employee_id,
    exists (select 1 from user_profiles u where lower(u.email) = f.email),
    f.status = 'submitted' and can_onboarding(f)
  from onboarding_forms f left join stores s on s.id = f.store_id
  where can_onboarding(f) and (p_all or f.status in ('invited', 'submitted'))
  order by (f.status = 'submitted') desc, f.created_at desc
$$;

create or replace function cancel_onboarding(p_id uuid) returns void
language plpgsql security definer set search_path = public as $$
declare f onboarding_forms;
begin
  select * into f from onboarding_forms where id = p_id;
  if not found or not can_onboarding(f) then raise exception 'Not allowed.'; end if;
  update onboarding_forms set status = 'cancelled' where id = p_id and status in ('invited', 'submitted');
  update outbox set status = 'cancelled' where ref_id = p_id and status = 'queued';
  insert into approval_log (entity, entity_id, action) values ('onboarding', p_id, 'cancelled');
end $$;

-- Approve: add or update the person, file their documents, start the first contract and
-- (Admin / P&T) create the login. The starting password is returned once, never stored.
create or replace function decide_onboarding(p_id uuid, p_approve boolean, p_note text default null,
  p_contract jsonb default null, p_create_login boolean default true)
returns jsonb language plpgsql security definer set search_path = public, extensions as $$
#variable_conflict use_column
declare f onboarding_forms; d jsonb; v_emp uuid; k text; v text; v_pw text; v_login text := 'none';
  fields text[] := array['phone', 'address', 'birth_date', 'nik', 'emergency_name', 'emergency_phone', 'bank_name', 'bank_account', 'npwp', 'bpjs_kes', 'bpjs_tk'];
begin
  select * into f from onboarding_forms where id = p_id for update;
  if not found or not can_onboarding(f) then raise exception 'You cannot decide this form.'; end if;
  if f.status <> 'submitted' then raise exception 'This form is not waiting for a decision.'; end if;
  if not p_approve then
    if nullif(trim(coalesce(p_note, '')), '') is null then raise exception 'Give a reason for rejecting.'; end if;
    -- A rejected form opens again so the person can fix it.
    update onboarding_forms set status = 'invited', note = trim(p_note), decided_by = auth.uid(), decided_at = now() where id = p_id;
    insert into approval_log (entity, entity_id, action, note) values ('onboarding', p_id, 'sent_back', p_note);
    perform queue_message('onboarding_fix', f.email, f.full_name, 'Please fix your onboarding form',
      'Halo ' || f.full_name || E',\n\nThe People team asked you to fix something: ' || trim(p_note) || E'\n\nOpen the same link again to update it.',
      '#/join?t=' || f.token, now(), 'onboarding', p_id);
    return jsonb_build_object('status', 'sent_back');
  end if;

  d := f.data;
  v_emp := coalesce(f.employee_id, (select id from employees where email = f.email));
  if v_emp is null then
    insert into employees (full_name, email, kind, position, ho_role, home_store_id, hire_date, first_work_day)
      values (coalesce(nullif(trim(d->>'full_name'), ''), f.full_name), f.email, f.emp_kind, f.position, f.ho_role,
              f.store_id, coalesce(f.start_date, wib_today()), coalesce(f.start_date, wib_today()))
      returning id into v_emp;
  elsif f.kind = 'new' then
    update employees set full_name = coalesce(nullif(trim(d->>'full_name'), ''), full_name), kind = f.emp_kind, position = f.position,
      ho_role = f.ho_role, home_store_id = f.store_id, hire_date = coalesce(f.start_date, hire_date),
      first_work_day = coalesce(f.start_date, first_work_day), last_work_day = null, active = true
    where id = v_emp;
  end if;
  foreach k in array fields loop
    v := nullif(trim(coalesce(d->>k, '')), '');
    if v is not null then
      execute format('update employees set %I = $1::%s where id = $2', k, case when k = 'birth_date' then 'date' else 'text' end) using v, v_emp;
    end if;
  end loop;
  for k, v in select key, value from jsonb_each_text(f.docs) loop
    insert into employee_documents (employee_id, kind, path) values (v_emp, k, v);
  end loop;

  -- Every new hire lands on Contracts & Probation.
  if f.kind = 'new' and not exists (select 1 from contracts where employee_id = v_emp and status = 'active') then
    perform add_contract(v_emp, coalesce(p_contract->>'type', 'fixed'), coalesce(f.start_date, wib_today()),
      case when coalesce(p_contract->>'type', 'fixed') = 'fixed'
           then coalesce(nullif(p_contract->>'end', '')::date, (coalesce(f.start_date, wib_today()) + interval '6 months')::date - 1) end,
      coalesce(nullif(p_contract->>'probation_end', '')::date, (coalesce(f.start_date, wib_today()) + interval '3 months')::date - 1),
      'From onboarding');
  end if;

  if p_create_login and not exists (select 1 from auth.users where email = f.email) then
    if is_setup_admin() then
      v_pw := 'Arusta-' || substr(encode(gen_random_bytes(9), 'base64'), 1, 10);
      v_pw := translate(v_pw, '+/=', 'xyz');
      perform admin_create_login(f.email, v_pw, 'staff', coalesce(nullif(trim(d->>'full_name'), ''), f.full_name), '{}');
      v_login := 'created';
    else
      v_login := 'needs_pt';
    end if;
  elsif exists (select 1 from auth.users where email = f.email) then
    v_login := 'exists';
  end if;

  update onboarding_forms set status = 'approved', employee_id = v_emp, decided_by = auth.uid(), decided_at = now(),
    note = nullif(trim(coalesce(p_note, '')), '') where id = p_id;
  insert into approval_log (entity, entity_id, action, note) values ('onboarding', p_id, 'approved',
    case v_login when 'created' then 'Login created.' when 'needs_pt' then 'Login still to be created by P&T.' else null end);
  return jsonb_build_object('status', 'approved', 'employee_id', v_emp, 'login', v_login, 'password', v_pw, 'email', f.email);
end $$;

-- ═════════════════════════════════════════════════════════════════════════
-- HO probation assessment (7.8)
-- ═════════════════════════════════════════════════════════════════════════
create table if not exists probation_reviews (
  id uuid primary key default gen_random_uuid(),
  contract_id uuid not null unique references contracts(id) on delete cascade,
  employee_id uuid not null references employees(id) on delete cascade,
  boss_id uuid references employees(id),
  boss_token uuid not null unique default gen_random_uuid(),
  employee_token uuid not null unique default gen_random_uuid(),
  probation_end date not null,
  objectives jsonb not null default '[]',
  objectives_at timestamptz,
  final_opened_at timestamptz,
  manager_ratings jsonb,
  manager_strengths text,
  manager_improve text,
  recommendation text check (recommendation in ('pass', 'fail')),
  manager_done_at timestamptz,
  employee_ratings jsonb,
  employee_good text,
  employee_better text,
  employee_done_at timestamptz,
  created_at timestamptz not null default now()
);

create or replace function final_opens(r probation_reviews) returns date
language sql immutable as $$ select r.probation_end - 14 $$;
create or replace function final_open(r probation_reviews) returns boolean
language sql stable set search_path = public as $$
  select r.final_opened_at is not null or wib_today() >= r.probation_end - 14
$$;

create or replace function queue_review_messages(p_id uuid, p_force boolean default false) returns void
language plpgsql security definer set search_path = public as $$
declare r probation_reviews; e employees; b employees; v_due timestamptz;
begin
  select * into r from probation_reviews where id = p_id;
  select * into e from employees where id = r.employee_id;
  select * into b from employees where id = r.boss_id;
  if r.objectives_at is null and b.id is not null then
    perform queue_message('probation_objectives', b.email, b.full_name, 'Set probation objectives for ' || e.full_name,
      'Halo ' || b.full_name || E',\n\n' || e.full_name || ' started probation. Please set up to 7 objectives and how they will be reached. Probation ends ' || to_char(r.probation_end, 'DD Mon YYYY') || '.',
      '#/assess?t=' || r.boss_token, now(), 'probation_review', r.id);
  end if;
  v_due := case when p_force or final_open(r) then now() else (final_opens(r) + time '08:00') at time zone 'Asia/Jakarta' end;
  if r.manager_done_at is null and b.id is not null then
    perform queue_message('probation_final', b.email, b.full_name, 'Probation review for ' || e.full_name,
      'Halo ' || b.full_name || E',\n\nThe probation of ' || e.full_name || ' ends ' || to_char(r.probation_end, 'DD Mon YYYY') || '. Please fill in the outcome of each objective and the manager 360, with your Pass/Fail recommendation.',
      '#/assess?t=' || r.boss_token, v_due, 'probation_review', r.id);
  end if;
  if r.employee_done_at is null then
    perform queue_message('probation_360', e.email, e.full_name, 'Your new-joiner feedback',
      'Halo ' || e.full_name || E',\n\nYour probation ends ' || to_char(r.probation_end, 'DD Mon YYYY') || '. Please tell us how your first months went (about 5 minutes).',
      '#/assess?t=' || r.employee_token, v_due, 'probation_review', r.id);
  end if;
end $$;

-- An HO contract with a probation creates its review.
create or replace function contract_review() returns trigger
language plpgsql security definer set search_path = public as $$
declare v_id uuid;
begin
  if new.probation_end is not null and new.probation_result is null
     and (select kind from employees where id = new.employee_id) = 'ho' then
    insert into probation_reviews (contract_id, employee_id, boss_id, probation_end)
      values (new.id, new.employee_id, find_boss(new.employee_id), new.probation_end)
      on conflict (contract_id) do update set probation_end = excluded.probation_end
      returning id into v_id;
    -- A changed end date re-times the final messages.
    update outbox set status = 'cancelled' where ref_id = v_id and status = 'queued' and kind in ('probation_final', 'probation_360');
    perform queue_review_messages(v_id);
  end if;
  return new;
end $$;
drop trigger if exists contract_review on contracts;
create trigger contract_review after insert or update of probation_end on contracts
  for each row execute function contract_review();

-- Public: what a review link shows.
create or replace function assess_get(p_token uuid)
returns table (who text, employee_name text, ho_role text, boss_name text, probation_end date, final_opens date, is_final_open boolean,
               objectives jsonb, objectives_set boolean, manager_done boolean, employee_done boolean)
language sql stable security definer set search_path = public as $$
  select case when r.boss_token = p_token then 'boss' else 'employee' end, e.full_name, e.ho_role, b.full_name,
    r.probation_end, final_opens(r), final_open(r),
    case when r.boss_token = p_token then r.objectives else '[]'::jsonb end,
    r.objectives_at is not null, r.manager_done_at is not null, r.employee_done_at is not null
  from probation_reviews r join employees e on e.id = r.employee_id left join employees b on b.id = r.boss_id
  join contracts c on c.id = r.contract_id
  where r.boss_token = p_token or r.employee_token = p_token
$$;

create or replace function assess_save_objectives(p_token uuid, p_objectives jsonb) returns void
language plpgsql security definer set search_path = public as $$
declare r probation_reviews; o jsonb; n integer := 0;
begin
  select * into r from probation_reviews where boss_token = p_token for update;
  if not found then raise exception 'This link is not valid.'; end if;
  if r.manager_done_at is not null then raise exception 'The review is already finished.'; end if;
  if jsonb_typeof(p_objectives) <> 'array' then raise exception 'Bad data.'; end if;
  for o in select * from jsonb_array_elements(p_objectives) loop
    if nullif(trim(coalesce(o->>'objective', '')), '') is null then raise exception 'Every objective needs a text.'; end if;
    n := n + 1;
  end loop;
  if n = 0 then raise exception 'Set at least one objective.'; end if;
  if n > 7 then raise exception 'Up to 7 objectives.'; end if;
  update probation_reviews set objectives = (select jsonb_agg(jsonb_build_object('objective', trim(x->>'objective'), 'how', trim(coalesce(x->>'how', '')),
    'outcome', coalesce(r.objectives->(i::int - 1)->>'outcome', ''), 'score', r.objectives->(i::int - 1)->'score'))
    from jsonb_array_elements(p_objectives) with ordinality t(x, i)), objectives_at = now() where id = r.id;
  update outbox set status = 'cancelled' where ref_id = r.id and kind = 'probation_objectives' and status = 'queued';
  insert into approval_log (entity, entity_id, action) values ('probation_review', r.id, 'objectives set');
end $$;

-- p_outcomes: [{"outcome": "...", "score": 1-5}] in objective order; p_ratings: 8 numbers 1–5.
create or replace function assess_submit_final(p_token uuid, p_outcomes jsonb, p_ratings jsonb, p_strengths text, p_improve text, p_recommendation text)
returns void language plpgsql security definer set search_path = public as $$
declare r probation_reviews; n integer; i integer;
begin
  select * into r from probation_reviews where boss_token = p_token for update;
  if not found then raise exception 'This link is not valid.'; end if;
  if r.manager_done_at is not null then raise exception 'You already sent this review. Thank you!'; end if;
  if not final_open(r) then raise exception 'The final review opens on %.', to_char(final_opens(r), 'DD Mon YYYY'); end if;
  if r.objectives_at is null then raise exception 'Set the objectives first.'; end if;
  n := jsonb_array_length(r.objectives);
  if jsonb_array_length(coalesce(p_outcomes, '[]')) <> n then raise exception 'Fill in the outcome of every objective.'; end if;
  for i in 0 .. n - 1 loop
    if nullif(trim(coalesce(p_outcomes->i->>'outcome', '')), '') is null or coalesce((p_outcomes->i->>'score')::int, 0) not between 1 and 5 then
      raise exception 'Objective %: write the outcome and give a score from 1 to 5.', i + 1;
    end if;
  end loop;
  if jsonb_array_length(coalesce(p_ratings, '[]')) <> 8 or exists (select 1 from jsonb_array_elements_text(p_ratings) x where x::int not between 1 and 5) then
    raise exception 'Answer all 8 ratings (1 to 5).';
  end if;
  if nullif(trim(coalesce(p_strengths, '')), '') is null or nullif(trim(coalesce(p_improve, '')), '') is null then raise exception 'Answer both questions.'; end if;
  if p_recommendation not in ('pass', 'fail') then raise exception 'Choose Pass or Fail.'; end if;
  update probation_reviews set
    objectives = (select jsonb_agg(o || jsonb_build_object('outcome', trim(p_outcomes->(ix::int - 1)->>'outcome'), 'score', (p_outcomes->(ix::int - 1)->>'score')::int) order by ix)
                  from jsonb_array_elements(r.objectives) with ordinality t(o, ix)),
    manager_ratings = p_ratings, manager_strengths = trim(p_strengths), manager_improve = trim(p_improve),
    recommendation = p_recommendation, manager_done_at = now()
  where id = r.id;
  update outbox set status = 'cancelled' where ref_id = r.id and kind = 'probation_final' and status = 'queued';
  insert into approval_log (entity, entity_id, action, note) values ('probation_review', r.id, 'manager review', 'Recommends ' || upper(p_recommendation));
end $$;

create or replace function assess_submit_employee(p_token uuid, p_ratings jsonb, p_good text, p_better text) returns void
language plpgsql security definer set search_path = public as $$
declare r probation_reviews;
begin
  select * into r from probation_reviews where employee_token = p_token for update;
  if not found then raise exception 'This link is not valid.'; end if;
  if r.employee_done_at is not null then raise exception 'You already sent your feedback. Thank you!'; end if;
  if not final_open(r) then raise exception 'This opens on %.', to_char(final_opens(r), 'DD Mon YYYY'); end if;
  if jsonb_array_length(coalesce(p_ratings, '[]')) <> 8 or exists (select 1 from jsonb_array_elements_text(p_ratings) x where x::int not between 1 and 5) then
    raise exception 'Answer all 8 ratings (1 to 5).';
  end if;
  if nullif(trim(coalesce(p_good, '')), '') is null or nullif(trim(coalesce(p_better, '')), '') is null then raise exception 'Answer both questions.'; end if;
  update probation_reviews set employee_ratings = p_ratings, employee_good = trim(p_good), employee_better = trim(p_better), employee_done_at = now() where id = r.id;
  update outbox set status = 'cancelled' where ref_id = r.id and kind = 'probation_360' and status = 'queued';
  insert into approval_log (entity, entity_id, action) values ('probation_review', r.id, 'employee 360');
end $$;

create or replace function probation_reviews_list()
returns table (id uuid, contract_id uuid, employee_id uuid, full_name text, ho_role text, boss_name text, probation_end date, final_opens date,
               is_final_open boolean, stage text, objectives jsonb, okr_score numeric, manager_avg numeric, employee_avg numeric,
               recommendation text, manager_strengths text, manager_improve text, employee_good text, employee_better text,
               manager_ratings jsonb, employee_ratings jsonb, boss_token uuid, employee_token uuid, probation_result text,
               manager_done boolean, employee_done boolean)
language sql stable security definer set search_path = public as $$
  select r.id, r.contract_id, r.employee_id, e.full_name, e.ho_role, b.full_name, r.probation_end, final_opens(r), final_open(r),
    case when c.probation_result is not null then 'Decided'
         when r.manager_done_at is not null and r.employee_done_at is not null then 'Ready to decide'
         when final_open(r) then 'Final review open'
         when r.objectives_at is not null then 'Objectives set'
         else 'Waiting for objectives' end,
    r.objectives,
    (select round(avg((o->>'score')::numeric) * 20, 0) from jsonb_array_elements(r.objectives) o where o->>'score' is not null),
    (select round(avg(x::numeric), 1) from jsonb_array_elements_text(r.manager_ratings) x),
    (select round(avg(x::numeric), 1) from jsonb_array_elements_text(r.employee_ratings) x),
    r.recommendation, r.manager_strengths, r.manager_improve, r.employee_good, r.employee_better, r.manager_ratings, r.employee_ratings,
    r.boss_token, r.employee_token, c.probation_result, r.manager_done_at is not null, r.employee_done_at is not null
  from probation_reviews r join employees e on e.id = r.employee_id left join employees b on b.id = r.boss_id
  join contracts c on c.id = r.contract_id
  where is_hr()
  order by c.probation_result is not null, r.probation_end
$$;

create or replace function review_open_early(p_id uuid) returns void
language plpgsql security definer set search_path = public as $$
begin
  if not is_hr() then raise exception 'Only the People team can do this.'; end if;
  update probation_reviews set final_opened_at = now() where id = p_id and final_opened_at is null;
  update outbox set status = 'cancelled' where ref_id = p_id and status = 'queued' and kind in ('probation_final', 'probation_360');
  perform queue_review_messages(p_id, true);
  insert into approval_log (entity, entity_id, action) values ('probation_review', p_id, 'opened early');
end $$;

create or replace function review_resend(p_id uuid) returns void
language plpgsql security definer set search_path = public as $$
begin
  if not is_hr() then raise exception 'Only the People team can do this.'; end if;
  update outbox set status = 'cancelled' where ref_id = p_id and status = 'queued';
  perform queue_review_messages(p_id, false);
  -- Resend now whatever is already open.
  update outbox set due_at = send_window(now()) where ref_id = p_id and status = 'queued'
    and (kind = 'probation_objectives' or (select final_open(r) from probation_reviews r where r.id = p_id));
  insert into approval_log (entity, entity_id, action) values ('probation_review', p_id, 'resent');
end $$;

-- ═════════════════════════════════════════════════════════════════════════
-- Contract documents & e-sign (7.9)
-- ═════════════════════════════════════════════════════════════════════════
create table if not exists contract_templates (
  id uuid primary key default gen_random_uuid(),
  code text not null unique,
  name text not null,
  number_prefix text not null,
  last_number integer not null default 0 check (last_number >= 0),
  body text not null,
  active boolean not null default true
);

create table if not exists contract_documents (
  id uuid primary key default gen_random_uuid(),
  template_id uuid not null references contract_templates(id),
  employee_id uuid references employees(id) on delete set null,
  number text,
  data jsonb not null default '{}',
  status text not null default 'draft' check (status in ('draft', 'sent', 'signed', 'cancelled')),
  token uuid unique,
  body_html text,
  sent_at timestamptz,
  signed_at timestamptz,
  signer_name text,
  signature_path text,
  pdf_path text,
  upload_path text,
  created_by uuid default auth.uid(),
  created_at timestamptz not null default now()
);

-- {{key}} → the value, HTML-escaped. Unknown keys are left visible so they get noticed.
create or replace function render_template(p_body text, p_data jsonb) returns text
language plpgsql immutable as $$
declare k text; v text; out text := p_body;
begin
  for k, v in select key, value from jsonb_each_text(p_data) loop
    v := replace(replace(replace(replace(coalesce(v, ''), '&', '&amp;'), '<', '&lt;'), '>', '&gt;'), '"', '&quot;');
    out := replace(out, '{{' || k || '}}', v);
  end loop;
  return out;
end $$;

create or replace function save_contract_doc(p_id uuid, p_template uuid, p_employee uuid, p_data jsonb) returns uuid
language plpgsql security definer set search_path = public as $$
declare v_id uuid;
begin
  if not is_hr() then raise exception 'Only the People team prepares contracts.'; end if;
  if p_id is null then
    insert into contract_documents (template_id, employee_id, data) values (p_template, p_employee, coalesce(p_data, '{}')) returning id into v_id;
    insert into approval_log (entity, entity_id, action) values ('contract_doc', v_id, 'created');
  else
    update contract_documents set template_id = p_template, employee_id = p_employee, data = coalesce(p_data, '{}')
      where id = p_id and status = 'draft' returning id into v_id;
    if v_id is null then raise exception 'Only a draft can be edited.'; end if;
  end if;
  return v_id;
end $$;

-- Number it (next in its template's sequence unless typed), freeze the text and queue the signing link.
create or replace function send_contract_doc(p_id uuid) returns text
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare d contract_documents; t contract_templates; v_no text; v_n integer; v_data jsonb; v_missing text;
begin
  if not is_hr() then raise exception 'Only the People team sends contracts.'; end if;
  select * into d from contract_documents where id = p_id for update;
  if not found or d.status <> 'draft' then raise exception 'Only a draft can be sent.'; end if;
  if d.data->>'email' is null or d.data->>'full_name' is null then raise exception 'Fill in at least the name and email.'; end if;
  select * into t from contract_templates where id = d.template_id for update;
  v_no := nullif(trim(coalesce(d.data->>'number', '')), '');
  if v_no is null then
    v_n := t.last_number + 1;
    update contract_templates set last_number = v_n where id = t.id;
    v_no := t.number_prefix || '/' || lpad(v_n::text, 4, '0') || '/' || to_char(wib_today(), 'YYYY');
  end if;
  v_data := d.data || jsonb_build_object('number', v_no, 'today', to_char(wib_today(), 'FMDD FMMonth YYYY'));
  -- Every placeholder the template uses must be filled in.
  select string_agg(distinct m[1], ', ') into v_missing from regexp_matches(render_template(t.body, v_data), '\{\{(\w+)\}\}', 'g') m;
  if v_missing is not null then raise exception 'Fill in: %.', v_missing; end if;
  update contract_documents set number = v_no, data = v_data, body_html = render_template(t.body, v_data),
    status = 'sent', token = gen_random_uuid(), sent_at = now()
  where id = p_id returning * into d;
  perform queue_message('contract_sign', d.data->>'email', d.data->>'full_name', 'Your contract ' || v_no || ' is ready to sign',
    'Halo ' || (d.data->>'full_name') || E',\n\nYour contract is ready. Open the link on your phone, read it, and sign with your finger (or upload a signed copy).',
    '#/sign?t=' || d.token, now(), 'contract_doc', d.id);
  insert into approval_log (entity, entity_id, action, note) values ('contract_doc', d.id, 'sent', v_no);
  return v_no;
end $$;

create or replace function cancel_contract_doc(p_id uuid) returns void
language plpgsql security definer set search_path = public as $$
begin
  if not is_hr() then raise exception 'Only the People team manages contracts.'; end if;
  update contract_documents set status = 'cancelled' where id = p_id and status in ('draft', 'sent');
  if not found then raise exception 'A signed contract cannot be cancelled.'; end if;
  update outbox set status = 'cancelled' where ref_id = p_id and status = 'queued';
  insert into approval_log (entity, entity_id, action) values ('contract_doc', p_id, 'cancelled');
end $$;

create or replace function sign_get(p_token uuid)
returns table (number text, full_name text, status text, body_html text, signed_at timestamptz)
language sql stable security definer set search_path = public as $$
  select d.number, d.data->>'full_name', d.status, case when d.status in ('sent', 'signed') then d.body_html end, d.signed_at
  from contract_documents d where d.token = p_token
$$;

create or replace function sign_submit(p_token uuid, p_name text, p_signature text, p_pdf text, p_upload text) returns void
language plpgsql security definer set search_path = public as $$
declare d contract_documents; v_folder text := 'sign-' || p_token::text || '/';
begin
  select * into d from contract_documents where token = p_token for update;
  if not found or d.status <> 'sent' then raise exception 'This contract is not open for signing.'; end if;
  if nullif(trim(coalesce(p_name, '')), '') is null then raise exception 'Type your full name.'; end if;
  if p_upload is not null then
    if p_upload not like v_folder || '%' or not file_exists(p_upload) then raise exception 'The upload did not finish. Please try again.'; end if;
  else
    if coalesce(p_signature, '') not like v_folder || '%' or not file_exists(p_signature) then raise exception 'Draw your signature first.'; end if;
    if coalesce(p_pdf, '') not like v_folder || '%' or not file_exists(p_pdf) then raise exception 'The signed copy could not be saved. Please try again.'; end if;
  end if;
  update contract_documents set status = 'signed', signed_at = now(), signer_name = trim(p_name),
    signature_path = p_signature, pdf_path = p_pdf, upload_path = p_upload where id = d.id;
  if d.employee_id is not null then
    insert into employee_documents (employee_id, kind, path) values (d.employee_id, 'Signed contract', coalesce(p_pdf, p_upload));
  end if;
  insert into approval_log (entity, entity_id, action, note) values ('contract_doc', d.id, 'signed',
    case when p_upload is not null then 'Uploaded a signed copy.' else 'Signed on screen.' end);
end $$;

create or replace function contract_docs_list()
returns table (id uuid, template_id uuid, template_name text, employee_id uuid, number text, data jsonb, status text, token uuid,
               sent_at timestamptz, signed_at timestamptz, signer_name text, pdf_path text, upload_path text, created_at timestamptz)
language sql stable security definer set search_path = public as $$
  select d.id, d.template_id, t.name, d.employee_id, d.number, d.data, d.status, d.token, d.sent_at, d.signed_at, d.signer_name,
    d.pdf_path, d.upload_path, d.created_at
  from contract_documents d join contract_templates t on t.id = d.template_id
  where is_hr() order by d.created_at desc
$$;

-- Documents bucket: a few more readers.
create or replace function doc_kinds() returns text[]
language sql immutable as $$
  select array['KTP', 'KK', 'NPWP card', 'BPJS card', 'Bank book', 'Diploma', 'Health certificate', 'Other', 'Signed contract', 'Photo']
$$;

-- ═════════════════════════════════════════════════════════════════════════
-- History, badges, privacy, grants
-- ═════════════════════════════════════════════════════════════════════════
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
      or (p_entity in ('data_change', 'photo', 'application', 'probation_review', 'contract_doc') and is_hr())
      or (p_entity = 'offboarding' and is_manager() and can_employee(p_id))
      or (p_entity = 'onboarding' and exists (select 1 from onboarding_forms f where f.id = p_id and can_onboarding(f)))
    )
  order by l.at
$$;

create or replace function people_badges() returns table (applications integer, onboarding integer, reviews integer, outbox integer)
language sql stable security definer set search_path = public as $$
  select
    (select count(*)::int from applications where status = 'new' and is_hr()),
    (select count(*)::int from onboarding_forms f where f.status = 'submitted' and can_onboarding(f)),
    (select count(*)::int from probation_reviews r join contracts c on c.id = r.contract_id
       where is_hr() and c.probation_result is null and r.manager_done_at is not null),
    (select count(*)::int from outbox where is_hr() and status = 'queued' and due_at <= now())
$$;

do $$
declare t text;
begin
  foreach t in array array['outbox', 'job_openings', 'applications', 'onboarding_forms', 'probation_reviews', 'contract_templates', 'contract_documents'] loop
    execute format('alter table %I enable row level security', t);
    execute format('drop policy if exists read on %I', t);
    execute format('drop policy if exists write on %I', t);
    execute format('revoke all on %I from anon', t);
    execute format('grant select on %I to authenticated', t);
    execute format('drop trigger if exists audit on %I', t);
    execute format('create trigger audit after insert or update or delete on %I for each row execute function audit_row()', t);
  end loop;
end $$;
create policy read on outbox for select to authenticated using (is_hr());
create policy read on job_openings for select to authenticated using (true);
create policy write on job_openings for all to authenticated using (is_hr()) with check (is_hr());
grant insert, update, delete on job_openings to authenticated;
create policy read on applications for select to authenticated using (is_hr() and status <> 'draft');
create policy read on onboarding_forms for select to authenticated using (can_onboarding(onboarding_forms));
create policy read on probation_reviews for select to authenticated using (is_hr());
create policy read on contract_templates for select to authenticated using (is_hr());
create policy write on contract_templates for all to authenticated using (is_setup_admin()) with check (is_setup_admin());
grant insert, update, delete on contract_templates to authenticated;
create policy read on contract_documents for select to authenticated using (is_hr());

-- ── Uploads from public pages: only into the folder of a live link ──────
create or replace function public_upload_ok(p_folder text) returns boolean
language sql stable security definer set search_path = public as $$
  select case
    when p_folder like 'app-%' then exists (select 1 from applications a where 'app-' || a.token::text = p_folder
                                              and a.status = 'draft' and a.created_at > now() - interval '2 days')
    when p_folder like 'onb-%' then exists (select 1 from onboarding_forms f where 'onb-' || f.token::text = p_folder and f.status = 'invited')
    when p_folder like 'sign-%' then exists (select 1 from contract_documents d where 'sign-' || d.token::text = p_folder and d.status = 'sent')
    else false end
$$;

-- Public uploads: only into the folder of a live link.
drop policy if exists "arusta public upload" on storage.objects;
create policy "arusta public upload" on storage.objects for insert to anon, authenticated with check (
  bucket_id = 'documents' and public_upload_ok((storage.foldername(name))[1])
);
-- AMs see the files of the existing-barista forms they handle.
drop policy if exists "arusta onboarding read" on storage.objects;
create policy "arusta onboarding read" on storage.objects for select to authenticated using (
  bucket_id = 'documents' and (storage.foldername(name))[1] like 'onb-%' and exists (
    select 1 from onboarding_forms f where 'onb-' || f.token::text = (storage.foldername(name))[1] and can_onboarding(f))
);

do $$
declare f text;
begin
  -- Public (no login) functions.
  foreach f in array array['open_jobs()', 'start_application(uuid)', 'submit_application(uuid,jsonb)', 'nearest_store(double precision,double precision)',
    'onboarding_get(uuid)', 'onboarding_submit(uuid,jsonb,jsonb,double precision,double precision)',
    'assess_get(uuid)', 'assess_save_objectives(uuid,jsonb)', 'assess_submit_final(uuid,jsonb,jsonb,text,text,text)',
    'assess_submit_employee(uuid,jsonb,text,text)', 'sign_get(uuid)', 'sign_submit(uuid,text,text,text,text)',
    'public_upload_ok(text)', 'km_between(double precision,double precision,double precision,double precision)'] loop
    execute format('revoke execute on function %s from public', f);
    execute format('grant execute on function %s to anon, authenticated', f);
  end loop;
  -- Logged-in functions.
  foreach f in array array['outbox_list(boolean)', 'outbox_mark(uuid,text)', 'applications_list()', 'set_application_status(uuid,text,text)',
    'create_onboarding(text,uuid,uuid,text,text,emp_kind,position_t,text,uuid,date)', 'onboarding_list(boolean)', 'cancel_onboarding(uuid)',
    'decide_onboarding(uuid,boolean,text,jsonb,boolean)', 'probation_reviews_list()', 'review_open_early(uuid)', 'review_resend(uuid)',
    'save_contract_doc(uuid,uuid,uuid,jsonb)', 'send_contract_doc(uuid)', 'cancel_contract_doc(uuid)', 'contract_docs_list()',
    'request_history(text,uuid)', 'people_badges()', 'doc_kinds()', 'can_onboarding(onboarding_forms)'] loop
    execute format('revoke execute on function %s from public, anon', f);
    execute format('grant execute on function %s to authenticated', f);
  end loop;
  foreach f in array array['queue_message(text,text,text,text,text,text,timestamptz,text,uuid)', 'queue_review_messages(uuid,boolean)',
    'purge_application_drafts()', 'store_point(uuid)', 'file_exists(text)', 'render_template(text,jsonb)', 'send_window(timestamptz)',
    'final_opens(probation_reviews)', 'final_open(probation_reviews)'] loop
    execute format('revoke execute on function %s from public, anon, authenticated', f);
  end loop;
end $$;

select cron.unschedule('purge-application-drafts') where exists (select 1 from cron.job where jobname = 'purge-application-drafts');
select cron.schedule('purge-application-drafts', '20 18 * * *', $$select public.purge_application_drafts()$$);

-- Sample job openings and contract templates (editable in the app).
insert into job_openings (title, kind, location_note, description, requirements, sort)
select * from (values
  ('Barista (Part-Time)', 'barista'::emp_kind, 'Jakarta & Tangerang stores',
   'Make great coffee, serve guests with a smile and keep the bar clean. Flexible shifts of 4–8 hours, including weekends.',
   'At least 18 years old. Friendly and on time. No experience needed: we train you.', 1),
  ('Barista (Full-Time)', 'barista', 'Jakarta & Tangerang stores',
   'Run the bar through a full 8-hour shift, help train new baristas and keep stock in order.',
   'At least 1 year as a barista or in food & beverage. Able to work shifts and weekends.', 2),
  ('People & Talent Officer', 'ho', 'Head office, Jakarta',
   'Support recruitment, onboarding and employee data for our stores and head office.',
   'Degree in psychology, management or similar. 1–2 years in HR. Good Excel.', 3)
) v(title, kind, location_note, description, requirements, sort)
where not exists (select 1 from job_openings);

insert into contract_templates (code, name, number_prefix, body) values
('PKWT', 'Fixed-term contract (PKWT)', 'PKWT', $t$
<h2>Fixed-Term Employment Agreement</h2><p class="muted">Perjanjian Kerja Waktu Tertentu · No. {{number}}</p>
<p>This agreement is made on {{today}} between <b>Arusta Development</b> (“the Company”) and:</p>
<table><tr><td>Name</td><td><b>{{full_name}}</b></td></tr><tr><td>NIK</td><td>{{nik}}</td></tr><tr><td>Address</td><td>{{address}}</td></tr></table>
<h3>1. Position and place of work</h3><p>The Employee works as <b>{{position}}</b> at <b>{{store}}</b>, and may be assigned to other locations when needed.</p>
<h3>2. Term</h3><p>This agreement runs from <b>{{start_date}}</b> to <b>{{end_date}}</b>.</p>
<h3>3. Pay</h3><p>The Employee receives <b>{{salary}}</b>, paid monthly, minus the deductions required by law.</p>
<h3>4. Working time</h3><p>Working hours follow the published work schedule and the company attendance rules, including clock-in and clock-out on the Arusta app.</p>
<h3>5. Other terms</h3><p>Company rules, leave and benefits follow the company regulations and Indonesian labour law.</p>
<p class="muted small">Sample template for testing only. Have your legal team review it before real use.</p>$t$),
('PKWTT', 'Permanent contract (PKWTT)', 'PKWTT', $t$
<h2>Permanent Employment Agreement</h2><p class="muted">Perjanjian Kerja Waktu Tidak Tertentu · No. {{number}}</p>
<p>This agreement is made on {{today}} between <b>Arusta Development</b> (“the Company”) and <b>{{full_name}}</b> (NIK {{nik}}).</p>
<h3>1. Position</h3><p>The Employee works as <b>{{position}}</b> at <b>{{store}}</b> from <b>{{start_date}}</b> for an unlimited period.</p>
<h3>2. Pay</h3><p>The Employee receives <b>{{salary}}</b>, paid monthly, minus the deductions required by law.</p>
<h3>3. Other terms</h3><p>Company rules, leave and benefits follow the company regulations and Indonesian labour law.</p>
<p class="muted small">Sample template for testing only. Have your legal team review it before real use.</p>$t$),
('INTERN', 'Internship agreement', 'MAG', $t$
<h2>Internship Agreement</h2><p class="muted">Perjanjian Pemagangan · No. {{number}}</p>
<p>This agreement is made on {{today}} between <b>Arusta Development</b> and <b>{{full_name}}</b> (NIK {{nik}}).</p>
<h3>1. Programme</h3><p>The intern learns the barista role at <b>{{store}}</b> from <b>{{start_date}}</b> to <b>{{end_date}}</b>.</p>
<h3>2. Allowance</h3><p>The intern receives an allowance of <b>{{salary}}</b> per month.</p>
<p class="muted small">Sample template for testing only. Have your legal team review it before real use.</p>$t$)
on conflict (code) do nothing;

-- Role Access: new pages.
insert into role_page_access (role, page)
select r::people_role, p from (values
  ('admin', 'recruitment'), ('admin', 'onboarding'), ('admin', 'probation-reviews'), ('admin', 'contract-docs'), ('admin', 'outbox'),
  ('pt', 'recruitment'), ('pt', 'onboarding'), ('pt', 'probation-reviews'), ('pt', 'contract-docs'), ('pt', 'outbox'),
  ('ops_head', 'recruitment'), ('ops_head', 'onboarding'), ('ops_head', 'probation-reviews'), ('ops_head', 'contract-docs'), ('ops_head', 'outbox'),
  ('am', 'onboarding')
) v(r, p)
on conflict do nothing;
