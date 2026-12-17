#!/usr/bin/env bash
# Run SQL as a given demo login (to test privacy rules). Usage: scripts/as.sh admin@arusta.demo <<< "select …"
set -euo pipefail
cd "$(dirname "$0")/.."
EMAIL="$1"; SQL="$(cat)"
scripts/sql.sh <<SQL
begin;
select set_config('request.jwt.claims', json_build_object('sub', (select id from auth.users where email = '$EMAIL'), 'role', 'authenticated')::text, true);
set local role authenticated;
$SQL;
commit;
SQL
