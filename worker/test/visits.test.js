import test from "node:test";
import assert from "node:assert/strict";
import worker from "../src/index.js";
import { hmacHex, torontoDay, addDays } from "../src/guards.js";
import { createD1 } from "./d1-shim.js";

function setup(extra = {}) {
  const DB = createD1();
  const env = { DB, HASH_SALT: "test-salt", ADMIN_TOKEN: "test-admin", LOCAL_DEV: "1", ...extra };
  const call = async (method, path, { ip = "203.0.113.1", body, headers = {}, same = true } = {}) => {
    const h = { ...(same ? { "sec-fetch-site": "same-origin" } : {}), ...headers };
    if (ip) h["cf-connecting-ip"] = ip;
    const init = { method, headers: h };
    if (body !== undefined) { init.body = JSON.stringify(body); h["content-type"] = "application/json"; }
    const res = await worker.fetch(new Request("http://localhost:8787" + path, init), env);
    const text = await res.text();
    return { status: res.status, text, json: text ? JSON.parse(text) : null, res };
  };
  const q = (sql, ...a) => DB.raw.prepare(sql).all(...a);
  return { env, DB, call, q };
}
const NO_USERS = { total: 0, visited: 0, voted: 0, commented: 0, only_visited: 0, voted_or_commented: 0, connections: 0 };
const voter = (n) => "voter-number-" + String(n).padStart(6, "0");
const visit = (call, n = 1, o = {}) => call("POST", "/api/visit", { ...o, body: { voter: voter(n) } });
const stats = (call, token = "test-admin") => call("GET", "/api/stats", { headers: token ? { authorization: "Bearer " + token } : {} });
const insert = (q, day, n) => q("INSERT INTO visits (day, voter_hash, author_hash) VALUES (?, ?, 'x')", day, "hash-" + n);

test("a visit is recorded, hashed, once per browser per day", async () => {
  const { call, q } = setup();
  const r = await visit(call, 1, { ip: "198.51.100.7" });
  assert.equal(r.status, 204);
  assert.equal(r.text, "");
  assert.equal((await visit(call, 1, { ip: "198.51.100.8" })).status, 204);
  const rows = q("SELECT * FROM visits");
  assert.equal(rows.length, 1);
  assert.equal(rows[0].day, torontoDay(new Date()));
  assert.equal(rows[0].voter_hash, await hmacHex("test-salt", "voter:" + voter(1)));
  assert.equal(rows[0].author_hash, await hmacHex("test-salt", "ip:198.51.100.7"));
});

test("two days are two rows but one browser in the totals", async () => {
  const { call, q } = setup();
  await visit(call);
  q("INSERT INTO visits SELECT ?, voter_hash, author_hash FROM visits", addDays(torontoDay(new Date()), -1));
  assert.equal(q("SELECT COUNT(*) AS n FROM visits")[0].n, 2);
  const s = (await stats(call)).json;
  assert.equal(s.today, 1);
  assert.equal(s.last7, 1);
  assert.equal(s.all_time, 1);
  assert.equal(s.days.length, 2);
});

test("visit: bad voter id, cross-origin, missing IP and wrong method are refused", async () => {
  const { call, q } = setup({ LOCAL_DEV: undefined });
  for (const bad of [undefined, "short", 12345678901234567, "has spaces in it here"]) {
    const r = await call("POST", "/api/visit", { body: { voter: bad } });
    assert.equal(r.status, 400);
    assert.equal(r.json.error.code, "bad_voter");
  }
  const cross = await visit(call, 1, { same: false, headers: { "sec-fetch-site": "cross-site" } });
  assert.equal(cross.status, 403);
  assert.equal(cross.json.error.code, "forbidden");
  assert.equal((await visit(call, 1, { same: false, headers: { origin: "http://evil.example" } })).status, 403);
  assert.equal((await visit(call, 1, { ip: null })).status, 503);
  assert.equal((await call("GET", "/api/visit")).status, 405);
  assert.equal(q("SELECT COUNT(*) AS n FROM visits")[0].n, 0);
});

test("stats need the admin token", async () => {
  const { call } = setup();
  for (const token of [null, "wrong"]) {
    const r = await stats(call, token);
    assert.equal(r.status, 401);
    assert.deepEqual(r.json, { error: { code: "unauthorized", message: "That admin token was not accepted." } });
  }
  assert.equal((await stats(setup({ ADMIN_TOKEN: undefined }).call)).status, 401);
});

test("stats: shape, window edges, newest first, not cached", async () => {
  const { call, q } = setup();
  const today = torontoDay(new Date());
  assert.deepEqual((await stats(call)).json, { today: 0, last7: 0, last30: 0, all_time: 0, days: [], users: NO_USERS });
  // browser n came this many days ago; browser 0 also came today and 6 days ago
  for (const [ago, n] of [[0, 0], [6, 0], [0, 1], [6, 2], [7, 3], [29, 4], [30, 5], [400, 6]]) insert(q, addDays(today, -ago), n);
  const r = await stats(call);
  assert.equal(r.status, 200);
  assert.equal(r.res.headers.get("cache-control"), "no-store");
  assert.deepEqual(r.json, {
    today: 2, last7: 3, last30: 5, all_time: 7,
    days: [[0, 2], [6, 2], [7, 1], [29, 1]].map(([ago, visitors]) => ({ day: addDays(today, -ago), visitors })),
    users: NO_USERS, // rows put straight into visits are not users
  });
});

test("210 parallel new browsers on one connection: exactly 200 rows, another connection still counts", async () => {
  const { call, q } = setup();
  const rs = await Promise.all(Array.from({ length: 210 }, (_, i) => visit(call, i)));
  assert.ok(rs.every(r => r.status === 204));
  assert.equal(q("SELECT COUNT(*) AS n FROM visits")[0].n, 200);
  await visit(call, 500, { ip: "203.0.113.2" });
  assert.equal(q("SELECT COUNT(*) AS n FROM visits")[0].n, 201);
});

test("torontoDay: midnight in winter and summer, and both daylight-saving changes", () => {
  const at = (iso) => torontoDay(new Date(iso));
  assert.equal(at("2026-01-15T04:59:59Z"), "2026-01-14");
  assert.equal(at("2026-01-15T05:00:00Z"), "2026-01-15");
  assert.equal(at("2026-07-15T03:59:59Z"), "2026-07-14");
  assert.equal(at("2026-07-15T04:00:00Z"), "2026-07-15");
  // clocks go forward on 2026-03-08 and back on 2026-11-01
  assert.equal(at("2026-03-08T04:59:59Z"), "2026-03-07");
  assert.equal(at("2026-03-09T03:59:59Z"), "2026-03-08");
  assert.equal(at("2026-03-09T04:00:00Z"), "2026-03-09");
  assert.equal(at("2026-11-01T03:59:59Z"), "2026-10-31");
  assert.equal(at("2026-11-02T04:59:59Z"), "2026-11-01");
  assert.equal(at("2026-11-02T05:00:00Z"), "2026-11-02");
});

test("addDays crosses months, years and leap days", () => {
  assert.equal(addDays("2026-03-09", -1), "2026-03-08");
  assert.equal(addDays("2026-01-01", -1), "2025-12-31");
  assert.equal(addDays("2028-03-01", -1), "2028-02-29");
  assert.equal(addDays("2026-11-04", -6), "2026-10-29");
});
