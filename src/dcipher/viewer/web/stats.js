/* Statistics: those of the open trip (Trip scope, or the selection) and those of all trips
   (All trips), same layout: indicators, time per band, range of each measure, engine map. */
"use strict";

const BAND_KEYS = ["speed", "rpm", "pedal", "boost"];
const RANGE_ROWS = ["speed", "rpm", "power", "torque", "pedal", "load", "brake", "boost", "rail", "fuel_lh", "fuel_l100", "coolant", "intake", "battery", "lat_g", "long_g"];
const RECORD_MIN_KM = 3;
const STOP_NAMED_S = 30;
const SPEED_STEP = 5; // km/h per column, as SPEED_STEP in distributions.py
const PHASES = {
  moving: "Moving",
  idle: "Idling: stopped, engine running",
  cut: "Injection cut (engine braking)",
  off: "Engine off",
};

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
/* Speed, continuous: one column per 5 km/h, the first one (stops and creeping) in grey; dashed, the mean when moving. */
function speedCard(profile, meanMoving) {
  const card = el("div", { class: "card panel speedp", "data-g": "speed" },
    el("h4", {}, el("span", { class: "mi" }, icon("speed")), el("span", { class: "u", text: "km/h · time spent" }),
      meanMoving ? el("span", { class: "u", text: `· ┆ ⌀ moving ${num(meanMoving, 0)}` }) : null));
  const total = profile.reduce((a, b) => a + b, 0);
  if (!total) { card.append(el("div", { class: "empty", text: "–" })); return card; }
  const top = Math.max(...profile);
  const span = profile.length * SPEED_STEP;
  const cols = el("div", { class: "vh" }, ...profile.map((seconds, k) => el("span", { class: k ? "c" : "c stop", "data-tip": `${k * SPEED_STEP}–${(k + 1) * SPEED_STEP} km/h${k ? "" : " (stops and creeping)"} · ${duration(seconds)} · ${share(seconds, total)}` },
    el("i", { style: `height:${((100 * seconds) / top).toFixed(1)}%` }))));
  if (meanMoving) cols.append(el("b", { class: "avg", style: `left:${((100 * meanMoving) / span).toFixed(2)}%` }));
  const step = span > 80 ? 20 : 10;
  const axis = el("div", { class: "vx" });
  for (let v = 0; v <= span; v += step) axis.append(el("span", { style: `left:${((100 * v) / span).toFixed(2)}%`, text: String(v) }));
  card.append(cols, axis);
  return card;
}
/* The trip in time: what the car does each second (moving, idling, engine braking, off); idling runs of
   STOP_NAMED_S or more carry their length. Click: that moment on the Dashboard. */
