// Reads the JSON the daily job exports. With no data yet, it says so: it never shows made-up numbers.
const $ = (id) => document.getElementById(id);
const pct = (x) => `${(x * 100).toFixed(1)}%`;
const min = (x) => `${x.toFixed(1)} min`;
const count = (n) => n.toLocaleString("en-CA");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
// The day number stays on the same line as its month.
const day = (iso, options) => new Date(`${iso}T12:00:00`).toLocaleDateString("en-CA", options).replace(/ (\d+)$/, "\u00a0$1");
const longDate = (iso) => day(iso, { weekday: "long", month: "long", day: "numeric" });
const shortDate = (iso) => day(iso, { weekday: "short", month: "short", day: "numeric" });
const hour = (h) => `${h % 12 || 12} ${h % 24 < 12 ? "a.m." : "p.m."}`;

// An arrival counts as on time from 1 minute early to 5 minutes late (see "How we measure").
const ON_TIME = { from: -1, to: 5 };

async function load(name) {
  try {
    const res = await fetch(`/data/${name}.json`, { cache: "no-cache" });
    return res.ok ? await res.json() : null;
  } catch {
    return null;
  }
}

function verdict(avg) {
  if (avg < 1) return "Huh. Not bad, actually.";
  if (avg < 3) return "Fashionably late.";
  if (avg < 6) return "Bring a book.";
  return "Bring a sleeping bag.";
}

/** A line from the scheduled time to the average arrival, with the on-time window behind it, all to scale. */
function scale(avg) {
  const from = ON_TIME.from, to = Math.max(8, Math.ceil(avg) + 2);
  const at = (m) => `${(((m - from) / (to - from)) * 100).toFixed(2)}%`;
  return `<div class="scale" role="img" aria-label="The average arrival is ${avg.toFixed(1)} minutes after the scheduled time. On time means from 1 minute early to 5 minutes late.">
    <i class="window" style="left:0;width:${at(ON_TIME.to)}"></i><i class="axis"></i>
    <i class="mark" style="left:${at(0)}"></i><span class="above" style="left:${at(0)}">Scheduled</span>
    <i class="mark avg" style="left:${at(avg)}"></i><span class="below avg-label" style="left:${at(avg)}">Average arrival</span>
    <i class="mark" style="left:${at(ON_TIME.to)}"></i><span class="above" style="left:${at(ON_TIME.to)}">Late after ${ON_TIME.to}<span class="unit"> min</span></span>
  </div>`;
}

function renderToday(summary) {
  const el = $("today");
  const d = summary?.latest;
  if (!d) {
    el.innerHTML = `<h1 class="words">No data yet.</h1>
      <p class="facts">We've only just started collecting. Check back in a day or two.</p>`;
    return;
  }
  const facts = [`${pct(d.pct_on_time)} of ${count(d.arrivals)} bus arrivals were on time.`];
  if (d.ghost_pct != null) facts.push(`${pct(d.ghost_pct)} of scheduled bus trips never showed up.`);
  if (!d.complete) facts.push("Data incomplete for this day: our collector missed some minutes.");
  el.innerHTML = `
    <p class="when">On ${esc(longDate(d.service_date))}, the average bus in Ottawa was</p>
    <h1><span>${esc(min(d.avg_min_late))}</span> <span>late</span></h1>
    <p class="joke">${esc(verdict(d.avg_min_late))}</p>
    ${scale(d.avg_min_late)}
    <p class="facts">${facts.map(esc).join(" ")}</p>`;
}

// "Parliament ~ Parlement <> Blair": the feed gives both languages; this page is in English.
const placeName = (name, id) =>
  name.replace(new RegExp(`^${id.replace(/\W/g, "\\$&")}\\s+`), "").replace(/ ~ [^<>/&]+?(?= (?:<>|\/|&) |$)/g, "").replaceAll(" <> ", " to ");

function recordHtml(id, route) {
  const days = [...route.days].sort((a, b) => b.service_date.localeCompare(a.service_date));
  const latest = days[0];
  const hours = [...route.hours].sort((a, b) => a.scheduled_hour - b.scheduled_hour);
  const worst = [...hours].sort((a, b) => b.avg_min_late - a.avg_min_late)[0];
  const chart = hours.length < 3 ? "" : `
    <div class="hours" aria-hidden="true">${hours.map((h) => `<i${h === worst ? ' class="worst"' : ""} style="height:${((h.avg_min_late / (worst.avg_min_late || 1)) * 100).toFixed(1)}%"></i>`).join("")}</div>
    <div class="hours-key" aria-hidden="true"><span>${hour(hours[0].scheduled_hour)}</span><span>${hour(hours.at(-1).scheduled_hour)}</span></div>`;
  return `<h3><b>${esc(id)}</b> ${esc(placeName(route.name, id))}</h3>
    ${latest ? `<p class="said"><strong>${esc(min(latest.avg_min_late))} late</strong> on average, ${esc(longDate(latest.service_date))}.</p>` : `<p class="said">No arrivals timed yet.</p>`}
    ${worst ? `<h4>Worst hour: ${hour(worst.scheduled_hour)}, ${esc(min(worst.avg_min_late))} late</h4>${chart}` : ""}
    ${days.length ? `<h4>Day by day</h4>
    <table><thead><tr><th scope="col">Day</th><th scope="col">Average late</th><th scope="col">On time</th><th scope="col">Arrivals</th></tr></thead>
    <tbody>${days.map((d) => `<tr><td>${esc(shortDate(d.service_date))}${d.complete ? "" : " *"}</td><td>${esc(min(d.avg_min_late))}</td><td>${esc(pct(d.pct_on_time))}</td><td>${esc(count(d.arrivals))}</td></tr>`).join("")}</tbody></table>` : ""}
    ${days.some((d) => !d.complete) ? `<p class="note">* Data incomplete that day.</p>` : ""}`;
}

