/* The dashboard (dials, trip computer, telltales, add-on gauges, chosen tracks) and the page of all the trip's
   measures. Here, things are only built: values are set on each frame by paintFrame (view.js), from the
   data-val, data-bar, data-st, data-state, data-alert, data-lamp and data-trip attributes. */
"use strict";

// A dashboard entry can overlay several measures with the same unit (solid line, then dashes).
const PICK = {
  speed: ["speed"], rpm: ["rpm"], power: ["power"], torque: ["torque"], boost: ["boost", "boost_sp"], coolant: ["coolant"],
  g: ["lat_g", "long_g"], clutch: ["clutch"], brake: ["brake"], pedal: ["pedal", "load"], fuel_l100: ["fuel_l100"], battery: ["battery"],
};
const PICK_TIP = {
  g: "Lateral (solid) and longitudinal (dashed) acceleration, g",
  pedal: "Accelerator pedal (solid) and engine load (dashed), %",
  boost: "Boost pressure (solid) and target (dashed), bar",
};

function loadPicked() {
  try {
    const saved = JSON.parse(localStorage.getItem(PICKED_KEY) || "null");
    if (Array.isArray(saved)) {
      const valid = saved.filter((key) => PICK[key]).slice(-MAX_PICKED);
      if (valid.length) S.picked = valid;
    }
  } catch (error) {
    // choice kept for this page only
  }
}
function togglePick(key) {
  const at = S.picked.indexOf(key);
  if (at >= 0) { if (S.picked.length > 1) S.picked.splice(at, 1); }
  else { S.picked.push(key); if (S.picked.length > MAX_PICKED) S.picked.shift(); }
  try { localStorage.setItem(PICKED_KEY, JSON.stringify(S.picked)); } catch (error) { /* same */ }
  render();
}

const value = (id, cls = "num big") => el("span", { class: cls, "data-val": id, text: "–" });
const unit = (id) => el("span", { class: "u", text: (S.measures[id] || {}).unit || "" });
const measureIcon = (id, tip = titleOf(id)) => el("span", { class: "mi", "data-tip": tip }, icon(MEASURE_ICON[id]));
function pickAttrs(key, extra = "") {
  return { role: "button", tabindex: "0", "data-pick": key, "data-tip": PICK_TIP[key] || titleOf(PICK[key][0]), class: `pick${S.picked.includes(key) ? " on" : ""}${extra}` };
}
function alertMark(id) {
  const m = S.measures[id];
  if (!m || (m.warn === undefined && m.crit === undefined && m.low === undefined)) return null;
  return el("span", { class: "alertmark", "data-alert": id, hidden: true }, icon("warn"));
}

/* ---------------- dashboard ---------- */
/* Telltales with the car's own symbols, in three fixed groups: Stop (red), Check (orange), Lights. A red warning is
   filled and ringed, an orange one filled, a light drawn as an outline in its colour: the severity never rests on the
   hue alone, and each telltale carries its name. The indicators sit in the speedometer's header, the gear shift
   arrows in the rev counter's. While the cluster runs its lamp check, all of them light up, as in the car. */