function barcodeCard(phases, from, to) {
  const span = Math.max(to - from, 1);
  const total = { moving: 0, idle: 0, cut: 0 };
  const track = el("div", { class: "bc" });
  const stops = el("div", { class: "bcs" });
  let lastStop = -Infinity;
  for (const [at, length, phase] of phases) {
    if (phase in total) total[phase] += length;
    if (!(phase in PHASES)) continue;
    const t = from + at, left = (100 * at) / span, width = (100 * length) / span;
    track.append(el("i", { class: `ph ${phase}`, style: `left:${left.toFixed(3)}%;width:${width.toFixed(3)}%`,
      "data-tip": `${PHASES[phase]} · ${elapsed(t)}–${elapsed(t + length)} · ${duration(length)} · click: go there`,
      onclick: () => openMoment(S.info.id, t) }));
    if (phase === "idle" && length >= STOP_NAMED_S && left - lastStop > 9) {
      stops.append(el("span", { style: `left:${(left + width / 2).toFixed(2)}%`, text: duration(length) }));
      lastStop = left;
    }
  }
  const axis = el("div", { class: "vx" });
  const step = niceStep(span, 6);
  for (let v = Math.ceil(from / step) * step; v <= to; v += step) axis.append(el("span", { style: `left:${((100 * (v - from)) / span).toFixed(2)}%`, text: elapsed(v) }));
  const key = (phase, label) => el("span", { class: "bck", "data-tip": PHASES[phase] }, el("i", { class: `ph ${phase}` }), `${label} ${elapsed(total[phase])}`);
  return el("div", { class: "card panel bcp" },
    el("h4", {}, icon("clock"), el("span", { class: "u", text: "trip in time" }), key("moving", "moving"), key("idle", "idle"), key("cut", "fuel cut")),
    stops, track, axis);
}
function ggCard(gg) {
  const card = el("div", { class: "card panel ggp", "data-g": "neutral" },
    el("h4", { "data-tip": "Lateral against longitudinal acceleration, time spent in each cell; dashed: the circle holding 95 % of the time" },
      icon("lat"), el("span", { class: "u", text: gg ? `g-g · ┄ 95 % inside ${num(gg.p95, 2)} g` : "g-g" })));
  if (!gg) { card.append(el("div", { class: "empty", text: "–" })); return card; }
  const canvas = el("canvas", { "data-k": "ggc" });
  canvas._gg = gg;
  card.append(canvas);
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
  const across = `left:${X(row.min)}%;width:${(X(row.max) - X(row.min)).toFixed(2)}%`;
  const top = row.shape ? Math.max(...row.shape) : 0;
  if (top > 0) {
    bar.append(el("span", { class: "shape", style: across }, ...row.shape.map((v) => el("i", { style: `height:${(100 * Math.sqrt(v / top)).toFixed(1)}%` }))));
  } else {
    bar.append(el("i", { class: "span", style: across }));
  }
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
    el("h4", {}, icon("all"), el("span", { class: "u", text: "range · " }), el("i", { class: "boxkey" }), el("span", { class: "u", text: " 5–95 % · | median · shape: time spent" })),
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
/* What the driver did: stops, clutch presses on the floor switch, reverse gear. */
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
      cell("idle", String(k.stops), "stops", `Stopped 5 s or more after moving${perKm(k.stops)}`, "neutral"),
      cell("clock", k.longest_idle_s ? elapsed(k.longest_idle_s) : "–", "longest idle", "Longest run stopped with the engine running", "neutral"),
      cell("clutch", known(k.clutch_presses), "clutch presses", k.clutch_presses === null ? noSwitch : `Clutch pressed to the floor${perKm(k.clutch_presses)}`, "pedal"),
      cell("clutch", k.clutch_s === null ? "–" : elapsed(k.clutch_s), "clutch down", k.clutch_s === null ? noSwitch : `Time with the clutch on the floor · ${share(k.clutch_s, k.duration_s)} of the time`, "pedal"),
      cell("dist", k.stops && km ? num(km / k.stops, 1) : "–", "km per stop", "Distance between stops: distance ÷ number of stops", "speed"),
      cell("left", known(k.reverse_count), "reverse", k.reverse_count === null ? "No reverse frame in this trip" : "Times reverse gear was engaged", "neutral")));
}
const WEEK_DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const WEEK_HOURS_MIN = 8;
/* When the car is driven: one row per weekday, one column per hour (browser time zone), disc area = km. */
function weekCard(trips) {
  const card = el("div", { class: "card panel weekp", "data-g": "speed" },
    el("h4", { "data-tip": "Trips by weekday and starting hour, in this browser's time zone · disc area = km" }, icon("cal"), el("span", { class: "u", text: "week · area = km" })));
  const cells = new Map();
  let first = 23, last = 0;
  for (const trip of trips) {
    const start = startOf(trip);
    const day = (start.getDay() + 6) % 7, hour = start.getHours();
    first = Math.min(first, hour);
    last = Math.max(last, hour);
    const cell = cells.get(`${day}:${hour}`) || { km: 0, trips: [] };
    cell.km += trip.distance_km;
    cell.trips.push(trip);
    cells.set(`${day}:${hour}`, cell);
  }
  if (!cells.size) { card.append(el("div", { class: "empty", text: "–" })); return card; }
  while (last - first + 1 < WEEK_HOURS_MIN) {
    if (first > 0) first -= 1;
    if (last - first + 1 < WEEK_HOURS_MIN && last < 23) last += 1;
  }
  const top = Math.max(...[...cells.values()].map((c) => c.km), 0.1);
  const grid = el("div", { class: "wk", style: `grid-template-columns: 2.4em repeat(${last - first + 1}, minmax(0, 1fr))` });
  WEEK_DAYS.forEach((name, day) => {
    grid.append(el("span", { class: "wd", text: name }));
    for (let hour = first; hour <= last; hour += 1) {
      const cell = cells.get(`${day}:${hour}`);
      if (!cell) { grid.append(el("span", { class: "wc" })); continue; }
      const longest = cell.trips.reduce((a, b) => (b.distance_km > a.distance_km ? b : a));
      const count = cell.trips.length;
      const size = Math.max(Math.sqrt(cell.km / top), 0.25);
      grid.append(el("button", { class: "wc on", type: "button", onclick: () => openMoment(longest.id, 0),
        "data-tip": `${name} ${hour}h · ${count} trip${count > 1 ? "s" : ""} · ${num(cell.km, 1)} km · click: open ${count > 1 ? "the longest" : "it"}` },
        el("i", { style: `--d:${size.toFixed(2)}` })));
    }
  });
  grid.append(el("span"));
  for (let hour = first; hour <= last; hour += 1) grid.append(el("span", { class: "wh", text: hour % 3 ? "" : `${hour}h` }));
  card.append(grid);
  return card;
}
/* Each trip: distance across (square root, short trips spread out), consumption up; the darker, the colder the
   engine at the start; the bigger, the longer. Above the scale: pinned to the top. */
