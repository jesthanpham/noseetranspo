import test from "node:test";
import assert from "node:assert/strict";
import { hasProfanity } from "../src/profanity-check.js";
import { checkBody } from "../src/guards.js";

test("profanity is caught with swaps, repeats, accents and French", () => {
  for (const s of ["what the fuck", "FUCK this bus", "this is sh1t", "such a b!tch", "f*ck", "sh*t", "fuuuuck", "fuckyou", "a55hole driver", "$hit service", "@ss", "f u c k", "f.u.c.k", "bullshit", "stupid assholes", "c0ck", "merde", "putain de bus", "enculé", "tabarnak", "Câlisse", "osti", "ostie de bus", "you are a nigger", "faggot", "kys", "fuuck",
  "fvck", "fu\u0441k", "\u0455hit", "f\u03c5ck", "f\u057dck", "\u{1F175}\u{1F184}\u{1F172}\u{1F17A}", "\u{1F1EB}\u{1F1FA}\u{1F1E8}\u{1F1F0}", "\u{1F1EB} \u{1F1FA} \u{1F1E8} \u{1F1F0}", "\u24d5\u24e4\u24d2\u24da", "\uff46\uff55\uff43\uff4b", "f  u  c  k", "f . u . c . k", "f-u-c-k", "s_h_i_t", "s h i t", "f uck", "fuc k", "s hit", "shi t", "c unt", "f#ck", "f_ck", "phuck", "fuq", "shyt", "biatch", "(f)(u)(c)(k)"]) {
    assert.equal(hasProfanity(s), true, s);
  }
});

test("ordinary words pass the profanity check", () => {
  for (const s of ["class", "Scunthorpe", "assess", "bass", "assassin", "classic assessment", "passenger", "Cockburn Street", "analysis", "peacock", "dickens", "Essex", "shiitake", "grass", "mass transit", "compass", "hello", "The 7 never shows up after 5 p.m.", "Cumberland", "Penistone", "Bitcoin", "tit for tat", "con artist", "snigger", "retire", "Sussex", "as soon as", "cul-de-sac but ok" === "x" ? "" : "bus class 101", "Rideau and Bank", "l'autobus est en retard", "tres lent", "Hurdman", "Route 455 was late", "at 455 pm", "Bus 5 hit the curb", "it's hit or miss", "The driver's hit the curb", "push it back", "a very slow bus", "I have a bus pass", "j'ai pu te voir", "la mer de glace", "ni que je sache", "vs the 95", "c'est nul", "j'ai attendu", "bus 455, 456 and 5", "\u0412\u0441\u0435\u0433\u0434\u0430 \u043e\u043f\u0430\u0437\u0434\u044b\u0432\u0430\u0435\u0442", "\u03a4\u03bf \u03bb\u03b5\u03c9\u03c6\u03bf\u03c1\u03b5\u03af\u03bf \u03ac\u03c1\u03b3\u03b7\u03c3\u03b5"]) {
    assert.equal(hasProfanity(s), false, s);
    assert.equal(checkBody(s).ok || checkBody(s).code === "too_short", true, s);
  }
});

test("reviewer false positives pass, and go die is caught", () => {
  for (const s of ["a traffic cone", "pros and cons", "Cris was driving", "en crise", "spicy", "spiced", "spices", "spicing", "the 455s are always late", "***** service", "stuck on a cul-de-sac", "two culs de sacs"]) {
    assert.equal(hasProfanity(s), false, s);
  }
  for (const s of ["go die", "just go  die", "conne", "crisse", "coons"]) assert.equal(hasProfanity(s), true, s);
});

test("times pass, glued and split slurs are caught", () => {
  for (const s of ["Le bus de 5h17 n'est jamais pass\u00e9", "snigger", "they sniggered", "cul-de-sac"]) assert.equal(hasProfanity(s), false, s);
  for (const s of ["niggerlover", "faggotry", "nig-ger", "nig.ger", "fu\u20e3ck"]) assert.equal(hasProfanity(s), true, s);
});
