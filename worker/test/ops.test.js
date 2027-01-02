// The /ops page's states, from hand-written data. The numbers below are made up and small on purpose.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  NO_DATA, adherenceSection, chart, day, narrowLines, headline, healthSection, isStale, min, page, render, runtimeSection, stopName, viewFrom,
} from "../../site/assets/ops.js";

const NOW = new Date("2027-03-10T18:00:00Z"); // 13:00 in Toronto
const WIDTH = 1192;

const cell = (o = {}) => ({
  stop_id: "a", to_stop_id: "b", from_stop_name: "ALPHA / MAIN", to_stop_name: "BRAVO 2A", band: "mid",
  row_order: 1001, in_main_pattern: true, scheduled_trips: 44, trips: 41, days: 4, first_date: "2027-03-02", last_date: "2027-03-08",
  scheduled_median_s: 300, observed_median_s: 444, observed_p85_s: 510, excess_median_s: 126, excess_p85_s: 200,
  from_lateness_median_s: 30, meets_minimum: true, is_held: false, runs_over: true, too_little_time: true,
  more_time_than_needed: false, ...o,
});
const quiet = (o = {}) => cell({ excess_median_s: 6, runs_over: false, too_little_time: false, ...o });
const few = (o = {}) => quiet({ trips: 12, days: 2, meets_minimum: false, ...o });
const row = (o = {}) => ({ band: "mid", stop_id: null, stop_name: null, row_order: null, in_main_pattern: null, arrivals: 200, pct_early: 0.2, pct_on_time: 0.7, pct_late: 0.1, ...o });
const dir = (route, n, o = {}) => ({ route, dir: n, headsigns: ["North End"], headline: { rule: "not_enough" }, cells: [], adherence: [], ...o });

function fixture(o = {}) {
  return {
    meta: {
      generated_at: "2027-03-10T17:00:00+00:00", newest_loaded_day: "2027-03-09", newest_loaded_day_complete: true,
      latest_complete_day: "2027-03-09", window_days: 10, lookback_days: 45, min_trips: 30, min_days: 3, floor_s: 60,
      hold_s: -60, on_time_early_s: -60, on_time_late_s: 300, ...o.meta,
    },
    window: { days: ["2027-03-02", "2027-03-03", "2027-03-08", "2027-03-09"], enough: true, ...o.window },
    default: { route: "6", dir: 1, band: "pm" },
    directions: ["6", "7", "11", "88"].flatMap((r) => [0, 1].map((n) =>
      r === "7" && n === 0
        ? dir(r, n, { headsigns: ["North End", "Harbour"], headline: { rule: "segment", cell: cell({ band: "eve" }) }, cells: [cell(), cell({ band: "eve" })], adherence: [row()] })
        : dir(r, n))),
    health: {
      service_date: "2027-03-09", good_polls: 1431, expected_polls: 1440, gap_minutes: 9, stale_polls: 0, low_polls: 2,
      live_trip_ids: 7000, unmatched_trip_ids: 61, relabelled_trips: 5, timepoints: 28000, timepoints_without_arrival: 350, ...o.health,
    },
    excluded: [{ from_date: "2027-02-15", to_date: "2027-02-15", reason: "Family Day" }, { from_date: "2027-03-15", to_date: "2027-03-19", reason: "March break" }],
  };
}
const text = (html) => html.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");
const d7 = (o = {}) => ({ ...fixture().directions[2], ...o });
const quietly = (fn) => { const { error } = console; console.error = () => {}; try { return fn(); } finally { console.error = error; } };

// --- headline ---

