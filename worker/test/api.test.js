import test from "node:test";
import assert from "node:assert/strict";
import worker from "../src/index.js";
import { hmacHex } from "../src/guards.js";
import { createD1 } from "./d1-shim.js";

function setup(extra = {}) {
  const DB = createD1();
  const env = { DB, HASH_SALT: "test-salt", ADMIN_TOKEN: "test-admin", LOCAL_DEV: "1", ASSETS: { fetch: async () => new Response(JSON.stringify({ "7": {}, "95": {}, "10": {} })) }, ...extra };
  const call = async (method, path, { ip = "203.0.113.1", body, headers = {}, same = true, host = "http://localhost:8787" } = {}) => {
    const h = { ...(same ? { "sec-fetch-site": "same-origin" } : {}), ...headers };
    if (ip) h["cf-connecting-ip"] = ip;
    const init = { method, headers: h };
    if (body !== undefined) { init.body = typeof body === "string" ? body : JSON.stringify(body); h["content-type"] = "application/json"; }
    const res = await worker.fetch(new Request(host + path, init), env);
    return { status: res.status, json: await res.json(), res };
  };
  const q = (sql, ...a) => DB.raw.prepare(sql).all(...a);
  return { env, DB, call, q };
}
const voter = (n) => "voter-number-" + String(n).padStart(6, "0");
const postComment = (call, o = {}) => call("POST", "/api/comments", { ...o, body: { route: "7", voter: voter(1), body: "Always late at five", ...(o.body || {}) } });
const putVote = (call, route, v, o = {}) => call("PUT", "/api/votes/" + route, { ...o, body: { voter: o.voter || voter(1), vote: v } });

// ---- client IP ----
test("missing CF-Connecting-IP falls back only for local dev on localhost", async () => {
  const a = setup();
  assert.equal((await postComment(a.call, { ip: null })).status, 201);
  const b = setup({ LOCAL_DEV: undefined });
  const r = await postComment(b.call, { ip: null });
  assert.equal(r.status, 503);
  assert.equal(r.json.error.code, "unavailable");
  const c = setup();
  assert.equal((await postComment(c.call, { ip: null, host: "http://site.test:8787" })).status, 503);
  assert.equal((await c.call("PUT", "/api/votes/7", { ip: null, host: "http://127.0.0.1:8787", body: { voter: voter(1), vote: 1 } })).status, 200);
});

test("IPv6 clients are bucketed by /64", async () => {
  const { call, q } = setup();
  for (let i = 0; i < 3; i++) assert.equal((await postComment(call, { ip: "2001:db8:1:2::" + (i + 1), body: { body: "msg number " + i, voter: voter(i) } })).status, 201);
  await postComment(call, { ip: "2001:db8:1:2:ffff::9", body: { body: "msg number 9", voter: voter(9) } });
  await postComment(call, { ip: "2001:db8:1:3::1", body: { body: "msg from next door", voter: voter(10) } });
  assert.equal(q("SELECT COUNT(DISTINCT author_hash) AS n FROM comments")[0].n, 2);
});

test("hashes are keyed and stored, raw ip and voter id are not", async () => {
  const { call, q } = setup();
  const r = await postComment(call, { ip: "198.51.100.7" });
  assert.equal(r.status, 201);
  assert.deepEqual(Object.keys(r.json).sort(), ["body", "created_at", "id", "liked", "likes", "route"]);
  assert.equal(q("SELECT author_hash FROM comments")[0].author_hash, await hmacHex("test-salt", "ip:198.51.100.7"));
  assert.equal(q("SELECT voter_hash FROM comments")[0].voter_hash, await hmacHex("test-salt", "voter:" + voter(1)));
  await putVote(call, "7", 1, { ip: "198.51.100.7" });
  assert.equal(q("SELECT voter FROM votes")[0].voter, await hmacHex("test-salt", "voter:" + voter(1)));
});

