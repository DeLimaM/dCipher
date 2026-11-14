/* Tableau de bord de la Sandero : direct, trajet enregistré, tous les trajets. Lecture seule.
   Une grandeur = une mesure (S.meta.measures) : sa source est résolue selon ce que contient la session. */
"use strict";

/* ---------- thème ---------- */
function paintThemeButton() {
  const dark = effectiveTheme() === "dark";
  setIcon($("theme"), dark ? "sun" : "moon");
}
/* Les couleurs des dessins sont lues dans la feuille de style : on les relit, et on redessine tout. */
function themeChanged() {
  readColors();
  paintThemeButton();
  render();
}
function toggleTheme() {
  const next = effectiveTheme() === "dark" ? "light" : "dark";
  // Revenir au thème du système efface le choix : la page le suit de nouveau.
  const system = matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  try {
    if (next === system) localStorage.removeItem(THEME_KEY);
    else localStorage.setItem(THEME_KEY, next);
  } catch (error) { /* choix gardé pour cette page seulement */ }
  applyTheme(next === system ? null : next);
  themeChanged();
}

/* ---------- portée et page ---------- */
function goScope(scope) {
  if (scope === "all") {
    if (S.scope === "all") return;
    S.playing = false;
    S.scope = "all";
    render();
    return;
  }
  if (scope === "live") {
    const live = S.sessions.find((s) => s.live);
    if (!live) return;
    S.scope = "live";
    if (S.page === "diag") S.page = S.lastPage;
    if (S.info && S.info.id === live.id) { S.follow = true; S.playing = false; S.t = S.duration; S.zoom = null; render(); }
    else openSession(live.id).catch(() => {});
    return;
  }
  // Trajet : celui qui est ouvert s'il est fini, sinon le dernier fini ; un second clic ouvre le sélecteur.
  if (S.scope === "trip") { openTripPicker(); return; }
  S.scope = "trip";
  if (S.info && !S.info.live) { render(); return; }
  const last = S.sessions.find((s) => isTrip(s) && !s.live);
  if (last) openSession(last.id).catch(() => {});
  else render();
}
function goPage(page) {
  if (S.scope === "all") S.scope = S.info && S.info.live ? "live" : "trip";
  if (page !== "diag") S.lastPage = page;
  S.page = page === S.page && page === "diag" ? S.lastPage : page;
  render();
}

/* ---------- barre du bas ---------- */
function setupFooter() {
  for (const seconds of WINDOWS) {
    $("windows").append(el("button", { type: "button", class: "chip num", "data-win": seconds, "aria-pressed": "false", text: `${seconds / 60} min`, "data-tip": `Show the last ${seconds / 60} min` }));
  }
  $("windows").addEventListener("click", (event) => {
    const button = event.target.closest("[data-win]");
    if (button) { S.win = Number(button.dataset.win); S.dirty = true; paintTransport(); }
  });
  $("speed").addEventListener("click", () => {
    S.speed = SPEEDS[(SPEEDS.indexOf(S.speed) + 1) % SPEEDS.length];
    paintTransport();
    writeHash();
  });
  $("play").addEventListener("click", togglePlay);
  $("selchip").addEventListener("click", clearSelection);
  const overview = $("overview");
  watchSize(overview);
  overview.addEventListener("dblclick", resetZoom);
}