test("rule 1: one sentence names the segment, the line below has the cell's own figures, dates and counts", () => {
  assert.deepEqual(headline(d7(), fixture()), {
    sentence: "Route 7 to North End / Harbour, evening, runs 2.1 min over schedule between Alpha / Main and Bravo 2A.",
    figures: "Median scheduled 5.0 min · observed median 7.4 · 85th percentile 8.5 · median excess 2.1 · n=41 trips on 4 weekdays, 2 Mar to 8 Mar 2027",
  });
  const over = d7({ headline: { rule: "segment", cell: cell({ first_date: "2026-12-18", last_date: "2027-01-05" }) } });
  assert.match(headline(over, fixture()).figures, /, 18 Dec 2026 to 5 Jan 2027$/); // both years when they differ
});

test("rule 2 says nothing runs over, and owns up to holding", () => {
  const h = { rule: "none_over", cells: 9, over_but_held: 0, first_date: "2027-03-02", last_date: "2027-03-09" };
  const says = (o) => headline(d7({ headline: { ...h, ...o } }), fixture());
  assert.deepEqual(says({}), {
    sentence: "Route 7 to North End / Harbour: no measured segment runs a median of a minute or more over its scheduled runtime.",
    figures: "9 segment and band cells measured · weekdays, 2 Mar to 9 Mar 2027",
  });
  assert.deepEqual(says({ over_but_held: 2 }), {
    sentence: "Route 7 to North End / Harbour: no measured segment needs more time; it runs a median of a minute or more over its scheduled runtime only where the median bus arrives early and waits.",
    figures: "2 of 9 segment and band cells run a minute or more over · weekdays, 2 Mar to 9 Mar 2027",
  });
  assert.match(says({ over_but_held: 1 }).figures, /^1 of 9 segment and band cells runs /);
});

test("rule 3: no cell meets the minimum, and the table still lists the cells with their counts", () => {
  const d = d7({ headline: { rule: "not_enough" }, cells: [few()] });
  assert.deepEqual(headline(d, fixture()), {
    sentence: "Not enough weekday data yet for route 7 to North End / Harbour.",
    figures: "A segment needs at least 30 trips on 3 weekdays.",
  });
  const html = text(runtimeSection(d, "mid", fixture(), WIDTH));
  assert.match(html, /Alpha \/ Main to Bravo 2A fewer than 30 trips \(12 on 2 days\) 12 of 44/);
});

