// Small pure checks used by the API. No I/O in here so they can be unit tested with `node --test`.
import { hasLinkOrContact } from "./links.js";
import { hasProfanity, foldForProfanity } from "./profanity-check.js";
export { hasLinkOrContact, hasProfanity, foldForProfanity };

export const MIN_BODY = 2;
export const MAX_BODY = 200;
export const MAX_REQUEST_BYTES = 2048;
// Who is "one person": a browser (its random vote id). Votes, comments and likes are not limited by internet
// connection at all, because a residence or campus can put hundreds of riders behind one address.
// Only reports still count by connection, so one person with several browsers cannot hide a comment alone.
// Comments per browser per day. No shorter cooldown: the per-route cap and the daily cap do the work.
export const COMMENT_LIMITS = [
  { windowSec: 24 * 60 * 60, max: 20 },
];
// Comments one browser can have up on one route at a time. Deleting one frees a slot.
export const ROUTE_COMMENTS_MAX = 5;
export const VOTE_LIMIT = { windowSec: 60 * 60, max: 60 };
export const DUPLICATE_WINDOW_SEC = 24 * 60 * 60;
export const ROUTE_VOTE_LIMIT = { windowSec: 60 * 60, max: 100 };
export const GLOBAL_COMMENTS_PER_HOUR = 200;
export const REPORT_LIMIT = { windowSec: 60 * 60, max: 10 };
// Like or unlike changes on comments, per browser.
export const LIKE_LIMIT = { windowSec: 60 * 60, max: 60 };
export const TOP_COMMENTS_MAX = 10;
export const REPORTS_TO_HIDE = 3;
// New visit rows one connection can add in a day. High on purpose: a residence shares one address.
export const VISITS_PER_CONNECTION_PER_DAY = 200;

export const MESSAGES = {
  profanity: "Keep it clean: that wording isn't allowed.",
  link: "No links or contact details in comments.",
  tooShort: "Write at least 2 characters.",
  tooLong: "Keep it to 200 characters or fewer.",
  duplicate: "You already said that on this route.",
  slowDown: "That's your 20 comments for today. Try again tomorrow.",
  routeLimit: "You have 5 comments on this route. Delete one to post another.",
  slowDownVotes: "That is a lot of vote changes. Try again later.",
  routeBusy: "This route is getting a lot of votes right now. Try again later.",
  busy: "Lots of comments right now. Try again in a bit.",
  slowDownLikes: "That is a lot of likes. Try again in a bit.",
  slowDownReports: "That is a lot of reports. Try again later.",
};

// ---- voter and route ----

export function isValidVoter(v) {
  return typeof v === "string" && /^[A-Za-z0-9_-]{16,64}$/.test(v);
}

export function isValidRouteShape(r) {
  return typeof r === "string" && /^[A-Za-z0-9-]{1,8}$/.test(r);
}

// `known` is a Set of route numbers from data/routes.json.
export function isKnownRoute(r, known) {
  return isValidRouteShape(r) && known instanceof Set && known.has(r);
}

// ---- comment body ----

const ZERO_WIDTH = /[\u00AD\u034F\u061C\u115F\u1160\u17B4\u17B5\u180B-\u180F\u200B-\u200F\u202A-\u202E\u2060-\u206F\u2800\u3164\uFE00-\uFE0F\uFEFF\uFFA0\uFFF9-\uFFFC\u{1D173}-\u{1D17A}\u{E0100}-\u{E01EF}]/gu;
// The joiner and emoji-style selector stay when they are part of an emoji ("❤️", "🤷‍♀️").
const STRAY_JOINER = /(?<![\p{Extended_Pictographic}\p{Emoji_Modifier}]\uFE0F?)\u200D|\u200D(?!\p{Extended_Pictographic})/gu;
const STRAY_SELECTOR = /(?<!\p{Extended_Pictographic})\uFE0F/gu;
// Invisible tag characters, except where they spell out a flag after U+1F3F4 (England, Scotland, Wales).
const STRAY_TAG = /(?<!\u{1F3F4}[\u{E0020}-\u{E007F}]{0,6})[\u{E0000}-\u{E007F}]/gu;
const CONTROL = /[\u0000-\u001F\u007F-\u009F]/g;

// Normalise, strip invisible characters, collapse whitespace, trim.
export function cleanBody(raw) {
  if (typeof raw !== "string") return "";
  let s = raw.normalize("NFKC");
  s = s.replace(/[\t\n\r\u2028\u2029\u0085]/g, " ");
  s = s.replace(CONTROL, "").replace(ZERO_WIDTH, c => (c === "\u200D" || c === "\uFE0F" ? c : ""));
  s = s.replace(STRAY_SELECTOR, "").replace(STRAY_JOINER, "").replace(STRAY_TAG, "");
  s = s.replace(/(\p{M}{4})\p{M}+/gu, "$1"); // "zalgo" stacks would spill over other comments
  s = s.replace(/\s+/g, " ").trim();
  return s;
}

