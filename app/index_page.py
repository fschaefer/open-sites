"""Server-rendered index page that lists all sites."""

from __future__ import annotations

from html import escape
from typing import Any

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>open-sites</title>
<style>
  :root {
    color-scheme: light dark;
    --bg: light-dark(#f6f7f9, #111317); --card: light-dark(#ffffff, #1a1d23);
    --text: light-dark(#16181d, #e9ebef); --muted: light-dark(#5d6470, #9aa1ad);
    --line: light-dark(#e2e5ea, #2a2e36); --accent: light-dark(#3a63d8, #7c9cff);
    --tag: light-dark(#eef1f6, #252932); --warn: light-dark(#b4540a, #f0a35c);
  }
  * { box-sizing: border-box; }
  body { margin: 0; background: var(--bg); color: var(--text);
         font: 15px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; }
  main { max-width: 1100px; margin: 0 auto; padding: 32px 16px 64px; }
  header { display: flex; flex-wrap: wrap; gap: 12px 24px; align-items: baseline;
           justify-content: space-between; margin-bottom: 20px; }
  h1 { font-size: 22px; margin: 0; letter-spacing: -0.01em; }
  h1 span { color: var(--muted); font-weight: 400; font-size: 15px; margin-left: 8px; }
  nav a { color: var(--muted); text-decoration: none; margin-left: 16px; font-size: 14px; }
  nav a:hover { color: var(--accent); }
  input[type=search] { width: 100%; padding: 10px 12px; border-radius: 8px; border: 1px solid var(--line);
                       background: var(--card); color: var(--text); font: inherit; margin-bottom: 20px; }
  .grid { display: grid; gap: 14px; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); }
  .card { display: flex; flex-direction: column; gap: 6px; padding: 16px; border-radius: 10px;
          background: var(--card); border: 1px solid var(--line); color: inherit; text-decoration: none;
          transition: border-color .15s, transform .15s; }
  .card:hover { border-color: var(--accent); transform: translateY(-1px); }
  .card h2 { font-size: 16px; margin: 0; }
  .card p { margin: 0; color: var(--muted); font-size: 14px; overflow-wrap: anywhere; }
  .meta { margin-top: auto; padding-top: 8px; display: flex; flex-wrap: wrap; gap: 6px; align-items: center;
          font-size: 12px; color: var(--muted); }
  .tag { background: var(--tag); padding: 1px 8px; border-radius: 99px; }
  .warn { color: var(--warn); }
  .shared { color: var(--accent); }
  .empty { padding: 48px 16px; text-align: center; color: var(--muted); border: 1px dashed var(--line);
           border-radius: 10px; }
  code { background: var(--tag); padding: 1px 6px; border-radius: 4px; font-size: 13px; }
</style>
</head>
<body>
<main>
  <header>
    <h1>open-sites<span>__COUNT__</span></h1>
    <nav><a href="/docs">API docs</a><a href="/openapi.json">OpenAPI</a><a href="/healthz">Status</a></nav>
  </header>
  __BODY__
</main>
<script>
  const fmt = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' });
  document.querySelectorAll('time[datetime]').forEach(t => {
    const d = new Date(t.dateTime);
    if (!isNaN(d)) t.textContent = fmt.format(d);
  });
  const q = document.getElementById('q');
  if (q) q.addEventListener('input', () => {
    const term = q.value.trim().toLowerCase();
    document.querySelectorAll('.card').forEach(c => {
      c.hidden = term && !c.dataset.search.includes(term);
    });
  });
</script>
</body>
</html>
"""

EMPTY = """<div class="empty">No sites yet. An agent creates one with
<code>POST /api/sites</code>, see the <a href="/docs">API docs</a>.</div>"""


def _card(site: dict[str, Any]) -> str:
    tags = "".join(f'<span class="tag">{escape(t)}</span>' for t in site["tags"])
    warn = "" if site["has_index"] else '<span class="warn">no index.html</span>'
    if site["shared"]:
        tags += '<span class="tag shared">shared publicly</span>'
    search = " ".join([site["title"], site["slug"], site["description"], *site["tags"]]).lower()
    desc = f"<p>{escape(site['description'])}</p>" if site["description"] else ""
    when = escape(site["updated_at"][:16].replace("T", " "))
    return (
        f'<a class="card" href="/s/{escape(site["slug"])}/" data-search="{escape(search)}">'
        f"<h2>{escape(site['title'])}</h2>{desc}"
        f'<div class="meta">{tags}{warn}<time datetime="{escape(site["updated_at"])}">'
        f"{when}</time></div></a>"
    )


def render_index(sites: list[dict[str, Any]], version: str) -> str:
    count = f"{len(sites)} Site" + ("" if len(sites) == 1 else "s") + f" · v{escape(version)}"
    if sites:
        body = (
            '<input id="q" type="search" placeholder="Search sites…" autocomplete="off">'
            f'<div class="grid">{"".join(_card(s) for s in sites)}</div>'
        )
    else:
        body = EMPTY
    return PAGE.replace("__COUNT__", count).replace("__BODY__", body)
