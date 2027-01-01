/* All the measures of the trip, one section per group of the catalogue: what moves as cards, what barely changes as
   small tiles, the states last. A measure the trip did not record is simply absent. */

import { S } from "./state.js";
import { el, setPressed } from "./dom.js";
import { icon, MEASURE_ICON } from "./icons.js";
import { num } from "./formats.js";
import { extentOf, measureStatus, resolve, scaledOf, segmentsOf, STATUS_LABEL, titleOf, typeOf } from "./values.js";
import { statCell, unit, value } from "./gauges.js";

const WHEELS = [["wheel_fl", "Front left"], ["wheel_fr", "Front right"], ["wheel_rl", "Rear left"], ["wheel_rr", "Rear right"]];
/* A title without its remark in brackets, which stays in the tooltip. */
function plainTitle(id) { return S.measures[id].title.replace(/ \([^)]*\)$/, ""); }
/* A counter, or values that stay within two steps of their last digit. */
function barelyMoves(id) {
  if (id === WHEELS[0][0]) return false; // the four wheels share a card
  const measure = S.measures[id], [low, high] = extentOf(resolve(id)) || [0, 0];
  return !!measure.counter || high - low <= 2.01 * 10 ** -measure.digits;
}
function statusBadge(id) {
  const status = measureStatus(resolve(id).s);
  return status ? el("span", { class: "tag", text: STATUS_LABEL[status] || status }) : null;
}
function measureCard(id) {
  const target = S.measures[id].ref;
  return el("article", { class: "card mc", "data-c": typeOf(id) },
    el("div", { class: "nn" }, el("span", { class: "n", "data-tip": titleOf(id), text: plainTitle(id) }), statusBadge(id),
      target && resolve(target) ? el("small", {}, "target ", value(target)) : null),
    el("div", { class: "v" }, el("b", {}, value(id), unit(id)),
      el("span", { class: "span" }, statCell("min", id), " to ", statCell("max", id))),
    el("canvas", { class: "plot", "data-k": "card", "data-m": id }));
}
function stillTile(id) {
  const [low, high] = S.measures[id].counter ? tripChange(id) : [0, 0], change = high - low, digits = S.measures[id].digits;
  const moved = Math.abs(change) >= 0.5 * 10 ** -digits;
  return el("div", { class: "card flat" }, el("span", { class: "n", "data-tip": titleOf(id), text: plainTitle(id) }), statusBadge(id),
    el("div", {}, el("b", {}, value(id)), unit(id),
      moved ? el("small", { class: "ch", text: `${change > 0 ? "+" : ""}${num(change, digits)} over the trip` }) : null));
}
/* First and last value of a measure over the trip. */
function tripChange(id) {
  const line = resolve(id);
  const values = S.data[line.s].v.map((raw) => scaledOf(line, raw)).filter((v) => v !== null);
  return values.length ? [values[0], values[values.length - 1]] : [0, 0];
}
function wheelsCard() {
  return el("article", { class: "card mc", "data-c": "speed" }, el("span", { class: "n", text: "Wheel speeds, rpm" }),
    el("div", { class: "wheels" }, ...WHEELS.map(([id, name]) => el("div", {}, el("span", { class: "sub", text: name }), el("b", {}, value(id))))));
}
function stateRow(id, inTime) {
  return el("div", { class: "stt" }, icon(MEASURE_ICON[id]), el("span", { class: "n", text: S.measures[id].title, "data-tip": titleOf(id) }),
    el("b", { "data-state": id, text: "–" }), inTime && (S.measures[id].on || []).length ? el("canvas", { class: "when", "data-k": "when", "data-m": id }) : null);
}
function groupsOfTrip() {
  const targets = new Set(Object.values(S.measures).map((m) => m.ref).filter(Boolean));
  const wheels = WHEELS.map(([id]) => id);
  const groups = new Map();
  for (const measure of Object.values(S.measures)) {
    const { id, group } = measure;
    if (!resolve(id) || targets.has(id) || wheels.slice(1).includes(id)) continue; // shown with another one
    groups.set(group, [...(groups.get(group) || []), id]);
  }
  return groups;
}
function measureSection(ids) {
  const moving = ids.filter((id) => !barelyMoves(id)), still = ids.filter(barelyMoves);
  return [
    moving.length ? el("div", { class: "cards" }, ...moving.map((id) => (id === WHEELS[0][0] ? wheelsCard() : measureCard(id)))) : null,
    still.length ? el("div", { class: "cards" }, ...still.map(stillTile)) : null,
  ];
}
function stateSection(ids) {
  const changes = (id) => new Set(segmentsOf(id, 0, S.duration).map((segment) => segment[2])).size > 1;
  const changed = ids.filter(changes), same = ids.filter((id) => !changes(id));
  return [
    changed.length ? el("div", { class: "card" }, el("h3", { text: "Changed during the trip" }), el("div", { class: "sts" }, ...changed.map((id) => stateRow(id, true)))) : null,
    same.length ? el("div", { class: "card" }, el("h3", { text: "The same from start to finish" }), el("div", { class: "sts same" }, ...same.map((id) => stateRow(id, false)))) : null,
  ];
}
export function renderMeas(view) {
  const sections = [...groupsOfTrip()].map(([name, ids]) => el("section", { class: "sec" }, el("h2", { text: name }),
    ...(ids.every((id) => S.measures[id].state) ? stateSection(ids) : measureSection(ids))));
  const buttons = sections.map((section, i) => el("button", { type: "button", "aria-pressed": i ? "false" : "true", text: section.firstChild.textContent, onclick: () => section.scrollIntoView({ block: "start" }) }));
  const page = el("div", { class: "measures" }, el("div", { class: "groups", role: "group", "aria-label": "Groups of measures" }, ...buttons), ...sections);
  view.append(page);
  followSections(view, sections, buttons);
}
/* The button of the section at the top of the window is the pressed one. */
function followSections(view, sections, buttons) {
  view.onscroll = () => {
    const top = view.getBoundingClientRect().top + view.clientHeight / 4;
    const passed = sections.filter((section) => section.getBoundingClientRect().top <= top).length;
    const atEnd = view.scrollTop + view.clientHeight >= view.scrollHeight - 2;
    const current = atEnd ? sections.length - 1 : Math.max(passed - 1, 0);
    buttons.forEach((button, i) => setPressed(button, i === current));
  };
}