const lit = (id) => (t) => isLit(id, t);
const valueIn = (id, values) => (t) => values.includes(valueOf(id, t));
const DOORS = ["driver_door", "passenger_door", "rear_left_door", "rear_right_door", "tailgate", "hood"];
const LAMP_GROUPS = [["stop", "Stop"], ["check", "Check"], ["lights", "Lights"]];
const LAMPS = [
  { k: "shiftUp", at: "rpm", g: "sym", c: "ink", ids: ["shift"], on: valueIn("shift", [1]), nm: "Shift up", tip: "Gear shift indicator: shift up" },
  { k: "shiftDown", at: "rpm", g: "sym", c: "ink", ids: ["shift"], on: valueIn("shift", [2]), nm: "Shift down", tip: "Gear shift indicator: shift down" },
  { k: "blinkL", at: "speed", g: "sym", c: "tt-green", ids: ["indicator_lamps"], on: valueIn("indicator_lamps", [1, 3]), nm: "Left", tip: "Left indicator" },
  { k: "blinkR", at: "speed", g: "sym", c: "tt-green", ids: ["indicator_lamps"], on: valueIn("indicator_lamps", [2, 3]), nm: "Right", tip: "Right indicator" },
  { k: "park", at: "stop", g: "warn", c: "tt-red", ids: ["handbrake"], on: lit("handbrake"), nm: "Handbrake", tip: "Handbrake applied" },
  { k: "battlamp", at: "stop", g: "warn", c: "tt-red", ids: ["battery_warning"], on: lit("battery_warning"), nm: "Charging", tip: "Battery charge warning" },
  { k: "oil", at: "stop", g: "warn", c: "tt-red", ids: ["oil_warning"], on: lit("oil_warning"), nm: "Oil pressure", tip: "Oil pressure warning" },
  { k: "coolantw", at: "stop", g: "warn", c: "tt-red", ids: ["coolant_warning"], on: lit("coolant_warning"), nm: "Coolant", tip: "Coolant temperature warning" },
  { k: "airbag", at: "stop", g: "warn", c: "tt-red", ids: ["airbag"], on: lit("airbag"), nm: "Airbag", tip: "Airbag fault" },
  { k: "door", at: "stop", g: "warn", c: "tt-red", ids: DOORS, on: (t) => DOORS.some((id) => isLit(id, t)), nm: "Door open", tip: "Door, tailgate or bonnet open" },
  { k: "belt", at: "stop", g: "warn", c: "tt-red", ids: ["belt_driver", "belt_passenger"], on: (t) => isLit("belt_driver", t) || isLit("belt_passenger", t), nm: "Seatbelt", tip: "Seatbelt reminder (on the centre console in the car)" },
  { k: "multi", at: "check", g: "warn", c: (t) => (valueOf("vehicle_warning", t) >= 2 ? "tt-red" : "tt-amber"), ids: ["vehicle_warning"], on: lit("vehicle_warning"), nm: "Warning", tip: "Vehicle warning: red STOP, orange SERVICE" },
  { k: "engine", at: "check", g: "warn", c: "tt-amber", ids: ["mil"], on: lit("mil"), nm: "Engine", tip: "Engine malfunction" },
  { k: "glow", at: "check", g: "warn", c: "tt-amber", ids: ["preheat"], on: lit("preheat"), nm: "Preheating", tip: "Diesel preheating" },
  { k: "dpf", at: "check", g: "warn", c: "tt-amber", ids: ["dpf_warning"], on: lit("dpf_warning"), nm: "Particulate filter", tip: "Particulate filter clogged" },
  { k: "abs", at: "check", g: "warn", c: "tt-amber", ids: ["abs_fault"], on: lit("abs_fault"), nm: "ABS", tip: "ABS fault" },
  { k: "esp", at: "check", g: "warn", c: "tt-amber", ids: ["esp_fault"], on: lit("esp_fault"), nm: "ESC", tip: "ESC fault" },
  { k: "fuel", at: "check", g: "warn", c: "tt-amber", ids: ["fuel_low"], on: lit("fuel_low"), nm: "Low fuel", tip: "Low fuel" },
  { k: "sidelight", at: "lights", g: "info", c: "tt-green", ids: ["position_lights"], on: lit("position_lights"), nm: "Position", tip: "Position lights" },
  { k: "lowbeam", at: "lights", g: "info", c: "tt-green", ids: ["low_beam"], on: lit("low_beam"), nm: "Low beam", tip: "Low beam" },
  { k: "highbeam", at: "lights", g: "info", c: "tt-blue", ids: ["high_beam"], on: lit("high_beam"), nm: "High beam", tip: "High beam" },
  { k: "fogfront", at: "lights", g: "info", c: "tt-green", ids: ["front_fog"], on: lit("front_fog"), nm: "Front fog", tip: "Front fog lights" },
  { k: "fogrear", at: "lights", g: "info", c: "tt-amber", ids: ["rear_fog"], on: lit("rear_fog"), nm: "Rear fog", tip: "Rear fog light" },
  { k: "eco", at: "lights", g: "info", c: "tt-green", ids: ["eco"], on: valueIn("eco", [1]), nm: "Eco mode", tip: "Eco mode" },
];
/* The multifunction lamp's name follows its colour, as on the car's display. */
function lampName(lamp, on, color) {
  if (lamp.k !== "multi" || !on) return lamp.nm;
  return color === "tt-red" ? "STOP" : "SERVICE";
}
function lampNode(lamp, index) {
  const color = typeof lamp.c === "function" ? "tt-amber" : lamp.c;
  const attrs = { class: `lamp ${lamp.g}${color === "tt-red" ? " red" : ""}`, "data-lamp": index, style: `--tt: var(--${color})`, "data-tip": lamp.tip };
  if (lamp.g === "sym") return el("span", attrs, icon(lamp.k));
  return el("span", attrs, el("span", { class: "tile" }, icon(lamp.k)), el("span", { class: "nm", text: lamp.nm }));
}
function lampsAt(at) { return LAMPS.map((lamp, i) => (lamp.at === at ? lampNode(lamp, i) : null)); }
function paintLamps(nodes, t) {
  const check = isLit("lamp_check", t);
  for (const [node, index] of nodes) {
    const lamp = LAMPS[index];
    const missing = !lamp.ids.some((id) => resolve(id));
    const on = check || (!missing && lamp.on(t));
    if (node.classList.contains("on") !== on) node.classList.toggle("on", on);
    if (node.classList.contains("nodata") !== missing) {
      node.classList.toggle("nodata", missing);
      node.dataset.tip = missing ? `${lamp.tip} · no signal in this trip` : lamp.tip;
    }
    if (typeof lamp.c === "function") {
      const color = check ? "tt-red" : lamp.c(t);
      const style = `var(--${color})`;
      if (node.style.getPropertyValue("--tt") !== style) node.style.setProperty("--tt", style);
      if (node.classList.contains("red") !== (color === "tt-red")) node.classList.toggle("red", color === "tt-red");
      const name = node.querySelector(".nm");
      if (name) setText(name, lampName(lamp, on, color));
    }
  }
}
function telltales() {
  const groups = LAMP_GROUPS.flatMap(([at, title], i) => [
    i ? el("span", { class: "ttsep" }) : null,
    el("div", { class: "ttg" }, el("span", { class: "ttn", text: title }), el("div", { class: "lamps" }, ...lampsAt(at)))]);
  return el("div", { class: "card a-tt" }, ...groups);
}