// ---- same-origin writes ----
test("writes must be same-origin", async () => {
  const { call } = setup();
  const ok = { route: "7", voter: voter(1), body: "Hello there bus" };
  const cross = await call("POST", "/api/comments", { same: false, headers: { "sec-fetch-site": "cross-site" }, body: ok });
  assert.equal(cross.status, 403); assert.equal(cross.json.error.code, "forbidden");
  assert.equal((await call("POST", "/api/comments", { same: false, body: ok })).status, 403);
  assert.equal((await call("POST", "/api/comments", { same: false, headers: { origin: "http://evil.example" }, body: ok })).status, 403);
  assert.equal((await call("POST", "/api/comments", { headers: { origin: "http://evil.example" }, body: ok })).status, 403);
  assert.equal((await call("POST", "/api/comments", { same: false, headers: { origin: "http://localhost:8787" }, body: ok })).status, 201);
  assert.equal((await call("PUT", "/api/votes/7", { same: false, body: { voter: voter(1), vote: 1 } })).status, 403);
  assert.equal((await call("DELETE", "/api/comments/1", { same: false, headers: { authorization: "Bearer test-admin" } })).status, 403);
  assert.equal((await call("GET", "/api/votes", { same: false })).status, 200);
});

// ---- comments ----
test("posting and listing comments", async () => {
  const { call } = setup();
  assert.equal((await postComment(call)).status, 201);
  const l = await call("GET", "/api/comments?route=7");
  assert.equal(l.json.comments.length, 1);
  assert.deepEqual(Object.keys(l.json.comments[0]).sort(), ["body", "created_at", "id", "liked", "likes", "route"]);
  assert.equal((await postComment(call, { body: { body: "a" } })).status, 422);
  assert.equal((await postComment(call, { body: { route: "999" } })).status, 400);
});

test("10 parallel comments from one browser on one route: exactly 5 get in", async () => {
  const { call, q } = setup();
  const rs = await Promise.all(Array.from({ length: 10 }, (_, i) => postComment(call, { body: { body: "parallel comment " + i } })));
  assert.equal(rs.filter(r => r.status === 201).length, 5);
  assert.equal(rs.filter(r => r.status === 429 && r.json.error.code === "route_limit").length, 5);
  assert.equal(q("SELECT COUNT(*) AS n FROM comments")[0].n, 5);
});

test("no short cooldown: 20 comments in a row across routes, the 21st waits for tomorrow", async () => {
  const { call } = setup();
  const routes = ["7", "95", "10"];
  for (let i = 0; i < 15; i++) assert.equal((await postComment(call, { body: { route: routes[i % 3], body: "back to back " + i } })).status, 201);
  // the three test routes are now full at 5 each, so the daily cap is checked on a fresh database with 20 of today's comments already in
  const { call: c2, q } = setup();
  const vh = await hmacHex("test-salt", "voter:" + voter(1)), t = Math.floor(Date.now() / 1000);
  for (let i = 0; i < 20; i++) q("INSERT INTO comments (route, body, created_at, author_hash, voter_hash) VALUES ('95', ?, ?, 'x', ?)", "today " + i, t - 60, vh);
  const r = await postComment(c2);
  assert.equal(r.status, 429);
  assert.equal(r.json.error.message, "That's your 20 comments for today. Try again tomorrow.");
});

test("the browser's limit holds across connections", async () => {
  const { call } = setup();
  for (let i = 0; i < 5; i++) assert.equal((await postComment(call, { ip: "10.0.0." + i, body: { body: "from many places " + i } })).status, 201);
  const r = await postComment(call, { ip: "10.0.0.50", body: { body: "one more please" } });
  assert.equal(r.status, 429);
  assert.equal(r.json.error.code, "route_limit");
});

test("daily comment limit: 20 per browser, none per connection", async () => {
  const { call, q } = setup();
  const old = Math.floor(Date.now() / 1000) - 3 * 3600;
  const vh = await hmacHex("test-salt", "voter:" + voter(1));
  for (let i = 0; i < 20; i++) q("INSERT INTO comments (route, body, created_at, author_hash, voter_hash) VALUES ('95', ?, ?, 'someone', ?)", "old " + i, old, vh);
  assert.equal((await postComment(call, { ip: "10.9.9.9" })).status, 429);
  // someone else on the same connection is not held back by that browser
  assert.equal((await postComment(call, { ip: "10.9.9.9", body: { voter: voter(2) } })).status, 201);
  // a busy shared connection (a residence) does not hold anyone back
  const ah = await hmacHex("test-salt", "ip:10.9.9.20");
  for (let i = 0; i < 150; i++) q("INSERT INTO comments (route, body, created_at, author_hash, voter_hash) VALUES ('95', ?, ?, ?, ?)", "crowd " + i, old, ah, "v" + i);
  assert.equal((await postComment(call, { ip: "10.9.9.20", body: { voter: voter(3) } })).status, 201);
});

