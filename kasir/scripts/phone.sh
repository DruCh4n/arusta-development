#!/usr/bin/env bash
# Open Kasir on a phone without deploying: starts the app plus a temporary public https link
# (cloudflared quick tunnel) and prints it. Stop everything with:  docker compose --profile phone down
set -euo pipefail
cd "$(dirname "$0")/.."

docker compose --profile phone up -d --build
echo "Waiting for the phone link (up to a minute)..."
url=""
for _ in $(seq 1 30); do
  url=$(docker compose logs tunnel 2>/dev/null | grep -Eo 'https://[a-z0-9-]+\.trycloudflare\.com' | tail -1 || true)
  [ -n "$url" ] && break
  sleep 2
done

if [ -z "$url" ]; then
  echo "No link yet. Check the tunnel with:  docker compose logs tunnel"
  exit 1
fi
echo
echo "  Phone link:  $url"
echo
echo "  On this Mac, open  http://localhost:8000/connect  and scan the QR code with your phone."
echo "  The link changes every time the tunnel restarts."