export function bodyLength(s) {
  return Array.from(s).length;
}

// Returns {ok:true, body} or {ok:false, code, message}. Never says which word matched.
export function checkBody(raw) {
  const body = cleanBody(raw);
  const n = bodyLength(body);
  if (n < MIN_BODY) return { ok: false, code: "too_short", message: MESSAGES.tooShort };
  if (n > MAX_BODY) return { ok: false, code: "too_long", message: MESSAGES.tooLong };
  if (hasLinkOrContact(body)) return { ok: false, code: "no_links", message: MESSAGES.link };
  if (hasProfanity(body)) return { ok: false, code: "not_allowed", message: MESSAGES.profanity };
  return { ok: true, body };
}

// ---- rate limits (pure part: decide from counts the caller read from the database) ----

// counts: [{windowSec, count}] aligned with COMMENT_LIMITS
export function commentLimited(counts) {
  return COMMENT_LIMITS.some((l, i) => (counts[i] || 0) >= l.max);
}
export function voteLimited(count) {
  return count >= VOTE_LIMIT.max;
}

// ---- days ----

const TORONTO = new Intl.DateTimeFormat("en-US", { timeZone: "America/Toronto", year: "numeric", month: "2-digit", day: "2-digit" });

// The calendar date in Ottawa at this moment, as YYYY-MM-DD.
export function torontoDay(date) {
  const p = {};
  for (const part of TORONTO.formatToParts(date)) p[part.type] = part.value;
  return `${p.year}-${p.month}-${p.day}`;
}

// A YYYY-MM-DD date moved by whole calendar days. Done in UTC, so daylight saving cannot shift it.
export function addDays(day, n) {
  const d = new Date(day + "T00:00:00Z");
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}

// ---- request checks ----

// POST, PUT and DELETE must come from this site: Sec-Fetch-Site same-origin, or (header absent) an Origin equal to our own.
// Any request whose Origin is present and different is refused.
export function writeAllowed({ method, secFetchSite, origin, selfOrigin }) {
  if (origin && origin !== selfOrigin) return false;
  if (!["POST", "PUT", "DELETE"].includes(String(method).toUpperCase())) return true;
  if (secFetchSite) return secFetchSite === "same-origin";
  return !!origin && origin === selfOrigin;
}

// IPv4 stays as is. IPv6 is cut to its /64 (first four groups); ::ffff:1.2.3.4 counts as the IPv4.
export function ipBucket(ip) {
  let s = String(ip).trim().toLowerCase().replace(/^\[|\]$/g, "").replace(/%.*$/, "");
  if (!s.includes(":")) return s;
  let tail = [];
  const v4 = /(\d+)\.(\d+)\.(\d+)\.(\d+)$/.exec(s);
  if (v4) {
    const [a, b, c, d] = v4.slice(1).map(Number);
    s = s.slice(0, v4.index) + ((a << 8) | b).toString(16) + ":" + ((c << 8) | d).toString(16);
  }
  const [head, rest] = s.split("::");
  const h = head ? head.split(":") : [];
  tail = rest === undefined ? [] : rest ? rest.split(":") : [];
  const groups = rest === undefined ? h : [...h, ...Array(Math.max(0, 8 - h.length - tail.length)).fill("0"), ...tail];
  if (groups.length === 8 && groups.slice(0, 5).every(g => parseInt(g, 16) === 0) && parseInt(groups[5], 16) === 0xffff) {
    const hi = parseInt(groups[6], 16), lo = parseInt(groups[7], 16);
    return [hi >> 8, hi & 255, lo >> 8, lo & 255].join(".");
  }
  return groups.slice(0, 4).map(g => (parseInt(g, 16) || 0).toString(16)).join(":") + "::/64";
}

// ---- hashing and token compare ----

// HMAC-SHA256 keyed by `key`, hex, cut to `length` characters.
export async function hmacHex(key, message, length = 24) {
  const k = await crypto.subtle.importKey("raw", new TextEncoder().encode(String(key)), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const sig = await crypto.subtle.sign("HMAC", k, new TextEncoder().encode(String(message)));
  return Array.from(new Uint8Array(sig), b => b.toString(16).padStart(2, "0")).join("").slice(0, length);
}

export async function sha256Hex(text) {
  const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(buf), b => b.toString(16).padStart(2, "0")).join("");
}

// Compares SHA-256 digests of both strings, so length is not leaked either.
export async function safeEqual(a, b) {
  const [x, y] = await Promise.all([sha256Hex(String(a)), sha256Hex(String(b))]);
  let d = 0;
  for (let i = 0; i < x.length; i++) d |= x.charCodeAt(i) ^ y.charCodeAt(i);
  return d === 0;
}
