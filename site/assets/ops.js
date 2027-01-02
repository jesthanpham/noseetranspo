// /ops: turns /data/ops.json into the page. Everything that decides a number, a highlight or the headline
// was worked out in the daily run (dbt/models/ops, transit/export.py). This only words and draws it.
//
// Nothing here falls back to a made-up value: a number that is missing where one is needed throws, and the
// page then shows one message. The functions are exported for worker/test/ops.test.js.

export const BANDS = { am: "AM peak", mid: "midday", pm: "PM peak", eve: "evening" };
const BAND_BUTTONS = { am: "AM peak", mid: "Midday", pm: "PM peak", eve: "Evening" };
const BAND_HOURS = { am: "06:00 to 08:59", mid: "09:00 to 14:59", pm: "15:00 to 17:59", eve: "18:00 to 23:59" };
const AUDIT = "https://www.oagottawa.ca/media/ghlo0we2/audit-of-bus-service-planning-and-scheduling-final_secured.pdf";
const ZONE = "America/Toronto";

// --- words and numbers ---

export const esc = (s) => String(s).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

function finite(n) {
  if (typeof n !== "number" || !Number.isFinite(n)) throw new Error(`expected a number, got ${n}`);
  return n;
}

const noMinusZero = (s) => (/^-0(\.0+)?$/.test(s) ? s.slice(1) : s).replace("-", "−");
/** Seconds as minutes to one decimal. */
export const min = (s) => noMinusZero((finite(s) / 60).toFixed(1));
const signedMin = (s) => (min(s).startsWith("−") || min(s) === "0.0" ? min(s) : `+${min(s)}`);
const pct = (share) => (finite(share) * 100).toFixed(1);
const count = (n) => finite(n).toLocaleString("en-CA");
const plural = (n, one, many = `${one}s`) => `${count(n)} ${n === 1 ? one : many}`;

/** "2026-12-18" as "18 Dec 2026". */
export function day(iso) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(iso)) throw new Error(`expected a date, got ${iso}`);
  const [y, m, d] = iso.split("-").map(Number);
  const month = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][m - 1];
  return `${d} ${month} ${y}`;
}

/** Two dates as a range. The first one's year goes when it is the same: "18 Dec to 23 Dec 2026". */
const dates = (from, to) => `${from.slice(0, 4) === to.slice(0, 4) ? day(from).slice(0, -5) : day(from)} to ${day(to)}`;

const weekday = (iso) => new Date(`${iso}T12:00:00Z`).toLocaleDateString("en-CA", { weekday: "long", timeZone: "UTC" });

const clock = (iso) => {
  const parts = Object.fromEntries(
    new Intl.DateTimeFormat("en-CA", {
      timeZone: ZONE, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
    }).formatToParts(new Date(iso)).map((p) => [p.type, p.value]),
  );
  return `${day(`${parts.year}-${parts.month}-${parts.day}`)}, ${parts.hour}:${parts.minute} Toronto time`;
};

/** The feed's capitals in normal case. Bay letters and numbers (3B, W) and TD stay as they are. */
export const stopName = (raw) =>
  raw.replace(/\s+/g, " ").trim().replace(/[\p{L}\p{N}'’.]+/gu, (w) => {
    if (/\d/.test(w) || w.length === 1 || w === "TD" || /^(\p{L}\.)+\p{L}?$/u.test(w) || w !== w.toUpperCase()) return w;
    return w[0] + w.slice(1).toLowerCase();
  });

const segmentName = (c) => `${stopName(c.from_stop_name)} to ${stopName(c.to_stop_name)}`;
const towards = (d) => (d.headsigns.length ? `to ${d.headsigns.join(" / ")}` : `direction ${d.dir}`);

// --- which view ---

const direction = (data, route, dir) => data.directions.find((d) => d.route === String(route) && d.dir === Number(dir));
export const headlineBand = (d) => (d.headline?.rule === "segment" ? d.headline.cell.band : "mid");

/** The view for a query string. A bad route or direction gives the whole default view. */
export function viewFrom(search, data) {
  const q = new URLSearchParams(search);
  const d = /^[01]$/.test(q.get("dir") ?? "") ? direction(data, q.get("route"), q.get("dir")) : undefined;
  if (!d) return { ...data.default };
  const band = Object.hasOwn(BANDS, q.get("band") ?? "") ? q.get("band") : headlineBand(d);
  return { route: d.route, dir: d.dir, band };
}

