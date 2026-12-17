-- Face checks on clock-in selfies (5.6): face match against the profile photo, head-turn
-- liveness and anti-spoof. The checks run on the phone with open models bundled in the app
-- (no photo is sent to an outside service). The phone sends its result here before the punch;
-- a trigger on punches copies it onto the punch, flags it for review, or refuses it when a
-- check is set to "enforce".
set check_function_bodies = off;

insert into app_settings (key, value) values ('face_checks',
  '{"match": {"mode": "shadow", "max_distance": 0.5},
    "liveness": {"mode": "shadow", "min_turn": 0.18, "seconds": 8},
    "spoof": {"mode": "enforce", "min_motion": 0.05}}')
on conflict (key) do nothing;

create or replace function save_setting(p_key text, p_value jsonb) returns void
language plpgsql security definer set search_path = public as $$
begin
  if not is_setup_admin() then raise exception 'Not allowed.'; end if;
  if p_key not in ('roster_items_per_person', 'roster_labour_cap_pct', 'roster_weeks', 'hourly_wage', 'paid_leave_hours', 'face_checks') then
    raise exception 'Unknown setting.';
  end if;
  if p_key = 'face_checks' then
    if exists (select 1 from jsonb_each(p_value) c where c.key not in ('match', 'liveness', 'spoof') or c.value->>'mode' not in ('off', 'shadow', 'enforce')) then
      raise exception 'Each check needs a mode: off, shadow or enforce.';
    end if;
    if (p_value->'match'->>'max_distance')::numeric not between 0.2 and 1
       or (p_value->'liveness'->>'min_turn')::numeric not between 0.03 and 0.5
       or (p_value->'liveness'->>'seconds')::numeric not between 3 and 30
       or (p_value->'spoof'->>'min_motion')::numeric not between 0.01 and 0.3 then
      raise exception 'A threshold is out of range.';
    end if;
  end if;
  insert into app_settings (key, value) values (p_key, p_value) on conflict (key) do update set value = excluded.value;
end $$;

alter table punches drop constraint if exists punches_face_result_check;
alter table punches add constraint punches_face_result_check check (face_result in ('pending', 'match', 'no_match', 'no_face', 'skipped'));
alter table punches add column if not exists face_detail jsonb;

-- Every check the phone ran, including refused attempts.
create table if not exists face_checks (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null default auth.uid(),
  selfie_path text not null unique,
  face_result text not null check (face_result in ('match', 'no_match', 'no_face', 'skipped')),
  face_distance double precision,
  liveness text not null check (liveness in ('pass', 'fail', 'skipped')),
  spoof text not null check (spoof in ('real', 'spoof', 'skipped')),
  detail jsonb,
  allowed boolean not null,
  refused_reason text,
  created_at timestamptz not null default now()
);
-- The employee behind the login, so managers can read and name the attempts.
alter table face_checks add column if not exists employee_id uuid references employees(id) on delete set null default my_employee_id();
create index if not exists face_checks_user on face_checks (user_id, created_at desc);
alter table face_checks enable row level security;
drop policy if exists read on face_checks;
create policy read on face_checks for select to authenticated using (
  user_id = auth.uid() or (is_manager() and employee_id is not null and can_employee(employee_id)));

-- What the settings say about a result: refuse (with the reason), flag for review, or fine.
create or replace function face_verdict(p_face text, p_live text, p_spoof text, out refuse text, out flag boolean)
language plpgsql stable security definer set search_path = public as $$
declare s jsonb := coalesce((select value from app_settings where key = 'face_checks'), '{}');
  m text := coalesce(s->'match'->>'mode', 'shadow'); l text := coalesce(s->'liveness'->>'mode', 'shadow'); p text := coalesce(s->'spoof'->>'mode', 'enforce');
