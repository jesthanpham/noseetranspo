// Folds look-alike letters (Cyrillic, Greek, Armenian, small caps, enclosed and regional-indicator
// letters) to plain Latin. Everything else (digits, punctuation, real Latin letters, accents) is left alone.
// Chosen by what the glyph looks like, so Cyrillic Н becomes H and Cyrillic у becomes y.

// "hexcode letter" pairs. Hex keeps the table free of look-alike characters that are easy to mistype.
const TABLE = `
0430 a 0432 b 0441 c 0435 e 0451 e 04bb h 0456 i 0457 i 0458 j 043a k 043c m 043d h 043e o 0440 p
0455 s 0442 t 0443 y 0445 x 0501 d 051b q 051d w 0438 u 050d g 0475 v 04af y
0410 A 0412 B 0421 C 0415 E 0401 E 04ba H 0406 I 0407 I 0408 J 041a K 041c M 041d H 041e O 0420 P
0405 S 0422 T 0423 Y 0425 X 0500 D 051a Q 051c W 0418 U
03b1 a 03b2 b 03b3 y 03b5 e 03b7 n 03b9 i 03ba k 03bc u 03bd v 03bf o 03c1 p 03c4 t 03c5 u 03c7 x 03c9 w 03f2 c
0391 A 0392 B 0395 E 0396 Z 0397 H 0399 I 039a K 039c M 039d N 039f O 03a1 P 03a4 T 03a5 Y 03a7 X 03f9 C
0585 o 057d u 0570 h 0578 n 0566 q 0581 g 0575 j 0561 w 057c n 0584 p
0555 O 054d U 0548 U 053c L 0545 J
0131 i 0142 l 00f8 o 0111 d 0192 f 0251 a 0261 g 0138 k 0127 h 0167 t 0269 i 0237 j
0141 L 00d8 O 0110 D 0126 H 0166 T
1d00 a 0299 b 1d04 c 1d05 d 1d07 e a730 f 0262 g 029c h 026a i 1d0a j 1d0b k 029f l 1d0d m 0274 n
1d0f o 1d18 p a7af q 0280 r a731 s 1d1b t 1d1c u 1d20 v 1d21 w 028f y 1d22 z
`;
const MAP = new Map();
const words = TABLE.trim().split(/\s+/);
for (let i = 0; i < words.length; i += 2) MAP.set(parseInt(words[i], 16), words[i + 1]);

// Alphabets that sit in 26 consecutive code points, A to Z. NFKD turns some of these into "(a)" or
// leaves them alone, so they are handled here, before any normalizing.
const RUNS = [0x249c, 0x24b6, 0x24d0, 0x1f110, 0x1f130, 0x1f150, 0x1f170, 0x1f1e6];
for (const start of RUNS) for (let i = 0; i < 26; i++) MAP.set(start + i, String.fromCharCode(97 + i));
// filled and dingbat circled digits, which NFKC leaves alone
for (const start of [0x24f5, 0x2776, 0x2780, 0x278a]) for (let i = 0; i < 9; i++) MAP.set(start + i, String(i + 1));
MAP.set(0x24ff, "0");

export function foldConfusables(text) {
  let out = "";
  for (const ch of String(text)) { // by code point, so astral letters stay whole
    const cp = ch.codePointAt(0);
    if (MAP.has(cp)) { out += MAP.get(cp); continue; }
    // accented look-alike (Greek ό, Cyrillic й): fold the base letter and keep the accent for NFKD to strip
    const d = ch.normalize("NFD");
    const base = d !== ch ? MAP.get(d.codePointAt(0)) : undefined;
    out += base ? base + d.slice(String.fromCodePoint(d.codePointAt(0)).length) : ch;
  }
  return out;
}
