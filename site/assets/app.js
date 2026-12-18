// Reads the JSON the daily job exports. With no data yet, it says so: it never shows made-up numbers.
const $ = (id) => document.getElementById(id);
const pct = (x) => `${(x * 100).toFixed(1)}%`;
const min = (x) => `${x.toFixed(1)} min`;
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const longDate = (iso) =>
  new Date(`${iso}T12:00:00`).toLocaleDateString("en-CA", { weekday: "long", month: "long", day: "numeric" });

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

function renderHeadline(summary) {
  const el = $("headline");
  const d = summary?.latest;
  if (!d) {
    el.innerHTML = `<p class="lede">No data yet.</p>
      <p class="note">We've only just started collecting. Check back in a day or two.</p>`;
    return;
  }
  el.innerHTML = `
    <p class="lede">On ${esc(longDate(d.service_date))}, the average arrival was</p>
    <p class="big">${esc(min(d.avg_min_late))} late</p>
    <p class="sub">${esc(pct(d.pct_on_time))} of bus and O-Train arrivals were on time. ${esc(verdict(d.avg_min_late))}</p>
    ${d.ghost_pct != null ? `<p class="sub">👻 ${esc(pct(d.ghost_pct))} of scheduled trips never showed up.</p>` : ""}
    ${d.complete ? "" : `<p class="note">Data incomplete for this day: our collector missed some minutes.</p>`}`;
}

function renderShame(rows) {
  const el = $("shame");
  if (!rows?.length) {
    el.outerHTML = `<p class="empty" id="shame">Not enough complete days yet.</p>`;
    return;
  }
  $("shame-range").textContent = `${rows[0].from_date} to ${rows[0].to_date}`;
  el.innerHTML = rows
    .map((r) => `<li>Route ${esc(r.route_short_name || r.route_id)}: <span class="late">${esc(min(r.avg_min_late))}</span> late on average</li>`)
    .join("");
}

function renderOtrain(rows) {
  const el = $("otrain");
  if (!rows?.length) {
    el.innerHTML = `<li class="empty">No complete days yet.</li>`;
    return;
  }
  el.innerHTML = rows
    .map((r) => `<li>Line ${esc(r.route_short_name || r.route_id)}: ${esc(pct(r.pct_on_time))} on time</li>`)
    .join("");
}

function renderRoutes(routes) {
  const pick = $("route-pick");
  const ids = Object.keys(routes ?? {}).sort((a, b) => a.localeCompare(b, "en", { numeric: true }));
  if (!ids.length) {
    pick.disabled = true;
    $("route-detail").innerHTML = `<p class="empty">No routes yet.</p>`;
    return;
  }
  pick.insertAdjacentHTML("beforeend", ids.map((id) => `<option value="${esc(id)}">${esc(routes[id].name || id)}</option>`).join(""));
  pick.addEventListener("change", () => {
    const r = routes[pick.value];
    if (!r) return ($("route-detail").innerHTML = "");
    const days = r.days.map((d) => `<tr><td>${esc(d.service_date)}${d.complete ? "" : " *"}</td><td>${esc(min(d.avg_min_late))}</td><td>${esc(pct(d.pct_on_time))}</td></tr>`).join("");
    const worst = [...r.hours].sort((a, b) => b.avg_min_late - a.avg_min_late)[0];
    $("route-detail").innerHTML = `
      ${worst ? `<p>Worst hour: <strong>${esc(worst.scheduled_hour)}:00</strong>, ${esc(min(worst.avg_min_late))} late on average.</p>` : ""}
      <table><thead><tr><th>Day</th><th>Avg late</th><th>On time</th></tr></thead><tbody>${days}</tbody></table>
      ${r.days.some((d) => !d.complete) ? `<p class="empty">* Data incomplete that day.</p>` : ""}`;
  });
}

function renderMeta(summary) {
  const m = summary?.meta;
  if (!m) return;
  const parts = [`Updated ${new Date(m.generated_at).toLocaleString("en-CA")}`];
  if (m.days_collected) parts.push(`${m.days_collected} days collected`);
  if (m.uptime_pct != null) parts.push(`collector uptime ${pct(m.uptime_pct)}`);
  $("meta").textContent = parts.join(" · ");
}

const [summary, shame, otrain, routes] = await Promise.all(["summary", "hall_of_shame", "otrain", "routes"].map(load));
renderHeadline(summary);
renderShame(shame);
renderOtrain(otrain);
renderRoutes(routes);
renderMeta(summary);
