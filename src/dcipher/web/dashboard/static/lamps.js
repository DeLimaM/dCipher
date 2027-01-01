/* Telltales with the car's own symbols, silent when all is well: only the lit ones show, in the header, and a dialog
   lists them all. Stop is red, Check orange, the rest neutral; each one carries its name, so that nothing rests on the
   colour alone. */

import { S } from "./state.js";
import { $, dialogOf, el } from "./dom.js";
import { dialogHead, icon } from "./icons.js";
import { isLit, measureAt, resolve } from "./values.js";

const lit = (id) => (t) => isLit(id, t);
const valueIn = (id, values) => (t) => values.includes(measureAt(id, t));
const DOORS = ["driver_door", "passenger_door", "rear_left_door", "rear_right_door", "tailgate", "hood"];
const LAMP_GROUPS = [["stop", "Stop"], ["check", "Check"], ["info", "Lights and indicators"]];
const LAMPS = [
  { k: "park", at: "stop", ids: ["handbrake"], on: lit("handbrake"), nm: "Handbrake" },
  { k: "battlamp", at: "stop", ids: ["battery_warning"], on: lit("battery_warning"), nm: "Charging" },
  { k: "oil", at: "stop", ids: ["oil_warning"], on: lit("oil_warning"), nm: "Oil pressure" },
  { k: "coolantw", at: "stop", ids: ["coolant_warning"], on: lit("coolant_warning"), nm: "Coolant" },
  { k: "airbag", at: "stop", ids: ["airbag"], on: lit("airbag"), nm: "Airbag" },
  { k: "door", at: "stop", ids: DOORS, on: (t) => DOORS.some((id) => isLit(id, t)), nm: "Door open" },
  { k: "belt", at: "stop", ids: ["belt_driver", "belt_passenger"], on: (t) => isLit("belt_driver", t) || isLit("belt_passenger", t), nm: "Seatbelt" },
  { k: "multi", at: "check", ids: ["vehicle_warning"], on: lit("vehicle_warning"), nm: "Vehicle warning" },
  { k: "engine", at: "check", ids: ["mil"], on: lit("mil"), nm: "Engine" },
  { k: "glow", at: "check", ids: ["preheat"], on: lit("preheat"), nm: "Preheating" },
  { k: "dpf", at: "check", ids: ["dpf_warning"], on: lit("dpf_warning"), nm: "Particulate filter" },
  { k: "abs", at: "check", ids: ["abs_fault"], on: lit("abs_fault"), nm: "ABS" },
  { k: "esp", at: "check", ids: ["esp_fault"], on: lit("esp_fault"), nm: "ESC" },
  { k: "blinkL", at: "info", ids: ["indicator_lamps"], on: valueIn("indicator_lamps", [1, 3]), nm: "Left" },
  { k: "blinkR", at: "info", ids: ["indicator_lamps"], on: valueIn("indicator_lamps", [2, 3]), nm: "Right" },
  { k: "shiftUp", at: "info", ids: ["shift"], on: valueIn("shift", [1]), nm: "Shift up" },
  { k: "shiftDown", at: "info", ids: ["shift"], on: valueIn("shift", [2]), nm: "Shift down" },
  { k: "sidelight", at: "info", ids: ["position_lights"], on: lit("position_lights"), nm: "Position" },
  { k: "lowbeam", at: "info", ids: ["low_beam"], on: lit("low_beam"), nm: "Low beam" },
  { k: "highbeam", at: "info", ids: ["high_beam"], on: lit("high_beam"), nm: "High beam" },
  { k: "fogfront", at: "info", ids: ["front_fog"], on: lit("front_fog"), nm: "Front fog" },
  { k: "fogrear", at: "info", ids: ["rear_fog"], on: lit("rear_fog"), nm: "Rear fog" },
  { k: "eco", at: "info", ids: ["eco"], on: valueIn("eco", [1]), nm: "Eco mode" },
];
/* The vehicle warning is the car's framed trace: red for STOP, orange for SERVICE. */
function lampFace(lamp, t) {
  if (lamp.k !== "multi") return { level: lamp.at, name: lamp.nm };
  return (measureAt("vehicle_warning", t) ?? 0) >= 2 ? { level: "stop", name: "Stop" } : { level: "check", name: "Service" };
}
/* The lit lamps at t. The cluster's own lamp check at key-on lights them all, as in the car: a pill names it. */
export function litLamps(t) {
  if (isLit("lamp_check", t)) return [{ k: "grid", level: "info", name: "Lamp check" }];
  return LAMPS.filter((lamp) => lamp.on(t)).map((lamp) => ({ k: lamp.k, ...lampFace(lamp, t) }));
}
/* Right-aligned in the header, what flashes first: the others do not move. */
export function paintLamps(t) {
  const row = $("lamps"), on = litLamps(t);
  const key = on.map((lamp) => lamp.k + lamp.name).join();
  if (row.dataset.key === key) return;
  row.dataset.key = key;
  const rank = (lamp) => ["info", "check", "stop"].indexOf(lamp.level);
  const calm = on.every((lamp) => lamp.level === "info");
  row.replaceChildren(
    ...on.sort((a, b) => rank(a) - rank(b)).map((lamp) => el("span", { class: `lamp ${lamp.level}`, "data-tip": lamp.name }, icon(lamp.k), el("span", { text: lamp.name }))),
    el("button", { type: "button", class: "lamp", text: calm ? "No warning" : "All lights", "data-tip": "Every warning light", onclick: openLamps }));
  if (dialogOf("lampdialog").open) renderLampDialog(t);
}
function renderLampDialog(t) {
  const row = (lamp) => {
    const known = lamp.ids.some((id) => resolve(id)), on = known && lamp.on(t);
    return el("div", { class: on ? "lit" : "" }, icon(lamp.k), on ? lampFace(lamp, t).name : lamp.nm, el("em", { text: on ? "On" : known ? "Off" : "No signal" }));
  };
  $("lampbody").replaceChildren(
    dialogHead("Warning lights", dialogOf("lampdialog")),
    el("div", { class: "lampg" }, ...LAMP_GROUPS.map(([at, title]) => el("section", {}, el("h3", { text: title }), ...LAMPS.filter((lamp) => lamp.at === at).map(row)))));
}
function openLamps() {
  renderLampDialog(S.t);
  dialogOf("lampdialog").showModal();
}