begin
  flag := false;
  if p = 'enforce' and p_spoof = 'spoof' then
    refuse := 'This looks like a photo or a screen, not a live face. Try again in good light, facing the camera.';
  elsif l = 'enforce' and p_live = 'fail' then
    refuse := 'We could not see the head turn. Try again, and turn your head the way the arrow shows.';
  elsif m = 'enforce' and p_face in ('no_match', 'no_face') then
    refuse := case when p_face = 'no_face' then 'No face found in the selfie. Try again, face inside the oval.'
                   else 'The selfie does not match your profile photo. Try again, or ask the People team to check your profile photo.' end;
  end if;
  flag := (m <> 'off' and p_face in ('no_match', 'no_face'))
       or (l <> 'off' and p_live in ('fail', 'skipped'))
       or (p <> 'off' and p_spoof in ('spoof', 'skipped'));
end $$;

create or replace function submit_face_check(p_selfie text, p_result jsonb) returns table (allowed boolean, message text)
language plpgsql security definer set search_path = public as $$
declare v record; f text := coalesce(p_result->>'face_result', 'skipped'); l text := coalesce(p_result->>'liveness', 'skipped');
  sp text := coalesce(p_result->>'spoof', 'skipped');
begin
  if auth.uid() is null or split_part(coalesce(p_selfie, ''), '/', 1) <> auth.uid()::text then raise exception 'Selfie upload is not yours.'; end if;
  if f not in ('match', 'no_match', 'no_face', 'skipped') or l not in ('pass', 'fail', 'skipped') or sp not in ('real', 'spoof', 'skipped') then
    raise exception 'Bad face check result.';
  end if;
  v := face_verdict(f, l, sp);
  insert into face_checks (selfie_path, face_result, face_distance, liveness, spoof, detail, allowed, refused_reason)
  values (p_selfie, f, nullif(p_result->>'face_distance', '')::double precision, l, sp, p_result->'detail', v.refuse is null, v.refuse)
  on conflict (selfie_path) do nothing;
  return query select v.refuse is null, v.refuse;
end $$;

-- Copy the check onto the punch; refuse or flag it per the settings.
create or replace function punch_face() returns trigger
language plpgsql security definer set search_path = public as $$
declare c face_checks; v record; s jsonb := coalesce((select value from app_settings where key = 'face_checks'), '{}');
begin
  if new.selfie_path is null or auth.uid() is null then return new; end if;
  select * into c from face_checks where selfie_path = new.selfie_path and user_id = auth.uid();
  if not found then
    -- No check was sent (old app, or a call that skipped it).
    if 'enforce' in (s->'match'->>'mode', s->'liveness'->>'mode', s->'spoof'->>'mode') then
      raise exception 'The face check did not run. Close and reopen the app, then try again.';
    end if;
    new.face_result := 'skipped'; new.liveness := 'skipped'; new.spoof := 'skipped';
    new.review_status := 'flagged';
    return new;
  end if;
  if not c.allowed then raise exception '%', c.refused_reason; end if;
  v := face_verdict(c.face_result, c.liveness, c.spoof);
  if v.refuse is not null then raise exception '%', v.refuse; end if;
  new.face_result := c.face_result; new.face_score := c.face_distance; new.liveness := c.liveness; new.spoof := c.spoof;
  new.face_detail := c.detail;
  if v.flag then new.review_status := 'flagged'; end if;
  return new;
end $$;
drop trigger if exists punch_face on punches;
create trigger punch_face before insert on punches for each row execute function punch_face();

do $$
begin
  revoke execute on function submit_face_check(text, jsonb) from public, anon;
  grant execute on function submit_face_check(text, jsonb) to authenticated;
  revoke execute on function face_verdict(text, text, text) from public, anon, authenticated;
  revoke execute on function punch_face() from public, anon, authenticated;
end $$;

insert into role_page_access (role, page) values ('admin', 'face-checks'), ('pt', 'face-checks'), ('ops_head', 'face-checks')
on conflict do nothing;
