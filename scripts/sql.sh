#!/usr/bin/env bash
# Run a .sql file (or stdin) against the Supabase project through the Management API.
# The proxy in this environment adds the access token; elsewhere set SUPABASE_ACCESS_TOKEN.
set -euo pipefail
REF="${SUPABASE_REF:-sprjjmldbqdjzpidqaef}"
SQL="$(if [ $# -gt 0 ]; then cat "$1"; else cat; fi)"
AUTH=()
[ -n "${SUPABASE_ACCESS_TOKEN:-}" ] && AUTH=(-H "Authorization: Bearer $SUPABASE_ACCESS_TOKEN")
python3 -c 'import json,sys; print(json.dumps({"query": sys.stdin.read()}))' <<<"$SQL" |
  curl -sS -X POST "https://api.supabase.com/v1/projects/$REF/database/query" \
    -H 'Content-Type: application/json' "${AUTH[@]}" --data-binary @-
echo
