/* Overall rendering, painting of each frame, shareable link, live. Pointer and selection: pointer.js. */
"use strict";

/* ---------- overall rendering ---------- */
/* The trip pages, in link order: built at once (draw) or after a request (load, every `refresh` ms while live);
   transport: playback bar shown. */
const PAGE_VIEWS = {
  dash: { draw: renderDash, transport: true },
  meas: { draw: renderMeas, transport: true },
  stats: { load: renderTripStats, refresh: 5000, transport: true },
  diag: { load: renderQuality, transport: false },
};
function emptyView() {
  return el("div", { class: "empty big" }, icon("board"), el("span", { text: "No trips yet" }));
}
function render() {
  hideHoverTip();
  clearInterval(S.statsTimer);
  S.relayout = false;
  S.lastLayout = performance.now();
  const view = $("view");
  view.replaceChildren();
  view.dataset.page = S.scope === "all" ? "all" : S.page;
  paintTop();
  const fail = (error) => view.replaceChildren(el("div", { class: "empty big", text: `Could not read: ${error.message}` }));
  if (S.scope === "all") {
    setHidden($("transport"), true);
    view.append(el("div", { class: "empty", text: "…" }));
    renderAll(view).catch(fail);
    writeHash();
    return;
  }
  if (!S.info) {
    setHidden($("transport"), true);
    view.append(emptyView());
    return;
  }
  const page = PAGE_VIEWS[S.page];
  setHidden($("transport"), !page.transport);
  if (page.draw) page.draw(view);
  else {
    view.append(el("div", { class: "empty", text: "…" }));
    page.load(view).catch(fail);
    if (page.refresh && S.info.live) S.statsTimer = setInterval(() => { if (!S.sel) page.load(view).catch(fail); }, page.refresh);
  }
  afterRender();
  writeHash();
}
/* Once the page is built: collect the nodes to paint on each frame, follow the canvas sizes. */
function afterRender() {
  const view = $("view");
  const pairs = (attr) => [...view.querySelectorAll(`[${attr}]`)].map((node) => [node, node.getAttribute(attr)]);
  const canvases = [...view.querySelectorAll("canvas[data-k]")];
  canvases.forEach(watchSize);
  S.nodes = { vals: pairs("data-val"), bars: pairs("data-bar"), sts: pairs("data-st"), states: pairs("data-state"), alerts: pairs("data-alert"), lamps: pairs("data-lamp"), trip: view.querySelector("[data-trip]"), canvases };
  S.dirty = true;
  paintFrame(true);
}

/* ---------------- top bar ---------- */
function paintTop() {
  const live = S.sessions.find((s) => s.live);
  const onLive = S.scope === "live";
  setPressed($("scopelive"), onLive);
  setPressed($("scopetrip"), S.scope === "trip");
  setPressed($("scopeall"), S.scope === "all");
  $("scopelive").disabled = !live;
  $("scopelive").dataset.tip = live ? `Live · recording since ${tripHour(live)}` : "Live · no recording right now";
  $("recdot").classList.toggle("on", !!live);
  setHidden($("pages"), S.scope === "all");
  for (const button of $("pages").querySelectorAll("button")) setPressed(button, button.dataset.page === S.page);
  setHidden($("livebadge"), !onLive);
  setHidden($("tripnav"), S.scope !== "trip");
  setHidden($("allchip"), S.scope !== "all");
  setPressed($("link"), S.page === "diag" && S.scope !== "all");
  if (S.scope === "all") paintAllChip();
}
function paintAllChip() {
  const trips = S.sessions.filter((s) => s.kind === "trip" && !s.live);
  if (!trips.length) { setText($("allrange"), "–"); setText($("allcount"), ""); return; }
  const first = startOf(trips[trips.length - 1]), last = startOf(trips[0]);
  const day = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short" });
  setText($("allrange"), `${day.format(first)} – ${day.format(last)}`);
  setText($("allcount"), `${trips.length} trips`);
}

