import test from "node:test";
import assert from "node:assert/strict";
import { DatabaseSync } from "node:sqlite";
import { readdirSync, readFileSync } from "node:fs";
import worker from "../src/index.js";
import { hmacHex, torontoDay, VOTE_LIMIT, VISITS_PER_CONNECTION_PER_DAY } from "../src/guards.js";
import { createD1 } from "./d1-shim.js";

function setup() {
  const DB = createD1();
  const env = { DB, HASH_SALT: "test-salt", ADMIN_TOKEN: "test-admin", ASSETS: { fetch: async () => new Response(JSON.stringify({ "7": {}, "95": {} })) } };
  const call = async (method, path, { ip = "203.0.113.1", body, headers = {} } = {}) => {
    const h = { "sec-fetch-site": "same-origin", "cf-connecting-ip": ip, ...headers };
    const init = { method, headers: h };
    if (body !== undefined) { init.body = JSON.stringify(body); h["content-type"] = "application/json"; }
    const res = await worker.fetch(new Request("http://localhost:8787" + path, init), env);
    const text = await res.text();
    return { status: res.status, json: text ? JSON.parse(text) : null };
  };
  const q = (sql, ...a) => DB.raw.prepare(sql).all(...a).map(r => ({ ...r }));
  const users = async () => (await call("GET", "/api/stats", { headers: { authorization: "Bearer test-admin" } })).json.users;
  return { DB, call, q, users };
}
const voter = (n) => "voter-number-" + String(n).padStart(6, "0");
const visit = (call, n = 1, o = {}) => call("POST", "/api/visit", { ...o, body: { voter: voter(n) } });
const vote = (call, v, n = 1, o = {}) => call("PUT", "/api/votes/7", { ...o, body: { voter: voter(n), vote: v } });
const comment = (call, n = 1, text = "Always late at five") => call("POST", "/api/comments", { body: { route: "7", voter: voter(n), body: text } });
const shape = (total, visited, voted, commented, only_visited, voted_or_commented, connections) =>
  ({ total, visited, voted, commented, only_visited, voted_or_commented, connections });

test("visit, vote and comment from one browser is one user, and it never goes down", async () => {
  const { call, q, users } = setup();
  assert.deepEqual(await users(), shape(0, 0, 0, 0, 0, 0, 0));
  await visit(call);
  assert.equal((await vote(call, 1)).status, 200);
  const c = await comment(call);
  assert.equal(c.status, 201);
  assert.deepEqual(await users(), shape(1, 1, 1, 1, 0, 1, 1));
  const before = q("SELECT * FROM users");
  assert.equal((await vote(call, 0)).status, 200);
  assert.equal((await call("DELETE", "/api/comments/" + c.json.id, { body: { voter: voter(1) } })).status, 200);
  await visit(call, 1, { ip: "203.0.113.9" });
  await vote(call, -1, 1, { ip: "203.0.113.9" });
  assert.deepEqual(await users(), shape(1, 1, 1, 1, 0, 1, 1));
  assert.deepEqual(q("SELECT * FROM users"), before); // times and first connection are kept
  assert.equal(before[0].voter_hash, await hmacHex("test-salt", "voter:" + voter(1)));
  assert.equal(before[0].author_hash, await hmacHex("test-salt", "ip:203.0.113.1"));
});

test("two browsers are two users; only_visited and voted_or_commented add up", async () => {
  const { call, users } = setup();
  await visit(call, 1);
  await visit(call, 2, { ip: "203.0.113.2" });
  await comment(call, 2);
  const u = await users();
  assert.deepEqual(u, shape(2, 2, 0, 1, 1, 1, 2));
  assert.equal(u.only_visited + u.voted_or_commented, u.total);
});

test("removing a vote that was never cast makes no voter", async () => {
  const { call, users } = setup();
  assert.equal((await vote(call, 0)).status, 200);
  assert.deepEqual(await users(), shape(0, 0, 0, 0, 0, 0, 0));
});