test("same text on the same route is a duplicate", async () => {
  const { call } = setup();
  assert.equal((await postComment(call)).status, 201);
  const r = await postComment(call, { ip: "203.0.113.1" });
  assert.equal(r.status, 409);
  assert.equal(r.json.error.code, "duplicate");
  assert.equal((await postComment(call, { body: { route: "95" } })).status, 201);
});

test("global comment cap per hour", async () => {
  const { call, q } = setup();
  const t = Math.floor(Date.now() / 1000) - 60;
  for (let i = 0; i < 200; i++) q("INSERT INTO comments (route, body, created_at, author_hash, voter_hash) VALUES ('7', ?, ?, ?, ?)", "c" + i, t, "a" + i, "v" + i);
  const r = await postComment(call);
  assert.equal(r.status, 429);
  assert.equal(r.json.error.code, "busy");
  assert.equal(r.json.error.message, "Lots of comments right now. Try again in a bit.");
});

// ---- votes ----
test("voting, mine and totals", async () => {
  const { call, q } = setup();
  let r = await putVote(call, "7", 1);
  assert.deepEqual(r.json, { route: "7", up: 1, down: 0, mine: 1 });
  r = await putVote(call, "7", -1);
  assert.deepEqual(r.json, { route: "7", up: 0, down: 1, mine: -1 });
  assert.deepEqual((await call("GET", "/api/votes?voter=" + voter(1))).json, { routes: { 7: { up: 0, down: 1 } }, mine: { 7: -1 } });
  assert.deepEqual((await call("GET", "/api/votes?voter=" + voter(2))).json.mine, {});
  r = await putVote(call, "7", 0);
  assert.deepEqual(r.json, { route: "7", up: 0, down: 0, mine: 0 });
  assert.equal(q("SELECT COUNT(*) AS n FROM votes")[0].n, 0);
  assert.equal((await putVote(call, "8", 1)).status, 404);
  assert.equal((await putVote(call, "7", 5)).status, 400);
});

test("70 parallel vote changes from one voter: at most 60 succeed", async () => {
  const { call } = setup();
  const rs = await Promise.all(Array.from({ length: 70 }, (_, i) => putVote(call, "7", i % 2 ? 1 : -1)));
  const ok = rs.filter(r => r.status === 200).length;
  assert.equal(ok, 60);
  assert.ok(rs.filter(r => r.status === 429).every(r => r.json.error.code === "rate_limited"));
});

test("route cap of 100 vote changes per hour across everyone", async () => {
  const { call } = setup();
  for (let i = 0; i < 100; i++) assert.equal((await putVote(call, "10", i % 2 ? 1 : -1, { voter: voter(i % 20), ip: "192.0.2." + (i % 20) })).status, 200, "vote " + i);
  const r = await putVote(call, "10", 1, { voter: voter(77), ip: "192.0.2.200" });
  assert.equal(r.status, 429);
  assert.match(r.json.error.message, /route/i);
  assert.equal((await putVote(call, "7", 1, { voter: voter(77), ip: "192.0.2.200" })).status, 200);
});

// ---- reports ----
async function newComment(call, text = "A comment to report") {
  return (await postComment(call, { ip: "172.16.0.250", body: { body: text, voter: voter(250) } })).json.id;
}

