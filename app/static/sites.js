// open-sites runtime helper. Include with <script src="/_sites.js"></script>.
// Gives pages served at /s/<slug>/ or a share link /p/<token>/ a small JSON key-value store:
//   await sites.kv.set("messages", [...]);
//   const messages = (await sites.kv.get("messages")) ?? [];
// On share links, writes fail with HTTP 403 unless the share allows them (sites.shared tells you).
(() => {
  const match = location.pathname.match(/^\/(s|p)\/([^/]+)\//);
  const shared = match ? match[1] === "p" : false;
  const slug = match && !shared ? match[2] : null;
  const base = match ? `/${match[1]}/${match[2]}/_api/kv` : null;

  async function call(method, key, value) {
    if (!base) throw new Error("open-sites: page is not served under /s/<slug>/ or /p/<token>/");
    const init = { method };
    if (value !== undefined) {
      init.headers = { "content-type": "application/json" };
      init.body = JSON.stringify(value);
    }
    const url = key === undefined ? base : `${base}/${encodeURIComponent(key)}`;
    const res = await fetch(url, init);
    if (method === "GET" && key !== undefined && res.status === 404) return null;
    if (!res.ok) throw new Error(`open-sites kv ${method} ${key ?? ""}: HTTP ${res.status}`);
    return method === "GET" ? res.json() : undefined;
  }

  window.sites = {
    slug,
    shared,
    kv: {
      get: (key) => call("GET", key),
      set: (key, value) => call("PUT", key, value),
      delete: (key) => call("DELETE", key),
      keys: async () => (await call("GET")).keys,
    },
  };
})();
