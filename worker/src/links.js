// Link and contact-detail check for comments. Pure, no I/O.
// The text is folded first (look-alikes, disguised dots, spelled-out digits) so simple patterns can catch it.
import { foldConfusables } from "./confusables.js";

const GENERIC = "com|net|org|info|biz|app|dev|xyz|link|edu|gov|online|store|shop|club|site|tech|live|pro";
// a TLD is any two letters or one of the generic ones, and must not run on into more letters or digits
const TLD = "(?:" + GENERIC + "|[a-z]{2})(?![a-z0-9])";
// after a full stop and a space only TLDs that are not ordinary words count
const AFTER_SPACE_TLD = "(?:com|net|org|io|info|biz|xyz|gg|ly|tv|dev|edu|gov)(?![a-z0-9])";

const NUMBER_WORDS = {
  zero: 0, oh: 0, one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7, eight: 8, nine: 9,
  un: 1, une: 1, deux: 2, trois: 3, quatre: 4, cinq: 5, sept: 7, huit: 8, neuf: 9,
};
const NUMBER_WORD_RE = new RegExp("\\b(" + Object.keys(NUMBER_WORDS).join("|") + ")\\b", "g");

const LINK_RES = [
  /@/,
  /xn--/,
  /\bhttps?\s*(?::|\/\/)/,
  /:\s*\/\//,
  /\bwww\d?\s*\./,
  new RegExp("[a-z0-9-]\\.(?:" + GENERIC + "|[a-z]{2}|xn--)(?![a-z0-9])"), // tight: evil.com
  new RegExp("[a-z0-9-]\\s+\\.\\s*" + TLD), // space before the dot: evil . com
  new RegExp("[a-z0-9-]\\.\\s+" + AFTER_SPACE_TLD), // space after only: evil. com
  /[a-z0-9-]\.\s+(?!(?:to|or|in|on|of|at|if|is|it|as|by|no|so|we|he|be|us|do|up)\b)[a-z]{2}\/\S/, // evil. me/x
  /\b(?:dot|point)\s*(?:com|net|org|io|fr)\b/,
  /\bdot\s*(?:ca|co)\b/,
  /\b(?:bit\s*\.\s*ly|t\s*\.\s*me|wa\s*\.\s*me|tinyurl)\b/,
  /\b(?:gmail|hotmail|protonmail|icloud)\b/,
  /\bat\s+[a-z0-9-]+\s*(?:\.|dot)\s*[a-z]{2,}/,
];

const SOCIAL_RES = [
  /\b(?:my|mon|ma)\s+(?:insta|instagram|snap|snapchat|ig|tiktok|telegram|discord|whatsapp|handle|kik|wechat|facebook|fb|twitter|email|e-mail)\b/,
  /\b(?:ig|insta|instagram|snap|snapchat|tiktok|telegram|discord|whatsapp|wechat|kik)\s*:/,
  /\b(?:add|follow|dm|message|text)\s+me\b/,
  /\bhit\s+me\s+up\b/,
  /\bfind\s+me\s+on\b/,
  /\bhmu\b/,
  /\b(?:ajoute|ajoutez|ajouter|ecris|ecrivez|contacte|contactez)[\s-]+moi\b/,
];

function fold(text) {
  let s = foldConfusables(String(text)).normalize("NFKC").toLowerCase();
  s = s.replace(/%2e/g, ".").replace(/%2f/g, "/").replace(/%3a/g, ":").replace(/%40/g, "@");
  s = s.replace(/[\u3002\uff61\u2024\u00b7\u2022\u2219\u30fb]/g, ".");
  s = s.replace(/[[({<]\s*(?:\.|dot)\s*[\])}>]/g, ".");
  s = s.replace(/[[({<]\s*at\s*[\])}>]/g, "@");
  return s.normalize("NFD").replace(/\p{M}/gu, "");
}

// True when the text looks like a link, an email address, a social handle or a phone number.
export function hasLinkOrContact(text) {
  const s = fold(text);
  if (LINK_RES.some((re) => re.test(s)) || SOCIAL_RES.some((re) => re.test(s))) return true;
  // spelled-out digits become digits, then 7 or more digits in a row (spaces, dashes, dots, brackets, plus allowed)
  const digits = s.replace(NUMBER_WORD_RE, (w) => NUMBER_WORDS[w]);
  return /\+?\d(?:[\s\-.()]*\d){6,}/.test(digits);
}
