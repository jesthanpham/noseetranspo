import test from "node:test";
import assert from "node:assert/strict";
import {
  cleanBody, checkBody, hasLinkOrContact, hasProfanity, isValidVoter, isKnownRoute, isValidRouteShape,
  commentLimited, voteLimited, safeEqual, sha256Hex, bodyLength, writeAllowed, ipBucket, hmacHex,
} from "../src/guards.js";

test("cleanBody trims, collapses whitespace and strips invisible characters", () => {
  assert.equal(cleanBody("  the   7 \n\n was\tlate  "), "the 7 was late");
  assert.equal(cleanBody("la\u200Bte\u200D \u0007bus\uFEFF"), "late bus");
  assert.equal(cleanBody("ｌａｔｅ"), "late"); // NFKC folds full-width letters
  assert.equal(cleanBody(42), "");
});

test("checkBody enforces 2 to 200 characters after cleaning", () => {
  assert.equal(checkBody("a").ok, false);
  assert.equal(checkBody("  a \u200B ").ok, false);
  assert.equal(checkBody("ok").ok, true);
  assert.equal(checkBody("x".repeat(200)).ok, true);
  assert.equal(checkBody("x".repeat(201)).ok, false);
  assert.equal(bodyLength("é😀"), 2);
  assert.equal(checkBody("Always late at five.").body, "Always late at five.");
});

test("checkBody messages do not name the matched word", () => {
  const a = checkBody("what the fuck");
  assert.equal(a.ok, false);
  assert.equal(a.message, "Keep it clean: that wording isn't allowed.");
  assert.equal(checkBody("see example.com").message, "No links or contact details in comments.");
  assert.equal(checkBody("x".repeat(201)).ok, false);
});

test("voter ids", () => {
  assert.equal(isValidVoter("abcdefghijklmnop"), true);
  assert.equal(isValidVoter("A_b-1234567890xyzABC"), true);
  assert.equal(isValidVoter("short"), false);
  assert.equal(isValidVoter("x".repeat(65)), false);
  assert.equal(isValidVoter("has space 123456789"), false);
  assert.equal(isValidVoter("bad;chars;1234567890"), false);
  assert.equal(isValidVoter(null), false);
  assert.equal(isValidVoter(12345678901234567), false);
});

test("routes must be in the real list", () => {
  const known = new Set(["7", "95", "10"]);
  assert.equal(isKnownRoute("7", known), true);
  assert.equal(isKnownRoute("8", known), false);
  assert.equal(isKnownRoute("7; DROP TABLE", known), false);
  assert.equal(isKnownRoute(7, known), false);
  assert.equal(isKnownRoute("7", null), false);
  assert.equal(isValidRouteShape(""), false);
  assert.equal(isValidRouteShape("a".repeat(9)), false);
});

test("rate limit decisions", () => {
  assert.equal(commentLimited([19]), false);
  assert.equal(commentLimited([20]), true);
  assert.equal(voteLimited(59), false);
  assert.equal(voteLimited(60), true);
});

test("token compare and hashing", async () => {
  assert.equal(await safeEqual("abc", "abc"), true);
  assert.equal(await safeEqual("abc", "abd"), false);
  assert.equal(await safeEqual("abc", "abcd"), false);
  assert.equal((await sha256Hex("a")).length, 64);
});

test("hmacHex is stable, keyed and truncated", async () => {
  const a = await hmacHex("k1", "ip:1.2.3.4");
  assert.equal(a.length, 24);
  assert.match(a, /^[0-9a-f]{24}$/);
  assert.equal(a, await hmacHex("k1", "ip:1.2.3.4"));
  assert.notEqual(a, await hmacHex("k2", "ip:1.2.3.4"));
  assert.notEqual(a, await hmacHex("k1", "ip:1.2.3.5"));
  assert.equal((await hmacHex("k1", "x", 10)).length, 10);
});

test("writeAllowed: same-origin writes only", () => {
  const self = "http://localhost:8787";
  const w = (o) => writeAllowed({ method: "POST", selfOrigin: self, ...o });
  assert.equal(w({ secFetchSite: "same-origin" }), true);
  assert.equal(w({ secFetchSite: "same-origin", origin: self }), true);
  assert.equal(w({ secFetchSite: "cross-site" }), false);
  assert.equal(w({ secFetchSite: "same-site" }), false);
  assert.equal(w({ secFetchSite: "none" }), false);
  assert.equal(w({ origin: self }), true);
  assert.equal(w({ origin: "http://evil.example" }), false);
  assert.equal(w({}), false);
  assert.equal(w({ secFetchSite: "same-origin", origin: "http://evil.example" }), false);
  assert.equal(writeAllowed({ method: "PUT", selfOrigin: self }), false);
  assert.equal(writeAllowed({ method: "DELETE", selfOrigin: self, secFetchSite: "same-origin" }), true);
  assert.equal(writeAllowed({ method: "GET", selfOrigin: self }), true);
  assert.equal(writeAllowed({ method: "GET", selfOrigin: self, origin: "http://evil.example" }), false);
});

test("ipBucket", () => {
  assert.equal(ipBucket("203.0.113.9"), "203.0.113.9");
  assert.equal(ipBucket("::ffff:1.2.3.4"), "1.2.3.4");
  assert.equal(ipBucket("::FFFF:102:304"), "1.2.3.4");
  assert.equal(ipBucket("2001:db8:1:2:3:4:5:6"), "2001:db8:1:2::/64");
  assert.equal(ipBucket("2001:db8:1:2:aaaa:bbbb:cccc:dddd"), ipBucket("2001:0DB8:0001:0002::1"));
  assert.equal(ipBucket("2001:db8::1"), "2001:db8:0:0::/64");
  assert.equal(ipBucket("::1"), "0:0:0:0::/64");
  assert.equal(ipBucket("::"), "0:0:0:0::/64");
  assert.notEqual(ipBucket("2001:db8:1:2::1"), ipBucket("2001:db8:1:3::1"));
  assert.equal(ipBucket("[2001:db8:1:2::9]"), "2001:db8:1:2::/64");
});

test("blank braille is empty, emoji joiners survive, stray ones are stripped", () => {
  assert.equal(checkBody("\u2800\u2800\u2800").code, "too_short");
  for (const e of ["\u2764\uFE0F", "\u{1F937}\u200D\u2640\uFE0F", "\u{1F937}\u{1F3FD}\u200D\u2640\uFE0F", "\u{1F468}\u200D\u{1F469}\u200D\u{1F467}"]) {
    assert.equal(cleanBody(e), e, e);
  }
  assert.equal(cleanBody("te\u200Dst\uFE0F"), "test");
  assert.equal(cleanBody("a\u200D\u{1F600} \u{1F600}\u200Db"), "a\u{1F600} \u{1F600}b");
  assert.equal(checkBody("fu\u200Dck").code, "not_allowed");
});

test("cleanBody strips more invisibles and caps stacked marks", () => {
  assert.equal(cleanBody("la\u180F\uFFFC\u{1D173}\u{E0100}te"), "late");
  assert.equal(Array.from(cleanBody("q" + "\u0301".repeat(30))).length, 5);
});
