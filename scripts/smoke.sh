#!/usr/bin/env bash
# End-to-end test against a running open-sites container.
# Publishes examples/demo as site "demo" (kept afterwards) and exercises the API.
set -euo pipefail
cd "$(dirname "$0")/.."

BASE="${OPEN_SITES_URL:-http://127.0.0.1:${OPEN_SITES_PORT:-8010}}"
SHARE="${OPEN_SITES_SHARE_TEST_URL:-http://127.0.0.1:${OPEN_SITES_SHARE_PORT:-8011}}"
KEY="${OPEN_SITES_API_KEY:-$(sed -n 's/^OPEN_SITES_API_KEY=//p' .env 2>/dev/null)}"
[ -n "$KEY" ] || { echo "no API key (run make init)"; exit 1; }

pass=0
check() {  # check <name> <expected-status> <curl args...>
  local name=$1 want=$2; shift 2
  local got
  got=$(curl -s -o /tmp/open-sites-smoke.out -w '%{http_code}' "$@")
  if [ "$got" = "$want" ]; then pass=$((pass + 1)); echo "ok   $name ($got)"
  else echo "FAIL $name: want $want, got $got"; cat /tmp/open-sites-smoke.out; echo; exit 1; fi
}
auth=(-H "Authorization: Bearer $KEY")
json=(-H "Content-Type: application/json")

payload=$(python3 - <<'PY'
import json, pathlib
files = [{"path": p.name, "content": p.read_text()} for p in sorted(pathlib.Path("examples/demo").iterdir())]
print(json.dumps({"slug": "demo", "title": "Demo: mini dashboard",
                  "description": "Counter and chat backed by the key-value store", "tags": ["demo"], "files": files}))
PY
)

check "health"                 200 "$BASE/healthz"
check "api without key"        401 "$BASE/api/sites"
check "api with wrong key"     401 -H "Authorization: Bearer nope" "$BASE/api/sites"
curl -s -o /dev/null -X DELETE "${auth[@]}" "$BASE/api/sites/demo" || true
check "create demo"            201 "${auth[@]}" "${json[@]}" -d "$payload" "$BASE/api/sites"
check "create duplicate"       409 "${auth[@]}" "${json[@]}" -d "$payload" "$BASE/api/sites"
check "list"                   200 "${auth[@]}" "$BASE/api/sites"
check "detail"                 200 "${auth[@]}" "$BASE/api/sites/demo"
check "read file"              200 "${auth[@]}" "$BASE/api/sites/demo/files/style.css"
check "serve index"            200 "$BASE/s/demo/"
check "redirect to slash"      308 "$BASE/s/demo"
check "serve css"              200 "$BASE/s/demo/style.css"
check "index page"             200 "$BASE/"
check "helper js"              200 "$BASE/_sites.js"
check "traversal rejected"     422 "${auth[@]}" "${json[@]}" -X PUT -d '{"content":"x"}' "$BASE/api/sites/demo/files/..%2F..%2Fx"
check "dotfile rejected"       422 "${auth[@]}" "${json[@]}" -X PUT -d '{"content":"x"}' "$BASE/api/sites/demo/files/.env"
check "reserved rejected"      422 "${auth[@]}" "${json[@]}" -X PUT -d '{"content":"x"}' "$BASE/api/sites/demo/files/_api/x"
check "write nested file"      200 "${auth[@]}" "${json[@]}" -X PUT -d '{"content":"aGk=","encoding":"base64"}' "$BASE/api/sites/demo/files/assets/hi.txt"
check "serve nested file"      200 "$BASE/s/demo/assets/hi.txt"
check "delete nested file"     204 "${auth[@]}" -X DELETE "$BASE/api/sites/demo/files/assets/hi.txt"
check "kv missing"             404 "$BASE/s/demo/_api/kv/smoke"
check "kv put"                 204 "${json[@]}" -X PUT -d '{"n":1}' "$BASE/s/demo/_api/kv/smoke"
check "kv get"                 200 "$BASE/s/demo/_api/kv/smoke"
check "kv invalid json"        422 "${json[@]}" -X PUT -d '{nope' "$BASE/s/demo/_api/kv/smoke"
check "kv delete"              204 -X DELETE "$BASE/s/demo/_api/kv/smoke"
check "share port: no api"     404 "${auth[@]}" "$SHARE/api/sites"
check "share port: no index"   404 "$SHARE/"
check "share port: no /s/"     404 "$SHARE/s/demo/"
check "share port: no docs"    404 "$SHARE/docs"
check "share bad token"        404 "$SHARE/p/aaaaaaaaaaaaaaaaaaaaaaaa/"
check "create ro share"        201 "${auth[@]}" "${json[@]}" -d '{"kv":"read","note":"smoke"}' "$BASE/api/sites/demo/shares"
ro=$(python3 -c 'import json; print(json.load(open("/tmp/open-sites-smoke.out"))["token"])')
check "create rw share"        201 "${auth[@]}" "${json[@]}" -d '{"kv":"write","expires_in_hours":1}' "$BASE/api/sites/demo/shares"
rw=$(python3 -c 'import json; print(json.load(open("/tmp/open-sites-smoke.out"))["token"])')
check "list shares"            200 "${auth[@]}" "$BASE/api/sites/demo/shares"
check "share serves page"      200 "$SHARE/p/$ro/"
check "share serves css"       200 "$SHARE/p/$ro/style.css"
check "share redirect"         308 "$SHARE/p/$ro"
check "share helper js"        200 "$SHARE/_sites.js"
check "ro share kv read"       200 "$SHARE/p/$ro/_api/kv"
check "ro share kv write 403"  403 "${json[@]}" -X PUT -d '1' "$SHARE/p/$ro/_api/kv/x"
check "rw share kv write"      204 "${json[@]}" -X PUT -d '1' "$SHARE/p/$rw/_api/kv/x"
check "rw share kv delete"     204 -X DELETE "$SHARE/p/$rw/_api/kv/x"
check "revoke ro share"        204 "${auth[@]}" -X DELETE "$BASE/api/sites/demo/shares/$ro"
check "revoked share 404"      404 "$SHARE/p/$ro/"
check "revoke rw share"        204 "${auth[@]}" -X DELETE "$BASE/api/sites/demo/shares/$rw"
check "auto slug"             201 "${auth[@]}" "${json[@]}" -d '{"title":"Smoke Test Ü","files":[{"path":"index.html","content":"<h1>hi</h1>"}]}' "$BASE/api/sites"
slug=$(python3 -c 'import json,sys; print(json.load(open("/tmp/open-sites-smoke.out"))["slug"])')
check "delete auto-slug site"  204 "${auth[@]}" -X DELETE "$BASE/api/sites/$slug"
check "deleted site 404"       404 "$BASE/s/$slug/"

echo "all $pass checks passed · demo: $BASE/s/demo/"
