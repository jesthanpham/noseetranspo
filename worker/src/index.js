// NoSeeTranspo prototype API: votes and comments. Plain Worker, D1 (SQLite), no framework.
// Same-origin only: no CORS headers are sent, and a request whose Origin is not this site is refused.
import {
  MAX_REQUEST_BYTES, MESSAGES, COMMENT_LIMITS, VOTE_LIMIT, DUPLICATE_WINDOW_SEC,
  NEW_VOTERS_PER_DAY, ROUTE_VOTE_LIMIT, GLOBAL_COMMENTS_PER_HOUR, REPORT_LIMIT, REPORTS_TO_HIDE,
  isValidVoter, isKnownRoute, isValidRouteShape, checkBody, safeEqual, writeAllowed, ipBucket, hmacHex,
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
      (SELECT COUNT(*) FROM rate_events WHERE kind = 'vote' AND author_hash = ?1 AND created_at > ?6) < ?7
      AND (SELECT COUNT(*) FROM rate_events WHERE kind = 'vote' AND voter_hash = ?2 AND created_at > ?6) < ?7
      AND (SELECT COUNT(*) FROM rate_events WHERE kind = 'vote' AND scope = ?3 AND created_at > ?6) < ?8
      AND (EXISTS (SELECT 1 FROM voters WHERE voter_hash = ?2) OR (SELECT COUNT(*) FROM voters WHERE author_hash = ?1 AND created_at > ?9) < ?10)`,
      ah, vh, route, rid, t, hour, VOTE_LIMIT.max, ROUTE_VOTE_LIMIT.max, t - 86400, NEW_VOTERS_PER_DAY),
    p(`INSERT OR IGNORE INTO voters (voter_hash, author_hash, created_at) SELECT ?2, ?3, ?4 WHERE ${gate}`, rid, vh, ah, t),
    body.vote === 0
      ? p(`DELETE FROM votes WHERE route = ?2 AND voter = ?3 AND ${gate}`, rid, route, vh)
      : p(`INSERT INTO votes (route, voter, vote, updated_at) SELECT ?2, ?3, ?4, ?5 WHERE ${gate} ON CONFLICT(route, voter) DO UPDATE SET vote = excluded.vote, updated_at = excluded.updated_at`, rid, route, vh, body.vote, t),
    p(`SELECT ${gate} AS ok`, rid),
    p("SELECT COALESCE(SUM(vote = 1), 0) AS up, COALESCE(SUM(vote = -1), 0) AS down FROM votes WHERE route = ?1", route),
  ]);
  if (!check.results[0].ok) {
    const r = await p(`SELECT
      EXISTS (SELECT 1 FROM voters WHERE voter_hash = ?2) AS known,
      (SELECT COUNT(*) FROM voters WHERE author_hash = ?1 AND created_at > ?3) AS newv,
      (SELECT COUNT(*) FROM rate_events WHERE kind = 'vote' AND scope = ?4 AND created_at > ?5) AS routen`, ah, vh, t - 86400, route, hour).first();
    if (!r.known && r.newv >= NEW_VOTERS_PER_DAY) throw new ApiError(429, "rate_limited", MESSAGES.newVoters);
    if (r.routen >= ROUTE_VOTE_LIMIT.max) throw new ApiError(429, "rate_limited", MESSAGES.routeBusy);
    throw new ApiError(429, "rate_limited", MESSAGES.slowDownVotes);
  }
  return json({ route, up: tot.results[0].up, down: tot.results[0].down, mine: body.vote });
}

// ---- comments ----

async function getComments(env, url) {
  const p = url.searchParams, route = p.get("route");
  let limit = 20;
  if (p.has("limit")) { limit = Number(p.get("limit")); if (!Number.isInteger(limit) || limit < 1 || limit > 50) throw new ApiError(400, "bad_limit", "Ask for between 1 and 50 comments."); }
  let before = null;
  if (p.has("before")) { before = Number(p.get("before")); if (!Number.isInteger(before) || before < 1) throw new ApiError(400, "bad_before", "That page marker is not valid."); }
  if (route !== null && !isValidRouteShape(route)) throw new ApiError(400, "bad_route", "That route is not on our list.");
  const sql = "SELECT id, route, body, created_at FROM comments WHERE hidden = 0" + (route !== null ? " AND route = ?1" : " AND ?1 IS NULL") + (before !== null ? " AND id < ?2" : " AND ?2 IS NULL") + " ORDER BY id DESC LIMIT ?3";
  const rows = await env.DB.prepare(sql).bind(route, before, limit + 1).all();
  const list = rows.results.slice(0, limit).map(r => ({ id: r.id, route: r.route, body: r.body, created_at: r.created_at }));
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
  const t = now(), [short, long] = COMMENT_LIMITS;
  // One statement counts and inserts, so parallel requests cannot slip past the limits.
  const ins = await env.DB.prepare(`INSERT INTO comments (route, body, created_at, author_hash, voter_hash)
    SELECT ?1, ?2, ?3, ?4, ?5 WHERE
      (SELECT COUNT(*) FROM comments WHERE author_hash = ?4 AND created_at > ?6) < ?9
      AND (SELECT COUNT(*) FROM comments WHERE voter_hash = ?5 AND created_at > ?6) < ?9
      AND (SELECT COUNT(*) FROM comments WHERE author_hash = ?4 AND created_at > ?7) < ?10
      AND (SELECT COUNT(*) FROM comments WHERE voter_hash = ?5 AND created_at > ?7) < ?10
      AND (SELECT COUNT(*) FROM comments WHERE created_at > ?8) < ?11
      AND NOT EXISTS (SELECT 1 FROM comments WHERE author_hash = ?4 AND route = ?1 AND body = ?2 AND created_at > ?12)
    RETURNING id`).bind(body.route, chk.body, t, ah, vh, t - short.windowSec, t - long.windowSec, t - 3600, short.max, long.max, GLOBAL_COMMENTS_PER_HOUR, t - DUPLICATE_WINDOW_SEC).first();
  if (!ins) {
    const r = await env.DB.prepare(`SELECT
      EXISTS (SELECT 1 FROM comments WHERE author_hash = ?1 AND route = ?2 AND body = ?3 AND created_at > ?4) AS dup,
      (SELECT COUNT(*) FROM comments WHERE created_at > ?5) AS total`).bind(ah, body.route, chk.body, t - DUPLICATE_WINDOW_SEC, t - 3600).first();
    if (r.dup) throw new ApiError(409, "duplicate", MESSAGES.duplicate);
    if (r.total >= GLOBAL_COMMENTS_PER_HOUR) throw new ApiError(429, "busy", MESSAGES.busy);
    throw new ApiError(429, "rate_limited", MESSAGES.slowDown);
  }
  return json({ id: ins.id, route: body.route, body: chk.body, created_at: t }, 201);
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

async function deleteComment(request, env, id) {
  const auth = request.headers.get("authorization") || "";
  const m = /^Bearer (.+)$/.exec(auth);
  if (!env.ADMIN_TOKEN || !m || !(await safeEqual(m[1], env.ADMIN_TOKEN))) throw new ApiError(401, "unauthorized", "That admin token was not accepted.");
  if (!/^\d{1,12}$/.test(id)) throw new ApiError(404, "not_found", "No such comment.");
  const r = await env.DB.prepare("UPDATE comments SET hidden = 1 WHERE id = ?1").bind(Number(id)).run();
  if (!r.meta.changes) throw new ApiError(404, "not_found", "No such comment.");
  return json({ id: Number(id), hidden: true });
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
        if (m === "GET") return await getComments(env, url);
        if (m === "POST") return await postComment(request, env, url);
        throw new ApiError(405, "method", "That method is not allowed here.");
      }
      if ((seg = /^\/api\/comments\/([^/]+)\/report$/.exec(path))) {
        if (m !== "POST") throw new ApiError(405, "method", "That method is not allowed here.");
        return await reportComment(request, env, url, seg[1]);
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
