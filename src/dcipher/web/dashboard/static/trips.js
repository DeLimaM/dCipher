/* The trip picker, loading and preloading trips. */

import { S } from "./state.js";
import { $, api, dialogOf, el, setHidden, setText } from "./dom.js";
import { dialogHead } from "./icons.js";
import {
  clamp, duration, isTrip, LONG_DAY_FORMAT, num, percent, silencedText, startOf, tripDay, tripHour, tripName,
} from "./formats.js";
import { paintTop, render } from "./view.js";

const ECO_LABEL = { eco: "Eco", normal: "Normal", mixed: "Mixed" };
const TRIPS_PAGE = 100;
function plain(text) { return text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase(); }
/* The summary of a session, for the header and the list, one text per figure. */
function tripFacts(info) {
  if (!info.samples) return ["no data"];
  return [isTrip(info) ? `${num(info.distance_km, 1)} km` : "stationary", duration(info.duration_s)];
}
const searchTexts = new Map(); // computed once per trip: search follows typing, even with thousands of trips
function searchText(info) {
  let text = searchTexts.get(info.revision);
  if (text === undefined) {
    const words = [tripDay(info), startOf(info).toLocaleDateString("en-GB"), tripHour(info), ...tripFacts(info), ECO_LABEL[info.eco] || "", info.kind];
    text = plain(words.join(" "));
    searchTexts.set(info.revision, text);
  }
  return text;
}
const LIST_L100 = 13; // L/100 km at the end of the list's bars
function tripRow(info, selected, onPick) {
  const lost = silencedText(info);
  const mark = lost ? el("span", { class: "mark", text: "Polling gap", "data-tip": lost }) : null;
  const known = info.l100 !== null && info.l100 !== undefined, facts = tripFacts(info);
  const start = info.coolant_start === null || info.coolant_start === undefined ? "" : `, coolant ${num(info.coolant_start, 0)} °C at the start`;
  return el("button", {
    class: `trip${isTrip(info) ? "" : " dim"}`, type: "button", "data-c": "fuel", "aria-current": info.id === selected ? "true" : false, "data-id": info.id,
    "data-tip": isTrip(info) ? `Up to ${num(info.top_speed, 0)} km/h${ECO_LABEL[info.eco] ? `, ${ECO_LABEL[info.eco].toLowerCase()} mode` : ""}${start}` : null,
    onclick: () => onPick(info.id),
  }, el("b", { text: tripHour(info) }), el("span", { text: facts[0] }), el("span", { class: "sub", text: facts[1] || "" }),
  el("span", { class: "bar" }, known ? el("i", { style: `width:${percent(clamp(info.l100 / LIST_L100, 0, 1))}` }) : null),
  el("b", { text: known ? num(info.l100, 1) : "–" }), mark ? el("span", { class: "marks" }, mark) : null);
}
function dayHead(day, trips) {
  const distance = trips.reduce((total, t) => total + (t.distance_km || 0), 0);
  return el("div", { class: "day" }, el("span", { text: day }), el("small", { text: trips.some(isTrip) ? `${num(distance, 1)} km` : "" }));
}
/* Holds up with thousands of trips: grouped by day, searchable, and shown in pages. */
export function openTripPicker() {
  const dialog = dialogOf("tripdialog");
  const all = S.sessions, selected = S.info && S.info.id;
  const state = { query: "", kind: "trips", shown: TRIPS_PAGE };
  const list = el("div", { class: "triplist" });
  const search = el("input", { type: "search", placeholder: "Saturday, 7 November, 19:12, eco", "aria-label": "Search trips", autocomplete: "off" });
  const kinds = el("div", { class: "seg", role: "group", "aria-label": "Which trips to show" });
  const pick = (id) => { dialog.close(); openSession(id).catch(() => {}); };
  const matching = () => {
    const tokens = plain(state.query).split(/\s+/).filter(Boolean);
    return all.filter((info) => {
      if (state.kind === "trips" && !isTrip(info)) return false;
      if (!tokens.length) return true;
      const text = searchText(info);
      return tokens.every((token) => text.includes(token));
    });
  };
  const draw = () => {
    const found = matching();
    const kind = (name, label, count) => el("button", { type: "button", "aria-pressed": state.kind === name ? "true" : "false", text: `${label} (${count})`, onclick: () => { state.kind = name; state.shown = TRIPS_PAGE; draw(); } });
    const chosen = kinds.contains(document.activeElement);
    kinds.replaceChildren(kind("trips", "Trips", all.filter(isTrip).length), kind("all", "All", all.length));
    // The button just pressed is replaced: without the focus, the arrow keys would no longer reach the dialog.
    if (chosen) kinds.querySelector('[aria-pressed="true"]').focus();
    const nodes = [];
    let day = "";
    const shown = found.slice(0, state.shown);
    const heads = new Map();
    for (const info of found) {
      const key = tripDay(info);
      if (!heads.has(key)) heads.set(key, []);
      heads.get(key).push(info);
    }
    for (const info of shown) {
      const key = tripDay(info);
      if (key !== day) { day = key; nodes.push(dayHead(day, heads.get(key))); }
      nodes.push(tripRow(info, selected, pick));
    }
    if (!found.length) nodes.push(el("div", { class: "empty", text: state.query ? "No matching trips" : "No trips: try All" }));
    if (found.length > state.shown) {
      nodes.push(el("button", { class: "pill more", type: "button", text: `Show more (${found.length - state.shown} left)`, onclick: () => { state.shown += TRIPS_PAGE; draw(); } }));
    }
    list.replaceChildren(...nodes);
  };
  search.addEventListener("input", () => { state.query = search.value; state.shown = TRIPS_PAGE; draw(); });
  dialog.onkeydown = (event) => {
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    const rows = [...list.querySelectorAll("button.trip")];
    if (!rows.length) return;
    event.preventDefault();
    const at = rows.indexOf(document.activeElement);
    if (event.key === "ArrowDown") rows[Math.min(at + 1, rows.length - 1)].focus();
    else if (at <= 0) search.focus();
    else rows[at - 1].focus();
  };
  dialog.onclick = (event) => { if (event.target === dialog) dialog.close(); }; // click outside the panel
  $("tripbody").replaceChildren(
    el("div", { class: "triphead" }, dialogHead("Trips", dialog), el("div", { class: "tools" }, search, kinds),
      el("div", { class: "trip cols4" }, el("span"), el("span", { text: "Distance" }), el("span", { text: "Time" }), el("span"), el("span", { text: "L/100" }))),
    list,
  );
  draw();
  dialog.showModal();
  search.focus();
  const current = list.querySelector('[aria-current="true"]');
  if (current) current.scrollIntoView({ block: "center" });
}
export function neighbours() {
  const trips = S.sessions.filter(isTrip);
  if (!S.info) return { older: null, newer: null };
  const started = S.info.started;
  return { older: trips.find((s) => s.started < started) || null, newer: [...trips].reverse().find((s) => s.started > started) || null };
}
/* The header: the open trip, in full or shorter on a phone. */
function paintTitle(info) {
  setText($("pickerlong"), info ? `${LONG_DAY_FORMAT.format(startOf(info))}, ${tripHour(info)}` : "No trip");
  setText($("pickershort"), info ? tripName(info) : "No trip");
  $("pickerfacts").replaceChildren(...(info ? tripFacts(info) : []).map((text) => el("span", { text })));
}
function paintTrip() {
  const info = S.info;
  paintTitle(info);
  const { older, newer } = neighbours();
  $("older").toggleAttribute("disabled", !older);
  $("newer").toggleAttribute("disabled", !newer);
  const lost = silencedText(info);
  setHidden($("silenced"), !lost);
  $("silenced").dataset.tip = lost;
  paintTop();
}
export async function refreshSessions() {
  const meta = await api("/api/sessions");
  S.meta = meta;
  S.measures = Object.fromEntries(meta.measures.map((m) => [m.id, m]));
  S.sessions = meta.sessions;
  const key = S.sessions.map((s) => s.revision).join();
  if (key !== S.sessionsKey) {
    const known = !!S.sessionsKey;
    S.sessionsKey = key;
    S.cache.clear(); // a trip may have been made again
    paintTrip();
    if (known && S.scope === "all") render(); // one trip more or less in the total
  }
}
function remember(id, data) {
  S.cache.delete(id);
  S.cache.set(id, data); // last: the least recently opened go first
  const [oldest] = S.cache.keys();
  if (S.cache.size > 6) S.cache.delete(oldest);
}
function sessionUrl(id) { return `/api/session/${encodeURIComponent(id)}/data`; }
/* Numbers sent as the step from the one before, in whole units of 1/scale. */
function fromSteps(steps, scale) {
  let at = 0;
  return steps.map((step) => (at += step) / scale);
}
export async function fetchTrip(id) {
  const data = await api(sessionUrl(id));
  for (const series of Object.values(data.signals)) {
    series.t = fromSteps(series.t, 1000);
    series.v = fromSteps(series.v, 10 ** series.p);
  }
  return data;
}
/* The previous and next trips are loaded in the background: the ‹ › arrows respond without waiting. */
function prefetchNeighbours() {
  const idle = window.requestIdleCallback || ((callback) => setTimeout(callback, 200));
  const { older, newer } = neighbours();
  for (const info of [older, newer]) {
    if (!info || S.cache.has(info.id)) continue;
    idle(() => fetchTrip(info.id).then((data) => { if (!S.cache.has(info.id)) remember(info.id, data); }).catch(() => {}));
  }
}
async function loadSession(id) {
  const known = S.sessions.find((s) => s.id === id);
  const cached = known && S.cache.get(id); // already loaded: immediate reopening
  if (cached) { remember(id, cached); return cached; }
  if (known) paintTitle(known);
  $("view").classList.add("waiting");
  const data = await fetchTrip(id);
  remember(id, data);
  return data;
}
export async function openSession(id, opts = {}) {
  S.playing = false;
  S.sel = null;
  const mine = ++S.openCount; // a more recent click wins, whatever order the answers arrive in
  let data;
  try {
    data = await loadSession(id);
  } catch (error) {
    if (mine === S.openCount) { $("view").classList.remove("waiting"); paintTrip(); }
    throw error;
  }
  if (mine !== S.openCount) return;
  $("view").classList.remove("waiting");
  S.info = data.session;
  S.data = data.signals;
  S.catalog = data.catalog;
  S.t0 = data.t0;
  S.duration = Math.max(...Object.values(S.data).map((s) => (s.t.length ? s.t[s.t.length - 1] : 0)), 0);
  S.version += 1;
  S.zoom = opts.zoom && opts.zoom[1] <= S.duration + 1 ? opts.zoom : null;
  if (!opts.keepScope) S.scope = "trip";
  S.t = clamp(opts.t ?? 0, 0, S.duration);
  if (opts.sel) S.sel = opts.sel;
  paintTrip();
  render();
  prefetchNeighbours();
}