function renderRoutes(routes) {
  const ids = Object.keys(routes ?? {}).sort((a, b) => a.localeCompare(b, "en", { numeric: true }));
  const rack = $("rack"), record = $("record"), find = $("find");
  if (!ids.length) {
    find.disabled = true;
    rack.innerHTML = `<p class="none">No routes yet.</p>`;
    return;
  }
  const newest = ids.flatMap((id) => routes[id].days.map((d) => d.service_date)).sort().at(-1);
  const onNewest = (id) => routes[id].days.find((d) => d.service_date === newest);
  if (newest) $("routes-note").textContent = `Average minutes late on ${longDate(newest)}. Amber means more than 5. Pick a route for its record.`;

  rack.innerHTML = `<legend class="sr-only">Routes</legend>${ids.map((id) => {
    const d = onNewest(id);
    const late = d ? d.avg_min_late.toFixed(1) : "–"; // amber goes by this rounded figure, the one people see
    return `<label${d && Number(late) > ON_TIME.to ? ' class="over"' : ""}><input type="radio" name="route" value="${esc(id)}" aria-label="${esc(`${id} ${placeName(routes[id].name, id)}, ${d ? `${late} minutes late` : "no data that day"}`)}"><b>${esc(id)}</b><span>${late}</span></label>`;
  }).join("")}<p class="none" hidden>No route matches that. Try a number or a stop name.</p>`;

  const inputs = [...rack.querySelectorAll("input")];
  const show = (id) => {
    record.innerHTML = recordHtml(id, routes[id]);
    inputs.find((i) => i.value === id).checked = true;
  };
  rack.addEventListener("change", (e) => {
    show(e.target.value);
    history.replaceState(null, "", `#${encodeURIComponent(e.target.value)}`);
  });
  // On a phone the record sits above the rack, so a tap (not an arrow key) brings it into view.
  rack.addEventListener("click", (e) => {
    if (e.detail && e.target.matches("input") && record.getBoundingClientRect().top < 0) record.scrollIntoView({ block: "start" });
  });

  find.addEventListener("input", () => {
    const q = find.value.trim().toLowerCase();
    const byNumber = /^[a-z]?\d+$/.test(q);
    let shown = 0, only = null;
    for (const i of inputs) {
      const hit = !q || (byNumber ? i.value.toLowerCase().startsWith(q) : routes[i.value].name.toLowerCase().includes(q));
      i.parentElement.hidden = !hit;
      if (hit) { shown++; only = i.value; }
    }
    rack.querySelector(".none").hidden = shown > 0;
    $("found").textContent = q ? `${shown} ${shown === 1 ? "route" : "routes"} found` : "";
    const exact = inputs.find((i) => i.value.toLowerCase() === q)?.value;
    if (q && (exact || shown === 1)) show(exact ?? only);
  });

  const fromHash = () => { const id = decodeURIComponent(location.hash.slice(1)); return routes[id] ? id : null; };
  addEventListener("hashchange", () => { const id = fromHash(); if (id) show(id); });
  // Open on the linked route, else the one with the most timed arrivals.
  show(fromHash() ?? ids.reduce((a, b) => ((onNewest(b)?.arrivals ?? 0) > (onNewest(a)?.arrivals ?? 0) ? b : a)));
}

function renderShame(rows) {
  if (!rows?.length) {
    $("shame-note").textContent = "The routes with the longest average delay. Not enough complete days yet.";
    return;
  }
  $("shame-note").textContent = `The routes with the longest average delay, ${shortDate(rows[0].from_date)} to ${shortDate(rows[0].to_date)}.`;
  const top = Math.max(...rows.map((r) => r.avg_min_late)) || 1;
  $("shame").innerHTML = rows
    .map((r) => `<li><b><span class="sr-only">Route </span>${esc(r.route_short_name || r.route_id)}</b><i style="width:${((r.avg_min_late / top) * 100).toFixed(1)}%"></i><span>${esc(min(r.avg_min_late))} late</span></li>`)
    .join("");
}

function renderOtrain(rows) {
  if (!rows?.length) {
    $("otrain-note").textContent = "OC Transpo's live feed has no train positions, so we can't time the O-Train yet.";
    return;
  }
  $("otrain-note").textContent = "Arrivals on time, last 7 days.";
  $("otrain").innerHTML = rows
    .map((r) => `<li><b>${esc(pct(r.pct_on_time))}</b>Line ${esc(r.route_short_name || r.route_id)}</li>`)
    .join("");
}

function renderMeta(summary) {
  const m = summary?.meta;
  if (!m) return;
  const parts = [`Updated ${new Date(m.generated_at).toLocaleString("en-CA", { dateStyle: "long", timeStyle: "short" })}`];
  if (m.days_collected) parts.push(`${m.days_collected} ${m.days_collected === 1 ? "day" : "days"} collected`);
  if (m.uptime_pct != null) parts.push(`collector uptime ${pct(m.uptime_pct)}`);
  $("meta").textContent = `${parts.join(", ")}.`;
}

const [summary, shame, otrain, routes] = await Promise.all(["summary", "hall_of_shame", "otrain", "routes"].map(load));
renderToday(summary);
renderRoutes(routes);
renderShame(shame);
renderOtrain(otrain);
renderMeta(summary);