// --- how old ---

export const torontoToday = (now) => new Intl.DateTimeFormat("en-CA", { timeZone: ZONE, year: "numeric", month: "2-digit", day: "2-digit" }).format(now);
const daysBefore = (iso, now) => Math.round((Date.parse(torontoToday(now)) - Date.parse(iso)) / 864e5);

export function isStale(data, now) {
  const { generated_at, newest_loaded_day } = data.meta;
  return now - new Date(generated_at) > 36 * 3600e3 || daysBefore(newest_loaded_day, now) > 2;
}

// --- is the file whole ---

const META_NUMBERS = ["window_days", "lookback_days", "min_trips", "min_days", "floor_s", "hold_s", "on_time_early_s", "on_time_late_s"];

/** Throws unless every field that words a sentence or decides a warning is there. */
export function check(data) {
  const { meta, window: w } = data;
  for (const key of META_NUMBERS) finite(meta[key]);
  if (typeof meta.generated_at !== "string" || Number.isNaN(Date.parse(meta.generated_at))) throw new Error("meta.generated_at is not a time");
  day(meta.newest_loaded_day);
  if (meta.latest_complete_day !== null) day(meta.latest_complete_day); // null before the first complete day
  for (const flag of [meta.newest_loaded_day_complete, w.enough]) {
    if (typeof flag !== "boolean") throw new Error(`expected true or false, got ${flag}`);
  }
  w.days.forEach(day);
  if (w.enough && !w.days.length) throw new Error("window.days is empty");
  if (data.health === undefined) throw new Error("health is missing"); // null is allowed, and means none yet
}

// --- sections ---

const NOT_YET = "Not enough weekdays yet.";

function qualified(data) {
  const { days } = data.window;
  const have = days.length ? `Qualified so far: ${days.map(day).join(", ")}.` : "None has qualified so far.";
  return `This needs ${plural(data.meta.min_days, "weekday")}, without holidays, school breaks or incomplete days. ${have}`;
}
const notEnough = (data) => `${NOT_YET} ${qualified(data)}`;

/** The headline: one plain sentence, and the figures behind it for the smaller line below. */
export function headline(d, data) {
  const { meta } = data;
  if (!data.window.enough) return { sentence: NOT_YET, figures: qualified(data) };
  const h = d.headline;
  const route = `Route ${d.route} ${towards(d)}`;
  if (h.rule === "segment") {
    const c = h.cell;
    return {
      sentence: `${route}, ${BANDS[c.band]}, runs ${min(c.excess_median_s)} min over schedule between ${stopName(c.from_stop_name)} and ${stopName(c.to_stop_name)}.`,
      figures: `Median scheduled ${min(c.scheduled_median_s)} min · observed median ${min(c.observed_median_s)} · 85th percentile ${min(c.observed_p85_s)} · ` +
        `median excess ${min(c.excess_median_s)} · n=${plural(c.trips, "trip")} on ${plural(c.days, "weekday")}, ${dates(c.first_date, c.last_date)}`,
    };
  }
  if (h.rule === "none_over") {
    const cells = plural(h.cells, "segment and band cell");
    const when = `weekdays, ${dates(h.first_date, h.last_date)}`;
    return h.over_but_held
      ? {
        sentence: `${route}: no measured segment needs more time; it runs a median of a minute or more over its scheduled runtime only where the median bus arrives early and waits.`,
        figures: `${count(h.over_but_held)} of ${cells} ${h.over_but_held === 1 ? "runs" : "run"} a minute or more over · ${when}`,
      }
      : {
        sentence: `${route}: no measured segment runs a median of a minute or more over its scheduled runtime.`,
        figures: `${cells} measured · ${when}`,
      };
  }
  if (h.rule === "not_enough") {
    return {
      sentence: `Not enough weekday data yet for route ${d.route} ${towards(d)}.`,
      figures: `A segment needs at least ${plural(meta.min_trips, "trip")} on ${plural(meta.min_days, "weekday")}.`,
    };
  }
  throw new Error(`unknown headline rule ${h.rule}`);
}

const windowDates = ({ days }) => `${day(days[0])} to ${day(days.at(-1))}, ${plural(days.length, "day")} in that range`;

