/* Statistics: those of the open trip (Live and Trip scopes, or the selection) and those of all trips
   (All trips), same layout: indicators, time per band, range of each measure, engine map. */
"use strict";

const BAND_KEYS = ["speed", "rpm", "pedal", "boost"];
const RANGE_ROWS = ["speed", "rpm", "power", "torque", "pedal", "load", "brake", "boost", "rail", "fuel_lh", "fuel_l100", "coolant", "intake", "battery", "lat_g", "long_g"];
const DAYS_SHOWN = 10;

function kpi(name, text, unitText, tip) {
  return el("div", { class: "card kpi", "data-tip": tip }, icon(name), el("span", { class: "num big", text }), el("span", { class: "u", text: unitText }));
}
function hoursMinutes(seconds) {
  const s = Math.max(0, Math.round(seconds || 0));
  return `${Math.floor(s / 3600)} h ${String(Math.floor((s % 3600) / 60)).padStart(2, "0")}`;
}
function share(part, total) { return total ? `${Math.round((100 * part) / total)}%` : "–"; }

function bandsCard(key, histogram) {
  const card = el("div", { class: "card panel", "data-g": typeOf(key) }, el("h4", {}, el("span", { class: "mi" }, icon(MEASURE_ICON[key])), el("span", { class: "u", text: histogram.unit })));
  const used = histogram.bands.map((b, i) => (b.seconds ? i : -1)).filter((i) => i >= 0);
  if (!used.length) { card.append(el("div", { class: "empty", text: "–" })); return card; }
  // Empty or nearly empty bands at the tail: hidden, the room goes to the others.
  let last = used[used.length - 1];
  while (last > used[0] + 2 && histogram.bands[last].share < 0.005) last -= 1;
  const bands = histogram.bands.slice(used[0], last + 1);
  const top = Math.max(...bands.map((b) => b.share), 1e-9);
  for (const band of bands) {
    card.append(el("div", { class: "hb", "data-tip": `${duration(band.seconds)} in this band` },
      el("span", { text: band.label }),
      el("span", { class: "tr" }, el("i", { class: "fl", style: `width:${((100 * band.share) / top).toFixed(1)}%` })),
      el("b", { text: `${Math.round(100 * band.share)}%` })));
  }
  return card;
}
function rangeBar(row, id) {
  const measure = S.measures[id] || {};
  let [low, high] = measure.range || [row.min, row.max];
  low = Math.min(low, row.min);
  high = Math.max(high, row.max);
  if (!(high > low)) high = low + 1;
  const X = (v) => (((v - low) / (high - low)) * 100).toFixed(2);
  const bar = el("span", { class: "rbar" }, el("i", { class: "rail" }));
  bar.append(el("i", { class: "span", style: `left:${X(row.min)}%;width:${(X(row.max) - X(row.min)).toFixed(2)}%` }));
  if (row.p05 !== null && row.p05 !== undefined && row.p95 !== null && row.p95 !== undefined) {
    bar.append(el("i", { class: "box", style: `left:${X(row.p05)}%;width:${(X(row.p95) - X(row.p05)).toFixed(2)}%` }));
  }
  if (row.median !== null && row.median !== undefined) bar.append(el("i", { class: "med", style: `left:calc(${X(row.median)}% - 1.5px)` }));
  return bar;
}
/* A click on a min or a max: the instant in the open trip, or the trip where it happened. */
function extremeCell(row, kind, overall) {
  const digits = row.digits;
  const tripId = overall ? row[`${kind}_trip`] : S.info && S.info.id;
  const t = row[`${kind}_t`];
  const trip = overall ? S.sessions.find((s) => s.id === tripId) : S.info;
  const label = kind === "min" ? "Minimum" : "Maximum";
  if (!trip || t === undefined || t === null) return el("span", { class: "n", text: num(row[kind], digits), "data-tip": label });
  const where = overall ? `opens ${tripName(trip)} at ${elapsed(t)}` : `go to ${elapsed(t)}`;
  return el("button", { class: "n jump", type: "button", text: num(row[kind], digits), "data-tip": `${label} · click: ${where}`, onclick: () => openMoment(tripId, t) });
}
function rangesCard(table, overall, total) {
  const rows = new Map(table.map((r) => [r.id, r]));
  const card = el("div", { class: "card panel ranges" },
    el("h4", {}, icon("all"), el("span", { class: "u", text: "range · " }), el("i", { class: "boxkey" }), el("span", { class: "u", text: " 5–95 % · | median" })),
    el("div", { class: "rg hd" }, el("span"), el("span"), el("span"), el("span", { class: "n", text: "↓" }), el("span", { class: "n", text: "~" }), el("span", { class: "n avg", text: "⌀" }), el("span", { class: "n", text: "↑" })));
  for (const id of RANGE_ROWS) {
    const row = rows.get(id);
    if (!row) continue;
    const partial = overall && row.trips < total ? ` · ${row.trips} of ${total} trips` : "";
    card.append(el("div", { class: "rg", "data-g": typeOf(id) },
      el("span", { class: "mi", "data-tip": `${titleOf(id).replace(" · no signal", "")}${partial}` }, icon(MEASURE_ICON[id])),
      el("span", { class: "u", text: row.unit }),
      rangeBar(row, id),
      extremeCell(row, "min", overall),
      el("span", { class: "n m", text: num(row.median, row.digits), "data-tip": overall ? "Median (approximate)" : "Median" }),
      el("span", { class: "n avg", text: num(row.mean, row.digits), "data-tip": "Mean, time-weighted" }),
      extremeCell(row, "max", overall)));
  }
  return card;
}
function heatCard(heat) {
  const yName = heat ? heat.y_label.replace(/ \(.*/, "") : "";
  const yIcon = { Torque: "torque", Load: "load", "Boost pressure": "boost" }[yName] || "torque";
  const card = el("div", { class: "card panel heatp", "data-g": "rpm" },
    el("h4", { "data-tip": "Time spent in each cell: the darker, the longer" }, el("span", { class: "mi" }, icon("rpm")), el("span", { class: "u", text: "rpm" }), icon(yIcon),
      el("span", { class: "u", text: heat ? `${heat.y_label.replace(/.*\((.*)\)/, "$1")} · time spent` : "" })));
  if (!heat) { card.append(el("div", { class: "empty", text: "–" })); return card; }
  const canvas = el("canvas", { "data-k": "heat" });
  canvas._heat = heat;
  card.append(canvas);
  return card;
}
function splitCard(k) {
  const total = k.duration_s || 1;
  const row = (name, seconds, type, tip) => el("div", { class: "hb split", "data-tip": tip, "data-g": type },
    el("span", { class: "mi" }, icon(name)),
    el("span", { class: "tr" }, el("i", { class: "fl", style: `width:${((100 * seconds) / total).toFixed(1)}%` })),
    el("b", { text: elapsed(seconds) }));
  return el("div", { class: "card panel dayp" },
    el("h4", {}, icon("clock"), el("span", { class: "u", text: `time split · ${elapsed(k.duration_s)}` })),
    row("speed", k.moving_s, "speed", "Moving"),
    row("idle", k.idle_s, "neutral", "Idling: stopped, engine running"),
    row("cut", k.cut_s, "fuel", "Injection cut (engine braking)"));
}
/* What the driver did: stops, clutch and reverse gear (clutch floor switch and reverse switch, checked on the car). */
function actionsCard(k) {
  const km = k.distance_km >= 1 ? k.distance_km : null;
  const perKm = (count) => (count === null || count === undefined || !km ? "" : ` · ${num(count / km, 1)} per km`);
  const known = (count) => (count === null || count === undefined ? "–" : String(count));
  const cell = (name, text, label, tip, type) => el("div", { class: "act", "data-tip": tip, "data-g": type },
    el("span", { class: "mi" }, icon(name)), el("b", { class: "num", text }), el("span", { class: "u", text: label }));
  const noSwitch = "No clutch frame (0x55D) in this trip";
  return el("div", { class: "card panel actp" },
    el("h4", {}, icon("flag"), el("span", { class: "u", text: "driver actions" })),
    el("div", { class: "acts" },
      cell("idle", String(k.stops), "stops", `Came to a halt after moving${perKm(k.stops)}`, "neutral"),
      cell("clock", k.longest_idle_s ? elapsed(k.longest_idle_s) : "–", "longest idle", "Longest run stopped with the engine running", "neutral"),
      cell("clutch", known(k.clutch_presses), "clutch presses", k.clutch_presses === null ? noSwitch : `Clutch pressed to the floor${perKm(k.clutch_presses)}`, "pedal"),
      cell("clutch", k.clutch_s === null ? "–" : elapsed(k.clutch_s), "clutch down", k.clutch_s === null ? noSwitch : `Time with the clutch on the floor · ${share(k.clutch_s, k.duration_s)} of the trip`, "pedal"),
      cell("dist", k.stops && km ? num(km / k.stops, 1) : "–", "km between stops", "Distance ÷ number of stops", "speed"),
      cell("left", known(k.reverse_count), "reverse", k.reverse_count === null ? "No reverse frame in this trip" : "Times reverse gear was engaged", "neutral")));
}
const DAY_KEY = new Intl.DateTimeFormat("en-CA", { year: "numeric", month: "2-digit", day: "2-digit" });
function daysCard(trips) {
  const days = new Map();
  for (const trip of trips) {
    const key = DAY_KEY.format(startOf(trip));
    days.set(key, (days.get(key) || 0) + trip.distance_km);
  }
  const keys = [...days.keys()].sort().slice(-DAYS_SHOWN);
  const top = Math.max(...keys.map((k) => days.get(k)), 0.1);
  return el("div", { class: "card panel dayp" },
    el("h4", {}, icon("dist"), el("span", { class: "u", text: "km per day" })),
    el("div", { class: "days" }, ...keys.map((key) => el("div", { class: "d", "data-tip": `${num(days.get(key), 1)} km` },
      el("b", { text: num(days.get(key), 0) }), el("i", { style: `height:${((days.get(key) / top) * 80).toFixed(0)}%` }),
      el("span", { text: `${key.slice(8)}/${key.slice(5, 7)}` })))));
}
function statsLayout(kpis, histograms, table, heat, side, overall, total) {
  return el("div", { class: "all" },
    el("div", { class: "kpis" }, ...kpis),
    el("div", { class: "bands" }, ...BAND_KEYS.map((key) => bandsCard(key, histograms[key]))),
    rangesCard(table, overall, total),
    heatCard(heat),
    side);
}

/* ---------- the open trip ---------- */
async function renderTripStats(view) {
  const id = S.info.id;
  const scope = S.sel ? `?from=${S.sel[0]}&to=${S.sel[1]}` : "";
  const data = await api(`/api/session/${encodeURIComponent(id)}/stats${scope}`);
  if (S.page !== "stats" || S.scope === "all" || !S.info || S.info.id !== id) return;
  const k = data.kpis;
  const fuelTip = k.fuel_source === "counter" ? "Fuel used ÷ distance · 66A counter" : k.trip_fuel_delta !== null && k.trip_fuel_delta !== undefined ? `Fuel used ÷ distance · trip computer ${num(k.trip_fuel_delta, 1)} L` : "Fuel used ÷ distance";
  const kpis = [
    kpi("dist", num(k.distance_km, 1), "km", k.trip_km_delta !== null && k.trip_km_delta !== undefined ? `Distance from speed · trip computer ${num(k.trip_km_delta, 1)} km` : "Distance from speed"),
    kpi("clock", duration(k.duration_s), "driving time", `Engine running ${duration(k.running_s)}`),
    kpi("speed", num(k.avg_speed_moving, 1), "km/h moving", "Average speed while moving"),
    kpi("l100", num(k.l100_calc, 1), "L/100 km", k.fuel_calc_l !== null ? `${fuelTip} · ${num(k.fuel_calc_l, 2)} L` : fuelTip),
    kpi("eco", k.eco_share === null ? "–" : `${Math.round(100 * k.eco_share)}%`, "eco mode", "Share of time in eco mode"),
    kpi("idle", share(k.idle_s, k.duration_s), "idling", `Stopped, engine running · ${duration(k.idle_s)}`),
    kpi("cut", duration(k.cut_s), "fuel cut", "Injection cut (engine braking)"),
  ];
  if (S.sel) {
    kpis.unshift(el("button", { class: "card kpi selkpi", type: "button", "data-tip": "Statistics of the selection only. Click to clear.", onclick: clearSelection },
      icon("x"), el("span", { class: "num big", text: `${elapsed(S.sel[0])}–${elapsed(S.sel[1])}` }), el("span", { class: "u", text: "selection" })));
  }
  view.replaceChildren(statsLayout(kpis, data.histograms, data.table, data.heatmap, el("div", { class: "sidep" }, splitCard(k), actionsCard(k)), false, 1));
  afterRender();
}

/* ---------- all trips ---------- */
/* What the total leaves aside, for the tooltip of the trips indicator. */
function leftOut() {
  const live = S.sessions.some((s) => s.live);
  const stationary = S.sessions.filter((s) => !s.live && s.kind !== "trip").length;
  const left = [];
  if (live) left.push("the live trip, until it ends");
  if (stationary) left.push(`${stationary} stationary or empty session${stationary > 1 ? "s" : ""}`);
  return left.length ? `Finished trips · not counted: ${left.join(", ")}` : "Finished trips";
}
async function renderAll(view) {
  const data = await api("/api/overall");
  if (S.scope !== "all") return;
  const k = data.totals;
  if (!k.trips) { view.replaceChildren(el("div", { class: "empty big", text: "No finished trips yet." })); return; }
  const counter = (k.fuel_sources || {}).counter || 0;
  const kpis = [
    kpi("flag", String(k.trips), "trips", leftOut()),
    kpi("dist", num(k.distance_km, 1), "km", "Distance from speed"),
    kpi("clock", hoursMinutes(k.moving_s), "driving time", `Engine running ${hoursMinutes(k.running_s)}`),
    kpi("speed", num(k.avg_speed_moving, 1), "km/h moving", "Average speed while moving"),
    kpi("l100", num(k.l100, 1), "L/100 km", `Fuel used ÷ distance · ${num(k.fuel_l, 1)} L over ${num(k.fuel_km, 1)} km${counter ? ` · ${counter} trip${counter > 1 ? "s" : ""} by 66A counter` : ""}`),
    kpi("eco", k.eco_share === null ? "–" : `${Math.round(100 * k.eco_share)}%`, "eco mode", "Share of time in eco mode"),
    kpi("idle", share(k.idle_s, k.duration_s), "idling", `Stopped, engine running · ${hoursMinutes(k.idle_s)}`),
    kpi("cut", `${Math.round(k.cut_s / 60)} min`, "fuel cut", "Injection cut (engine braking)"),
  ];
  view.replaceChildren(statsLayout(kpis, data.histograms, data.table, data.heatmap, daysCard(data.trips), true, k.trips));
  afterRender();
}
