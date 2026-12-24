// NoSeeTranspo prototype API: votes, comments and a private visitor count. Plain Worker, D1 (SQLite), no framework.
// Same-origin only: no CORS headers are sent, and a request whose Origin is not this site is refused.
import {
  MAX_REQUEST_BYTES, MESSAGES, COMMENT_LIMITS, ROUTE_COMMENTS_MAX, VOTE_LIMIT, DUPLICATE_WINDOW_SEC,
  ROUTE_VOTE_LIMIT, GLOBAL_COMMENTS_PER_HOUR, REPORT_LIMIT, REPORTS_TO_HIDE, LIKE_LIMIT, TOP_COMMENTS_MAX,
  isValidVoter, isKnownRoute, isValidRouteShape, checkBody, safeEqual, writeAllowed, ipBucket, hmacHex,
  VISITS_PER_CONNECTION_PER_DAY, torontoDay, addDays,
} from "./guards.js";

let knownRoutes = null; // Set of route numbers, loaded once from data/routes.json

class ApiError extends Error {
  constructor(status, code, message) { super(message); this.status = status; this.code = code; }
}

function json(data, status = 200, extra = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", "x-content-type-options": "nosniff", ...extra },
  });
}
function fail(status, code, message, extra) { return json({ error: { code, message } }, status, extra); }

async function loadRoutes(env, url) {
  if (knownRoutes) return knownRoutes;
  const res = await env.ASSETS.fetch(new URL("/data/routes.json", url));
  if (!res.ok) throw new ApiError(503, "unavailable", "Route list is not available right now.");
  knownRoutes = new Set(Object.keys(await res.json()));
  return knownRoutes;
}

async function readJson(request) {
  const len = Number(request.headers.get("content-length") || 0);
  if (len > MAX_REQUEST_BYTES) throw new ApiError(413, "too_large", "That request is too big.");
  const text = await request.text();
  if (new TextEncoder().encode(text).length > MAX_REQUEST_BYTES) throw new ApiError(413, "too_large", "That request is too big.");
  try {
    const v = JSON.parse(text || "null");
    if (!v || typeof v !== "object" || Array.isArray(v)) throw 0;
    return v;
  } catch (e) { throw new ApiError(400, "bad_json", "That request could not be read."); }
}

function authorHash(request, env, url) {
  if (!env.HASH_SALT) throw new ApiError(500, "not_configured", "The server is not set up yet.");
  let ip = request.headers.get("CF-Connecting-IP");
  if (!ip) {
    // No client IP: only allowed when running locally on purpose, otherwise everyone would share one bucket.
    if (env.LOCAL_DEV === "1" && LOCAL_HOSTS.includes(url.hostname)) ip = "local-dev";
    else throw new ApiError(503, "unavailable", "This is not available right now.");
  }
  return hmacHex(env.HASH_SALT, "ip:" + ipBucket(ip));
}
function voterHash(env, voter) { return hmacHex(env.HASH_SALT, "voter:" + voter); }

const LOCAL_HOSTS = ["localhost", "127.0.0.1", "[::1]"];
const now = () => Math.floor(Date.now() / 1000);

// ---- users: the running total ----

// Marks the first time a browser did something (column is visited_at, voted_at or commented_at), adding its row
// if it is new. Runs only when `cond` holds, so it goes in the same batch as the write it depends on.
// Binds ?1 voter hash, ?2 connection hash, ?3 now; `cond` uses ?4 and up. Nothing ever clears a row or a time.
function markUser(db, column, cond, vh, ah, t, ...a) {
  return db.prepare(`INSERT INTO users (voter_hash, author_hash, first_seen, ${column}) SELECT ?1, ?2, ?3, ?3 WHERE ${cond}
    ON CONFLICT(voter_hash) DO UPDATE SET ${column} = excluded.${column} WHERE users.${column} IS NULL`).bind(vh, ah, t, ...a);
}

// ---- votes ----

async function getVotes(env, url) {
  const rows = await env.DB.prepare("SELECT route, SUM(vote = 1) AS up, SUM(vote = -1) AS down FROM votes GROUP BY route").all();
  const routes = {};
  for (const r of rows.results) routes[r.route] = { up: r.up, down: r.down };
  const out = { routes };
  const voter = url.searchParams.get("voter");
  if (voter !== null) {
    if (!isValidVoter(voter)) throw new ApiError(400, "bad_voter", "Something is off with your browser's vote ID. Reload the page.");
    const mine = {};
    if (!env.HASH_SALT) throw new ApiError(500, "not_configured", "The server is not set up yet.");
    const mr = await env.DB.prepare("SELECT route, vote FROM votes WHERE voter = ?1").bind(await voterHash(env, voter)).all();
    for (const r of mr.results) mine[r.route] = r.vote;
    out.mine = mine;
  }
  return json(out);
}