function sourceLine(data) {
  const weekdays = data.window.enough ? ` Weekdays ${windowDates(data.window)}.` : "";
  return `Built only from OC Transpo's public GTFS and GTFS-realtime feeds.${weekdays} ` +
    `Generated ${clock(data.meta.generated_at)}. <a href="#health">Data health</a>`;
}

/** Why a cell has no numbers, or null if it has them. */
const tooFew = (c, meta) =>
  c.meets_minimum ? null : c.trips < meta.min_trips ? `fewer than ${meta.min_trips} trips` : `fewer than ${meta.min_days} days`;
const counts = (c) => `${count(c.trips)} on ${plural(c.days, "day")}`;
const waits = (c) => c.runs_over && c.is_held;
const tone = (c) => (c.too_little_time ? "over" : c.more_time_than_needed ? "under" : "");

function axis(maxS, plotWidth) {
  const top = maxS / 60;
  const step = [1, 2, 5, 10, 20].find((s) => top / s <= Math.min(7, plotWidth / 70)) ?? 30;
  const end = Math.max(step, Math.ceil(top / step) * step);
  return { end, ticks: Array.from({ length: Math.round(end / step) + 1 }, (_, i) => i * step) };
}

/** Below this width the labels go above the marks instead of beside them. */
const NARROW = 900;
const LINE = 17;
/** A generous guess at the width of 13px text. It only decides where lines break. */
const textWidth = (t) => t.length * 7.3;
const flagWords = (c) =>
  c.too_little_time ? "too little time" : c.more_time_than_needed ? "more time than needed" : waits(c) ? "arrives early and waits" : "";

/** The text above a narrow row's marks: the name at the left, the figure and its flag at the right, each on
 *  a line where it fits beside the other. Returns [{ left, right, dim }] from top to bottom. */
export function narrowLines(c, meta, width) {
  const few = tooFew(c, meta);
  const fits = (left, right) => textWidth(left) + textWidth(right) + 12 <= width;
  const right = few ? [`${few} (${counts(c)})`] : [signedMin(c.excess_median_s), flagWords(c)].filter(Boolean);
  const name = segmentName(c);
  const left = fits(name, few ? "" : right[0]) ? [name] : [stopName(c.from_stop_name), `to ${stopName(c.to_stop_name)}`];
  const lines = left.map((l) => ({ left: l, right: "", dim: Boolean(few) }));
  let at = 0;
  for (const words of right) {
    while (at < lines.length && !fits(lines[at].left, words)) at++;
    if (at === lines.length) lines.push({ left: "", right: "", dim: Boolean(few) });
    lines[at++].right = words;
  }
  return lines;
}