/* Trip computer: every page of the car's one at once, in the handbook order. Averages, distance and fuel are the
   car's own, since the trip computer was last reset; the range is computed. */
const TANK_L = 50, FUEL_BLOCKS = 10; // usable tank capacity, from the handbook
function range(litres, l100) { return litres === null || !l100 ? null : (litres / l100) * 100; }
function fuelBlocks(litres) { return litres === null ? 0 : clamp(Math.round((litres / TANK_L) * FUEL_BLOCKS), 0, FUEL_BLOCKS); }
const TRIP_ROWS = [
  { tag: "INST", unit: "L/100 km", tip: "Instant consumption, shown above 30 km/h as in the car", val: (t) => ((valueOf("speed", t) ?? 0) < 30 ? "--.-" : fmt("fuel_l100", valueOf("fuel_l100", t))) },
  { tag: "AVG", unit: "L/100 km", tip: "Average consumption since the trip computer was reset", val: (t) => fmt("trip_l100", valueOf("trip_l100", t)) },
  { tag: "RANGE", unit: "km", tip: "Range: fuel in the tank over the trip computer average (computed: the car's own figure is not on the bus)", val: (t) => num(range(valueOf("fuel_tank", t), valueOf("trip_l100", t)), 0) },
  { tag: "TRIP", unit: "km", tip: "Distance since the trip computer was reset", val: (t) => fmt("trip_km", valueOf("trip_km", t)) },
  { tag: "FUEL USED", unit: "L", tip: "Fuel used since the trip computer was reset", val: (t) => fmt("trip_fuel", valueOf("trip_fuel", t)) },
  { tag: "AVG SPEED", unit: "km/h", tip: "Average speed since the trip computer was reset", val: (t) => num(valueOf("trip_avg_speed", t), 0) },
  { tag: "OIL CHANGE", unit: "km", tip: "Distance to the next oil change", val: (t) => fmt("oil_drain", valueOf("oil_drain", t)) },
];
function tripCard() {
  const rows = TRIP_ROWS.map((row, i) => el("div", { class: i ? "" : "hero", "data-tip": row.tip },
    el("span", { text: row.tag }), el("b", {}, el("span", { "data-l": `r${i}`, text: "–" }), el("small", { text: row.unit }))));
  return el("div", { class: "card a-trip", "data-trip": "1", "data-g": "fuel" },
    el("span", { class: "gh" }, icon("dist"), el("span", { text: "Trip computer" })),
    el("div", { class: "tcgrid" }, ...rows),
    el("div", { class: "fuelbar", "data-tip": `Fuel in the tank, in blocks as in the car (${TANK_L} L tank)` },
      icon("fuel"), el("span", { class: "blocks" }, ...Array.from({ length: FUEL_BLOCKS }, (_, i) => el("i", { "data-l": `b${i}` }))), el("b", { "data-l": "tank", text: "–" })),
    el("div", { class: "tcfoot" },
      el("span", { "data-tip": "Odometer" }, el("span", { "data-l": "odo", text: "–" }), " km"),
      el("span", { "data-tip": "Outside temperature" }, "Outside ", el("span", { "data-l": "out", text: "–" }), " °C")));
}
function paintTripComputer(node, t) {
  if (!node) return;
  if (!node._parts) node._parts = Object.fromEntries([...node.querySelectorAll("[data-l]")].map((n) => [n.dataset.l, n]));
  const p = node._parts;
  TRIP_ROWS.forEach((row, i) => setText(p[`r${i}`], row.val(t)));
  const odo = valueOf("odometer", t), tank = valueOf("fuel_tank", t);
  setText(p.odo, odo === null ? "–" : num(odo, 0));
  setText(p.out, fmt("ambient", valueOf("ambient", t)));
  setText(p.tank, tank === null ? "–" : `${num(tank, 0)} L`);
  const blocks = fuelBlocks(tank);
  for (let i = 0; i < FUEL_BLOCKS; i++) {
    const cls = i >= blocks ? "" : blocks <= 1 ? "low" : "on";
    if (p[`b${i}`].className !== cls) p[`b${i}`].className = cls;
  }
}

