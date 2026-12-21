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
  const { call } = setup();
  for (let i = 0; i < 3; i++) assert.equal((await postComment(call, { ip: "2001:db8:1:2::" + (i + 1), body: { body: "msg number " + i, voter: voter(i) } })).status, 201);
  assert.equal((await postComment(call, { ip: "2001:db8:1:2:ffff::9", body: { body: "msg number 9", voter: voter(9) } })).status, 429);
});

test("hashes are keyed and stored, raw ip and voter id are not", async () => {
  const { call, q } = setup();
  const r = await postComment(call, { ip: "198.51.100.7" });
  assert.equal(r.status, 201);
  assert.deepEqual(Object.keys(r.json).sort(), ["body", "created_at", "id", "route"]);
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
  assert.deepEqual(Object.keys(l.json.comments[0]).sort(), ["body", "created_at", "id", "route"]);
  assert.equal((await postComment(call, { body: { body: "a" } })).status, 422);
  assert.equal((await postComment(call, { body: { route: "999" } })).status, 400);
});

test("10 parallel comments from one connection: exactly 3 get in", async () => {
  const { call, q } = setup();
  const rs = await Promise.all(Array.from({ length: 10 }, (_, i) => postComment(call, { body: { body: "parallel comment " + i } })));
  assert.equal(rs.filter(r => r.status === 201).length, 3);
  assert.equal(rs.filter(r => r.status === 429 && r.json.error.code === "rate_limited").length, 7);
  assert.equal(q("SELECT COUNT(*) AS n FROM comments")[0].n, 3);
});

test("the voter id limit holds across connections", async () => {
  const { call } = setup();
  for (let i = 0; i < 3; i++) assert.equal((await postComment(call, { ip: "10.0.0." + i, body: { body: "from many places " + i } })).status, 201);
  const r = await postComment(call, { ip: "10.0.0.50", body: { body: "one more please" } });
  assert.equal(r.status, 429);
  assert.equal(r.json.error.code, "rate_limited");
});

test("daily comment limit of 20", async () => {
  const { call, q } = setup();
  const ah = await hmacHex("test-salt", "ip:10.9.9.9");
  const old = Math.floor(Date.now() / 1000) - 3 * 3600;
  for (let i = 0; i < 20; i++) q("INSERT INTO comments (route, body, created_at, author_hash, voter_hash) VALUES ('7', ?, ?, ?, 'x')", "old " + i, old, ah);
  assert.equal((await postComment(call, { ip: "10.9.9.9" })).status, 429);
  assert.equal((await postComment(call, { ip: "10.9.9.10" })).status, 201);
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

test("the 6th new voter id from one connection in a day is refused, known ones keep working", async () => {
  const { call, q } = setup();
  for (let i = 1; i <= 5; i++) assert.equal((await putVote(call, "7", 1, { voter: voter(i) })).status, 200);
  const r = await putVote(call, "7", 1, { voter: voter(6) });
  assert.equal(r.status, 429);
  assert.equal(r.json.error.message, "Too many new votes from your network today. Try again tomorrow.");
  assert.equal((await putVote(call, "7", -1, { voter: voter(3) })).status, 200);
  assert.equal((await putVote(call, "7", 1, { voter: voter(6), ip: "203.0.113.99" })).status, 200);
  assert.equal(q("SELECT COUNT(*) AS n FROM voters")[0].n, 6);
  assert.equal(q("SELECT COUNT(*) AS n FROM votes WHERE voter = ?", voter(6)).at(0).n, 0); // raw ids are never stored
});

test("parallel new voters from one connection: at most 5 get in", async () => {
  const { call } = setup();
  const rs = await Promise.all(Array.from({ length: 12 }, (_, i) => putVote(call, "95", 1, { voter: voter(i + 1) })));
  assert.equal(rs.filter(r => r.status === 200).length, 5);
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
  assert.equal((await call("DELETE", `/api/comments/${id}`)).status, 401);
  assert.deepEqual((await call("DELETE", `/api/comments/${id}`, { headers: { authorization: "Bearer test-admin" } })).json, { id, hidden: true });
  assert.equal(q("SELECT hidden FROM comments")[0].hidden, 1);
});

test("a badly encoded route in the URL is a 404, not a 500", async () => {
  const { call } = setup();
  const r = await call("PUT", "/api/votes/%", { body: { voter: voter(1), vote: 1 } });
  assert.equal(r.status, 404);
});
