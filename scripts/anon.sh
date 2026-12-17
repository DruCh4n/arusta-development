#!/usr/bin/env bash
# Run SQL as a visitor with no login (to test the public pages). Usage: scripts/anon.sh <<< "select …"
set -euo pipefail
cd "$(dirname "$0")/.."
SQL="$(cat)"
scripts/sql.sh <<SQL
begin;
select set_config('request.jwt.claims', '{"role":"anon"}', true);
set local role anon;
$SQL;
commit;
SQL