/** One row per segment: a tick at the scheduled runtime, a dot at the observed median, a line to the 85th. */
export function chart(cells, meta, width) {
  const narrow = width < NARROW;
  const left = narrow ? 6 : 396;
  const right = narrow ? 6 : 284;
  const figures = width - right + 44;
  const shown = cells.filter((c) => c.meets_minimum);
  const { end, ticks } = axis(Math.max(60, ...shown.flatMap((c) => [finite(c.scheduled_median_s), finite(c.observed_p85_s)])), width - right - left);
  const x = (s) => +(left + (s / 60 / end) * (width - right - left)).toFixed(1);
  const grid = (top, bottom) => ticks.map((t) => `<line class="grid" x1="${x(t * 60)}" x2="${x(t * 60)}" y1="${top}" y2="${bottom}"/>`).join("");
  let y = 22;
  let body = "";
  let other = false;
  for (const c of cells) {
    if (!c.in_main_pattern && !other) {
      other = true;
      body += `<text class="dim" x="0" y="${y + 17}">Other stopping patterns</text>`;
      y += 24;
    }
    const few = tooFew(c, meta);
    const name = esc(segmentName(c));
    const flag = flagWords(c);
    const figure = few ? `${few} (${counts(c)})` : `${signedMin(c.excess_median_s)}${flag ? ` ${flag}` : ""}`;
    const title = few ? figure : `scheduled ${min(c.scheduled_median_s)} min, observed median ${min(c.observed_median_s)} min, ` +
      `85th percentile ${min(c.observed_p85_s)} min, median excess ${signedMin(c.excess_median_s)} min${flag ? `, ${flag}` : ""}`;
    const lines = narrow ? narrowLines(c, meta, width) : [];
    const textH = lines.length * LINE;
    const rowH = narrow ? textH + 24 : 29;
    const mid = y + (narrow ? textH + 11 : rowH / 2);
    body += `<g class="${few ? "few" : tone(c)}"><title>${name}: ${esc(title)}</title><rect x="0" y="${y}" width="${width}" height="${rowH}" fill="transparent"/>`;
    if (narrow) {
      body += grid(mid - 9, mid + 9) + lines.map((l, i) => {
        const at = y + 13 + i * LINE;
        return (l.left ? `<text x="0" y="${at}">${esc(l.left)}</text>` : "") +
          (l.right ? `<text class="${l.dim ? "dim" : ""}" x="${width}" y="${at}" text-anchor="end">${esc(l.right)}</text>` : "");
      }).join("");
    } else {
      body += `<text x="0" y="${mid + 4}">${name}</text><text class="${few ? "dim" : ""}" x="${figures}" y="${mid + 4}">${esc(figure)}</text>`;
    }
    if (!few) {
      body += `<line class="span" x1="${x(c.observed_median_s)}" x2="${x(c.observed_p85_s)}" y1="${mid}" y2="${mid}"/>` +
        `<circle class="dot" cx="${x(c.observed_median_s)}" cy="${mid}" r="4.5"/>` +
        `<line class="tick" x1="${x(c.scheduled_median_s)}" x2="${x(c.scheduled_median_s)}" y1="${mid - 8}" y2="${mid + 8}"/>`;
    }
    body += "</g>";
    y += rowH;
  }
  const labels = ticks.map((t) =>
    `<text class="dim" x="${x(t * 60)}" y="13" text-anchor="${narrow && t === 0 ? "start" : narrow && t === end ? "end" : "middle"}">${t}${t === end ? " min" : ""}</text>`).join("");
  const top = narrow ? "" : `${grid(20, y)}<text class="dim" x="${figures}" y="13">Median excess, min</text>`;
  return `<svg viewBox="0 0 ${width} ${y + 2}" role="img" aria-label="Scheduled and observed running time by segment, in minutes. The table below has the same numbers.">${labels}${top}${body}</svg>`;
}

const LEGEND = `<svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true"><path d="M7 0v14" stroke="#1b1f23" stroke-width="2"/></svg> scheduled (median)
  &nbsp; <svg width="30" height="14" viewBox="0 0 30 14" aria-hidden="true"><path d="M5 7h25" stroke="#7b848d" stroke-width="2"/><circle cx="5" cy="7" r="4.5" fill="#1b1f23"/></svg> observed median, line to the 85th percentile`;
const legend = (cells, width) => LEGEND +
  (cells.some((c) => c.too_little_time) ? ` <i class="late"></i>too little time` : "") +
  (cells.some((c) => c.more_time_than_needed) ? ` <i class="early"></i>more time than needed` : "") +
  (width < NARROW ? `; number at right: median excess, min` : "");

/**
 * A wide screen shows every column. Below the same width as the chart, the flag goes under the segment's name and
 * three columns wait behind the More columns button, so the rest fit.
 */
function runtimeTable(cells, meta, width, more) {
  const narrow = width < NARROW;
  const all = more || !narrow;
  const extra = (html) => (all ? html : "");
  const columns = 5 + (narrow ? 0 : 1) + (all ? 3 : 0);
  let other = false;
  const rows = cells.map((c) => {
    let out = "";
    if (!c.in_main_pattern && !other) {
      other = true;
      out = `<tr class="group"><th colspan="${columns}" scope="colgroup">Other stopping patterns</th></tr>`;
    }
    const few = tooFew(c, meta);
    const flag = c.too_little_time ? `<span class="flag over">too little time</span>`
      : c.more_time_than_needed ? `<span class="flag under">more time than needed${extra(`<br><small>85th pct excess ${signedMin(c.excess_p85_s)} min</small>`)}</span>`
      : waits(c) ? "arrives early and waits" : "";
    return `${out}<tr><th scope="row">${esc(segmentName(c))}${narrow && flag ? `<div class="under-name">${flag}</div>` : ""}</th>` +
      (few ? `<td class="few" colspan="${all ? 5 : 3}">${few} (${counts(c)})</td>`
        : `<td>${min(c.scheduled_median_s)}</td><td>${min(c.observed_median_s)}</td>${extra(`<td>${min(c.observed_p85_s)}</td>`)}` +
          `<td>${signedMin(c.excess_median_s)}</td>${extra(`<td>${signedMin(c.from_lateness_median_s)}</td>`)}`) +
      `<td>${count(c.trips)} of ${count(c.scheduled_trips)}</td>${extra(`<td>${count(c.days)}</td>`)}${narrow ? "" : `<td class="left">${flag}</td>`}</tr>`;
  }).join("");
  const head = (words) => `<th scope="col">${words}</th>`;
  return `${narrow ? `<button type="button" class="more" data-more aria-pressed="${more}">More columns</button>` : ""}
    <div class="scroll" tabindex="0" role="region" aria-label="Running time by segment, table"><table class="runtimes">
    <thead><tr>${head("Segment")}${head("Scheduled, median, min")}${head("Observed, median, min")}${extra(head("Observed, 85th pct, min"))}${head("Excess, median, min")}${
      extra(head("Lateness at from-stop, median, min"))}${head("Trips measured, of scheduled")}${extra(head("Days"))}${narrow ? "" : head("")}</tr></thead>
    <tbody>${rows}</tbody></table></div>`;
}