function tripsCard(trips, average) {
  const card = el("div", { class: "card panel scp", "data-g": "temperature" },
    el("h4", { "data-tip": "Each trip: L/100 km against distance · darker = colder engine at the start · bigger = longer · click: open the trip" },
      icon("l100"), el("span", { class: "u", text: "trips · L/100 km" }),
      el("span", { class: "bck" }, el("i", { class: "dot cold" }), "cold"), el("span", { class: "bck" }, el("i", { class: "dot warm" }), "warm")));
  const points = trips.filter((t) => t.l100 !== null && t.l100 !== undefined && t.distance_km >= 0.3);
  if (!points.length) { card.append(el("div", { class: "empty", text: "–" })); return card; }
  const xHigh = Math.max(...points.map((t) => t.distance_km), 1);
  const yHigh = Math.ceil(Math.min(Math.max(...points.map((t) => t.l100)), Math.max(2.5 * (average || 6), 12)) / 2) * 2;
  const X = (km) => (100 * Math.sqrt(Math.min(km, xHigh) / xHigh)).toFixed(2);
  const Y = (l) => ((100 * Math.min(l, yHigh)) / yHigh).toFixed(2);
  const plot = el("div", { class: "sc" });
  const yStep = yHigh > 20 ? 5 : 2;
  for (let v = yStep; v <= yHigh + 1e-9; v += yStep) plot.append(el("span", { class: "gy", style: `bottom:${Y(v)}%` }, el("b", { text: num(v, 0) })));
  for (const km of [1, 2, 5, 10, 20, 50, 100, 200].filter((k) => k <= xHigh)) plot.append(el("span", { class: "gx", style: `left:${X(km)}%` }, el("b", { text: km === xHigh || km * 2 > xHigh ? `${km} km` : String(km) })));
  if (average) plot.append(el("span", { class: "avgl", style: `bottom:${Y(average)}%` }, el("b", { text: `all trips ${num(average, 1)}` })));
  for (const trip of [...points].sort((a, b) => b.duration_s - a.duration_s)) {
    const cold = trip.coolant_start === null || trip.coolant_start === undefined ? null : clamp((trip.coolant_start - 10) / 70, 0, 1);
    const size = Math.min(0.5 + Math.sqrt(trip.duration_s / 60) * 0.12, 1.6);
    const water = cold === null ? "water at start unknown" : `water ${num(trip.coolant_start, 0)} °C at the start`;
    plot.append(el("button", { class: cold === null ? "pt unknown" : "pt", type: "button", onclick: () => openMoment(trip.id, 0),
      style: `left:${X(trip.distance_km)}%;bottom:${Y(trip.l100)}%;--s:${size.toFixed(2)}em;--a:${cold === null ? 0 : (0.95 - 0.6 * cold).toFixed(2)}`,
      "data-tip": `${tripName(trip)} · ${num(trip.distance_km, 1)} km · ${num(trip.l100, 1)} L/100 km${trip.l100 > yHigh ? " (above the scale)" : ""} · ${duration(trip.duration_s)} · ${water}` }));
  }
  card.append(plot);
  return card;
}
/* The trips that stand out, one click away. */
function recordsRow(trips, table) {
  const longEnough = trips.filter((t) => t.l100 !== null && t.l100 !== undefined && t.distance_km >= RECORD_MIN_KM);
  const warmed = trips.filter((t) => t.coolant_start !== null && t.coolant_start !== undefined);
  const pick = (list, key, better) => (list.length ? list.reduce((a, b) => (better(b[key], a[key]) ? b : a)) : null);
  const speed = table.find((r) => r.id === "speed");
  const record = (name, trip, value, unitText, label, t = 0) => {
    if (!trip) return null;
    const where = S.sessions.find((s) => s.id === trip.id) || trips.find((t) => t.id === trip.id) || trip;
    return el("button", { class: "card kpi rec", type: "button", "data-tip": `${label} · ${tripName(where)} · click: open it`, onclick: () => openMoment(trip.id, t) },
      icon(name), el("span", { class: "num big", text: value }), el("span", { class: "u", text: unitText }));
  };
  const longest = pick(trips, "distance_km", (a, b) => a > b);
  const lasting = pick(trips, "duration_s", (a, b) => a > b);
  const frugal = pick(longEnough, "l100", (a, b) => a < b);
  const thirsty = pick(longEnough, "l100", (a, b) => a > b);
  const coldest = pick(warmed, "coolant_start", (a, b) => a < b);
  return el("div", { class: "recs" },
    record("dist", longest, longest && num(longest.distance_km, 1), "km · longest", "Longest trip"),
    record("clock", lasting, lasting && duration(lasting.duration_s), "longest drive", "Longest drive"),
    speed && speed.max_trip ? record("speed", { id: speed.max_trip }, num(speed.max, 0), "km/h · fastest", "Top speed", speed.max_t) : null,
    record("l100", frugal, frugal && num(frugal.l100, 1), "L/100 · best", `Lowest consumption over ${RECORD_MIN_KM} km or more`),
    record("fuel", thirsty, thirsty && num(thirsty.l100, 1), "L/100 · worst", `Highest consumption over ${RECORD_MIN_KM} km or more`),
    record("coolant", coldest, coldest && num(coldest.coolant_start, 0), "°C · coldest start", "Coldest engine at the start"));
}