async function putVote(request, env, url, route) {
  const known = await loadRoutes(env, url);
  if (!isKnownRoute(route, known)) throw new ApiError(404, "unknown_route", "That route is not on our list.");
  const body = await readJson(request);
  if (!isValidVoter(body.voter)) throw new ApiError(400, "bad_voter", "Something is off with your browser's vote ID. Reload the page.");
  if (body.vote !== 1 && body.vote !== -1 && body.vote !== 0) throw new ApiError(400, "bad_vote", "A vote is a like, a dislike, or nothing.");
  const ah = await authorHash(request, env, url), vh = await voterHash(env, body.voter);
  const t = now(), rid = crypto.randomUUID(), hour = t - VOTE_LIMIT.windowSec;
  const gate = "EXISTS (SELECT 1 FROM rate_events WHERE rid = ?1)"; // the gate row of this request is there only if it passed
  const db = env.DB, p = (sql, ...a) => db.prepare(sql).bind(...a);
  const [, , , , check, tot] = await db.batch([
    p("DELETE FROM rate_events WHERE created_at < ?1", t - 2 * 86400),
    p(`INSERT INTO rate_events (kind, author_hash, voter_hash, scope, rid, created_at) SELECT 'vote', ?1, ?2, ?3, ?4, ?5 WHERE
      (SELECT COUNT(*) FROM rate_events WHERE kind = 'vote' AND voter_hash = ?2 AND created_at > ?6) < ?7
      AND (SELECT COUNT(*) FROM rate_events WHERE kind = 'vote' AND scope = ?3 AND created_at > ?6) < ?8`,
      ah, vh, route, rid, t, hour, VOTE_LIMIT.max, ROUTE_VOTE_LIMIT.max),
    p(`INSERT OR IGNORE INTO voters (voter_hash, author_hash, created_at) SELECT ?2, ?3, ?4 WHERE ${gate}`, rid, vh, ah, t),
    body.vote === 0
      ? p(`DELETE FROM votes WHERE route = ?2 AND voter = ?3 AND ${gate}`, rid, route, vh)
      : p(`INSERT INTO votes (route, voter, vote, updated_at) SELECT ?2, ?3, ?4, ?5 WHERE ${gate} ON CONFLICT(route, voter) DO UPDATE SET vote = excluded.vote, updated_at = excluded.updated_at`, rid, route, vh, body.vote, t),
    p(`SELECT ${gate} AS ok`, rid),
    p("SELECT COALESCE(SUM(vote = 1), 0) AS up, COALESCE(SUM(vote = -1), 0) AS down FROM votes WHERE route = ?1", route),
    // Removing a vote (0) does not make someone a voter.
    ...(body.vote === 0 ? [] : [markUser(db, "voted_at", "EXISTS (SELECT 1 FROM rate_events WHERE rid = ?4)", vh, ah, t, rid)]),
  ]);
  if (!check.results[0].ok) {
    const r = await p(`SELECT (SELECT COUNT(*) FROM rate_events WHERE kind = 'vote' AND scope = ?1 AND created_at > ?2) AS routen`, route, hour).first();
    if (r.routen >= ROUTE_VOTE_LIMIT.max) throw new ApiError(429, "rate_limited", MESSAGES.routeBusy);
    throw new ApiError(429, "rate_limited", MESSAGES.slowDownVotes);
  }
  return json({ route, up: tot.results[0].up, down: tot.results[0].down, mine: body.vote });
}

// ---- comments ----

