#!/usr/bin/env bash
# Load demo data. Usage: DEMO_PASSWORD='…' scripts/seed.sh   (the password is never committed)
set -euo pipefail
: "${DEMO_PASSWORD:?set DEMO_PASSWORD}"
cd "$(dirname "$0")/.."
sed "s/__DEMO_PASSWORD__/${DEMO_PASSWORD//\//\\/}/g" supabase/seed/demo.sql | scripts/sql.sh
