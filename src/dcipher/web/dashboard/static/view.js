/* Overall rendering, painting of each frame, shareable link. Pointer and selection: pointer.js. */
"use strict";

/* ---------- overall rendering ---------- */
/* The trip pages, in link order: built at once (draw) or after a request (load); transport: playback bar shown. */
const PAGE_VIEWS = {
  dash: { draw: renderDash, transport: true },
  meas: { draw: renderMeas, transport: true },
  stats: { load: renderTripStats, transport: true },
  diag: { load: renderQuality, transport: false },
};
function render() {
  hideHoverTip();
  const view = $("view");
  view.replaceChildren();
  view.onscroll = null;
  view.scrollTop = 0;
  view.dataset.page = S.scope === "all" ? "all" : S.page;
  paintTop();
  const fail = (error) => view.replaceChildren(el("div", { class: "empty big", text: `Could not read: ${error.message}` }));
  if (S.scope === "all") {
    setHidden($("transport"), true);
    view.append(el("div", { class: "loading", role: "status", "aria-label": "Loading" }));
    renderAll(view).catch(fail);
    writeHash();
    return;
  }
  if (!S.info) {
    setHidden($("transport"), true);
    view.append(el("div", { class: "empty big", text: "No trips yet" }));
    return;
  }
  const page = PAGE_VIEWS[S.page];
  setHidden($("transport"), !page.transport);
  if (page.draw) page.draw(view);
  else {
    view.append(el("div", { class: "loading", role: "status", "aria-label": "Loading" }));
    page.load(view).catch(fail);
  }
  afterRender();
  writeHash();
}
/* Which time the tracks show; a zoom is none of the buttons. */
function paintFollow() {
  for (const button of document.querySelectorAll("[data-follow]")) setPressed(button, !S.zoom && Number(button.dataset.follow) === S.follow);
}
/* Once the page is built: collect the nodes to paint on each frame, follow the canvas sizes. */
function afterRender() {
  const view = $("view");
  const pairs = (attr) => [...view.querySelectorAll(`[${attr}]`)].map((node) => [node, node.getAttribute(attr)]);
  const canvases = [...view.querySelectorAll("canvas[data-k]")];
  canvases.forEach(watchSize);
  S.nodes = {
    vals: pairs("data-val"), derived: pairs("data-derived"), bars: pairs("data-bar"), goals: pairs("data-goal"), sts: pairs("data-st"),
    states: pairs("data-state"), alerts: pairs("data-alert"), balls: [...view.querySelectorAll("[data-ball]")], canvases,
  };
  S.dirty = true;
  paintFollow();
  paintFrame(true);
}

/* ---------- navigation and header ---------- */
function paintTop() {
  const all = S.scope === "all";
  for (const button of document.querySelectorAll(".rail [data-page]")) {
    const here = button.dataset.page === (all ? "all" : S.page);
    if (here) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  }
  setHidden($("tripnav"), all);
  setHidden($("allnav"), !all);
  setHidden($("lamps"), all || S.page !== "dash" || !S.info);
  if (all) paintAllTitle();
}
function paintAllTitle() {
  const trips = S.sessions.filter((s) => isTrip(s) && !s.incomplete);
  const day = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "long" });
  setText($("allrange"), trips.length ? `${day.format(startOf(trips[trips.length - 1]))} to ${day.format(startOf(trips[0]))}` : "");
}

/* ------------ each frame ---------- */
function paintNodes() {
  const t = cursorT();
  const nodes = S.nodes;
  for (const [node, id] of nodes.vals) setText(node, fmt(id, valueOf(id, t)));
  for (const [node, name] of nodes.derived) setText(node, DERIVED[name](t));
  for (const [node, id] of nodes.bars) paintBar(node, id, t);
  for (const [node, id] of nodes.goals) paintGoal(node, id, t);
  for (const node of nodes.balls) paintBall(node, t);
  for (const [node, id] of nodes.states) {
    const value = valueOf(id, t);
    setText(node, stateText(id, value));
    const on = value !== null && ((S.measures[id] || {}).on || []).includes(value);
    node.parentNode.classList.toggle("lit", on);
  }
  if (S.page === "dash") paintLamps(t);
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
      const value = at === null || at === undefined ? "" : String(at);
      if (node.dataset.t !== value) node.dataset.t = value;
    }
  }
}
function paintTransport() {
  setIcon($("play"), S.playing ? "pause" : "play");
  $("play").dataset.tip = S.playing ? "Pause (space)" : "Play (space)";
  $("play").setAttribute("aria-label", S.playing ? "Pause" : "Play");
  setText($("clock"), elapsed(S.t));
  setText($("wall"), S.duration ? wall(S.t) : "");
  setText($("speed"), `×${S.speed}`);
  setHidden($("selchip"), !S.sel);
  if (S.sel) setText($("seltext"), `${elapsed(S.sel[0])} to ${elapsed(S.sel[1])}`);
}
function paintFrame(force) {
  const now = performance.now();
  if (!S.info || S.scope === "all") {
    S.dirty = false;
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
    if (S.playing) {
      const [, end] = playSpan();
      S.t += (step / 1000) * S.speed;
      if (S.t >= end) { S.t = end; S.playing = false; }
    }
    if (S.playing || S.dirty) paintFrame(false);
  }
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
    params.set("t", S.t.toFixed(1));
    if (S.speed !== 1) params.set("v", S.speed);
    if (S.sel) params.set("sel", `${S.sel[0].toFixed(1)},${S.sel[1].toFixed(1)}`);
    if (S.follow) params.set("follow", S.follow);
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
    follow: params.has("follow") ? Number(params.get("follow")) : undefined,
    play: params.get("play") === "1",
  };
}
