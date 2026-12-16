/* The trip picker, loading and preloading trips. */
"use strict";

/* ------------ trips ---------- */
function isTrip(info) { return info.kind === "trip"; }
function plain(text) { return text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase(); }
const searchTexts = new Map(); // computed once per trip: search follows typing, even with thousands of trips
function searchText(info) {
  const key = `${info.id}:${info.samples}:${info.incomplete}`;
  let text = searchTexts.get(key);
  if (text === undefined) {
    const words = [tripDay(info), startOf(info).toLocaleDateString("en-GB"), tripHour(info), tripFacts(info), ECO_LABEL[info.eco] || "", info.incomplete ? "incomplete" : "", info.kind];
    text = plain(words.join(" "));
    searchTexts.set(key, text);
  }
  return text;
}
function tripRow(info, selected, onPick) {
  const fact = (text, known) => el("span", { class: `fact ${known ? "" : "none"}`, text: known ? text : "–" });
  const mode = info.incomplete ? el("span", { class: "incomplete", text: "incomplete", "data-tip": INCOMPLETE_TIP }) : (ECO_LABEL[info.eco] || "");
  const start = info.coolant_start === null || info.coolant_start === undefined ? "" : `coolant ${num(info.coolant_start, 0)} °C`;
  const lost = silencedText(info);
  const silenced = lost ? el("span", { class: "silenced", "data-tip": lost, "aria-label": lost }) : null;
  return el("button", {
    class: `trip ${isTrip(info) ? "" : "dim"}`, type: "button", "aria-current": info.id === selected ? "true" : false, "data-id": info.id,
    onclick: () => onPick(info.id),
  }, el("span", { class: "hour", text: tripHour(info) }),
  fact(`${num(info.distance_km, 1)} km`, info.kind === "trip"), fact(duration(info.duration_s), info.samples),
  fact(`${num(info.top_speed, 0)} km/h`, info.kind === "trip" && info.top_speed !== null), fact(`${num(info.l100, 1)} L/100`, info.l100 !== null),
  el("span", { class: "fact" }, mode), el("span", { class: "last" }, silenced, start));
}
function dayHead(day, trips) {
  const distance = trips.reduce((total, t) => total + (t.distance_km || 0), 0);
  const seconds = trips.reduce((total, t) => total + (t.duration_s || 0), 0);
  const moved = trips.filter(isTrip).length;
  const facts = moved ? `${moved} trip${moved > 1 ? "s" : ""} · ${num(distance, 1)} km · ${duration(seconds)}` : `${trips.length} stationary session${trips.length > 1 ? "s" : ""}`;
  return el("div", { class: "day" }, el("b", { text: day }), el("span", { text: facts }));
}
/* Holds up with thousands of trips: grouped by day, searchable, and shown in pages. */
function openTripPicker({ title = "Trips", exclude = null, selected = S.info && S.info.id, onPick = openSession } = {}) {
  const dialog = $("tripdialog");
  const all = S.sessions.filter((s) => s.id !== exclude);
  const state = { query: "", kind: "trips", shown: TRIPS_PAGE };
  const list = el("div", { class: "triplist" });
  const search = el("input", { class: "search", type: "search", placeholder: "Search: saturday, 7 november, 19:12, eco…", "aria-label": "Search trips", autocomplete: "off" });
  const kinds = el("div", { class: "seg", role: "group", "aria-label": "Which trips to show" });
  const pick = (id) => { dialog.close(); onPick(id); };
  const close = el("button", { class: "iconbtn", type: "button", "aria-label": "Close", onclick: () => dialog.close() }, icon("x"));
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
    kinds.replaceChildren(
      el("button", { type: "button", class: state.kind === "trips" ? "on" : "", text: `Trips (${all.filter(isTrip).length})`, onclick: () => { state.kind = "trips"; state.shown = TRIPS_PAGE; draw(); } }),
      el("button", { type: "button", class: state.kind === "all" ? "on" : "", text: `All (${all.length})`, onclick: () => { state.kind = "all"; state.shown = TRIPS_PAGE; draw(); } }),
    );
    const nodes = [];
    let day = null;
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
    if (!found.length) nodes.push(el("div", { class: "empty", text: state.query ? "No matching trips." : "No trips: try “All”." }));
    if (found.length > state.shown) {
      nodes.push(el("button", { class: "more", type: "button", text: `Show more (${found.length - state.shown} left)`, onclick: () => { state.shown += TRIPS_PAGE; draw(); } }));
    }
    list.replaceChildren(...nodes);
  };
  search.addEventListener("input", () => { state.query = search.value; state.shown = TRIPS_PAGE; draw(); });
  dialog.onkeydown = (event) => {
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    const rows = [...list.querySelectorAll(".trip")];
    if (!rows.length) return;
    event.preventDefault();
    const at = rows.indexOf(document.activeElement);
    if (event.key === "ArrowDown") rows[Math.min(at + 1, rows.length - 1)].focus();
    else if (at <= 0) search.focus();
    else rows[at - 1].focus();
  };
  dialog.onclick = (event) => { if (event.target === dialog) dialog.close(); }; // click outside the panel
  $("tripbody").replaceChildren(
    el("div", { class: "drawer-head" }, el("div", { class: "drawer-title" }, el("h2", { text: title }), close), search, el("div", {}, kinds)),
    list,
  );
  draw();
  dialog.showModal();
  search.focus();
  const current = list.querySelector('[aria-current="true"]');
  if (current) current.scrollIntoView({ block: "center" });
}
function neighbours() {
  const trips = S.sessions.filter(isTrip);
  if (!S.info) return { older: null, newer: null };
  const started = S.info.started;
  return { older: trips.find((s) => s.started < started) || null, newer: [...trips].reverse().find((s) => s.started > started) || null };
}
function paintTrip() {
  const info = S.info;
  setText($("pickerlabel"), info ? tripName(info) : "No trip");
  setText($("pickerfacts"), info ? tripFacts(info) : "");
  const { older, newer } = neighbours();
  $("older").disabled = !older;
  $("newer").disabled = !newer;
  setHidden($("incomplete"), !(info && info.incomplete));
  const lost = silencedText(info);
  setHidden($("silenced"), !lost);
  $("silenced").dataset.tip = lost;
  paintTop();
}
async function refreshSessions() {
  const meta = await api("/api/sessions");
  S.meta = meta;
  S.measures = Object.fromEntries(meta.measures.map((m) => [m.id, m]));
  S.sessions = meta.sessions;
  // A trip being received changes with each chunk: its version is not part of the key, otherwise the cache would be
  // emptied every 3 s. It is read again when opened again (never kept in the cache).
  const key = S.sessions.map((s) => `${s.id}:${s.incomplete ? "incomplete" : s.stamp}`).join();
  if (key !== S.sessionsKey) {
    const known = !!S.sessionsKey;
    S.sessionsKey = key;
    S.cache.clear(); // a trip may have been recomputed
    paintTrip();
    if (known && S.scope === "all") render(); // one trip more or less in the total
  }
}
function remember(id, data) {
  S.cache.delete(id);
  S.cache.set(id, data); // last: the least recently opened go first
  if (S.cache.size > 6) S.cache.delete(S.cache.keys().next().value);
}
function sessionUrl(id) { return `/api/session/${encodeURIComponent(id)}/data`; }
/* Numbers sent as the step from the one before, in whole units of 1/scale. */
function fromSteps(steps, scale) {
  let at = 0;
  return steps.map((step) => (at += step) / scale);
}
async function fetchTrip(id) {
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
    if (!info || info.incomplete || S.cache.has(info.id)) continue;
    idle(() => fetchTrip(info.id).then((data) => { if (!S.cache.has(info.id)) remember(info.id, data); }).catch(() => {}));
  }
}
async function loadSession(id) {
  const known = S.sessions.find((s) => s.id === id);
  const cached = known && !known.incomplete && S.cache.get(id); // already loaded and complete: immediate reopening
  if (cached) { remember(id, cached); return cached; }
  if (known) { $("pickerlabel").textContent = tripName(known); $("pickerfacts").textContent = tripFacts(known); }
  $("view").classList.add("waiting");
  const data = await fetchTrip(id);
  if (!data.session.incomplete) remember(id, data);
  return data;
}
async function openSession(id, opts = {}) {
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
  S.t = 0;
  if (opts.t !== undefined) S.t = clamp(opts.t, 0, S.duration);
  if (opts.sel) S.sel = opts.sel;
  paintTrip();
  render();
  prefetchNeighbours();
}