/* ------------ each frame ---------- */
function paintNodes() {
  const t = cursorT();
  const nodes = S.nodes;
  for (const [node, id] of nodes.vals) setText(node, fmt(id, valueOf(id, t)));
  for (const [node, id] of nodes.bars) {
    const measure = S.measures[id];
    const value = valueOf(id, t);
    const [low, high] = (measure && measure.range) || [0, 100];
    const height = value === null ? "0%" : `${(clamp((value - low) / (high - low), 0, 1) * 100).toFixed(1)}%`;
    if (node.style.height !== height) node.style.height = height;
  }
  for (const [node, id] of nodes.states) {
    const value = valueOf(id, t);
    setText(node, stateText(id, value));
    const on = value !== null && ((S.measures[id] || {}).on || []).includes(value);
    if (node.parentNode.classList.contains("on") !== on) node.parentNode.classList.toggle("on", on);
  }
  if (nodes.lamps.length) paintLamps(nodes.lamps, t);
  paintTripComputer(nodes.trip, t);
  for (const [node, id] of nodes.alerts) {
    const m = S.measures[id];
    const value = valueOf(id, t);
    const crit = value !== null && ((m.crit !== undefined && value >= m.crit) || (m.low !== undefined && value <= m.low));
    const warn = value !== null && m.warn !== undefined && value >= m.warn;
    setHidden(node, !(crit || warn));
    node.classList.toggle("crit", crit);
  }
  if (nodes.sts.length) {
    const [a, b] = statsRange();
    for (const [node, spec] of nodes.sts) {
      const [kind, id] = spec.split(":");
      const stats = rangeStats(id, a, b);
      setText(node, stats ? fmt(id, stats[kind]) : "–");
      const at = stats && (kind === "min" ? stats.minT : kind === "max" ? stats.maxT : null);
      const holder = node.parentNode;
      const value = at === null || at === undefined ? "" : String(at);
      if (holder.dataset.t !== value) holder.dataset.t = value;
    }
  }
}
function paintTransport() {
  const live = S.scope === "live";
  const following = live && S.follow;
  setIcon($("play"), live ? (following ? "pause" : "live") : S.playing ? "pause" : "play");
  $("play").dataset.tip = live ? (following ? "Pause the view (recording continues)" : "Back to live") : S.playing ? "Pause (space)" : "Play (space)";
  setText($("clock"), S.duration ? `${elapsed(S.t)} · ${wall(S.t)}` : "–");
  setHidden($("speed"), live);
  setText($("speed"), `×${S.speed}`);
  setHidden($("windows"), !live);
  for (const button of $("windows").querySelectorAll("button")) setPressed(button, Number(button.dataset.win) === S.win);
  const fresh = $("fresh");
  if (live && S.info && S.info.live) {
    const age = (performance.now() - S.lastSampleAt) / 1000;
    setHidden(fresh, age < 2);
    if (age >= 2) { setText(fresh, `−${duration(age)}`); fresh.dataset.tip = `No data received for ${duration(age)}`; }
    fresh.classList.toggle("stale", age >= 5);
  } else setHidden(fresh, true);
  setHidden($("selchip"), !S.sel);
  if (S.sel) setText($("selchip"), `${elapsed(S.sel[0])}–${elapsed(S.sel[1])} ✕`);
}
function paintFrame(force) {
  const now = performance.now();
  if (S.relayout && now - S.lastLayout > 1000 && (S.page === "dash" || S.page === "meas") && S.scope !== "all") { render(); return; }
  if (!S.info || S.scope === "all") {
    for (const canvas of (S.nodes && S.nodes.canvases) || []) if (canvas.dataset.k === "heat") drawHeat(canvas);
    return;
  }
  if (S.nodes) {
    paintNodes();
    for (const canvas of S.nodes.canvases) DRAW[canvas.dataset.k](canvas);
  }
  if (!$("transport").hidden) drawOverview($("overview"));
  if (force || now - S.lastTransport > 200) { S.lastTransport = now; paintTransport(); writeHash(true); }
  S.dirty = false;
}
function tick(now) {
  const step = now - S.lastFrame;
  S.lastFrame = now;
  if (S.info && S.scope !== "all") {
    if (S.scope === "live" && S.follow) S.t = S.duration;
    else if (S.playing) {
      const end = S.sel ? S.sel[1] : S.zoom ? S.zoom[1] : S.duration;
      S.t += (step / 1000) * S.speed;
      if (S.t >= end) { S.t = end; S.playing = false; }
    }
    if (S.playing || S.dirty) paintFrame(false);
    else if (now - S.lastTransport > 1000) paintTransport(); // live freshness, even without data
  } else if (S.dirty) paintFrame(false); // all trips: the engine map, once its size is known
  requestAnimationFrame(tick);
}

