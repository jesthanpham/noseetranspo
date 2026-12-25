// Share links (/r/7): the home page with a <head> that names that route, so link previews show it.
// The numbers mirror build() in site/index.html, so a preview matches what the page shows.

const MIN_RANK_ARR = 200;
const MAX_PARAM = 8;

let cached = null; // Map of route number to its stats; data only changes on deploy
export function resetPreviewCache() { cached = null; } // for tests

export function routeStats(routesJson) {
  const full = new Set();
  for (const r of Object.values(routesJson)) for (const d of r.days || []) if (d.complete) full.add(d.service_date);
  const first = [...full].sort().slice(-7)[0];

  const stats = new Map();
  for (const [num, r] of Object.entries(routesJson)) {
    let days = r.days || [];
    if (first) {
      const recent = days.filter((d) => d.service_date >= first);
      if (recent.length) days = recent;
    }
    const complete = days.filter((d) => d.complete);
    let arr = 0, late = 0, ot = 0;
    for (const d of complete.length ? complete : days) {
      arr += d.arrivals;
      late += d.arrivals * d.avg_min_late;
      ot += d.arrivals * d.pct_on_time;
    }
    stats.set(num, { num, name: plainName(num, r.name), arr, late: arr ? late / arr : 0, ot: arr ? ot / arr : 0, rank: 0, of: 0 });
  }

  const ranked = [...stats.values()].filter((s) => s.arr >= MIN_RANK_ARR).sort((a, b) => b.late - a.late);
  ranked.forEach((s, i) => { s.rank = i + 1; s.of = ranked.length; });
  return stats;
}

// "7 Carleton <> St-Laurent" becomes "Carleton to St-Laurent".
export function plainName(num, name) {
  const s = String(name);
  const rest = s.indexOf(num + " ") === 0 ? s.slice(num.length + 1) : s;
  return rest.split(" <> ").map((p) => p.split(" ~ ")[0]).join(" to ");
}

// The same clean-up the page does on its ?route=. Returns null for anything not worth looking up.
export function cleanParam(value) {
  if (!value || value.length > MAX_PARAM) return null;
  return value.trim().replace(/^0+(?=\d)/, "") || null;
}

export function findRoute(stats, k) { return stats.get(k.toUpperCase()) || stats.get(k) || null; }

export function previewText(s) {
  if (!s.rank) {
    return { title: `Route ${s.num} on NoSeeTranspo`, description: `${s.name}. Too few arrivals to rank yet.` };
  }
  let description = `${s.name}: ${s.late.toFixed(1)} min late on average, ${Math.round(s.ot * 100)}% on time.`;
  if (s.rank === 1) description += ` Worst of ${s.of} routes in Ottawa.`;
  else if (s.rank <= 10) description += ` #${s.rank} worst of ${s.of} routes in Ottawa.`;
  return { title: `Route ${s.num} runs ${s.late.toFixed(1)} min late | NoSeeTranspo`, description };
}

const ENTITIES = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" };
export function escapeHtml(s) { return String(s).replace(/[&<>"]/g, (c) => ENTITIES[c]); }

// Swaps the text of the head tags. A tag that is not there is left alone.
export function rewriteHead(html, { title, description, url }) {
  const meta = (page, attr, name, value) => page.replace(
    new RegExp(`(<meta\\s+${attr}="${name}"\\s+content=")[^"]*(")`, "i"),
    (_, start, end) => start + escapeHtml(value) + end,
  );
  let out = html.replace(/<title>[^<]*<\/title>/i, () => `<title>${escapeHtml(title)}</title>`);
  out = meta(out, "name", "description", description);
  out = meta(out, "property", "og:title", title);
  out = meta(out, "property", "og:description", description);
  return meta(out, "property", "og:url", url);
}

async function loadStats(env, url) {
  if (cached) return cached;
  const res = await env.ASSETS.fetch(new URL("/data/routes.json", url));
  if (!res.ok) throw new Error("routes.json " + res.status);
  cached = routeStats(await res.json());
  return cached;
}

// The route key in /r/<key> or /r/<key>/, cleaned up. Null if it is empty, too long or badly encoded.
function pathKey(pathname) {
  try {
    return cleanParam(decodeURIComponent(pathname.slice("/r/".length).replace(/\/$/, "")));
  } catch (e) {
    return null;
  }
}

function redirect(location) {
  return new Response(null, { status: 302, headers: { location, "cache-control": "no-store" } });
}

// The rewritten home page for a known route.
async function routePage(request, env, url, s) {
  // "/" rather than "/index.html", which the asset server redirects.
  const page = await env.ASSETS.fetch(new URL("/", url));
  if (page.status !== 200) throw new Error("home page " + page.status);
  const share = `${url.origin}/r/${encodeURIComponent(s.num)}`;
  const html = rewriteHead(await page.text(), { ...previewText(s), url: share });

  const headers = new Headers(page.headers);
  for (const h of ["etag", "last-modified", "content-length", "content-encoding"]) headers.delete(h);
  headers.set("content-type", "text/html; charset=utf-8");
  headers.set("cache-control", "public, max-age=300");
  headers.set("x-robots-tag", "noindex"); // one page per route would be near-duplicates in search
  return new Response(request.method === "HEAD" ? null : html, { status: 200, headers });
}

// /r/ paths are not files, so anything that goes wrong sends the visitor on to the static page.
export async function routeLink(request, env, url) {
  if (request.method !== "GET" && request.method !== "HEAD") return new Response(null, { status: 405, headers: { allow: "GET, HEAD" } });
  const k = pathKey(url.pathname);
  if (!k) return redirect("/");
  try {
    const s = findRoute(await loadStats(env, url), k);
    return s ? await routePage(request, env, url, s) : redirect("/");
  } catch (e) {
    console.error("route preview failed", e);
    return redirect("/?route=" + encodeURIComponent(k)); // the page can still open on the route
  }
}
