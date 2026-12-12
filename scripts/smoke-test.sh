#!/usr/bin/env bash
# End-to-end smoke test of the portal gate. Works in two modes:
#   bare  (default) — portal running directly:  cd portal && PORTAL_MODE=local DEV_OUTBOX=true ... uvicorn app.main:app
#                     ./scripts/smoke-test.sh bare http://127.0.0.1:8000
#   stack            — full local compose stack (Caddy TLS, hosts entries):
#                     ./scripts/smoke-test.sh stack
# Codes are read from the console outbox (/dev/outbox.json) or Mailpit's API when EMAIL_PROVIDER=smtp locally.
set -euo pipefail
MODE="${1:-bare}"
BASE="${2:-http://127.0.0.1:8000}"
PORTAL_HOST="${PORTAL_HOST:-beta.local.test}"
ADMIN_HOST="${ADMIN_HOST:-admin.local.test}"
APP_SLUG="${APP_SLUG:-demo}"
BASE_DOMAIN="${BASE_DOMAIN:-local.test}"
ADMIN_ID="${ADMIN_ID:-admin@example.com}"
TESTER="${TESTER:-smoke-$(date +%s)@example.com}"
MAILPIT="${MAILPIT:-http://127.0.0.1:8025}"
JAR="$(mktemp)"; STF="$(mktemp)"; trap 'rm -f "$JAR" "$STF"' EXIT
# bare mode: the portal listens on BASE (http://127.0.0.1:8000); we use real hostnames in the URL and
# pin them to that address with --resolve so cookies behave exactly as in a browser.
BARE_PORT="${BASE##*:}"; BARE_IP="${BASE#*://}"; BARE_IP="${BARE_IP%%:*}"
req() { # req <method> <host> <path> [curl args...] → prints body, sets STATUS
  local m=$1 h=$2 p=$3; shift 3
  local out; out="$(mktemp)"
  if [[ "$MODE" == "stack" ]]; then
    STATUS=$(curl -sS -k -b "$JAR" -c "$JAR" -o "$out" -w '%{http_code}' -X "$m" "https://$h$p" "$@")
  else
    STATUS=$(curl -sS -b "$JAR" -c "$JAR" -o "$out" -w '%{http_code}' -X "$m" --resolve "$h:$BARE_PORT:$BARE_IP" "http://$h:$BARE_PORT$p" "$@")
  fi
  echo "$STATUS" > "$STF"   # survives $(...) subshells
  cat "$out"; rm -f "$out"
}
csrf() { grep -o 'name="csrf_token" value="[^"]*"' | head -1 | sed 's/.*value="//; s/"$//'; }
expect() { STATUS=$(cat "$STF"); [[ "$STATUS" == "$1" ]] || { echo "FAIL: expected $1 got $STATUS ($2)"; exit 1; }; echo "ok   $2 → $STATUS"; }
code_for() { # code_for <recipient>
  local body
  body=$(req GET "$PORTAL_HOST" /dev/outbox.json)
  local c; c=$(echo "$body" | python3 -c 'import json,sys,re; to=sys.argv[1]
msgs=[m for m in json.load(sys.stdin) if m["to"].lower()==to.lower()]
m=re.search(r"\b(\d{6})\b", msgs[-1]["body"]) if msgs else None
print(m.group(1) if m else "")' "$1" 2>/dev/null || true)
  if [[ -z "$c" ]]; then
    c=$(curl -sS "$MAILPIT/api/v1/search?query=to:$1" | python3 -c 'import json,sys,re
d=json.load(sys.stdin); ms=d.get("messages",[])
print(re.search(r"\b(\d{6})\b", ms[0]["Snippet"]).group(1) if ms else "")' 2>/dev/null || true)
  fi
  [[ -n "$c" ]] || { echo "FAIL: no OTP found for $1 (check /dev/outbox or Mailpit)"; exit 1; }
  echo "$c"
}

echo "== smoke test ($MODE) tester=$TESTER"
req GET "$PORTAL_HOST" /healthz >/dev/null; expect 200 "portal healthz"
page=$(req GET "$PORTAL_HOST" /request); expect 200 "request form"
T=$(echo "$page" | csrf)
req POST "$PORTAL_HOST" /request --data-urlencode "csrf_token=$T" --data-urlencode "name=Smoke Tester" \
  --data-urlencode "email=$TESTER" --data-urlencode "apps=$APP_SLUG" --data-urlencode "consent=yes" \
  --data-urlencode "message=smoke" >/dev/null; expect 200 "request submitted (OTP sent)"
CODE=$(code_for "$TESTER")
req POST "$PORTAL_HOST" /request/verify --data-urlencode "csrf_token=$T" --data-urlencode "identifier=$TESTER" \
  --data-urlencode "code=$CODE" >/dev/null; expect 200 "request verified → pending"

# login before approval must not grant a session
page=$(req GET "$PORTAL_HOST" /login); T=$(echo "$page" | csrf)
req POST "$PORTAL_HOST" /login --data-urlencode "csrf_token=$T" --data-urlencode "via=email" --data-urlencode "contact=$TESTER" >/dev/null; expect 200 "login (unapproved) neutral page"
req POST "$PORTAL_HOST" /login/verify --data-urlencode "csrf_token=$T" --data-urlencode "identifier=$TESTER" --data-urlencode "code=000000" >/dev/null; expect 400 "bogus code rejected"

# forward_auth anonymous
if [[ "$MODE" == "stack" ]]; then
  req GET "$APP_SLUG.$BASE_DOMAIN" / >/dev/null; expect 302 "app without session → redirect to login"
else
  req GET "$PORTAL_HOST" /auth/verify -H "X-Forwarded-Host: $APP_SLUG.$BASE_DOMAIN" -H "X-Forwarded-Uri: /" >/dev/null; expect 302 "forward_auth anonymous → 302"
fi

# admin approves
page=$(req GET "$PORTAL_HOST" /login); T=$(echo "$page" | csrf)
req POST "$PORTAL_HOST" /login --data-urlencode "csrf_token=$T" --data-urlencode "via=email" --data-urlencode "contact=$ADMIN_ID" >/dev/null; expect 200 "admin login OTP"
CODE=$(code_for "$ADMIN_ID")
req POST "$PORTAL_HOST" /login/verify --data-urlencode "csrf_token=$T" --data-urlencode "identifier=$ADMIN_ID" --data-urlencode "code=$CODE" >/dev/null; expect 303 "admin session"
page=$(req GET "$ADMIN_HOST" /admin/requests); expect 200 "admin requests page"
REQ_ID=$(echo "$page" | grep -o '/admin/requests/[0-9]*' | head -1 | grep -o '[0-9]*$')
page=$(req GET "$ADMIN_HOST" "/admin/requests/$REQ_ID"); T=$(echo "$page" | csrf)
req POST "$ADMIN_HOST" "/admin/requests/$REQ_ID/approve" --data-urlencode "csrf_token=$T" >/dev/null; expect 303 "approved request #$REQ_ID"
req GET "$ADMIN_HOST" /admin/stats >/dev/null; expect 200 "admin stats page"
: > "$JAR"

# tester logs in and reaches the app
page=$(req GET "$PORTAL_HOST" /login); T=$(echo "$page" | csrf)
req POST "$PORTAL_HOST" /login --data-urlencode "csrf_token=$T" --data-urlencode "via=email" --data-urlencode "contact=$TESTER" >/dev/null; expect 200 "tester login OTP"
CODE=$(code_for "$TESTER")
req POST "$PORTAL_HOST" /login/verify --data-urlencode "csrf_token=$T" --data-urlencode "identifier=$TESTER" --data-urlencode "code=$CODE" >/dev/null; expect 303 "tester session"
page=$(req GET "$PORTAL_HOST" /apps); expect 200 "launcher"
echo "$page" | grep -q "Open " && echo "ok   launcher lists an app"
if [[ "$MODE" == "stack" ]]; then
  body=$(req GET "$APP_SLUG.$BASE_DOMAIN" /); expect 200 "app reachable through Caddy forward_auth"
  echo "$body" | grep -qi "X-Beta-User-Email" && echo "ok   identity header reached the app"
else
  req GET "$PORTAL_HOST" /auth/verify -H "X-Forwarded-Host: $APP_SLUG.$BASE_DOMAIN" -H "X-Forwarded-Uri: /" >/dev/null; expect 200 "forward_auth allows approved tester"
fi
echo "== all good"