// sort=top lists the most liked comments. Site-wide it only lists comments with at least one like;
// for one route it falls back to the newest, so a route with comments always has one to show.
async function getComments(request, env, url) {
  const p = url.searchParams, route = p.get("route"), top = p.get("sort") === "top";
  if (p.has("sort") && !top && p.get("sort") !== "new") throw new ApiError(400, "bad_sort", "Sort is new or top.");
  let limit = top ? 5 : 20;
  const maxLimit = top ? TOP_COMMENTS_MAX : 50;
  if (p.has("limit")) { limit = Number(p.get("limit")); if (!Number.isInteger(limit) || limit < 1 || limit > maxLimit) throw new ApiError(400, "bad_limit", `Ask for between 1 and ${maxLimit} comments.`); }
  let before = null;
  if (p.has("before")) { before = Number(p.get("before")); if (top || !Number.isInteger(before) || before < 1) throw new ApiError(400, "bad_before", "That page marker is not valid."); }
  if (route !== null && !isValidRouteShape(route)) throw new ApiError(400, "bad_route", "That route is not on our list.");
  // voter=ID lists only that browser's own comments (the id is matched by its hash, like votes).
  let vh = null;
  if (p.has("voter")) {
    if (!isValidVoter(p.get("voter"))) throw new ApiError(400, "bad_voter", "Something is off with your browser's vote ID. Reload the page.");
    if (!env.HASH_SALT) throw new ApiError(500, "not_configured", "The server is not set up yet.");
    vh = await voterHash(env, p.get("voter"));
  }
  // me=ID marks which comments that browser has liked.
  let me = null;
  if (p.has("me")) {
    if (!isValidVoter(p.get("me"))) throw new ApiError(400, "bad_voter", "Something is off with your browser's vote ID. Reload the page.");
    if (!env.HASH_SALT) throw new ApiError(500, "not_configured", "The server is not set up yet.");
    me = await voterHash(env, p.get("me"));
  }
  const inner = `SELECT c.id, c.route, c.body, c.created_at,
      (SELECT COUNT(*) FROM comment_likes l WHERE l.comment_id = c.id) AS likes,
      EXISTS (SELECT 1 FROM comment_likes l WHERE l.comment_id = c.id AND l.voter_hash = ?4) AS liked
    FROM comments c WHERE c.hidden = 0` + (route !== null ? " AND c.route = ?1" : " AND ?1 IS NULL") + (before !== null ? " AND c.id < ?2" : " AND ?2 IS NULL") + (vh !== null ? " AND c.voter_hash = ?5" : " AND ?5 IS NULL");
  const sql = top ? `SELECT * FROM (${inner}) ${route === null ? "WHERE likes > 0" : ""} ORDER BY likes DESC, id DESC LIMIT ?3` : inner + " ORDER BY c.id DESC LIMIT ?3";
  const rows = await env.DB.prepare(sql).bind(route, before, limit + 1, me, vh).all();
  const list = rows.results.slice(0, limit).map(r => ({ id: r.id, route: r.route, body: r.body, created_at: r.created_at, likes: r.likes, liked: !!r.liked }));
  return json({ comments: list, more: rows.results.length > limit, now: now() });
}

async function postComment(request, env, url) {
  const body = await readJson(request);
  const known = await loadRoutes(env, url);
  if (!isKnownRoute(body.route, known)) throw new ApiError(400, "unknown_route", "That route is not on our list.");
  if (!isValidVoter(body.voter)) throw new ApiError(400, "bad_voter", "Something is off with your browser's vote ID. Reload the page.");
  const chk = checkBody(body.body);
  if (!chk.ok) throw new ApiError(422, chk.code, chk.message);
  const ah = await authorHash(request, env, url), vh = await voterHash(env, body.voter);
  const t = now(), [long] = COMMENT_LIMITS;
  // One statement counts and inserts, so parallel requests cannot slip past the limits.
  const insert = env.DB.prepare(`INSERT INTO comments (route, body, created_at, author_hash, voter_hash)
    SELECT ?1, ?2, ?3, ?4, ?5 WHERE
      (SELECT COUNT(*) FROM comments WHERE voter_hash = ?5 AND created_at > ?7) < ?10
      AND (SELECT COUNT(*) FROM comments WHERE created_at > ?8) < ?11
      AND (SELECT COUNT(*) FROM comments WHERE voter_hash = ?5 AND route = ?1 AND hidden = 0) < ?13
      AND NOT EXISTS (SELECT 1 FROM comments WHERE voter_hash = ?5 AND route = ?1 AND body = ?2 AND created_at > ?12)
    RETURNING id`).bind(body.route, chk.body, t, ah, vh, null, t - long.windowSec, t - 3600, null, long.max, GLOBAL_COMMENTS_PER_HOUR, t - DUPLICATE_WINDOW_SEC, ROUTE_COMMENTS_MAX);
  // Same batch: the user is marked only if this browser's comment is really there.
  const [added] = await env.DB.batch([
    insert,
    markUser(env.DB, "commented_at", "EXISTS (SELECT 1 FROM comments WHERE voter_hash = ?1 AND route = ?4 AND body = ?5 AND created_at = ?3)", vh, ah, t, body.route, chk.body),
  ]);
  const ins = added.results[0];
  if (!ins) {
    const r = await env.DB.prepare(`SELECT
      EXISTS (SELECT 1 FROM comments WHERE voter_hash = ?1 AND route = ?2 AND body = ?3 AND created_at > ?4) AS dup,
      (SELECT COUNT(*) FROM comments WHERE created_at > ?5) AS total,
      (SELECT COUNT(*) FROM comments WHERE voter_hash = ?1 AND route = ?2 AND hidden = 0) AS on_route`)
      .bind(vh, body.route, chk.body, t - DUPLICATE_WINDOW_SEC, t - 3600).first();
    if (r.dup) throw new ApiError(409, "duplicate", MESSAGES.duplicate);
    if (r.total >= GLOBAL_COMMENTS_PER_HOUR) throw new ApiError(429, "busy", MESSAGES.busy);
    if (r.on_route >= ROUTE_COMMENTS_MAX) throw new ApiError(429, "route_limit", MESSAGES.routeLimit);
    throw new ApiError(429, "rate_limited", MESSAGES.slowDown);
  }
  return json({ id: ins.id, route: body.route, body: chk.body, created_at: t, likes: 0, liked: false }, 201);
}

