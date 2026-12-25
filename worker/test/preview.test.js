import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import worker from "../src/index.js";
import { resetPreviewCache, routeStats, rewriteHead } from "../src/preview.js";

const HTML = `<!doctype html><html><head>
<title>NoSeeTranspo: how late Ottawa's buses run</title>
<meta name="description" content="How late Ottawa's buses actually run, measured every minute from open data.">
<link rel="canonical" href="https://noseetranspo.benzpham.com/">
<meta property="og:url" content="https://noseetranspo.benzpham.com/">
<meta property="og:title" content="NoSeeTranspo: how late Ottawa's buses run">
<meta property="og:description" content="How late Ottawa's buses actually run, measured every minute from open data.">
</head><body>hi</body></html>`;

const day = (late, o = {}) => ({ service_date: "2026-12-20", arrivals: 1000, avg_min_late: late, pct_on_time: 0.426, complete: true, ...o });
const route = (name, ...days) => ({ name, days, hours: [] });

// Twelve ranked routes: "1" is the worst, "12" the best. Plus one with too few arrivals.
function fixture() {
  const data = {};
  for (let i = 1; i <= 12; i++) data[i] = route(`${i} Start <> End`, day(13 - i + 0.24));
  data["7"].name = "7 Carleton <> St-Laurent ~ Saint-Laurent";
  data.E1 = route("E1 Few <> Riders", day(30, { arrivals: 199 }));
  return data;
}

function setup(data = fixture(), assets) {
  resetPreviewCache();
  const ASSETS = assets || {
    fetch: async (input) => {
      const { pathname } = new URL(input.url || input);
      if (pathname === "/") return new Response(HTML, { headers: { "content-type": "text/html", etag: '"abc"', "content-length": String(HTML.length) } });
      if (pathname === "/data/routes.json") return new Response(JSON.stringify(data));
      return new Response("not found", { status: 404 });
    },
  };
  return async (path, method = "GET") => {
    const res = await worker.fetch(new Request("https://noseetranspo.benzpham.com" + path, { method }), { ASSETS });
    return { res, text: await res.text() };
  };
}

const title = (html) => html.match(/<title>(.*)<\/title>/)[1];
const meta = (html, name) => html.match(new RegExp(`="${name}" content="([^"]*)"`))[1];

test("a ranked route gets its own title and description", async () => {
  const get = setup();
  const { res, text } = await get("/r/7");
  assert.equal(res.status, 200);
  assert.equal(title(text), "Route 7 runs 6.2 min late | NoSeeTranspo");
  assert.equal(meta(text, "og:title"), "Route 7 runs 6.2 min late | NoSeeTranspo");
  const d = "Carleton to St-Laurent: 6.2 min late on average, 43% on time. #7 worst of 12 routes in Ottawa.";
  assert.equal(meta(text, "description"), d);
  assert.equal(meta(text, "og:description"), d);
  assert.equal(meta(text, "og:url"), "https://noseetranspo.benzpham.com/r/7");
  assert.ok(text.includes('<link rel="canonical" href="https://noseetranspo.benzpham.com/">'));
  assert.equal(res.headers.get("content-type"), "text/html; charset=utf-8");
  assert.equal(res.headers.get("cache-control"), "public, max-age=300");
  assert.equal(res.headers.get("etag"), null);
  assert.equal(res.headers.get("content-length"), null);
  assert.equal(res.headers.get("x-robots-tag"), "noindex");
});

test("a trailing slash and an encoded key work", async () => {
  const get = setup();
  for (const path of ["/r/7/", "/r/%37", "/r/%20007"]) assert.match(title((await get(path)).text), /^Route 7 runs/, path);
});