test("a vote over the limit and a refused comment mark nothing", async () => {
  const { call, q, users } = setup();
  const vh = await hmacHex("test-salt", "voter:" + voter(1)), t = Math.floor(Date.now() / 1000);
  for (let i = 0; i < VOTE_LIMIT.max; i++) q("INSERT INTO rate_events (kind, author_hash, voter_hash, created_at) VALUES ('vote', 'x', ?, ?)", vh, t);
  assert.equal((await vote(call, 1)).status, 429);
  assert.deepEqual(await users(), shape(0, 0, 0, 0, 0, 0, 0));
  await visit(call);
  assert.equal((await vote(call, 1)).status, 429);
  assert.equal(q("SELECT voted_at FROM users")[0].voted_at, null);
  assert.equal((await comment(call, 2, "see www.example.com")).status, 422);
  for (let i = 0; i < 200; i++) q("INSERT INTO comments (route, body, created_at, author_hash) VALUES ('95', 'x', ?, 'x')", t);
  assert.equal((await comment(call, 3)).status, 429);
  assert.deepEqual(await users(), shape(1, 1, 0, 0, 1, 0, 1));
});

test("a visit refused by the cap adds no user, also in parallel", async () => {
  const { call, q, users } = setup();
  await Promise.all(Array.from({ length: VISITS_PER_CONNECTION_PER_DAY + 10 }, (_, i) => visit(call, i)));
  assert.equal((await users()).total, VISITS_PER_CONNECTION_PER_DAY);
  await visit(call, 999);
  assert.equal((await users()).total, VISITS_PER_CONNECTION_PER_DAY);
  // a browser already counted today is still marked, even with its connection full
  q("UPDATE users SET visited_at = NULL, voted_at = 1 WHERE voter_hash = (SELECT voter_hash FROM visits LIMIT 1)");
  const first = q("SELECT voter_hash FROM visits LIMIT 1")[0].voter_hash;
  const ids = await Promise.all(Array.from({ length: VISITS_PER_CONNECTION_PER_DAY }, (_, i) => hmacHex("test-salt", "voter:" + voter(i))));
  await visit(call, ids.indexOf(first));
  assert.equal((await users()).visited, VISITS_PER_CONNECTION_PER_DAY);
  assert.equal(q("SELECT COUNT(*) AS n FROM visits WHERE day = ?", torontoDay(new Date()))[0].n, VISITS_PER_CONNECTION_PER_DAY);
});

test("0005 backfills one row per browser from voters, comments and visits", () => {
  const dir = new URL("../migrations/", import.meta.url);
  const db = new DatabaseSync(":memory:");
  const run = (f) => db.exec(readFileSync(new URL(f, dir), "utf8"));
  const files = readdirSync(dir).filter(f => f.endsWith(".sql")).sort();
  files.filter(f => f < "0005").forEach(run);
  const day = "2026-12-20", midnight = Date.UTC(2026, 11, 20) / 1000, late = midnight + 10 * 86400;
  db.exec(`
    INSERT INTO voters VALUES ('all', 'conn-v', ${midnight + 500}), ('vote-only', 'conn-a', ${midnight + 7});
    INSERT INTO comments (route, body, created_at, author_hash, voter_hash, hidden) VALUES
      ('7', 'second', ${midnight + 900}, 'conn-later', 'all', 0),
      ('7', 'first', ${midnight + 100}, 'conn-c', 'all', 1),
      ('7', 'mine', ${late}, 'conn-b', 'comment-only', 0),
      ('7', 'old', ${midnight}, 'conn-old', '', 0);
    INSERT INTO visits VALUES ('2026-12-22', 'all', 'conn-x'), ('${day}', 'all', 'conn-first'), ('${day}', 'visit-only', 'conn-a');
  `);
  run("0005_users.sql");
  const rows = db.prepare("SELECT * FROM users ORDER BY voter_hash").all().map(r => ({ ...r }));
  const row = (voter_hash, author_hash, first_seen, visited_at, voted_at, commented_at) => ({ voter_hash, author_hash, first_seen, visited_at, voted_at, commented_at });
  assert.deepEqual(rows, [
    row("all", "conn-first", midnight, midnight, midnight + 500, midnight + 100),
    row("comment-only", "conn-b", late, null, null, late),
    row("visit-only", "conn-a", midnight, midnight, null, null),
    row("vote-only", "conn-a", midnight + 7, null, midnight + 7, null),
  ]);
});