const HOW = `<a href="#method">how</a>`;
const heading = (title, d, data, band) =>
  `<h2>${title} <span class="scope">route ${esc(d.route)} ${esc(towards(d))}${band ? `, ${BANDS[band]}` : ""}` +
  `${data.window.enough ? `, weekdays ${windowDates(data.window)}` : ""}</span> ${HOW}</h2>`;

export function runtimeSection(d, band, data, width, more = false) {
  const open = `<section class="first" id="runtime">${heading("Running time by segment", d, data, band)}`;
  if (!data.window.enough) return `${open}<p class="message">${esc(notEnough(data))}</p></section>`;
  const cells = d.cells.filter((c) => c.band === band);
  if (!cells.length) return `${open}<p class="message">No segment is scheduled in this time band.</p></section>`;
  return `${open}<p class="key">${legend(cells, width)}</p><div class="chart">${chart(cells, data.meta, width)}</div>${runtimeTable(cells, data.meta, width, more)}
    <p class="note">Excess is observed minus scheduled, per trip.</p></section>`;
}

function mixRow(name, r, meta) {
  if (r.arrivals < meta.min_trips) {
    return `<tr><th scope="row">${esc(name)}</th><td class="few" colspan="3">fewer than ${meta.min_trips} arrivals</td><td class="bars"></td><td>${count(r.arrivals)}</td></tr>`;
  }
  const share = (v) => `flex:${finite(v)} 0 0${v === 0 ? ";display:none" : ""}`;
  return `<tr><th scope="row">${esc(name)}</th><td>${pct(r.pct_early)}</td><td>${pct(r.pct_on_time)}</td><td>${pct(r.pct_late)}</td>` +
    `<td class="bars"><span class="mix" aria-hidden="true"><i class="early" style="${share(r.pct_early)}"></i><i class="ontime" style="${share(r.pct_on_time)}"></i><i class="late" style="${share(r.pct_late)}"></i></span></td>` +
    `<td>${count(r.arrivals)}</td></tr>`;
}

export function adherenceSection(d, band, data) {
  const open = `<section id="adherence">${heading("Schedule adherence", d, data)}`;
  if (!data.window.enough) return `${open}<p class="message">${esc(notEnough(data))}</p></section>`;
  const { meta } = data;
  const table = (first, rows, label) => `<div class="scroll" tabindex="0" role="region" aria-label="${label}"><table class="adherence">
    <thead><tr><th scope="col">${first}</th><th scope="col">Early, %</th><th scope="col">On time, %</th><th scope="col">Late, %</th><th scope="col" class="bars"></th><th scope="col">Arrivals</th></tr></thead>
    <tbody>${rows}</tbody></table></div>`;
  const byBand = Object.keys(BANDS).map((b) => {
    const r = d.adherence.find((a) => a.band === b && a.stop_id === null);
    return r ? mixRow(BAND_BUTTONS[b], r, meta) : `<tr><th scope="row">${BAND_BUTTONS[b]}</th><td class="few" colspan="3">nothing scheduled</td><td class="bars"></td><td></td></tr>`;
  }).join("");
  const stops = d.adherence.filter((a) => a.band === band && a.stop_id !== null);
  let other = false;
  const byStop = stops.map((r) => {
    const group = !r.in_main_pattern && !other ? `<tr class="group"><th colspan="4" scope="colgroup">Other stopping patterns</th><td class="bars"></td><td></td></tr>` : "";
    other ||= !r.in_main_pattern;
    return group + mixRow(stopName(r.stop_name), r, meta);
  }).join("");
  return `${open}<p class="note">Timepoint arrivals, each trip's first and last stop left out. Not OC Transpo's published punctuality figure.
    On time is ${-meta.on_time_early_s / 60} minute early to ${meta.on_time_late_s / 60} minutes late.
    These are arrivals, not departures: a bus that arrives early and waits for its time counts as early.</p>
    <p class="key"><i class="early"></i>early <i class="ontime"></i>on time <i class="late"></i>late</p>
    ${table("Time band", byBand, "Schedule adherence by time band")}
    <h3>By timepoint, ${BANDS[band]}</h3>
    ${stops.length ? table("Timepoint", byStop, "Schedule adherence by timepoint") : `<p class="message">No timepoint is scheduled in this time band.</p>`}</section>`;
}