test("the legend and the figures keep the technical terms", () => {
  const html = text(page(fixture(), { route: "7", dir: 0, band: "mid" }, NOW, WIDTH));
  assert.match(html, /scheduled \(median\) &nbsp; observed median, line to the 85th percentile/);
  assert.doesNotMatch(html, /typical|slow trips [\d(]/i);
});

// --- the runtime table's columns ---

const columns = (html) => [...html.match(/<thead>.*?<\/thead>/s)[0].matchAll(/<th [^>]*>(.*?)<\/th>/g)].map((m) => m[1]).filter(Boolean);
const mixed = d7({ cells: [cell(), quiet({ more_time_than_needed: true, excess_p85_s: -70 }), few(), cell({ in_main_pattern: false })] });

test("a narrow screen keeps three columns behind the More columns button", () => {
  const shown = (more) => runtimeSection(mixed, "mid", fixture(), 852, more);
  const few5 = ["Segment", "Scheduled, median, min", "Observed, median, min", "Excess, median, min", "Trips measured, of scheduled"];
  assert.deepEqual(columns(shown(false)), few5);
  assert.deepEqual(columns(shown(true)), [...few5.slice(0, 3), "Observed, 85th pct, min", few5[3], "Lateness at from-stop, median, min", few5[4], "Days"]);
  assert.match(shown(false), /<button type="button"[^>]* aria-pressed="false">More columns<\/button>/);
  assert.match(shown(true), /<button type="button"[^>]* aria-pressed="true">More columns<\/button>/);
  assert.match(text(shown(true)), /5\.0 7\.4 8\.5 \+2\.1 \+0\.5 41 of 44 4/);
  assert.match(text(shown(true)), /85th pct excess −1\.2 min/);
  assert.doesNotMatch(text(shown(false)), /85th pct excess/);
});

test("a wide screen shows every column and has no More columns button", () => {
  for (const more of [false, true]) {
    const html = runtimeSection(mixed, "mid", fixture(), WIDTH, more);
    assert.deepEqual(columns(html), ["Segment", "Scheduled, median, min", "Observed, median, min", "Observed, 85th pct, min", "Excess, median, min",
      "Lateness at from-stop, median, min", "Trips measured, of scheduled", "Days"]);
    assert.doesNotMatch(html, /More columns/);
    assert.match(text(html), /Bravo 2A 5\.0 7\.4 8\.5 \+2\.1 \+0\.5 41 of 44 4 too little time/);
    assert.match(text(html), /85th pct excess −1\.2 min/);
  }
});

test("every runtime row spans the same columns, and a narrow screen has the flag under the name", () => {
  for (const width of [358, 852, WIDTH]) for (const more of [false, true]) {
    const html = runtimeSection(mixed, "mid", fixture(), width, more);
    const want = (more || width === WIDTH ? 8 : 5) + (width === WIDTH ? 1 : 0);
    for (const tr of html.match(/<tr.*?<\/tr>/gs)) {
      const span = [...tr.matchAll(/<t[hd]([^>]*)>/g)].reduce((n, m) => n + Number(m[1].match(/colspan="(\d+)"/)?.[1] ?? 1), 0);
      assert.equal(span, want, tr);
    }
    assert.equal(/Bravo 2A<div class="under-name"><span class="flag over">too little time/.test(html), width !== WIDTH);
  }
});

// --- view ---

test("the URL picks the view; a bad route or direction gives the whole default view", () => {
  const data = fixture();
  assert.deepEqual(viewFrom("?route=7&dir=0&band=am", data), { route: "7", dir: 0, band: "am" });
  for (const bad of ["", "?route=95&dir=0&band=am", "?route=7&band=am", "?route=7&dir=2&band=am", "?dir=0&band=am", "?route=7&dir=&band=am"]) {
    assert.deepEqual(viewFrom(bad, data), { route: "6", dir: 1, band: "pm" }, bad);
  }
});

test("a bad or missing band gives that direction's headline band, or midday", () => {
  const data = fixture();
  for (const band of ["", "&band=night", "&band=toString"]) {
    assert.equal(viewFrom(`?route=7&dir=0${band}`, data).band, "eve");
    assert.equal(viewFrom(`?route=11&dir=0${band}`, data).band, "mid");
  }
});

// --- cells and rows under their minimum ---

test("a cell under its minimum shows its counts, no numbers and no mark", () => {
  const html = runtimeSection(d7({ cells: [cell(), few(), few({ trips: 35 })] }), "mid", fixture(), WIDTH);
  assert.match(text(html), /fewer than 30 trips \(12 on 2 days\) 12 of 44/);
  assert.match(text(html), /fewer than 3 days \(35 on 2 days\) 35 of 44/);
  const svg = chart([few()], fixture().meta, WIDTH);
  assert.doesNotMatch(svg, /class="dot"/);
  assert.match(svg, /fewer than 30 trips \(12 on 2 days\)/);
});

test("highlights carry words, and a held cell is explained and not highlighted", () => {
  const html = runtimeSection(
    d7({ cells: [cell(), quiet({ more_time_than_needed: true, excess_median_s: -130 }), cell({ is_held: true, too_little_time: false, from_lateness_median_s: -95 })] }),
    "mid", fixture(), WIDTH, true,
  );
  assert.equal(html.match(/flag over/g).length, 1);
  assert.equal(html.match(/flag under/g).length, 1);
  assert.match(html, /<text[^>]*>\+2\.1 arrives early and waits<\/text>/); // the chart says it too
  assert.match(text(html), /\+2\.1 −1\.6 41 of 44 4 arrives early and waits/);
});

test("other stopping patterns come under their own subheading, once", () => {
  const html = runtimeSection(d7({ cells: [cell(), quiet({ in_main_pattern: false }), quiet({ in_main_pattern: false })] }), "mid", fixture(), WIDTH);
  assert.equal(html.match(/Other stopping patterns/g).length, 2); // the chart and the table
});

test("an adherence row under 30 arrivals has its count and no percentages", () => {
  const html = text(adherenceSection(d7({ adherence: [row({ arrivals: 29, pct_early: null, pct_on_time: null, pct_late: null })] }), "mid", fixture()));
  assert.match(html, /Midday fewer than 30 arrivals 29/);
  assert.doesNotMatch(html, /\d%|\d\.\d/);
});

// --- honest states ---

test("a missing or malformed file shows one message and nothing else", () => {
  quietly(() => {
    for (const bad of [null, {}, [], "x", { meta: {} }, { ...fixture(), directions: [] }, { ...fixture(), window: {} }, { ...fixture(), excluded: undefined }]) {
      assert.equal(render(bad, "", NOW, WIDTH), NO_DATA);
    }
    const hole = fixture();
    hole.directions[2].cells[0].observed_median_s = null;
    assert.equal(render(hole, "?route=7&dir=0&band=mid", NOW, WIDTH), NO_DATA);
  });
});

test("too few weekdays: sections 1 to 3 say so with the days that qualified, and health still shows", () => {
  const data = fixture({ window: { days: ["2027-03-02"], enough: false } });
  const html = page(data, { route: "7", dir: 0, band: "mid" }, NOW, WIDTH);
  assert.equal(text(html).match(/Not enough weekdays yet\. This needs 3 weekdays, without holidays, school breaks or incomplete days\. Qualified so far: 2 Mar 2027\./g).length, 3);
  assert.match(text(html), /1,431 of 1,440 expected polls were good, 9 gap minutes/);
  assert.doesNotMatch(html, /<svg viewBox="0 0 1192|Weekdays 2 Mar/);
  assert.match(headline(d7(), fixture({ window: { days: [], enough: false } })).figures, /None has qualified so far/);
});

test("stale after 36 hours, or when the newest day is over 2 days old, with everything still shown", () => {
  const at = (meta) => isStale(fixture({ meta }), NOW);
  assert.equal(at({ generated_at: "2027-03-09T06:00:00Z" }), false); // 36 hours
  assert.equal(at({ generated_at: "2027-03-09T05:59:59Z" }), true);
  assert.equal(at({ newest_loaded_day: "2027-03-08" }), false);
  assert.equal(at({ newest_loaded_day: "2027-03-07" }), true);
  // 23:30 in Toronto is already tomorrow in UTC.
  assert.equal(isStale(fixture({ meta: { generated_at: "2027-03-11T03:00:00Z", newest_loaded_day: "2027-03-08" } }), new Date("2027-03-11T04:30:00Z")), false);
  const html = page(fixture({ meta: { newest_loaded_day: "2027-03-07" } }), { route: "7", dir: 0, band: "mid" }, NOW, WIDTH);
  assert.match(text(html), /These numbers are out of date\. Generated 10 Mar 2027, 12:00 Toronto time/);
  assert.match(text(html), /runs 2\.1 min over schedule/);
  assert.doesNotMatch(page(fixture(), { route: "7", dir: 0, band: "mid" }, NOW, WIDTH), /out of date/);
});

test("health says when its day is over a week old, and when a newer day is incomplete", () => {
  const html = (meta) => text(healthSection(fixture({ meta }), NOW));
  assert.match(html({ latest_complete_day: "2027-03-02" }), /2 Mar 2027, is more than 7 days ago/);
  assert.doesNotMatch(html({ latest_complete_day: "2027-03-03" }), /more than 7 days ago/);
  assert.match(html({ newest_loaded_day: "2027-03-10", newest_loaded_day_complete: false }), /10 Mar 2027 is loaded but incomplete/);
  assert.doesNotMatch(html({}), /incomplete/);
});

test("health shows a real 0 as 0 and an unknown as not counted", () => {
  const html = text(healthSection(fixture({ health: { low_polls: null, relabelled_trips: null, unmatched_trip_ids: null, live_trip_ids: null } }), NOW));
  assert.match(html, /Stale polls 0 /);
  assert.match(html, /Low polls not counted/);
  assert.match(html, /so a nearly empty one could pass/); // good polls can't claim more than was checked
  assert.match(text(healthSection(fixture(), NOW)), /Good means fresh and not nearly empty/);
  assert.match(html, /another trip's label not counted/);
  assert.match(html, /not in the schedule not counted/);
  assert.match(text(healthSection({ ...fixture(), health: null }, NOW)), /No data health figures for a complete day yet/);
});

test("one missing field in meta, window or health shows the one message", () => {
  quietly(() => {
    const broken = (path) => { const f = fixture(); const [a, b] = path.split("."); if (b) delete f[a][b]; else delete f[a]; return f; };
    const fields = [...Object.keys(fixture().meta).map((k) => `meta.${k}`), "window.days", "window.enough", "health", "meta", "window"];
    assert.ok(fields.includes("meta.newest_loaded_day") && fields.includes("meta.hold_s"));
    for (const f of fields) assert.equal(render(broken(f), "?route=7&dir=0&band=mid", NOW, WIDTH), NO_DATA, f);
    for (const k of ["generated_at", "newest_loaded_day", "min_trips"]) {
      for (const bad of [null, "soon", {}]) assert.equal(render(fixture({ meta: { [k]: bad } }), "", NOW, WIDTH), NO_DATA, k);
    }
  });
  assert.notEqual(render(fixture(), "?route=7&dir=0&band=mid", NOW, WIDTH), NO_DATA);
  assert.notEqual(render({ ...fixture({ meta: { latest_complete_day: null } }), health: null }, "", NOW, WIDTH), NO_DATA);
});

// --- the chart when it is narrow ---

const LONG = { from_stop_name: "WAJASHK / ALGONQUIN COLLEGE RESIDENCE", to_stop_name: "QUEENSWAY CARLETON / EMERGENCY" };
const held = (o = {}) => cell({ is_held: true, too_little_time: false, ...o });
const spare = (o = {}) => quiet({ more_time_than_needed: true, excess_median_s: -130, ...o });

// The text boxes of a chart, with a width per letter that is wide for 13px type.
const boxes = (svg) => [...svg.matchAll(/<text([^>]*)>([^<]*)<\/text>/g)].map(([, attrs, words]) => {
  const num = (name) => Number(attrs.match(new RegExp(` ${name}="([^"]*)"`))[1]);
  const w = words.replace(/&#\d+;/g, "x").length * 7;
  const x = num("x") - (/text-anchor="end"/.test(attrs) ? w : /text-anchor="middle"/.test(attrs) ? w / 2 : 0);
  return { words, x, right: x + w, y: num("y") };
});

for (const width of [358, 720, 852, 976, 1192]) {
  test(`at ${width} px the chart prints the flag words and no text runs into other text`, () => {
    const svg = chart([cell(LONG), spare(LONG), held(LONG), few(LONG), cell(), held({ in_main_pattern: false }), few({ trips: 35 })], fixture().meta, width);
    const shown = svg.replace(/<title>.*?<\/title>/g, "");
    for (const words of ["too little time", "more time than needed", "arrives early and waits", "fewer than 30 trips", "fewer than 3 days"]) {
      assert.ok(shown.includes(words), words);
    }
    const all = boxes(svg);
    for (const b of all) assert.ok(b.x >= -3 && b.right <= width + 3, `${b.words} leaves the chart: ${b.x} to ${b.right}`);
    for (const [i, a] of all.entries()) for (const b of all.slice(i + 1)) {
      assert.ok(Math.abs(a.y - b.y) >= 13 || a.right <= b.x || b.right <= a.x, `"${a.words}" runs into "${b.words}"`);
    }
  });
}

test("axis labels keep apart whatever the longest runtime is", () => {
  for (const width of [358, 720, 976, 1192]) for (let p85 = 60; p85 <= 3000; p85 += 60) {
    const axis = boxes(chart([quiet({ observed_p85_s: p85, observed_median_s: 50, scheduled_median_s: 50 })], fixture().meta, width)).filter((b) => b.y === 13 && /^\d+( min)?$/.test(b.words));
    assert.ok(axis.length >= 2);
    for (const [i, b] of axis.slice(1).entries()) assert.ok(b.x - axis[i].right >= 4, `${width} px, ${p85} s: ${axis[i].words} and ${b.words}`);
  }
});

test("a long name breaks before \"to\", a short one stays whole", () => {
  const { meta } = fixture();
  const lines = (c) => narrowLines(c, meta, 358).map((l) => [l.left, l.right]);
  assert.deepEqual(lines(cell()), [["Alpha / Main to Bravo 2A", "+2.1"], ["", "too little time"]]);
  assert.deepEqual(lines(quiet()), [["Alpha / Main to Bravo 2A", "+0.1"]]);
  assert.deepEqual(lines(quiet(LONG)), [["Wajashk / Algonquin College Residence", "+0.1"], ["to Queensway Carleton / Emergency", ""]]);
  assert.deepEqual(lines(held(LONG)).map((l) => l[1]), ["+2.1", "", "arrives early and waits"]);
});

test("every adherence row has the same cells, with or without the bars", () => {
  const stop = (o) => row({ stop_id: "a", stop_name: "ALPHA", in_main_pattern: true, ...o });
  const html = adherenceSection(d7({ adherence: [row(), row({ band: "pm", arrivals: 3 }), stop(), stop({ in_main_pattern: false, arrivals: 4 })] }), "mid", fixture());
  for (const tr of html.match(/<tr.*?<\/tr>/gs)) {
    const cells = [...tr.matchAll(/<t[hd]([^>]*)>/g)].map((m) => m[1]);
    const span = (list) => list.reduce((n, a) => n + Number(a.match(/colspan="(\d+)"/)?.[1] ?? 1), 0);
    assert.equal(span(cells), 6, tr);
    assert.equal(span(cells.filter((a) => !a.includes('class="bars"'))), 5, tr);
  }
});

// --- words ---

test("times round to a tenth without a minus zero, and dates and names read plainly", () => {
  assert.deepEqual([188, 0, -2, -90].map(min), ["3.1", "0.0", "0.0", "−1.5"]);
  assert.throws(() => min(null));
  assert.equal(day("2027-03-02"), "2 Mar 2027");
  assert.throws(() => day("soon"));
  assert.deepEqual(
    ["TUNNEY'S PASTURE E", "ST-LAURENT / MONTRÉAL", "BILLINGS BRIDGE 1A (A)", "BELL H.S  WEST", "LANSDOWNE TD PLACE", "Already Mixed"].map(stopName),
    ["Tunney's Pasture E", "St-Laurent / Montréal", "Billings Bridge 1A (A)", "Bell H.S West", "Lansdowne TD Place", "Already Mixed"],
  );
});

test("names from the feed are escaped", () => {
  const html = page(
    (() => { const f = fixture(); f.directions[2].headsigns = ["<img src=x>"]; f.directions[2].cells[0].from_stop_name = "<b>x"; return f; })(),
    { route: "7", dir: 0, band: "mid" }, NOW, WIDTH,
  );
  assert.doesNotMatch(html, /<img|<b>x/i);
});

test("the page names its files and the home page doesn't link to it", () => {
  const site = (f) => readFileSync(new URL(`../../site/${f}`, import.meta.url), "utf8");
  assert.match(site("ops.html"), /src="\/assets\/ops\.js"/);
  for (const f of ["index.html", "how-we-measure.html", "sitemap.xml"]) assert.doesNotMatch(site(f), /["/]ops["<.]/);
});