/* ------------ shareable link ---------- */
function writeHash(onlyTime) {
  clearTimeout(S.hashTimer);
  if (onlyTime) {
    // One write once the movement stops: the browser limits replaceState calls and slows down beyond.
    if (!S.playing) S.hashTimer = setTimeout(writeHash, HASH_DELAY);
    return;
  }
  const params = new URLSearchParams();
  if (S.scope === "all") params.set("scope", "all");
  else if (S.info) {
    params.set("s", S.info.id);
    params.set("page", S.page);
    if (!(S.scope === "live" && S.follow)) params.set("t", S.t.toFixed(1));
    if (S.speed !== 1) params.set("v", S.speed);
    if (S.sel) params.set("sel", `${S.sel[0].toFixed(1)},${S.sel[1].toFixed(1)}`);
    if (S.zoom) params.set("zoom", `${S.zoom[0].toFixed(1)},${S.zoom[1].toFixed(1)}`);
  }
  const hash = `#${params}`;
  if (location.hash !== hash) history.replaceState(null, "", hash);
}
// Old links: tabs from before the redesign.
const OLD_TABS = { dashboard: "dash", charts: "meas", stats: "stats", diagnostics: "diag" };
function readHash() {
  const params = new URLSearchParams(location.hash.slice(1));
  const pair = (name) => {
    const v = (params.get(name) || "").split(",").map(Number);
    return v.length === 2 && v.every(Number.isFinite) && v[1] > v[0] ? v : undefined;
  };
  const tab = params.get("tab");
  const page = params.get("page") || OLD_TABS[tab];
  return {
    s: params.get("s"),
    all: params.get("scope") === "all" || tab === "overall",
    page: Object.hasOwn(PAGE_VIEWS, page) ? page : undefined,
    t: params.has("t") ? Number(params.get("t")) : undefined,
    v: params.has("v") ? Number(params.get("v")) : undefined,
    sel: pair("sel"),
    zoom: pair("zoom"),
    play: params.get("play") === "1",
  };
}

/* ------------ live ---------- */
function closeStream() {
  if (S.source) { S.source.close(); S.source = null; }
}
function openStream() {
  closeStream();
  const source = new EventSource(`/api/session/${encodeURIComponent(S.info.id)}/live?after=${S.rowid}`);
  source.onmessage = (event) => {
    const { rowid, samples } = JSON.parse(event.data);
    S.rowid = rowid;
    S.lastSampleAt = performance.now();
    for (const [t, name, value] of samples) {
      let series = S.data[name];
      if (!series) { series = S.data[name] = { t: [], v: [] }; S.relayout = true; } // new measure: rebuild the page
      series.t.push(t);
      series.v.push(value);
      if (t > S.duration) S.duration = t;
    }
    if (S.follow) S.t = S.duration;
    S.version += 1;
    S.dirty = true;
  };
  source.addEventListener("ended", async () => {
    closeStream();
    await refreshSessions();
    const again = S.sessions.find((s) => s.id === S.info.id);
    if (again) S.info = again;
    S.follow = false;
    if (S.scope === "live") S.scope = "trip";
    paintTrip();
    render();
  });
  S.source = source;
}
/* Link counters, in the link icon's help: misses, refusals, error frames, received rate. */
async function pollCounts() {
  if (!S.info || !S.info.live || document.hidden) return;
  try { S.counts = await api(`/api/session/${encodeURIComponent(S.info.id)}/counts`); } catch (error) { return; }
  paintLink();
}
function sampleRate() {
  let count = 0;
  const since = S.duration - RATE_SPAN;
  for (const series of Object.values(S.data)) {
    for (let i = series.t.length - 1; i >= 0 && series.t[i] > since; i--) count += 1;
  }
  return count / RATE_SPAN;
}
function paintLink() {
  const button = $("link");
  let tip = "Link to the car · diagnostics";
  if (S.info && S.info.live && S.counts) {
    const c = S.counts;
    tip = `Link · ${num(sampleRate(), 0)} samples/s · ${num(c.miss || 0, 0)} missed · ${num((c.refused || 0) + (c.negative_response || 0), 0)} refused · ${num(c.error_frame || 0, 0)} error frames · click: diagnostics`;
  }
  button.dataset.tip = tip;
}