export function healthSection(data, now) {
  const { health: h, meta } = data;
  const open = `<section id="health"><h2>Feed and data health <span class="scope">whole network, latest complete day</span> ${HOW}</h2>`;
  const notes = [];
  if (meta.latest_complete_day && daysBefore(meta.latest_complete_day, now) > 7) {
    notes.push(`The latest complete day, ${day(meta.latest_complete_day)}, is more than 7 days ago.`);
  }
  if (!meta.newest_loaded_day_complete && meta.newest_loaded_day > (meta.latest_complete_day ?? "")) {
    notes.push(`${day(meta.newest_loaded_day)} is loaded but incomplete, so it is not used here.`);
  }
  const above = notes.map((n) => `<p class="note">${n}</p>`).join("");
  if (!h) return `${open}${above}<p class="message">No data health figures for a complete day yet.</p></section>`;
  const known = (n) => (n === null ? "not counted" : count(n));
  const of = (n, total) => (n === null || total === null ? "not counted" : `${count(n)} of ${count(total)}`);
  const rows = [
    ["Good polls", of(h.good_polls, h.expected_polls), `Vehicle feed, one poll expected a minute. Good means fresh${h.low_polls === null ? ". Vehicles were not counted in every poll that day, so a nearly empty one could pass" : " and not nearly empty"}. This is not the number of polls received.`],
    ["Collector gaps", plural(h.gap_minutes, "minute"), "Minutes without a good poll."],
    ["Stale polls", known(h.stale_polls), "Vehicle feed only. The feed's own timestamp was over 3 minutes old, missing or unreadable."],
    ["Low polls", known(h.low_polls), "Vehicle feed only. Fresh, but with under a quarter as many vehicles as trips scheduled out at that minute, when at least 5 were due. Needs a vehicle count for every poll. Days loaded before that was kept are not counted."],
    ["Live trip IDs not in the schedule", of(h.unmatched_trip_ids, h.live_trip_ids), "Distinct trip IDs in the vehicle feed that match nothing in that day's schedule."],
    ["Trips recovered from another trip's label", known(h.relabelled_trips), "The bus ran the trip while the feed had it under a different trip. Recovered, not discarded."],
    ["Timepoints without an arrival", of(h.timepoints_without_arrival, h.timepoints), "Scheduled timepoints, first and last stops left out, on bus trips seen under their own trip ID."],
    ["Positions over 100 m off the route, backward GPS jumps", "filtered, not counted", "The daily batch drops these before working out arrivals."],
  ];
  return `${open}${above}<details><summary>${weekday(h.service_date)}, ${day(h.service_date)}: ${of(h.good_polls, h.expected_polls)} expected polls were good, ${plural(h.gap_minutes, "gap minute")}</summary>
    <div class="scroll"><table class="health"><tbody>${rows.map(([a, b, c]) => `<tr><th scope="row">${a}</th><td>${b}</td><td>${c}</td></tr>`).join("")}</tbody></table></div></details></section>`;
}

