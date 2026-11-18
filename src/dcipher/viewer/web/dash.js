/* The dashboard (primary measures: gauges, pedals, tiles, chosen tracks) and the page of all the trip's measures.
   Here, things are only built: values are set on each frame by paintFrame (view.js), from the
   data-val, data-bar, data-st, data-state and data-alert attributes. */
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
const TILES = ["boost", "coolant", "fuel_l100", "battery"]; // then the accelerator and the load, double width
// Measures page: 25 cards, 5 × 5 grid; below it, the measures with a `group`, one section per group.
const MEAS_ORDER = [
  "speed", "rpm", "power", "torque", "pedal", "load", "brake", "clutch", "boost", "boost_sp", "rail", "baro", "maf",
  "fuel_lh", "fuel_l100", "fuel_qty", "coolant", "intake", "ambient", "battery", "odometer", "soot", "lat_g", "long_g", "eco",
];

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
function dialCard(id) {
  return el("div", { ...pickAttrs(id, " card dial"), "data-g": typeOf(id) },
    el("canvas", { "data-k": "dial", "data-m": id }),
    el("span", { class: "dial-c" }, icon(MEASURE_ICON[id]), value(id), unit(id)));
}
function gCard() {
  const sub = (id) => el("span", { class: "dial-sub" }, icon(MEASURE_ICON[id]), value(id, "num"));
  return el("div", { ...pickAttrs("g", " card gcard"), "data-g": "neutral" },
    el("canvas", { "data-k": "g" }),
    el("span", { class: "gvals" }, sub("lat_g"), sub("long_g"), el("span", { class: "u", text: "g" })));
}
function pedalBar(id, key) {
  const missing = !resolve(id);
  return el("div", { ...pickAttrs(key, " vbar"), "data-g": "pedal", "data-tip": titleOf(id) },
    value(id, "num"),
    el("div", { class: `tr${missing ? " empty" : ""}` }, el("div", { class: "fl", "data-bar": id })),
    el("span", { class: "mi" }, icon(MEASURE_ICON[id])));
}
function pedalsCard() {
  return el("div", { class: "card pedals" }, el("div", { class: "barcol" }, pedalBar("clutch", "clutch"), pedalBar("brake", "brake"), pedalBar("pedal", "pedal")));
}
function tile(key, wide) {
  const [a, b] = PICK[key];
  return el("div", { ...pickAttrs(key, ` card tile${wide ? " w2" : ""}`), "data-g": typeOf(a) },
    icon(MEASURE_ICON[a]),
    el("span", { class: "v" }, value(a), unit(a), alertMark(a),
      b && wide ? el("span", { class: "v2", "data-g": typeOf(b) }, el("span", { class: "mi" }, icon(MEASURE_ICON[b])), value(b, "num"), unit(b)) : null),
    el("canvas", { "data-k": "spark", "data-m": PICK[key].join(",") }));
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
    el("div", { class: "a-cluster" }, dialCard("speed"), dialCard("rpm"), dialCard("power"), dialCard("torque"), gCard(), pedalsCard()),
    el("div", { class: "a-tiles" }, ...TILES.map((key) => tile(key, false)), tile("pedal", true)),
    el("div", { class: "card a-strips" }, ...strips)));
}

/* ---------------- all measures ---------- */
function measureCard(id) {
  const measure = S.measures[id];
  if (!measure) return null;
  if (measure.state) {
    return el("div", { class: "card mc", "data-g": typeOf(id) },
      el("div", { class: "hd" }, measureIcon(id)),
      el("div", { class: "state" }, el("span", { class: "num big", "data-state": id, text: "–" })));
  }
  const missing = !resolve(id);
  return el("div", { class: `card mc${missing ? " nodata" : ""}`, "data-g": typeOf(id) },
    el("div", { class: "hd" }, measureIcon(id), value(id), unit(id), alertMark(id),
      el("span", { class: "mm" },
        el("span", { "data-tip": "Minimum · click: go to that moment", class: "jump" }, "↓", el("b", { "data-st": `min:${id}`, text: "–" })),
        el("span", { "data-tip": "Maximum · click: go to that moment", class: "jump" }, "↑", el("b", { "data-st": `max:${id}`, text: "–" })))),
    el("canvas", { "data-k": "card", "data-m": id }));
}
/* A measure of a group: its name in full, it has no icon of its own. */
function groupCard(id) {
  const measure = S.measures[id];
  const status = statusOf((resolve(id) || {}).s);
  const tag = status ? el("span", { class: "tag", text: STATUS_LABEL[status] || status }) : null;
  const name = el("span", { class: "nm", "data-tip": titleOf(id), text: measure.title });
  if (measure.state) {
    return el("div", { class: `card stc${resolve(id) ? "" : " nodata"}` }, name, tag,
      el("span", { class: "num", "data-state": id, text: "–" }));
  }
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
    el("div", { class: ids.every((id) => S.measures[id].state) ? "states" : "meas more" }, ...ids.map(groupCard))));
  view.append(el("div", { class: "measpage" }, el("div", { class: "meas" }, ...MEAS_ORDER.map(measureCard)), ...sections));
}
