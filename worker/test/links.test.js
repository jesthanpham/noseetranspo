import test from "node:test";
import assert from "node:assert/strict";
import { hasLinkOrContact } from "../src/links.js";
import { checkBody } from "../src/guards.js";

test("links and contact details are caught", () => {
  for (const s of ["see http://x.co", "https://evil.example", "go to www.thing", "visit late.com now", "try bus.ca", "my site foo.io", "mail me a@b.org", "a@b.co", "foo dot com", "call 613-555-0199", "613 555 0199", "(613) 555.0199", "+1 613 555 0199", "6135550199", "613\u2013555\u20130199", "613\u2011555\u20110199", "613/555/0199", "name [at] mail"]) {
    assert.equal(hasLinkOrContact(s), true, s);
  }
});

test("disguised dots and domains are caught", () => {
  for (const s of ["evil . com", "evil .com", "evil (dot) com", "evil [dot] com", "evil dot com", "evil[.]com", "evil\u3002com", "evil\uff61com", "evil\u2024com", "evil%2Ecom", "evil%2ecom/x", "evil{dot}com", "evil point com", "evil.me", "evil.sh", "evil.bz", "evil.to", "x.xn--p1ai", "xn--e1afmkfd now", "bit . ly/x", "bit.ly/x", "tinyurl", "t.me/x", "evil. com", "evil. me/x", "http : //x", "www . evil"]) {
    assert.equal(hasLinkOrContact(s), true, s);
  }
});

test("email phrasing is caught", () => {
  for (const s of ["abc@gmail", "Meet @ 5", "abc at gmail", "abc (at) gmail", "abc [at] gmail", "send to hotmail", "my protonmail", "icloud works", "mail%40x"]) {
    assert.equal(hasLinkOrContact(s), true, s);
  }
});

test("social handle phrasing is caught", () => {
  for (const s of ["my insta is name", "my snap: name", "ig: name", "add me on snap", "follow me", "dm me", "hmu", "hit me up", "message me", "text me", "find me on tiktok", "my telegram", "my discord", "my handle is x", "mon insta", "ajoute moi", "ajoute-moi", "ecris moi", "\u00e9cris-moi"]) {
    assert.equal(hasLinkOrContact(s), true, s);
  }
});

test("spelled-out phone numbers are caught", () => {
  for (const s of ["six one three five five five zero one nine nine", "613 five five five 0199", "six un trois cinq cinq cinq zero un neuf neuf", "six-one-three five five five oh one nine nine", "S\u00cdX un trois cinq cinq cinq z\u00e9ro un neuf neuf"]) {
    assert.equal(hasLinkOrContact(s), true, s);
  }
});

test("ordinary sentences are not mistaken for links or phone numbers", () => {
  for (const s of [
    "Late again. Every day.", "It was late. In the evening, too.", "The 7 was 12 minutes late at 5:30.", "Route 95 and the 97 both skipped me.", "Waited 45 min. Then 2 came at once.", "Mr. Co. said so, 3.5 stars", "One bus came, then two more.", "I waited for one hour.", "En retard. Ca suffit.", "L'autobus est en retard. Encore.", "Bus was late... as usual", "5 p.m. and still nothing", "My phone said 5 min. It lied.", "Call me crazy but the 7 was on time", "The driver was great. So polite.", "OC Transpo's Instagram is useless", "No bus. No updates. Nothing.", "it's hit or miss", "I follow the 95 every day", "Text alerts never come", "No bus on 12/24 12/25",
  ]) {
    assert.equal(hasLinkOrContact(s), false, s);
  }
});

test("checkBody keeps the link message", () => {
  assert.equal(checkBody("see example.com").message, "No links or contact details in comments.");
});

test("sentence breaks are not obfuscated addresses", () => {
  for (const s of ["I waited at Hurdman. Never came.", "Stuck at Baseline. No bus.", "The bus didn't. Me neither.", "The bus didn\u2019t. Me neither."]) {
    assert.equal(hasLinkOrContact(s), false, s);
  }
  for (const s of ["abc at evil. com", "abc at evil dot zz", "t . me/x"]) assert.equal(hasLinkOrContact(s), true, s);
});

test("a comment of only invisible tag characters is refused", () => {
  assert.equal(checkBody("\u{E0041}\u{E0042}").ok, false);
  const scotland = "\u{1F3F4}\u{E0067}\u{E0062}\u{E0073}\u{E0063}\u{E0074}\u{E007F}";
  assert.equal(checkBody("go " + scotland).body, "go " + scotland);
});

test("dates and flags pass, odd phone separators and new TLDs are caught", () => {
  for (const s of ["Since Sept 15 2026 the 88 is always late", "No bus on 2026-12-24", "Still waiting for the 95.\u{1F1E8}\u{1F1E6}"]) assert.equal(hasLinkOrContact(s), false, s);
  for (const s of ["613,555,0199", "613*555*0199", "613|555|0199", "613~555~0199", "evil.casino", "evil dot gg"]) assert.equal(hasLinkOrContact(s), true, s);
});