export function methodSection(data) {
  const m = data.meta;
  const floor = `${finite(m.floor_s)} seconds`;
  const excluded = data.excluded.map((e) => `${day(e.from_date)}${e.to_date === e.from_date ? "" : ` to ${day(e.to_date)}`} (${esc(e.reason)})`).join("; ");
  return `<section class="method" id="method"><h2>Method notes</h2><ul>
    <li>Days: the ${m.window_days} most recent qualifying weekdays within ${m.lookback_days} days, and none of these numbers with fewer than ${m.min_days}. A day qualifies if collection was complete
      (at most 30 minutes missed, and no gap over 10 minutes between 07:00 and 09:00 or 15:00 and 18:00), at least 80% of its arrivals and trips matched the schedule, gaps hid at most 10% of trips, and it is not an excluded date. Weekends are never mixed in.
      Qualified now: ${data.window.days.map(day).join(", ") || "none"}.</li>
    <li>Time bands, by scheduled time at the stop in Ottawa (for a segment, the from-stop): ${Object.keys(BANDS).map((b) => `${BAND_BUTTONS[b]} ${BAND_HOURS[b]}`).join(", ")}.
      Anything scheduled before 06:00 or past midnight is outside the bands and is not shown.</li>
    <li>A segment is two neighbouring timepoints on a trip. Trips are pooled by that pair of stops, whatever their stopping pattern. Both ends need an arrival from the same trip. A missing one is never bridged.
      A runtime of zero or less, which can only come from two buses reporting one trip, counts as not measured.
      A segment with no trip scheduled in a band has no row there.</li>
    <li>A segment needs at least ${m.min_trips} trips from at least ${m.min_days} days to show runtimes. An adherence row needs ${m.min_trips} arrivals.</li>
    <li>Lateness at the from-stop is negative when the bus arrives early.</li>
    <li>Observed runtime is arrival to arrival: it includes any dwell or holding at the from-stop, and from a station it includes time stopped there.</li>
    <li>Median excess is the median of each trip's own difference between observed and scheduled runtime, so it need not equal the observed median minus the scheduled median shown with it.</li>
    <li>"Too little time" marks up to three segments per direction and band with the largest median excess, each at least ${floor}.
      "More time than needed" marks segments where the 85th percentile of per-trip excess is ${floor} under schedule or better, so even slow trips beat it by that much.</li>
    <li>For reference: Ottawa's Auditor General says OC Transpo's scheduled run time for a whole trip is an estimate baselined at the 85th percentile
      (<a href="${AUDIT}">Audit of Bus Service Planning and Scheduling, 2026, finding 1.1, PDF</a>). The marks on this page use each trip's excess instead.</li>
    <li>Where the median bus reaches the from-stop more than ${-m.hold_s} seconds early, the segment is never marked as too little time and never makes the headline. Those buses are early and waiting, so the long runtime is holding.
      This looks at the median bus only. Where fewer than half the buses wait, their waiting is still in the runtimes, mostly in the 85th percentile.</li>
    <li>If the timetable changed between two of the days, trips from both are pooled. Each trip's excess is against its own timetable. The scheduled median is over all of them.</li>
    <li>If two buses reported the same trip, the earliest arrival at each stop counts, so a runtime on that trip can start with one bus and end with the other.</li>
    <li>Without a route in the address, the page opens on the route, direction and time band with the largest median excess measured.</li>
    <li>Not measured: each trip's first and last stop, and so any segment touching them. Buses wait at the first stop before leaving, and the feed often drops a bus just before the last one, more often when it runs late.</li>
    <li>Accuracy: arrivals are interpolated between GPS positions that are usually a minute apart. An arrival is usually good to within about a minute, and a runtime, which uses two, to within about two.
      Where positions were up to 3 minutes apart the error can approach 3 minutes. Medians over many trips are steadier than single trips, and the 85th percentile includes some of this noise.</li>
    <li>Excluded dates: ${excluded}.</li>
    <li>Code, models and tests: <a href="https://github.com/jesthanpham/noseetranspo">github.com/jesthanpham/noseetranspo</a>.</li>
  </ul></section>`;
}

const buttons = (kind, options, current) =>
  `<span class="buttons" role="group" aria-label="${kind}">${options.map(([value, label]) =>
    `<button type="button" data-${kind}="${esc(value)}" aria-pressed="${value === current}">${esc(label)}</button>`).join("")}</span>`;