test("three distinct reporters hide a comment", async () => {
  const { call, q } = setup();
  const id = await newComment(call);
  let r = await call("POST", `/api/comments/${id}/report`, { ip: "10.1.0.1" });
  assert.equal(r.status, 200);
  assert.deepEqual(r.json, { id, reported: true, hidden: false });
  r = await call("POST", `/api/comments/${id}/report`, { ip: "10.1.0.1" });
  assert.deepEqual(r.json, { id, reported: true, hidden: false });
  assert.equal(q("SELECT COUNT(*) AS n FROM reports")[0].n, 1);
  await call("POST", `/api/comments/${id}/report`, { ip: "10.1.0.2" });
  assert.equal((await call("GET", "/api/comments?route=7")).json.comments.length, 1);
  r = await call("POST", `/api/comments/${id}/report`, { ip: "10.1.0.3" });
  assert.deepEqual(r.json, { id, reported: true, hidden: true });
  assert.equal(q("SELECT hidden FROM comments")[0].hidden, 2);
  assert.equal((await call("GET", "/api/comments?route=7")).json.comments.length, 0);
  assert.equal((await call("POST", `/api/comments/${id}/report`, { ip: "10.1.0.4" })).status, 404);
});

test("reports: missing comment, wrong method, origin, hourly cap", async () => {
  const { call } = setup();
  assert.equal((await call("POST", "/api/comments/999/report")).status, 404);
  assert.equal((await call("POST", "/api/comments/abc/report")).status, 404);
  assert.equal((await call("GET", "/api/comments/1/report")).status, 405);
  assert.equal((await call("POST", "/api/comments/1/report", { same: false })).status, 403);
  const ids = [];
  for (let i = 0; i < 11; i++) ids.push(await newCommentN(call, i));
  for (let i = 0; i < 10; i++) assert.equal((await call("POST", `/api/comments/${ids[i]}/report`, { ip: "10.2.0.1" })).status, 200);
  const r = await call("POST", `/api/comments/${ids[10]}/report`, { ip: "10.2.0.1" });
  assert.equal(r.status, 429);
});
async function newCommentN(call, i) {
  return (await postComment(call, { ip: "172.16.1." + i, body: { body: "reportable " + i, voter: voter(300 + i) } })).json.id;
}

test("admin delete hides with 1 and needs the token", async () => {
  const { call, q } = setup();
  const id = await newComment(call);
  assert.equal((await call("DELETE", `/api/comments/${id}`, { headers: { authorization: "Bearer wrong" } })).status, 401);
  assert.equal((await call("DELETE", `/api/comments/${id}`)).status, 400);   // no token and no browser id
  assert.deepEqual((await call("DELETE", `/api/comments/${id}`, { headers: { authorization: "Bearer test-admin" } })).json, { id, hidden: true });
  assert.equal(q("SELECT hidden FROM comments")[0].hidden, 1);
});

test("you can delete your own comment, nobody else's, and it frees a slot", async () => {
  const { call, q } = setup();
  const id = (await postComment(call, { body: { body: "mine to remove" } })).json.id;
  await like(call, id, true, { voter: voter(8) });
  assert.equal((await call("DELETE", `/api/comments/${id}`, { body: { voter: voter(2) } })).status, 404);
  assert.equal((await call("DELETE", `/api/comments/${id}`, { body: { voter: "short" } })).status, 400);
  assert.equal((await call("DELETE", `/api/comments/${id}`, { body: { voter: voter(1) }, same: false })).status, 403);
  assert.equal(q("SELECT COUNT(*) AS n FROM comments")[0].n, 1);
  assert.deepEqual((await call("DELETE", `/api/comments/${id}`, { body: { voter: voter(1) } })).json, { id, deleted: true });
  assert.equal(q("SELECT COUNT(*) AS n FROM comments")[0].n, 0);
  assert.equal(q("SELECT COUNT(*) AS n FROM comment_likes")[0].n, 0);
  assert.equal((await call("DELETE", `/api/comments/${id}`, { body: { voter: voter(1) } })).status, 404);
});

test("a badly encoded route in the URL is a 404, not a 500", async () => {
  const { call } = setup();
  const r = await call("PUT", "/api/votes/%", { body: { voter: voter(1), vote: 1 } });
  assert.equal(r.status, 404);
});

// ---- likes on comments ----
const like = (call, id, on, o = {}) => call("PUT", `/api/comments/${id}/like`, { ...o, body: { like: on, voter: o.voter || voter(1) } });

