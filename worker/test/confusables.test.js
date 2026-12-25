import test from "node:test";
import assert from "node:assert/strict";
import { foldConfusables } from "../src/confusables.js";

const cp = (...c) => String.fromCodePoint(...c);

test("Cyrillic look-alikes fold to Latin", () => {
  assert.equal(foldConfusables(cp(0x430, 0x432, 0x441, 0x435, 0x451, 0x4bb, 0x456, 0x457, 0x458, 0x43a, 0x43c, 0x43d, 0x43e, 0x440, 0x455, 0x442, 0x443, 0x445, 0x501, 0x51b, 0x51d, 0x438)), "abceehiijkmhopstyxdqwu");
  assert.equal(foldConfusables(cp(0x41d, 0x420, 0x421, 0x412, 0x41c)), "HPCBM");
});

test("Greek look-alikes fold to Latin", () => {
  assert.equal(foldConfusables(cp(0x3b1, 0x3b2, 0x3b5, 0x3b9, 0x3ba, 0x3bf, 0x3c1, 0x3c4, 0x3c5, 0x3bd, 0x3c7, 0x3bc, 0x3b7)), "abeikoptuvxun");
  assert.equal(foldConfusables(cp(0x397, 0x3a1, 0x3a4, 0x3a7, 0x39d, 0x392)), "HPTXNB");
  assert.equal(foldConfusables(cp(0x3cc)).normalize("NFD")[0], "o"); // accented Greek keeps its base letter mapped
});

test("Armenian look-alikes fold to Latin", () => {
  assert.equal(foldConfusables(cp(0x585, 0x57d, 0x570, 0x578, 0x566, 0x581, 0x575, 0x561)), "ouhnqgjw");
});

test("Latin specials and small capitals fold to plain letters", () => {
  assert.equal(foldConfusables(cp(0x131, 0x142, 0xf8, 0x111, 0x192, 0x251, 0x261)), "ilodfag");
  assert.equal(foldConfusables(cp(0x1d00, 0x299, 0x1d04, 0x1d05, 0x1d07, 0xa730, 0x262, 0x29c, 0x26a, 0x1d0a, 0x1d0b, 0x29f, 0x1d0d, 0x274, 0x1d0f, 0x1d18, 0xa7af, 0x280, 0xa731, 0x1d1b, 0x1d1c, 0x1d20, 0x1d21, 0x28f, 0x1d22)), "abcdefghijklmnopqrstuvwyz");
});

test("enclosed alphabets fold to plain letters", () => {
  const ranges = [0x249c, 0x1f110, 0x1f150, 0x1f170, 0x1f1e6, 0x24b6, 0x24d0, 0x1f130];
  for (const start of ranges) {
    let s = "";
    for (let i = 0; i < 26; i++) s += cp(start + i);
    assert.equal(foldConfusables(s), "abcdefghijklmnopqrstuvwxyz", start.toString(16));
  }
});

test("everything else is untouched", () => {
  for (const s of ["", "Hello, World 123 !?", "caf\u00e9 \u00e0 l'\u00e9t\u00e9", "455 @ $ + 0", "\u4e2d\u6587 \u0434", "emoji \ud83d\ude80"]) {
    assert.equal(foldConfusables(s), s);
  }
});
