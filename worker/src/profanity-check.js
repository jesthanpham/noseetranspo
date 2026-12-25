// Profanity matcher for comments. Pure, no I/O. Word list lives in profanity.js.
import { WORDS, CONTAINS } from "./profanity.js";
import { foldConfusables } from "./confusables.js";

const FOLD = { "0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "@": "a", "$": "s", "+": "t", "7": "t" };
const SUFFIXES = ["ing", "ers", "er", "ed", "es", "s", "y", "in"];

function collapseAll(w) { return w.replace(/(.)\1+/g, "$1"); }
function collapseTwo(w) { return w.replace(/(.)\1{2,}/g, "$1$1"); }

const PHRASES = [];
const SINGLE = new Set();
const FULL = new Set(); // letters collapsed to one each, only for words of 4+ letters so "ass" never becomes "as"
for (const w of WORDS) {
  if (w.includes(" ")) { PHRASES.push(w.replace(/ /g, "")); continue; }
  SINGLE.add(w);
  if (collapseAll(w).length >= 4) FULL.add(collapseAll(w));
}
// ordinary words that only hit because a listed word collapses onto them
const CLEAN = new Set(["cone", "cons", "cris", "crise"]);
const CLEAN_TOKENS = new Set(["spicy", "spiced", "spices", "spicing"]);
const WILD = WORDS.filter(w => !w.includes(" ") && w.length >= 4);

// lowercase, drop accents, undo common character swaps
export function foldForProfanity(text) {
  const s = String(text).normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase();
  // Swap digits and symbols for letters only inside a word that has a real letter or wildcard,
  // so a bus route like "455" stays a number instead of turning into "ass".
  return s.replace(/[a-z0-9@$+!*]+/g, w => {
    if (!/[a-z*]/.test(w) || /^\d+s$/.test(w) || /^\d+h\d*$/.test(w)) return w; // "the 455s" is a route too
    return w.replace(/(?<=[a-z])!(?=[a-z])/g, "i").replace(/[01345@$+7]/g, c => FOLD[c]);
  });
}

const APOS = /['\u2019]/;
// A run of single letters with messy separators: "f u c k", "f . u . c . k", "s_h_i_t".
// Not when touching an apostrophe, so "it's h i" style pieces never glue onto the letter before them.
const SPACED = /(?<![a-z'\u2019])(?:[a-z][\s.\-_*]+){2,}[a-z](?![a-z'\u2019])/g;

function tokensOf(folded) {
  const joined = folded
    .replace(SPACED, m => m.replace(/[\s.\-_*]+/g, ""))
    .replace(/(?<=[a-z])[#_](?=[a-z])/g, "*"); // "f#ck", "f_ck": a symbol inside a word is a wildcard
  const out = [];
  for (const chunk of joined.split(/[^a-z*'\u2019\s]+/)) { // digits and punctuation end a chunk
    const words = chunk.split(/\s+/).filter(Boolean);
    words.forEach((w, i) => {
      for (const part of w.split(/['\u2019]+/)) if (part) out.push(part);
      // One letter split off a word: "f uck", "shi t". Two multi-letter halves ("sh it") are never
      // joined, that would break real text. Words with an apostrophe never join ("it's hit", "l'autobus").
      const next = words[i + 1];
      if (next && !APOS.test(w + next) && (w.length === 1) !== (next.length === 1)) out.push(w + next);
    });
  }
  return out;
}

function wordHit(t) {
  if (CLEAN_TOKENS.has(t)) return false;
  const forms = [t];
  for (const suf of SUFFIXES) if (t.length > suf.length + 1 && t.endsWith(suf)) forms.push(t.slice(0, -suf.length));
  for (const f of forms) {
    if (SINGLE.has(f) || SINGLE.has(collapseTwo(f))) return true;
    const c = collapseAll(f);
    if (c.length >= 4 && FULL.has(c) && !CLEAN.has(f)) return true;
  }
  return false;
}

function tokenHit(t) {
  if (t.includes("*")) {
    if (t.length >= 4 && /[a-z]/.test(t) && WILD.some(w => w.length === t.length && [...t].every((ch, i) => ch === "*" || ch === w[i]))) return true;
    const plain = t.replace(/\*/g, "");
    return Boolean(plain) && wordHit(plain);
  }
  return wordHit(t);
}

export function hasProfanity(text) {
  // "cul-de-sac" is a street, not the listed French word
  const folded = foldForProfanity(foldConfusables(text)).replace(/\bculs?[\s-]+de[\s-]+sacs?\b/g, " ");
  const squashed = folded.replace(/\bsnigger/g, "snicker").replace(/[^a-z]/g, "");
  const asU = squashed.replace(/v/g, "u"); // "fvck": v standing in for u
  for (const c of CONTAINS) if (squashed.includes(c) || asU.includes(c)) return true;
  for (const p of PHRASES) if (p.length >= 8 && (squashed.includes(p) || asU.includes(p))) return true;
  if (/\bgo\s+die\b/.test(folded)) return true; // too short for the squashed phrase match above
  // "xx-yy" or "xx.yy": a listed word split by hyphens or periods
  for (const m of folded.match(/[a-z]+(?:[-.][a-z]+)+/g) || []) if (wordHit(m.replace(/[-.]/g, ""))) return true;
  for (const t of tokensOf(folded)) {
    if (tokenHit(t) || (t.includes("v") && tokenHit(t.replace(/v/g, "u")))) return true;
  }
  return false;
}