async function reportComment(request, env, url, id) {
  if (!/^\d{1,12}$/.test(id)) throw new ApiError(404, "not_found", "No such comment.");
  const cid = Number(id), ah = await authorHash(request, env, url), t = now(), db = env.DB;
  const [ins, upd, st] = await db.batch([
    db.prepare(`INSERT OR IGNORE INTO reports (comment_id, author_hash, created_at) SELECT ?1, ?2, ?3 WHERE
      EXISTS (SELECT 1 FROM comments WHERE id = ?1 AND hidden = 0)
      AND (SELECT COUNT(*) FROM reports WHERE author_hash = ?2 AND created_at > ?4) < ?5`).bind(cid, ah, t, t - REPORT_LIMIT.windowSec, REPORT_LIMIT.max),
    db.prepare("UPDATE comments SET hidden = 2 WHERE id = ?1 AND hidden = 0 AND (SELECT COUNT(*) FROM reports WHERE comment_id = ?1) >= ?2").bind(cid, REPORTS_TO_HIDE),
    db.prepare("SELECT (SELECT hidden FROM comments WHERE id = ?1) AS hidden, EXISTS (SELECT 1 FROM reports WHERE comment_id = ?1 AND author_hash = ?2) AS mine").bind(cid, ah),
  ]);
  const { hidden, mine } = st.results[0];
  const tipped = upd.meta.changes > 0;
  if (hidden === null || (hidden !== 0 && !tipped)) throw new ApiError(404, "not_found", "No such comment.");
  if (!mine) throw new ApiError(429, "rate_limited", MESSAGES.slowDownReports);
  return json({ id: cid, reported: true, hidden: tipped });
}

