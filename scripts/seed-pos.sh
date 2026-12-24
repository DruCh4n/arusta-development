#!/usr/bin/env bash
# Load POS demo data. Usage: DEMO_PIN='123…' scripts/seed-pos.sh   (the PIN is never committed)
set -euo pipefail
: "${DEMO_PIN:?set DEMO_PIN (6 digits)}"
[[ "$DEMO_PIN" =~ ^[0-9]{6}$ ]] || { echo "DEMO_PIN must be 6 digits"; exit 1; }
cd "$(dirname "$0")/.."
sed "s/__DEMO_PIN__/${DEMO_PIN}/g" supabase/seed/pos_demo.sql | scripts/sql.sh
