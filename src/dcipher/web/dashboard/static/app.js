/* Sandero dashboard: recorded trip, all trips. Read-only.
   One quantity = one measure (S.meta.measures): its source is resolved according to what the session contains. */

import { S } from "./state.js";
import { $, all, dialogOf, el, setText } from "./dom.js";
import { icon, setIcon } from "./icons.js";
import { isTrip } from "./formats.js";
import { hideHoverTip, setupTooltips } from "./tooltip.js";
import { readColors, REM, watchSize } from "./plot.js";
import { definePages, paintTransport, readHash, render, tick, writeHash } from "./view.js";
import { neighbours, openSession, openTripPicker, refreshSessions } from "./trips.js";
import { clearSelection, resetZoom, seek, togglePlay } from "./playback.js";
import { FOLLOWED, loadPicked, renderDash } from "./dash.js";
import { renderMeas } from "./measures.js";
import { renderTripStats } from "./stats.js";
import { renderAll } from "./alltrips.js";
import { renderQuality } from "./diagnostics.js";
import { onPointerCancel, onPointerDown, onPointerLeave, onPointerMove, onPointerUp, onViewClick } from "./pointer.js";
import { startBoard } from "./board.js";

const SPEEDS = [0.25, 0.5, 1, 2, 4, 8, 16, 32];

/* ---------- theme ---------- */
function paintThemeButton() {
  const dark = Theme.effective() === "dark";
  setIcon($("theme"), dark ? "sun" : "moon");
  setText($("themename"), dark ? "Light" : "Dark");
}
/* Drawing colours are read from the stylesheet: read them again, and redraw everything. */
function themeChanged() {
  readColors();
  paintThemeButton();
  render();
}
function toggleTheme() {
  const next = Theme.effective() === "dark" ? "light" : "dark";
  // Going back to the system theme clears the choice: the page follows it again.
  const system = matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  try {
    if (next === system) localStorage.removeItem(Theme.KEY);
    else localStorage.setItem(Theme.KEY, next);
  } catch { /* choice kept for this page only */ }
  Theme.apply(next === system ? null : next);
  themeChanged();
}

/* ---------- pages ---------- */
/* `all`: every trip; the others show the open trip, otherwise the last one. */
function goPage(page) {
  hideHoverTip();
  if (page === "all") {
    S.playing = false;
    S.scope = "all";
    render();
    return;
  }
  S.scope = "trip";
  S.page = page;
  const last = S.sessions.find(isTrip);
  if (S.info || !last) render();
  else openSession(last.id).catch(() => {});
}

/* ------------ bottom bar ---------- */
function setupFooter() {
  $("speed").addEventListener("click", () => {
    S.speed = SPEEDS[(SPEEDS.indexOf(S.speed) + 1) % SPEEDS.length];
    paintTransport();
    writeHash();
  });
  $("play").addEventListener("click", togglePlay);
  for (const id of ["lampdialog", "boarddialog"]) $(id).addEventListener("click", (event) => { if (event.target === $(id)) dialogOf(id).close(); });
  $("selchip").addEventListener("click", clearSelection);
  const overview = $("overview");
  watchSize(overview);
  overview.addEventListener("dblclick", resetZoom);
}
function setupEvents() {
  for (const button of all(".rail [data-page]")) button.addEventListener("click", () => goPage(button.dataset.page));
  $("theme").addEventListener("click", toggleTheme);
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { if (!Theme.stored()) themeChanged(); });
  $("picker").addEventListener("click", () => openTripPicker());
  $("older").addEventListener("click", () => { const { older } = neighbours(); if (older) openSession(older.id).catch(() => {}); });
  $("newer").addEventListener("click", () => { const { newer } = neighbours(); if (newer) openSession(newer.id).catch(() => {}); });
  for (const target of [$("view"), $("transport")]) {
    target.addEventListener("pointerdown", onPointerDown);
    target.addEventListener("pointermove", onPointerMove);
    target.addEventListener("pointerup", onPointerUp);
    target.addEventListener("pointercancel", onPointerCancel);
    target.addEventListener("pointerout", onPointerLeave);
  }
  $("view").addEventListener("click", onViewClick);
  addEventListener("keydown", (event) => {
    if (document.querySelector("dialog[open]") || event.ctrlKey || event.metaKey || event.altKey) return;
    const target = /** @type {HTMLElement} */ (event.target);
    if (["SELECT", "INPUT", "TEXTAREA"].includes(target.tagName)) return;
    if (event.key === " " && !target.closest("button")) { event.preventDefault(); togglePlay(); }
    else if (event.key === "/") { event.preventDefault(); openTripPicker(); }
    else if (event.key === "ArrowRight") { event.preventDefault(); seek(S.t + (event.shiftKey ? 30 : 5)); }
    else if (event.key === "ArrowLeft") { event.preventDefault(); seek(S.t - (event.shiftKey ? 30 : 5)); }
    else if (event.key === "t" || event.key === "T") toggleTheme();
    else if (event.key === "Escape" && S.sel) clearSelection();
  });
  // Text size follows the window size: drawings read their unit again.
  let resizeTimer;
  addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => { const before = REM; readColors(); if (REM !== before) S.dirty = true; }, 120);
  });
}
async function start() {
  definePages({
    dash: { draw: renderDash, transport: true },
    meas: { draw: renderMeas, transport: true },
    stats: { load: renderTripStats, transport: true },
    diag: { load: renderQuality, transport: false },
    all: { load: renderAll, transport: false },
  });
  readColors();
  paintThemeButton();
  for (const [page, name] of [["dash", "drive"], ["meas", "grid"], ["stats", "stat"], ["all", "trips"], ["diag", "link"]]) setIcon(document.querySelector(`.rail [data-page="${page}"]`), name);
  setIcon($("older"), "left");
  setIcon($("newer"), "right");
  setIcon($("board"), "board");
  $("picker").append(icon("chev"));
  $("selchip").append(icon("x"));
  setupFooter();
  setupEvents();
  setupTooltips();
  startBoard();
  loadPicked();
  const hash = readHash();
  if (hash.page) S.page = hash.page;
  if (hash.follow !== undefined && FOLLOWED.some(([seconds]) => seconds === hash.follow)) S.follow = hash.follow;
  if (hash.v !== undefined && SPEEDS.includes(hash.v)) S.speed = hash.v;
  await refreshSessions();
  const known = hash.s && S.sessions.find((s) => s.id === hash.s);
  const target = known || S.sessions.find(isTrip) || S.sessions.find((s) => s.samples) || null;
  S.scope = hash.all ? "all" : "trip";
  if (target) await openSession(target.id, known ? { t: hash.t, sel: hash.sel, zoom: hash.zoom, keepScope: hash.all } : { keepScope: hash.all });
  else { $("view").classList.remove("waiting"); render(); }
  if (hash.play && S.info && S.scope === "trip") { S.playing = true; paintTransport(); }
  S.lastFrame = performance.now();
  requestAnimationFrame(tick);
  const poll = () => { if (!document.hidden) refreshSessions().catch(() => {}); }; // background tab: nothing to update
  setInterval(poll, 3000);
  document.addEventListener("visibilitychange", poll);
  document.body.dataset.ready = "1";
}
window.addEventListener("error", (event) => {
  if (String(event.message).startsWith("ResizeObserver loop")) return; // browser notice, not a code error
  $("view").prepend(el("div", { class: "empty big", id: "fatal", text: `Interface error: ${event.message}` }));
});
start().catch((error) => {
  $("view").classList.remove("waiting");
  $("view").replaceChildren(el("div", { class: "empty big", id: "fatal", text: `Could not start: ${error.message}` }));
});