/* Same frame for a trip and for all trips; `top` (the trip in time, the records) and `cards` (beside the map) differ. */
function statsLayout({ kpis, data, speeds, top, cards, overall, total }) {
  return el("div", { class: "all tall" },
    el("div", { class: "kpis" }, ...kpis),
    top,
    el("div", { class: "bands" }, ...BAND_KEYS.map((key) => (key === "speed" ? speedCard(data.speed_hist || [], speeds) : bandsCard(key, data.histograms[key])))),
    rangesCard(data.table, overall, total),
    heatCard(data.heatmap),
    ...cards);
}

/* Where a trip's fuel comes from: the 66A counter, or the injected quantity for trips without it. */
function tripFuelTip(k) {
  const via = { counter: " · 66A counter", injection: " · injected quantity" }[k.fuel_source] || "";
  const computer = k.trip_fuel_delta !== null && k.trip_fuel_delta !== undefined ? ` · trip computer ${num(k.trip_fuel_delta, 1)} L` : "";
  return `Fuel used ÷ distance${via}${computer}`;
}
/* All trips: how many trips fell back on the injected quantity, none said when all come from the counter. */
function injectionNote(sources) {
  const n = (sources || {}).injection || 0;
  return n ? ` · ${n} trip${n > 1 ? "s" : ""} by injected quantity` : "";
}