/* Rev counter and speedometer: a click on the card adds or removes its track. */
function dialCard(key, title) {
  return el("div", { ...pickAttrs(key, " card dialcard"), "data-g": typeOf(key), "data-tip": `${titleOf(key)} · click: add or remove its track` },
    el("span", { class: "gh" }, icon(MEASURE_ICON[key]), el("span", { text: title }), el("span", { class: "syms" }, ...lampsAt(key))),
    el("canvas", { "data-k": "dial", "data-m": key }));
}
function gauge(key, kind, title, extra = {}) {
  const id = PICK[key][0];
  return el("div", { ...pickAttrs(key, " card gauge"), "data-g": typeOf(id) },
    el("span", { class: "gh" }, icon(MEASURE_ICON[id]), el("span", { text: title }), alertMark(id)),
    el("canvas", { "data-k": kind, ...extra }));
}
function gCard() {
  const sub = (id) => el("span", { class: "dial-sub" }, icon(MEASURE_ICON[id]), value(id, "num"));
  return el("div", { ...pickAttrs("g", " card gauge gcard"), "data-g": "neutral" },
    el("span", { class: "gh" }, icon("lat"), el("span", { text: "Acceleration" })),
    el("canvas", { "data-k": "g" }),
    el("span", { class: "gvals" }, sub("lat_g"), sub("long_g"), el("span", { class: "u", text: "g" })));
}
function pedalBar(id, key) {
  const missing = !resolve(id);
  return el("div", { ...pickAttrs(key, " vbar"), "data-g": "pedal", "data-tip": titleOf(id) },
    value(id, "num"),
    el("div", { class: `tr${missing ? " empty" : ""}${id === "load" ? " load" : ""}` }, el("div", { class: "fl", "data-bar": id })),
    el("span", { class: "mi" }, icon(MEASURE_ICON[id])));
}
function pedalsCard() {
  return el("div", { class: "card gauge pedals" },
    el("span", { class: "gh" }, icon("pedal"), el("span", { text: "Pedals and load" })),
    el("div", { class: "barcol" }, pedalBar("clutch", "clutch"), pedalBar("brake", "brake"), pedalBar("pedal", "pedal"), pedalBar("load", "pedal")));
}
function statCell(symbol, kind, id, tip) {
  const jump = kind === "min" || kind === "max";
  return el("div", { "data-tip": jump ? `${tip} · click: go to that moment` : tip, class: jump ? "jump" : "" },
    el("span", { text: symbol }), el("b", { "data-st": `${kind}:${id}`, text: "–" }));
}
function stripRow(key, axis) {
  const [a, b] = PICK[key];
  return el("div", { class: "strip", "data-g": typeOf(a) },
    el("div", { class: "sh" },
      el("div", { class: "l1" }, measureIcon(a), value(a), unit(a)),
      b ? el("div", { class: "l2", "data-g": typeOf(b) }, measureIcon(b), value(b, "num"), unit(b)) : null),
    el("canvas", { "data-k": "strip", "data-m": PICK[key].join(","), "data-axis": axis ? "1" : null }),
    el("div", { class: "ss" },
      statCell("↓", "min", a, "Minimum (window or selection)"), statCell("~", "med", a, "Median"),
      statCell("⌀", "mean", a, "Mean"), statCell("↑", "max", a, "Maximum")));
}
function renderDash(view) {
  const strips = S.picked.map((key, i) => stripRow(key, i === S.picked.length - 1));
  view.append(el("div", { class: "a-grid" },
    el("div", { class: "a-cluster" }, dialCard("rpm", "Engine speed"), dialCard("speed", "Speed"), tripCard(), telltales()),
    el("div", { class: "a-gauges" },
      gauge("boost", "boost", "Boost and target"), gauge("coolant", "coolant", "Coolant"),
      gauge("battery", "battery", "Battery"), gauge("fuel_l100", "fuel", "Consumption"),
      gauge("power", "bipolar", "Power", { "data-m": "power" }), gauge("torque", "bipolar", "Torque", { "data-m": "torque", "data-ref": "requested_torque" }),
      gCard(), pedalsCard()),
    el("div", { class: "card a-strips" }, ...strips)));
}