function setupEvents() {
  for (const button of document.querySelectorAll("[data-scope]")) button.addEventListener("click", () => goScope(button.dataset.scope));
  $("pages").addEventListener("click", (event) => { const button = event.target.closest("[data-page]"); if (button) goPage(button.dataset.page); });
  $("link").addEventListener("click", () => goPage("diag"));
  $("theme").addEventListener("click", toggleTheme);
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { if (!storedTheme()) themeChanged(); });
  $("picker").addEventListener("click", () => openTripPicker());
  $("older").addEventListener("click", () => { const { older } = neighbours(); if (older) openSession(older.id).catch(() => {}); });
  $("newer").addEventListener("click", () => { const { newer } = neighbours(); if (newer) openSession(newer.id).catch(() => {}); });
  for (const target of [$("view"), $("transport")]) {
    target.addEventListener("pointerdown", onPointerDown);
    target.addEventListener("pointermove", onPointerMove);
    target.addEventListener("pointerup", onPointerUp);
    target.addEventListener("pointercancel", onPointerUp);
    target.addEventListener("pointerout", onPointerLeave);
  }
  $("view").addEventListener("click", onViewClick);
  $("view").addEventListener("keydown", onViewKey);
  addEventListener("keydown", (event) => {
    if (document.querySelector("dialog[open]") || event.ctrlKey || event.metaKey || event.altKey) return;
    if (["SELECT", "INPUT", "TEXTAREA"].includes(event.target.tagName)) return;
    if (event.key === " " && !event.target.closest("button,[data-pick]")) { event.preventDefault(); togglePlay(); }
    else if (event.key === "/") { event.preventDefault(); openTripPicker(); }
    else if (event.key === "ArrowRight") { event.preventDefault(); seek(S.t + (event.shiftKey ? 30 : 5)); }
    else if (event.key === "ArrowLeft") { event.preventDefault(); seek(S.t - (event.shiftKey ? 30 : 5)); }
    else if (event.key === "t" || event.key === "T") toggleTheme();
    else if (event.key === "Escape" && S.sel) clearSelection();
  });
  // La taille du texte suit celle de la fenêtre : les dessins relisent leur unité.
  let resizeTimer;
  addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => { const before = REM; readColors(); if (REM !== before) S.dirty = true; }, 120);
  });
}

async function start() {
  readColors();
  paintThemeButton();
  setIcon($("scopelive"), "live");
  setIcon($("scopetrip"), "trips");
  setIcon($("scopeall"), "all");
  for (const [page, name] of [["dash", "speed"], ["meas", "grid"], ["stats", "stat"]]) setIcon(document.querySelector(`[data-page="${page}"]`), name);
  setIcon($("older"), "left");
  setIcon($("newer"), "right");
  setIcon($("link"), "link");
  setIcon($("board"), "board");
  setupFooter();
  setupEvents();
  loadPicked();
  const hash = readHash();
  if (hash.page) { S.page = hash.page; if (hash.page !== "diag") S.lastPage = hash.page; }
  if (SPEEDS.includes(hash.v)) S.speed = hash.v;
  const live = await refreshSessions();
  const known = hash.s && S.sessions.find((s) => s.id === hash.s);
  const first = S.sessions.find((s) => isTrip(s) && !s.live) || S.sessions.find((s) => s.samples);
  const target = known ? known : live || first || null;
  S.scope = hash.all ? "all" : target && target.live ? "live" : "trip";
  if (target) await openSession(target.id, known ? { t: hash.t, sel: hash.sel, zoom: hash.zoom, keepScope: hash.all } : { keepScope: hash.all });
  else render();
  if (hash.play && S.info && !S.info.live && S.scope === "trip") { S.playing = true; paintTransport(); }
  S.lastFrame = performance.now();
  requestAnimationFrame(tick);
  const poll = () => { if (!document.hidden) refreshSessions().catch(() => {}); }; // onglet en arrière-plan : rien à tenir à jour
  setInterval(poll, 3000);
  setInterval(pollCounts, COUNTS_POLL_MS);
  document.addEventListener("visibilitychange", poll);
  document.body.dataset.ready = "1";
}
window.addEventListener("error", (event) => {
  if (String(event.message).startsWith("ResizeObserver loop")) return; // avis du navigateur, pas une erreur du code
  $("view").prepend(el("div", { class: "empty big", id: "fatal", text: `Interface error: ${event.message}` }));
});
start().catch((error) => {
  $("view").replaceChildren(el("div", { class: "empty big", id: "fatal", text: `Could not start: ${error.message}` }));
});
