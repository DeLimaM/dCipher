/* L'onglet All trips : tous les trajets terminés, cumulés. Le trajet en direct et les essais à l'arrêt n'y entrent pas. */
"use strict";

const OVERALL_GROUPS = [["trip", "Trip"], ["day", "Day"], ["week", "Week"], ["month", "Month"]];
const PERIOD_DAY_FORMAT = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short", year: "numeric" });
const PERIOD_MONTH_FORMAT = new Intl.DateTimeFormat("en-GB", { month: "long", year: "numeric" });
const PERIOD_SHORT_FORMAT = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric" });

function overallKpis(k, odometer) {
  const row = el("div", { class: "kpis" });
  row.append(kpi("Trips", String(k.trips), `${duration(k.duration_s)} recorded`));
  row.append(kpi("Distance", `${num(k.distance_km, 1)} km`, "from speed"));
  if (odometer) row.append(kpi("Odometer", `${num(odometer.max, 0)} km`, `+${num(odometer.max - odometer.min, 0)} km since the first trip`));
  row.append(kpi("Driving time", duration(k.moving_s), `engine running ${duration(k.running_s)}`));
  row.append(kpi("Average speed", `${num(k.avg_speed_moving, 1)} km/h`, "while moving"));
  row.append(kpi("Idling", duration(k.idle_s), k.duration_s ? `${num((100 * k.idle_s) / k.duration_s, 0)}% of the time` : ""));
  row.append(kpi("Fuel cut", duration(k.cut_s), "foot off, engine braking"));
  if (k.fuel_l !== null) {
    const counter = k.fuel_sources.counter || 0;
    const parts = [`${num(k.fuel_l, 1)} L`];
    if (k.fuel_km < k.distance_km - 0.05) parts.push(`over ${num(k.fuel_km, 1)} km`);
    if (counter) parts.push(`${counter} trip${counter > 1 ? "s" : ""} by 66A counter`);
    row.append(kpi("Consumption", k.l100 !== null ? `${num(k.l100, 1)} L/100` : "–", parts.join(" · ")));
  }
  if (k.eco_share !== null) row.append(kpi("Eco mode", `${num(100 * k.eco_share, 0)}%`, "of the time"));
  return row;
}
/* Trajets regroupés par période, dans le fuseau du navigateur comme le sélecteur de trajets. */
function periodOf(trip, group) {
  const start = startOf(trip);
  if (group === "trip") return { key: trip.id, label: tripName(trip), open: trip.id };
  if (group === "day") return { key: start.toDateString(), label: PERIOD_DAY_FORMAT.format(start) };
  if (group === "week") {
    const monday = new Date(start);
    monday.setHours(0, 0, 0, 0);
    monday.setDate(monday.getDate() - ((monday.getDay() + 6) % 7));
    return { key: monday.toDateString(), label: `Week of ${PERIOD_SHORT_FORMAT.format(monday)}` };
  }
  return { key: `${start.getFullYear()}-${start.getMonth()}`, label: PERIOD_MONTH_FORMAT.format(start) };
}
function periods(trips, group) {
  const found = new Map();
  for (const trip of trips) {
    const { key, label, open } = periodOf(trip, group);
    let p = found.get(key);
    if (!p) {
      p = { label, open, trips: 0, distance_km: 0, moving_s: 0, fuel_l: 0, fuel_km: 0, fuel_known: false, eco_s: 0, eco_on: 0, top_speed: null };
      found.set(key, p);
    }
    p.trips += 1;
    p.distance_km += trip.distance_km;
    p.moving_s += trip.moving_s;
    if (trip.fuel_l !== null) { p.fuel_known = true; p.fuel_l += trip.fuel_l; p.fuel_km += trip.distance_km; }
    if (trip.eco_share !== null) { p.eco_s += trip.eco_known_s; p.eco_on += trip.eco_share * trip.eco_known_s; }
    if (trip.top_speed !== null && (p.top_speed === null || trip.top_speed > p.top_speed)) p.top_speed = trip.top_speed;
  }
  return [...found.values()];
}
function periodCard(trips) {
  const card = el("section", { class: "card" });
  const body = el("tbody");
  const seg = el("div", { class: "seg", role: "group", "aria-label": "Group trips by" });
  const head = el("thead");
  let shown = TRIPS_PAGE;
  const more = el("button", { class: "btn more", type: "button", onclick: () => { shown += TRIPS_PAGE; draw(); } });
  const draw = () => {
    const group = S.overallGroup;
    seg.replaceChildren(...OVERALL_GROUPS.map(([key, label]) => el("button", {
      type: "button", class: key === group ? "on" : "", text: label, "aria-pressed": String(key === group),
      onclick: () => { S.overallGroup = key; shown = TRIPS_PAGE; draw(); },
    })));
    const rows = periods(trips, group);
    const longest = Math.max(...rows.map((p) => p.distance_km), 0.001);
    const labels = [group === "trip" ? "Trip" : "Period", ...(group === "trip" ? [] : ["Trips"]), "Distance", "", "Driving", "Avg speed", "Fuel", "L/100", "Eco", "Top speed"];
    head.replaceChildren(el("tr", {}, ...labels.map((l) => el("th", { text: l, scope: "col", class: l ? "" : "barcol" }))));
    body.replaceChildren(...rows.slice(0, shown).map((p) => {
      const name = p.open
        ? el("button", { class: "jump", type: "button", text: p.label, title: "Open this trip", onclick: () => { S.tab = "stats"; openSession(p.open); } })
        : p.label;
      const l100 = p.fuel_known && p.fuel_km >= 0.2 ? (100 * p.fuel_l) / p.fuel_km : null;
      return el("tr", {}, el("td", {}, name), ...(group === "trip" ? [] : [el("td", { text: String(p.trips) })]),
        el("td", { text: `${num(p.distance_km, 1)} km` }),
        el("td", { class: "barcol" }, el("div", { class: "bar", style: `width:${(100 * p.distance_km) / longest}%;--c:${typeColor("speed")}` })),
        el("td", { text: duration(p.moving_s) }),
        el("td", { text: p.moving_s ? `${num(p.distance_km / (p.moving_s / 3600), 0)} km/h` : "–" }),
        el("td", { text: p.fuel_known ? `${num(p.fuel_l, 2)} L` : "–" }),
        el("td", { text: num(l100, 1) }),
        el("td", { text: p.eco_s ? `${num((100 * p.eco_on) / p.eco_s, 0)}%` : "–" }),
        el("td", { text: p.top_speed === null ? "–" : `${num(p.top_speed, 0)} km/h` }));
    }));
    setText(more, `Show more (${rows.length - shown} left)`);
    setHidden(more, rows.length <= shown);
  };
  card.append(el("div", { class: "toolbar" }, el("h2", { text: "By period" }), seg),
    el("div", { class: "tablewrap" }, el("table", {}, head, body)), more);
  draw();
  return card;
}
function jumpTo(tripId, t, text, digits) {
  const trip = S.sessions.find((s) => s.id === tripId);
  if (!trip) return el("span", { text: num(text, digits) });
  return el("button", {
    class: "jump", type: "button", text: num(text, digits), title: `Open ${tripName(trip)} at ${elapsed(t)}`,
    onclick: () => { S.tab = "dashboard"; openSession(tripId, { t }); },
  });
}
function overallTable(rows, total) {
  const card = el("section", { class: "card" }, el("h2", { text: "Records and averages" }),
    el("p", { class: "muted", text: "Time-weighted over every trip that has the measure. Click a min or max to open the trip at that moment." }));
  const head = el("tr", {}, ...["Measure", "Unit", "Min", "Mean", "Max", "Std dev", "Trips"].map((l) => el("th", { text: l, scope: "col", class: l === "Unit" ? "left" : "" })));
  const body = el("tbody", {}, ...rows.map((r) => el("tr", {},
    el("td", {}, typeDot(r.type), r.label, " ", r.status ? el("span", { class: "tag", text: STATUS_LABEL[r.status] || r.status, title: "Not confirmed against a reference on the car" }) : null),
    el("td", { class: "left muted", text: r.unit }),
    el("td", {}, jumpTo(r.min_trip, r.min_t, r.min, r.digits)),
    el("td", { text: num(r.mean, r.digits) }),
    el("td", {}, jumpTo(r.max_trip, r.max_t, r.max, r.digits)),
    el("td", { class: "muted", text: num(r.stddev, Math.max(r.digits, 1)) }),
    el("td", { class: "muted", text: r.trips < total ? `${r.trips} of ${total}` : String(r.trips) }))));
  card.append(el("div", { class: "tablewrap" }, el("table", {}, el("thead", {}, head), body)));
  return card;
}
function overallHint(trips) {
  const parts = [];
  if (trips.length) {
    const first = startOf(trips[trips.length - 1]), last = startOf(trips[0]);
    parts.push(`${trips.length} trip${trips.length > 1 ? "s" : ""} from ${PERIOD_SHORT_FORMAT.format(first)} to ${PERIOD_SHORT_FORMAT.format(last)}.`);
  }
  const live = S.sessions.some((s) => s.live);
  const stationary = S.sessions.filter((s) => !s.live && s.kind !== "trip").length;
  const left = [];
  if (live) left.push("the live trip, until it ends");
  if (stationary) left.push(`${stationary} stationary or empty session${stationary > 1 ? "s" : ""}`);
  if (left.length) parts.push(`Not counted: ${left.join(", ")}.`);
  return el("div", { class: "hint", text: parts.join(" ") });
}
async function renderOverall(view) {
  const data = await api("/api/overall");
  if (S.tab !== "overall") return;
  const total = data.totals.trips;
  if (!total) {
    view.replaceChildren(overallHint(data.trips), el("div", { class: "note", text: "No finished trips yet: they appear here once recorded." }));
    return;
  }
  const odometer = data.table.find((r) => r.id === "odometer");
  view.replaceChildren(overallHint(data.trips), overallKpis(data.totals, odometer));
  const grid = el("div", { class: "grid2" });
  for (const key of ["rpm", "speed", "pedal", "boost"]) {
    const h = data.histograms[key];
    grid.append(barsCard(h.trips < total ? { ...h, note: `${h.trips} of ${total} trips` } : h));
  }
  view.append(grid);
  if (data.heatmap) view.append(heatCard(data.heatmap.trips < total ? { ...data.heatmap, note: `${data.heatmap.trips} of ${total} trips.` } : data.heatmap));
  view.append(periodCard(data.trips), overallTable(data.table, total));
}