test("liking a comment: one per browser, unlike, and counts in the list", async () => {
  const { call, q } = setup();
  const id = await newComment(call, "Worth a like");
  let r = await like(call, id, true, { voter: voter(11) });
  assert.equal(r.status, 200);
  assert.deepEqual(r.json, { id, likes: 1, liked: true });
  r = await like(call, id, true, { voter: voter(11) });
  assert.deepEqual(r.json, { id, likes: 1, liked: true });
  // a second browser on the same connection (a residence, a campus) gets its own like
  r = await like(call, id, true, { voter: voter(12) });
  assert.deepEqual(r.json, { id, likes: 2, liked: true });
  let list = (await call("GET", "/api/comments?route=7&me=" + voter(11))).json.comments;
  assert.deepEqual([list[0].likes, list[0].liked], [2, true]);
  list = (await call("GET", "/api/comments?route=7&me=" + voter(13))).json.comments;
  assert.deepEqual([list[0].likes, list[0].liked], [2, false]);
  list = (await call("GET", "/api/comments?route=7")).json.comments;
  assert.deepEqual([list[0].likes, list[0].liked], [2, false]);
  assert.equal((await call("GET", "/api/comments?route=7&me=short")).status, 400);
  r = await like(call, id, false, { voter: voter(11) });
  assert.deepEqual(r.json, { id, likes: 1, liked: false });
  assert.equal(q("SELECT COUNT(*) AS n FROM comment_likes")[0].n, 1);
  assert.equal(q("SELECT voter_hash FROM comment_likes")[0].voter_hash.length, 24);
});

test("likes: bad input, missing or hidden comment, origin, method", async () => {
  const { call } = setup();
  const id = await newComment(call);
  assert.equal((await call("PUT", `/api/comments/${id}/like`, { body: { like: "yes", voter: voter(1) } })).status, 400);
  assert.equal((await call("PUT", `/api/comments/${id}/like`, { body: { like: true } })).status, 400);
  assert.equal((await like(call, 999, true)).status, 404);
  assert.equal((await like(call, "abc", true)).status, 404);
  assert.equal((await like(call, id, true, { same: false })).status, 403);
  assert.equal((await call("POST", `/api/comments/${id}/like`, { body: { like: true, voter: voter(1) } })).status, 405);
  assert.equal((await call("DELETE", `/api/comments/${id}`, { headers: { authorization: "Bearer test-admin" } })).status, 200);
  assert.equal((await like(call, id, true)).status, 404);
});

test("likes: 70 parallel changes from one browser, at most 60 get through", async () => {
  const { call } = setup();
  const id = await newComment(call);
  const rs = await Promise.all(Array.from({ length: 70 }, (_, i) => like(call, id, i % 2 === 0, { voter: voter(21) })));
  assert.equal(rs.filter(r => r.status === 200).length, 60);
  assert.equal(rs.filter(r => r.status === 429).length, 10);
  assert.equal((await like(call, id, true, { voter: voter(22) })).status, 200);
});

test("top comments: most liked first, only liked ones, hidden ones left out", async () => {
  const { call } = setup();
  const a = await newCommentN(call, 1), b = await newCommentN(call, 2), c = await newCommentN(call, 3);
  await like(call, a, true, { voter: voter(31) });
  for (const n of [31, 32, 33]) await like(call, b, true, { voter: voter(n) });
  let top = (await call("GET", "/api/comments?sort=top&me=" + voter(32))).json.comments;
  assert.deepEqual(top.map(x => [x.id, x.likes, x.liked]), [[b, 3, true], [a, 1, false]]);
  assert.equal(top.some(x => x.id === c), false);
  const forRoute = (await call("GET", "/api/comments?sort=top&route=7&limit=3")).json.comments;
  assert.deepEqual(forRoute.map(x => x.id), [b, a, c]);
  assert.equal((await call("GET", "/api/comments?sort=top&limit=11")).status, 400);
  assert.equal((await call("GET", "/api/comments?sort=top&before=5")).status, 400);
  assert.equal((await call("GET", "/api/comments?sort=old")).status, 400);
  await call("DELETE", `/api/comments/${b}`, { headers: { authorization: "Bearer test-admin" } });
  top = (await call("GET", "/api/comments?sort=top")).json.comments;
  assert.deepEqual(top.map(x => x.id), [a]);
});