function switches(data, view) {
  const routes = [...new Set(data.directions.map((d) => d.route))];
  const options = data.directions.filter((d) => d.route === view.route)
    .map((d) => `<option value="${d.dir}"${d.dir === view.dir ? " selected" : ""}>${esc(towards(d))}</option>`).join("");
  return `<header class="bar"><h1>Runtime and on-time performance</h1>
    <div class="switch"><span>Route</span>${buttons("route", routes.map((r) => [r, r]), view.route)}</div>
    <label class="switch direction"><span>Direction</span><select data-dir aria-label="Direction">${options}</select></label>
    <div class="switch band">${buttons("band", Object.entries(BAND_BUTTONS), view.band)}</div></header>`;
}

/** The whole page for one view, as HTML. Throws if the data can't be shown. */
export function page(data, view, now, width, more = false) {
  check(data);
  const d = direction(data, view.route, view.dir);
  if (!d) throw new Error("ops.json has no such direction");
  const stale = isStale(data, now)
    ? `<p class="stale" role="status">These numbers are out of date. Generated ${clock(data.meta.generated_at)}, newest day loaded ${day(data.meta.newest_loaded_day)}.</p>` : "";
  const { sentence, figures } = headline(d, data);
  return `${stale}${switches(data, view)}
    <p class="headline">${esc(sentence)}</p><p class="figures">${esc(figures)}</p>
    <p class="source">${sourceLine(data)}</p>
    ${runtimeSection(d, view.band, data, width, more)}${adherenceSection(d, view.band, data)}${healthSection(data, now)}${methodSection(data)}
    <footer>Not affiliated with the City of Ottawa or OC Transpo. Uses OC Transpo open data under the City of Ottawa Open Data licence. Nothing here is an official statistic.</footer>`;
}

export const NO_DATA = `<p class="message">The numbers for this page could not be loaded, so none are shown.</p>`;

/** page(), or the one message if the file is missing or malformed. */
export function render(data, search, now, width, more = false) {
  try {
    return page(data, viewFrom(search, data), now, width, more);
  } catch (error) {
    console.error(error);
    return NO_DATA;
  }
}

// --- the browser ---

async function start(root) {
  let data = null;
  try {
    const res = await fetch("/data/ops.json");
    if (!res.ok) throw new Error(`ops.json: HTTP ${res.status}`);
    data = await res.json();
  } catch (error) {
    console.error(error);
  }
  let width = 0;
  let more = false; // the runtime table's extra columns, kept from view to view
  const draw = () => {
    const open = root.querySelector("details")?.open || location.hash === "#health";
    const active = root.contains(document.activeElement) ? document.activeElement : null;
    const key = active && ["route", "band", "dir", "more"].map((k) => k in active.dataset && `[data-${k}${active.dataset[k] ? `="${active.dataset[k]}"` : ""}]`).find(Boolean);
    const style = getComputedStyle(root);
    width = Math.round(root.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight));
    root.innerHTML = data ? render(data, location.search, new Date(), width, more) : NO_DATA;
    root.removeAttribute("aria-busy");
    const details = root.querySelector("details");
    if (details) details.open = open;
    if (key) root.querySelector(key)?.focus({ preventScroll: true });
  };
  const go = (view) => {
    history.pushState(null, "", `?${new URLSearchParams(view)}`);
    draw();
  };
  root.addEventListener("click", (e) => {
    const b = e.target.closest("button");
    const view = b && viewFrom(location.search, data);
    if (b?.dataset.route) {
      const d = direction(data, b.dataset.route, view.dir);
      go({ route: d.route, dir: d.dir, band: headlineBand(d) });
    } else if (b?.dataset.band) go({ ...view, band: b.dataset.band });
    else if (b && "more" in b.dataset) {
      more = !more;
      draw();
    }
    else if (e.target.closest('a[href="#health"]')) {
      const details = root.querySelector("details");
      if (details) details.open = true;
    }
  });
  root.addEventListener("change", (e) => {
    if (!("dir" in e.target.dataset)) return;
    const d = direction(data, viewFrom(location.search, data).route, e.target.value);
    go({ route: d.route, dir: d.dir, band: headlineBand(d) });
  });
  addEventListener("popstate", draw);
  addEventListener("resize", () => {
    const style = getComputedStyle(root);
    if (Math.round(root.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight)) !== width) draw();
  });
  draw();
  if (location.hash) document.getElementById(location.hash.slice(1))?.scrollIntoView();
}

if (typeof document !== "undefined") start(document.getElementById("ops"));