/* ---------------- all measures, one section per group ---------- */
/* A measure: its icon when it has one, its name in full, its badge. */
function groupCard(id) {
  const measure = S.measures[id];
  const status = statusOf((resolve(id) || {}).s);
  const tag = status ? el("span", { class: "tag", text: STATUS_LABEL[status] || status }) : null;
  const mark = MEASURE_ICON[id] ? el("span", { class: "mi" }, icon(MEASURE_ICON[id])) : null;
  if (measure.state) {
    // A state: its telltale large on the left, over both lines.
    return el("div", { class: `card stc${resolve(id) ? "" : " nodata"}`, "data-tip": titleOf(id) }, mark || el("span", { class: "mi" }),
      el("span", { class: "nm", text: measure.title }), tag,
      el("span", { class: "num", "data-state": id, text: "–" }));
  }
  const name = el("span", { class: "nm", "data-tip": titleOf(id) }, mark, measure.title);
  return el("div", { class: `card mc grp${resolve(id) ? "" : " nodata"}`, "data-g": typeOf(id) },
    el("div", { class: "hd" }, name, tag),
    el("div", { class: "hd" }, value(id), unit(id),
      el("span", { class: "mm" },
        el("span", { "data-tip": "Minimum · click: go to that moment", class: "jump" }, "↓", el("b", { "data-st": `min:${id}`, text: "–" })),
        el("span", { "data-tip": "Maximum · click: go to that moment", class: "jump" }, "↑", el("b", { "data-st": `max:${id}`, text: "–" })))),
    el("canvas", { "data-k": "card", "data-m": id }));
}
function renderMeas(view) {
  const groups = new Map();
  for (const measure of Object.values(S.measures)) {
    if (measure.group) groups.set(measure.group, [...(groups.get(measure.group) || []), measure.id]);
  }
  const sections = [...groups].map(([name, ids]) => el("section", { class: "msec" },
    el("h4", { text: name }),
    el("div", { class: ids.every((id) => S.measures[id].state) ? "states" : "meas sub" }, ...ids.map(groupCard))));
  view.append(el("div", { class: "measpage" }, ...sections, timeline()));
}
/* Every state of the trip on the time axis: click = go to that moment, drag = select. */
function timeline() {
  const rows = chronoIds().length;
  if (!rows) return null;
  return el("section", { class: "msec" },
    el("h4", { text: "Timeline" }),
    el("div", { class: "card chrono" },
      el("canvas", { "data-k": "chrono", style: `height: ${(rows * CHRONO_ROW + 0.6).toFixed(2)}rem` })));
}