/* ---------- the open trip ---------- */
async function renderTripStats(view) {
  const id = S.info.id;
  const scope = S.sel ? `?from=${S.sel[0]}&to=${S.sel[1]}` : "";
  const data = await api(`/api/session/${encodeURIComponent(id)}/stats${scope}`);
  if (S.page !== "stats" || S.scope === "all" || !S.info || S.info.id !== id) return;
  const k = data.kpis;
  const fuelTip = tripFuelTip(k);
  const kpis = [
    kpi("dist", num(k.distance_km, 1), "km", k.trip_km_delta !== null && k.trip_km_delta !== undefined ? `Distance from speed · trip computer ${num(k.trip_km_delta, 1)} km` : "Distance from speed"),
    kpi("clock", duration(k.duration_s), "driving time", `Engine running ${duration(k.running_s)}`),
    kpi("speed", num(k.avg_speed_moving, 1), "km/h moving", "Average speed while moving"),
    kpi("l100", num(k.l100_calc, 1), "L/100 km", k.fuel_calc_l !== null ? `${fuelTip} · ${num(k.fuel_calc_l, 2)} L` : fuelTip),
    kpi("leaf", k.eco_share === null ? "–" : `${Math.round(100 * k.eco_share)}%`, "eco mode", "Share of time in eco mode"),
    kpi("idle", share(k.idle_s, k.duration_s), "idling", `Stopped, engine running · ${duration(k.idle_s)}`),
    kpi("cut", duration(k.cut_s), "fuel cut", "Injection cut (engine braking)"),
  ];
  if (S.sel) {
    kpis.unshift(el("button", { class: "card kpi selkpi", type: "button", "data-tip": "Statistics of the selection only. Click to clear.", onclick: clearSelection },
      icon("x"), el("span", { class: "num big", text: `${elapsed(S.sel[0])}–${elapsed(S.sel[1])}` }), el("span", { class: "u", text: "selection" })));
  }
  view.replaceChildren(statsLayout({ kpis, data, speeds: k.avg_speed_moving, top: barcodeCard(data.phases || [], data.from, data.to), cards: [ggCard(data.gg), actionsCard(k)], overall: false, total: 1 }));
  afterRender();
}

/* ---------- all trips ---------- */
/* What the total leaves aside, for the tooltip of the trips indicator. */
function leftOut() {
  const incomplete = S.sessions.filter((s) => s.kind === "trip" && s.incomplete).length;
  const stationary = S.sessions.filter((s) => s.kind !== "trip").length;
  const left = [];
  if (incomplete) left.push(`${incomplete} incomplete trip${incomplete > 1 ? "s" : ""}`);
  if (stationary) left.push(`${stationary} stationary or empty session${stationary > 1 ? "s" : ""}`);
  return left.length ? `Finished trips · not counted: ${left.join(", ")}` : "Finished trips";
}
async function renderAll(view) {
  const data = await api("/api/overall");
  if (S.scope !== "all") return;
  const k = data.totals;
  if (!k.trips) { view.replaceChildren(el("div", { class: "empty big", text: "No finished trips yet." })); return; }
  const kpis = [
    kpi("flag", String(k.trips), "trips", leftOut()),
    kpi("dist", num(k.distance_km, 1), "km", "Distance from speed"),
    kpi("clock", hoursMinutes(k.moving_s), "driving time", `Engine running ${hoursMinutes(k.running_s)}`),
    kpi("speed", num(k.avg_speed_moving, 1), "km/h moving", "Average speed while moving"),
    kpi("l100", num(k.l100, 1), "L/100 km", `Fuel used ÷ distance · ${num(k.fuel_l, 1)} L over ${num(k.fuel_km, 1)} km${injectionNote(k.fuel_sources)}`),
    kpi("leaf", k.eco_share === null ? "–" : `${Math.round(100 * k.eco_share)}%`, "eco mode", "Share of time in eco mode"),
    kpi("idle", share(k.idle_s, k.duration_s), "idling", `Stopped, engine running · ${hoursMinutes(k.idle_s)}`),
    kpi("cut", `${Math.round(k.cut_s / 60)} min`, "fuel cut", "Injection cut (engine braking)"),
  ];
  view.replaceChildren(statsLayout({ kpis, data, speeds: k.avg_speed_moving, top: recordsRow(data.trips, data.table), cards: [weekCard(data.trips), tripsCard(data.trips, k.l100)], overall: true, total: k.trips }));
  afterRender();
}