test("the rank sentence depends on the rank", async () => {
  const get = setup();
  const d = async (n) => meta((await get("/r/" + n)).text, "description");
  assert.match(await d(1), /on time\. Worst of 12 routes in Ottawa\.$/);
  assert.match(await d(2), / #2 worst of 12 routes in Ottawa\.$/);
  assert.match(await d(10), / #10 worst of 12 routes in Ottawa\.$/);
  assert.match(await d(11), /on time\.$/);
});

test("too few arrivals to rank; lowercase and leading zeros are accepted", async () => {
  const get = setup();
  const { text } = await get("/r/e1");
  assert.equal(title(text), "Route E1 on NoSeeTranspo");
  assert.equal(meta(text, "description"), "Few to Riders. Too few arrivals to rank yet.");
  assert.equal(meta((await get("/r/007")).text, "og:url"), "https://noseetranspo.benzpham.com/r/7");
});

test("only the last 7 full days count, and a part day is left out", () => {
  const days = [day(100, { service_date: "2026-12-01" })];
  for (let i = 10; i <= 16; i++) days.push(day(2, { service_date: `2026-12-${i}` }));
  days.push(day(50, { service_date: "2026-12-17", complete: false }));
  const stats = routeStats({ 1: route("1 A <> B", ...days), 2: route("2 C <> D", day(9, { service_date: "2026-12-02" })) });
  assert.equal(stats.get("1").late, 2);
  assert.equal(stats.get("1").arr, 7000);
  assert.equal(stats.get("2").late, 9); // nothing in the window, so its old days are kept
});

test("the home page goes straight to the assets, even with ?route=7", async () => {
  const get = setup();
  for (const path of ["/", "/?route=7"]) {
    const { res, text } = await get(path);
    assert.equal(text, HTML, path);
    assert.equal(res.headers.get("etag"), '"abc"', path);
    assert.equal(res.headers.get("x-robots-tag"), null, path);
  }
});

const redirects = (res, to, path) => {
  assert.equal(res.status, 302, path);
  assert.equal(res.headers.get("location"), to, path);
  assert.equal(res.headers.get("cache-control"), "no-store", path);
};

test("an unknown or bad route redirects home", async () => {
  const get = setup();
  for (const path of ["/r/999", "/r/", "/r//", "/r/constructor", "/r/__proto__", "/r/000000007", "/r/%", "/r/7/x"]) {
    redirects((await get(path)).res, "/", path);
  }
});

test("only GET and HEAD are allowed", async () => {
  const { res } = await setup()("/r/7", "POST");
  assert.equal(res.status, 405);
  assert.equal(res.headers.get("allow"), "GET, HEAD");
});

test("HEAD has the new headers and no body", async () => {
  const { res, text } = await setup()("/r/7", "HEAD");
  assert.equal(res.headers.get("cache-control"), "public, max-age=300");
  assert.equal(text, "");
});

test("a hostile route name is escaped", async () => {
  const data = { 7: route('7 "><script>alert(1)</script> <> $& Co', day(3)) };
  const { text } = await setup(data)("/r/7");
  assert.ok(!text.includes("<script>"));
  assert.equal(meta(text, "description"), "&quot;&gt;&lt;script&gt;alert(1)&lt;/script&gt; to $&amp; Co: 3.0 min late on average, 43% on time. Worst of 1 routes in Ottawa.");
});

test("a missing tag is skipped", () => {
  assert.equal(rewriteHead("<title>x</title>", { title: "a & b", description: "d", url: "u" }), "<title>a &amp; b</title>");
});

test("missing or broken files redirect to the page with the route", async (t) => {
  t.mock.method(console, "error", () => {}); // the fallback logs the reason
  const broken = [() => new Response("no", { status: 404 }), () => new Response("not json"), () => { throw new Error("boom"); }];
  const isHome = (input) => new URL(input.url || input).pathname === "/";
  for (const bad of broken) {
    const get = setup(null, { fetch: async (input) => isHome(input) ? new Response(HTML) : bad() });
    redirects((await get("/r/007")).res, "/?route=7");
  }
  for (const bad of [broken[0], broken[2]]) { // the data is fine but the page is not
    const get = setup(null, { fetch: async (input) => isHome(input) ? bad() : new Response(JSON.stringify(fixture())) });
    redirects((await get("/r/7")).res, "/?route=7");
  }
});

test("/api still answers, without touching the page", async () => {
  const get = setup();
  const { res, text } = await get("/api/nothing");
  assert.equal(res.headers.get("content-type"), "application/json; charset=utf-8");
  assert.ok(JSON.parse(text).error);
});

test("the real home page has every tag we rewrite", () => {
  const html = readFileSync(new URL("../../site/index.html", import.meta.url), "utf8");
  const out = rewriteHead(html, { title: "T1", description: "D1", url: "U1" });
  for (const s of ["<title>T1</title>", 'name="description" content="D1"', 'property="og:title" content="T1"', 'property="og:description" content="D1"', 'property="og:url" content="U1"']) assert.ok(out.includes(s), s);
});