test("reading comments works without a client IP", async () => {
  const { call } = setup({ LOCAL_DEV: undefined });
  const id = await newComment(call);
  await like(call, id, true, { ip: "10.4.0.1" });
  const r = await call("GET", "/api/comments?me=" + voter(1), { ip: null, host: "https://example.com" });
  assert.equal(r.status, 200);
  assert.deepEqual([r.json.comments[0].likes, r.json.comments[0].liked], [1, true]);
});

test("voter= lists only that browser's own comments", async () => {
  const { call } = setup();
  await postComment(call, { ip: "10.5.0.1", body: { voter: voter(1), body: "mine on the seven" } });
  await postComment(call, { ip: "10.5.0.2", body: { voter: voter(2), body: "someone else on the seven" } });
  await postComment(call, { ip: "10.5.0.1", body: { voter: voter(1), route: "95", body: "mine on the ninety five" } });
  const mine = (await call("GET", "/api/comments?voter=" + voter(1))).json.comments;
  assert.deepEqual(mine.map(c => c.body), ["mine on the ninety five", "mine on the seven"]);
  assert.equal((await call("GET", "/api/comments?voter=" + voter(3))).json.comments.length, 0);
  assert.equal((await call("GET", "/api/comments?voter=short")).status, 400);
});

test("five comments per browser per route, deleting one frees a slot", async () => {
  const { call, DB } = setup();
  const old = () => {};
  const ids = [];
  for (let i = 0; i < 5; i++) { const r = await postComment(call, { body: { body: "seven is late, take " + i } }); assert.equal(r.status, 201); ids.push(r.json.id); old(); }
  const sixth = await postComment(call, { body: { body: "seven is late again" } });
  assert.equal(sixth.status, 429);
  assert.equal(sixth.json.error.code, "route_limit");
  assert.equal((await postComment(call, { body: { route: "95", body: "the ninety five though" } })).status, 201);
  // another browser on the same connection has its own five
  assert.equal((await postComment(call, { body: { voter: voter(2), body: "seven from my roommate" } })).status, 201);
  old();
  assert.equal((await call("DELETE", `/api/comments/${ids[0]}`, { body: { voter: voter(1) } })).status, 200);
  assert.equal((await postComment(call, { body: { body: "seven, a fresh take" } })).status, 201);
});

test("votes and likes from many browsers on one connection all count", async () => {
  const { call } = setup();
  const id = (await postComment(call)).json.id;
  for (let i = 1; i <= 80; i++) {
    assert.equal((await putVote(call, "95", 1, { voter: voter(500 + i) })).status, 200);
    assert.equal((await like(call, id, true, { voter: voter(500 + i) })).status, 200);
  }
  assert.equal((await call("GET", "/api/votes")).json.routes["95"].up, 80);
  assert.equal((await call("GET", "/api/comments?route=7")).json.comments[0].likes, 80);
});

test("a 405 names the methods that path accepts", async () => {
  const { call } = setup();
  const r = await call("DELETE", "/api/comments");
  assert.equal(r.status, 405);
  assert.equal(r.res.headers.get("allow"), "GET, POST");
});

test("bad comment bodies: empty, not an object or unreadable is 400, too big is 413", async () => {
  const { call } = setup();
  for (const body of ["", "null", "[1]", "7", "{not json"]) {
    const r = await call("POST", "/api/comments", { body });
    assert.equal(r.status, 400, body);
    assert.equal(r.json.error.code, "bad_json");
  }
  const big = await call("POST", "/api/comments", { body: { route: "7", voter: voter(1), body: "x".repeat(3000) } });
  assert.equal(big.status, 413);
  assert.equal(big.json.error.code, "too_large");
});

test("before= pages to older comments and more turns false", async () => {
  const { call } = setup();
  for (let i = 0; i < 3; i++) assert.equal((await postComment(call, { body: { body: "page comment " + i } })).status, 201);
  const first = (await call("GET", "/api/comments?route=7&limit=2")).json;
  assert.deepEqual(first.comments.map(c => c.body), ["page comment 2", "page comment 1"]);
  assert.equal(first.more, true);
  const next = (await call("GET", "/api/comments?route=7&limit=2&before=" + first.comments[1].id)).json;
  assert.deepEqual(next.comments.map(c => c.body), ["page comment 0"]);
  assert.equal(next.more, false);
});
