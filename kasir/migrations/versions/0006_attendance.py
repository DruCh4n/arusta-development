"""Attendance: schedules, an append-only clock log (selfie + GPS, rotating QR, manual), selfie photos.

Revision ID: 0006
"""
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

SQL = r"""
-- The rotating QR on each branch tablet is an HMAC of the time window with this per-branch key.
-- Two random UUIDs = 32 random bytes, using only built-in functions.
alter table branches add column qr_secret bytea not null
  default (uuid_send(gen_random_uuid()) || uuid_send(gen_random_uuid()));

-- One planned shift per person per day. end_time < start_time means it ends after midnight.
create table schedules (
  id uuid primary key default gen_random_uuid(),
  company_id uuid not null references companies(id) on delete cascade,
  user_id uuid not null,
  branch_id uuid not null,
  day date not null,
  start_time time not null,
  end_time time not null,
  updated_at timestamptz not null default now(),
  updated_by uuid,
  unique (company_id, user_id, day),
  foreign key (company_id, user_id) references users (company_id, id),
  foreign key (company_id, branch_id) references branches (company_id, id),
  check (start_time <> end_time)
);
create index schedules_day on schedules (company_id, day, branch_id);

create table attendance_photos (
  id uuid primary key default gen_random_uuid(),
  company_id uuid not null references companies(id) on delete cascade,
  user_id uuid not null,
  content_type text not null check (content_type in ('image/jpeg', 'image/png', 'image/webp')),
  data bytea not null check (length(data) <= 400000),
  created_at timestamptz not null default now(),
  unique (company_id, id),
  foreign key (company_id, user_id) references users (company_id, id)
);

-- Append-only: a mistake is fixed by a manager's manual entry (with a reason), never by editing.
create table attendance_logs (
  id bigint generated always as identity primary key,
  company_id uuid not null references companies(id) on delete cascade,
  user_id uuid not null,
  branch_id uuid not null,
  kind text not null check (kind in ('in', 'out')),
  method text not null check (method in ('selfie', 'qr', 'manual')),
  at timestamptz not null default now(),
  lat numeric(9, 6),
  lng numeric(9, 6),
  accuracy_m integer check (accuracy_m >= 0),
  distance_m integer check (distance_m >= 0),
  photo_id uuid,
  reason text not null default '' check (length(reason) <= 300),
  created_at timestamptz not null default now(),
  created_by uuid not null,
  foreign key (company_id, user_id) references users (company_id, id),
  foreign key (company_id, branch_id) references branches (company_id, id),
  foreign key (company_id, photo_id) references attendance_photos (company_id, id),
  foreign key (company_id, created_by) references users (company_id, id),
  check (method <> 'selfie' or (photo_id is not null and lat is not null and lng is not null)),
  check (method <> 'manual' or length(trim(reason)) >= 3)
);
create index attendance_logs_user on attendance_logs (company_id, user_id, at desc);
create index attendance_logs_day on attendance_logs (company_id, at desc);

create function attendance_logs_immutable() returns trigger language plpgsql as $$
begin
  raise exception 'attendance_logs is append-only';
end $$;
create trigger attendance_logs_no_change before update or delete on attendance_logs
  for each row execute function attendance_logs_immutable();
"""

TENANT = ("schedules", "attendance_photos", "attendance_logs")


def upgrade() -> None:
    op.execute(SQL)
    for t in TENANT:
        op.execute(f"alter table {t} enable row level security")
        op.execute(f"create policy tenant_isolation on {t} using (company_id = app.current_company_id()) "
                   f"with check (company_id = app.current_company_id())")
    op.execute("grant select, insert, update, delete on schedules to app_rw")
    op.execute("grant select, insert on attendance_photos, attendance_logs to app_rw")


def downgrade() -> None:
    op.execute("drop table if exists attendance_logs, attendance_photos, schedules cascade")
    op.execute("drop function if exists attendance_logs_immutable()")
    op.execute("alter table branches drop column if exists qr_secret")