// Like or unlike a comment. One like per comment per browser; changes are rate limited per browser.
async function likeComment(request, env, url, id) {
  if (!/^\d{1,12}$/.test(id)) throw new ApiError(404, "not_found", "No such comment.");
  const body = await readJson(request);
  if (typeof body.like !== "boolean") throw new ApiError(400, "bad_like", "A like is true or false.");
  if (!isValidVoter(body.voter)) throw new ApiError(400, "bad_voter", "Something is off with your browser's vote ID. Reload the page.");
  const cid = Number(id), ah = await authorHash(request, env, url), vh = await voterHash(env, body.voter), t = now(), rid = crypto.randomUUID();
  const gate = "EXISTS (SELECT 1 FROM rate_events WHERE rid = ?1)";
  const db = env.DB, p = (sql, ...a) => db.prepare(sql).bind(...a);
  const [, , check] = await db.batch([
    p(`INSERT INTO rate_events (kind, author_hash, voter_hash, scope, rid, created_at) SELECT 'like', ?1, ?8, ?2, ?3, ?4 WHERE
      EXISTS (SELECT 1 FROM comments WHERE id = ?5 AND hidden = 0)
      AND (SELECT COUNT(*) FROM rate_events WHERE kind = 'like' AND voter_hash = ?8 AND created_at > ?6) < ?7`,
      ah, String(cid), rid, t, cid, t - LIKE_LIMIT.windowSec, LIKE_LIMIT.max, vh),
    body.like
      ? p(`INSERT OR IGNORE INTO comment_likes (comment_id, voter_hash, author_hash, created_at) SELECT ?2, ?3, ?5, ?4 WHERE ${gate}`, rid, cid, vh, t, ah)
      : p(`DELETE FROM comment_likes WHERE comment_id = ?2 AND voter_hash = ?3 AND ${gate}`, rid, cid, vh),
    p(`SELECT ${gate} AS ok,
      EXISTS (SELECT 1 FROM comments WHERE id = ?2 AND hidden = 0) AS found,
      (SELECT COUNT(*) FROM comment_likes WHERE comment_id = ?2) AS likes,
      EXISTS (SELECT 1 FROM comment_likes WHERE comment_id = ?2 AND voter_hash = ?3) AS liked`, rid, cid, vh),
  ]);
  const r = check.results[0];
  if (!r.found) throw new ApiError(404, "not_found", "No such comment.");
  if (!r.ok) throw new ApiError(429, "rate_limited", MESSAGES.slowDownLikes);
  return json({ id: cid, likes: r.likes, liked: !!r.liked });
}

// The browser that wrote a comment can remove it for good (its likes and reports go with it).
async function deleteOwnComment(request, env, id) {
  const body = await readJson(request);
  if (!isValidVoter(body.voter)) throw new ApiError(400, "bad_voter", "Something is off with your browser's vote ID. Reload the page.");
  if (!/^\d{1,12}$/.test(id)) throw new ApiError(404, "not_found", "No such comment.");
  const cid = Number(id), vh = await voterHash(env, body.voter), db = env.DB;
  const mine = "EXISTS (SELECT 1 FROM comments WHERE id = ?1 AND voter_hash = ?2)";
  const [, , del] = await db.batch([
    db.prepare(`DELETE FROM comment_likes WHERE comment_id = ?1 AND ${mine}`).bind(cid, vh),
    db.prepare(`DELETE FROM reports WHERE comment_id = ?1 AND ${mine}`).bind(cid, vh),
    db.prepare("DELETE FROM comments WHERE id = ?1 AND voter_hash = ?2").bind(cid, vh),
  ]);
  if (!del.meta.changes) throw new ApiError(404, "not_found", "No such comment.");
  return json({ id: cid, deleted: true });
}

async function requireAdmin(request, env) {
  const m = /^Bearer (.+)$/.exec(request.headers.get("authorization") || "");
  if (!env.ADMIN_TOKEN || !m || !(await safeEqual(m[1], env.ADMIN_TOKEN))) throw new ApiError(401, "unauthorized", "That admin token was not accepted.");
}

async function deleteComment(request, env, id) {
  if (!request.headers.get("authorization")) return deleteOwnComment(request, env, id);
  await requireAdmin(request, env);
  if (!/^\d{1,12}$/.test(id)) throw new ApiError(404, "not_found", "No such comment.");
  const r = await env.DB.prepare("UPDATE comments SET hidden = 1 WHERE id = ?1").bind(Number(id)).run();
  if (!r.meta.changes) throw new ApiError(404, "not_found", "No such comment.");
  return json({ id: Number(id), hidden: true });
}

// ---- visits ----

// One row per browser per day; loading the page again the same day changes nothing.
async function postVisit(request, env, url) {
  const body = await readJson(request);
  if (!isValidVoter(body.voter)) throw new ApiError(400, "bad_voter", "Something is off with your browser's vote ID. Reload the page.");
  const ah = await authorHash(request, env, url), vh = await voterHash(env, body.voter);
  const day = torontoDay(new Date());
  // One statement counts and inserts, so parallel requests cannot slip past the cap. The user is then marked
  // only if today's visit row exists (new or from earlier), so a refused visit adds no user. A batch is one
  // transaction, so another request cannot land between the two.
  await env.DB.batch([
    env.DB.prepare(`INSERT OR IGNORE INTO visits (day, voter_hash, author_hash)
      SELECT ?1, ?2, ?3 WHERE (SELECT COUNT(*) FROM visits WHERE day = ?1 AND author_hash = ?3) < ?4`)
      .bind(day, vh, ah, VISITS_PER_CONNECTION_PER_DAY),
    markUser(env.DB, "visited_at", "EXISTS (SELECT 1 FROM visits WHERE day = ?4 AND voter_hash = ?1)", vh, ah, now(), day),
  ]);
  return new Response(null, { status: 204, headers: { "cache-control": "no-store" } });
}

