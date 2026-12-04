---
name: open-sites
description: "Publish small websites (dashboards, chats, tools, reports, visualisations) to the user's open-sites server and get a URL back, like Canvas or Sites in other assistants. Use when the user asks to build, show, host or publish a page, dashboard, mini app or interactive view, or to share one publicly via link. Requires OPEN_SITES_URL and OPEN_SITES_API_KEY."
---

# open-sites

open-sites hosts small static websites with an optional JSON key-value store. You write files
through its REST API; people open the result at `<OPEN_SITES_URL>/s/<slug>/`.

## Before you start

```bash
test -n "$OPEN_SITES_URL" && test -n "$OPEN_SITES_API_KEY" && curl -fsS "$OPEN_SITES_URL/healthz"
```

If a variable is missing, ask the user for the server URL and API key. Never print the key.
The full API schema is at `$OPEN_SITES_URL/openapi.json`.

## Publish

The easiest path: build the site in a local folder, then publish the folder.

```bash
python3 scripts/publish.py ./my-site --title "Sales dashboard" --description "Q4 numbers" --tag sales
# prints the site URL; run again to update (files not in the folder are removed)
```

`scripts/publish.py` lives next to this file. It uses only the Python standard library, encodes
every file as base64, and creates or replaces the site.

Single requests with curl:

```bash
auth=(-H "Authorization: Bearer $OPEN_SITES_API_KEY" -H "Content-Type: application/json")

# create (slug is derived from the title unless given; 409 if a given slug exists)
curl -fsS "${auth[@]}" "$OPEN_SITES_URL/api/sites" -d '{
  "title": "Hello", "slug": "hello",
  "files": [{"path": "index.html", "content": "<h1>Hello</h1>"}]
}'

# write or overwrite one file
curl -fsS "${auth[@]}" -X PUT "$OPEN_SITES_URL/api/sites/hello/files/app.js" -d '{"content": "console.log(1)"}'

# inspect, read a file, delete
curl -fsS "${auth[@]}" "$OPEN_SITES_URL/api/sites/hello"
curl -fsS "${auth[@]}" "$OPEN_SITES_URL/api/sites/hello/files/index.html"
curl -fsS "${auth[@]}" -X DELETE "$OPEN_SITES_URL/api/sites/hello"
```

Before creating, `GET /api/sites` to check whether a fitting site already exists and update it
instead of creating near-duplicates.

## Building good sites

- `index.html` is the entry page. Use **relative** paths between files (`style.css`, not
  `/style.css`), so the site works both at `/s/<slug>/` and at a share link `/p/<token>/`.
- One self-contained `index.html` is fine for small things. CDN libraries are allowed
  (e.g. Chart.js, Alpine, Tailwind CDN); pin exact versions.
- Make pages responsive and readable in light and dark mode (`color-scheme: light dark`).
- Limits (defaults): 2 MB per file, 25 MB and 200 files per site.

## Persisting data from the page

For chats, counters, notes, todo lists or anything the page should remember:

```html
<script src="/_sites.js"></script>
<script>
  const items = (await sites.kv.get("items")) ?? [];   // null when the key does not exist
  items.push({ text: "Hi", at: Date.now() });
  await sites.kv.set("items", items);                  // any JSON, max 256 KB per key
  // also: sites.kv.delete(key), sites.kv.keys(), sites.shared (true on share links)
</script>
```

Keys: `A-Z a-z 0-9 . _ -`, max 128 characters. Last write wins, so re-read before a
read-modify-write and poll (e.g. every few seconds) if several people use the page at once.
You can seed data yourself: `curl -X PUT -H 'Content-Type: application/json' -d '[]' "$OPEN_SITES_URL/s/<slug>/_api/kv/items"`.

## Share publicly (only when the user asks)

```bash
curl -fsS "${auth[@]}" "$OPEN_SITES_URL/api/sites/hello/shares" -d '{"kv": "read", "expires_in_hours": 72, "note": "for the customer"}'
# → {"token": "...", "url": "https://.../p/<token>/", ...}
curl -fsS "${auth[@]}" -X DELETE "$OPEN_SITES_URL/api/sites/hello/shares/<token>"   # revoke
```

- `kv`: `off`, `read` (default) or `write`. Grant `write` only when outsiders must be able to
  post (e.g. a public chat); say so to the user.
- If `url` is only a path, the server has no public share URL configured; tell the user the
  path and that it needs their tunnel host in front.
- Share links are public. Never share pages that contain secrets, internal data or credentials
  without the user's explicit OK, and mention the expiry you chose.

## Report back

Give the user the site URL (and share URL if created), one line on what the page does, and
whether it stores data in the key-value store.
