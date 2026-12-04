# open-sites

A slim Docker container for small websites that agents build: dashboards, chats, tools,
reports. Similar to Canvas in Gemini or Sites in ChatGPT, but self-hosted, with a defined
REST API like the Open Terminal container.

- **REST API** (`/api`, Bearer key): create sites, write and read files, manage share links.
  OpenAPI at `/openapi.json`, Swagger UI at `/docs`.
- **Index page** (`/`): every site as a card, with search.
- **Sites** at `/s/<slug>/`, entry page `index.html`.
- **Key-value store** per site, so pages can keep data (chats, counters, notes).
- **Public share links** at `/p/<token>/` on a separate port, for Cloudflare Tunnel,
  Tailscale Funnel, ngrok and the like.

Two Python dependencies (FastAPI, uvicorn), data as plain files in a volume, no database.

![open-sites architecture](docs/architecture.svg)

*Editable source: [`docs/architecture.drawio`](docs/architecture.drawio)*

## Quick start

```bash
make init                    # .env with a random OPEN_SITES_API_KEY
docker compose up -d --build # build and start, http://127.0.0.1:8010
./scripts/smoke.sh           # end-to-end test, publishes the demo site "demo"
```

## API

Every `/api` call needs `Authorization: Bearer $OPEN_SITES_API_KEY`.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/sites` | list sites |
| POST | `/api/sites` | create a site: `title`, optional `slug`, `description`, `tags`, `files` |
| GET | `/api/sites/{slug}` | details with file list and active share links |
| PATCH | `/api/sites/{slug}` | change title, description, tags |
| DELETE | `/api/sites/{slug}` | delete a site with its files, data and share links |
| PUT | `/api/sites/{slug}/files` | write several files (`replace: true` replaces all) |
| GET / PUT / DELETE | `/api/sites/{slug}/files/{path}` | read, write, delete one file |
| GET / POST | `/api/sites/{slug}/shares` | list or create share links (`kv`, `expires_in_hours`, `note`) |
| DELETE | `/api/sites/{slug}/shares/{token}` | revoke a share link |
| GET | `/healthz` | health check |

Files are `{"path": "...", "content": "...", "encoding": "utf-8" | "base64"}`.

```bash
KEY=$(sed -n 's/^OPEN_SITES_API_KEY=//p' .env)
curl -s -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
  http://127.0.0.1:8010/api/sites -d '{
    "title": "Hello",
    "files": [{"path": "index.html", "content": "<h1>Hello world</h1>"}]
  }'
# → {"slug": "hello", "url": "http://127.0.0.1:8010/s/hello/", ...}
```

### Runtime data for pages

Pages include `<script src="/_sites.js"></script>` and use:

```js
const messages = (await sites.kv.get("messages")) ?? [];
messages.push({ text: "Hi", at: Date.now() });
await sites.kv.set("messages", messages);
```

Behind it is `GET|PUT|DELETE /s/<slug>/_api/kv/<key>` (any JSON, no auth), or
`/p/<token>/_api/kv/<key>` on share links. A complete example site is in
[`examples/demo`](examples/demo).

## Agent skill

[`skills/open-sites`](skills/open-sites) is an agent skill (`SKILL.md`) that teaches an agent
the API, conventions, key-value store and share links. It ships `scripts/publish.py`, which
creates or replaces a site from a local folder (Python standard library only).

```bash
ln -s "$PWD/skills/open-sites" ~/.claude/skills/open-sites   # Claude Code
ln -s "$PWD/skills/open-sites" ~/.agents/skills/open-sites   # other agents with skill support
export OPEN_SITES_URL=http://127.0.0.1:8010 OPEN_SITES_API_KEY=...   # in the agent's environment
```

## Sharing publicly

Port 8001 in the container (host: `127.0.0.1:8011`) serves **only** shared sites. The API,
index, docs and `/s/` are not reachable there. Expose only this port.

![Publish and share workflow](docs/workflow.svg)

*Editable source: [`docs/workflow.drawio`](docs/workflow.drawio)*

```bash
curl -s -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
  http://127.0.0.1:8010/api/sites/demo/shares -d '{"kv": "read", "expires_in_hours": 72}'
# → {"token": "…", "url": "https://sites.example.com/p/…/", "kv": "read", ...}
```

`kv` sets what visitors of a link may do with the key-value store: `off`, `read` (default)
or `write` (for example a public chat). Without `expires_in_hours` the link stays valid until
it is revoked. Set `OPEN_SITES_SHARE_URL` in `.env` so the API returns absolute links.

| Route | Command |
| --- | --- |
| Cloudflare Tunnel (own domain) | create a tunnel in the Cloudflare dashboard, route the hostname to `http://open-sites:8001`, put the token in `.env` as `CLOUDFLARE_TUNNEL_TOKEN`, then `docker compose --profile tunnel up -d` |
| Tailscale Funnel | `tailscale funnel --bg --https=8443 http://127.0.0.1:8011` |
| ngrok | `ngrok http 8011` |

## Configuration

Everything lives in `.env`, see [`.env.example`](.env.example): API key, ports and bind addresses,
public base URLs and Cloudflare Tunnel token.

## Limitations

- All sites share one origin. A site can read and write another site's key-value store
  from JavaScript. The container is meant for your own trusted agents, not multi-tenant hosting.
- The key-value store on port 8000 has no auth, so do not expose port 8000 to the internet.
- No rate limiting on share links. For `kv: "write"` on public links, consider putting the
  tunnel provider's protection (for example Cloudflare WAF) in front.
- Concurrent writes to the same key: last write wins.