// Admin only. Each total counts a browser once, however many days it came in that window.
// `users` is the running total from the users table; the rest comes from visits.
async function getStats(request, env) {
  await requireAdmin(request, env);
  const today = torontoDay(new Date()), week = addDays(today, -6), month = addDays(today, -29);
  const count = (from) => env.DB.prepare("SELECT COUNT(DISTINCT voter_hash) AS n FROM visits WHERE day >= ?1").bind(from);
  const [d1, d7, d30, all, days, users] = await env.DB.batch([
    count(today), count(week), count(month), count(""),
    env.DB.prepare("SELECT day, COUNT(*) AS visitors FROM visits WHERE day >= ?1 GROUP BY day ORDER BY day DESC").bind(month),
    env.DB.prepare(`SELECT COUNT(*) AS total, COUNT(visited_at) AS visited, COUNT(voted_at) AS voted, COUNT(commented_at) AS commented,
      COALESCE(SUM(visited_at IS NOT NULL AND voted_at IS NULL AND commented_at IS NULL), 0) AS only_visited,
      COALESCE(SUM(voted_at IS NOT NULL OR commented_at IS NOT NULL), 0) AS voted_or_commented,
      COUNT(DISTINCT author_hash) AS connections FROM users`),
  ]);
  return json({ today: d1.results[0].n, last7: d7.results[0].n, last30: d30.results[0].n, all_time: all.results[0].n, days: days.results, users: users.results[0] });
}

// ---- routing ----

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (!url.pathname.startsWith("/api/")) return env.ASSETS.fetch(request);
    try {
      const m = request.method;
      if (!writeAllowed({ method: m, secFetchSite: request.headers.get("sec-fetch-site"), origin: request.headers.get("origin"), selfOrigin: url.origin })) throw new ApiError(403, "forbidden", "This API only answers its own site.");
      const path = url.pathname.replace(/\/+$/, "");
      let seg;
      if (path === "/api/visit") {
        if (m !== "POST") throw new ApiError(405, "method", "That method is not allowed here.");
        return await postVisit(request, env, url);
      }
      if (path === "/api/stats") {
        if (m !== "GET") throw new ApiError(405, "method", "That method is not allowed here.");
        return await getStats(request, env);
      }
      if (path === "/api/votes") {
        if (m !== "GET") throw new ApiError(405, "method", "That method is not allowed here.");
        return await getVotes(env, url);
      }
      if ((seg = /^\/api\/votes\/([^/]+)$/.exec(path))) {
        if (m !== "PUT") throw new ApiError(405, "method", "That method is not allowed here.");
        let route;
        try { route = decodeURIComponent(seg[1]); } catch (e) { throw new ApiError(404, "unknown_route", "That route is not on our list."); }
        return await putVote(request, env, url, route);
      }
      if (path === "/api/comments") {
        if (m === "GET") return await getComments(request, env, url);
        if (m === "POST") return await postComment(request, env, url);
        throw new ApiError(405, "method", "That method is not allowed here.");
      }
      if ((seg = /^\/api\/comments\/([^/]+)\/report$/.exec(path))) {
        if (m !== "POST") throw new ApiError(405, "method", "That method is not allowed here.");
        return await reportComment(request, env, url, seg[1]);
      }
      if ((seg = /^\/api\/comments\/([^/]+)\/like$/.exec(path))) {
        if (m !== "PUT") throw new ApiError(405, "method", "That method is not allowed here.");
        return await likeComment(request, env, url, seg[1]);
      }
      if ((seg = /^\/api\/comments\/([^/]+)$/.exec(path))) {
        if (m !== "DELETE") throw new ApiError(405, "method", "That method is not allowed here.");
        return await deleteComment(request, env, seg[1]);
      }
      throw new ApiError(404, "not_found", "Nothing here.");
    } catch (e) {
      if (e instanceof ApiError) return fail(e.status, e.code, e.message, e.status === 405 ? { allow: "GET, POST, PUT, DELETE" } : {});
      console.error(e && e.message);
      return fail(500, "server_error", "Something broke on our side. Try again in a minute.");
    }
  },
};
