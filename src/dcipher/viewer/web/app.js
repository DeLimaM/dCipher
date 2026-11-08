/* Tableau de bord de la Sandero : direct, rejeu, statistiques. Lecture seule : seule la vidéo écrit, dans son cache.
   Une grandeur = une mesure (S.meta.measures) : sa source est résolue selon ce que contient la session. */
"use strict";

/* ---------- démarrage ---------- */
function setupSpeeds() {
  const group = $("speeds");
  for (const speed of SPEEDS) {
    const button = el("button", { text: `×${speed}`, class: speed === S.speed ? "on" : "" });
    button.addEventListener("click", () => {
      S.speed = speed;
      group.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b === button));
      writeHash();
    });
    group.append(button);
  }
}
function setupEvents() {
  $("tabs").addEventListener("click", (event) => {
    const tab = event.target.dataset.tab;
    if (tab) { S.tab = tab; render(); }
  });
  $("picker").addEventListener("click", () => openTripPicker());
  $("older").addEventListener("click", () => { const { older } = neighbours(); if (older) openSession(older.id); });
  $("newer").addEventListener("click", () => { const { newer } = neighbours(); if (newer) openSession(newer.id); });
  $("golive").addEventListener("click", () => {
    const live = S.sessions.find((s) => s.live);
    if (live) { S.tab = "dashboard"; openSession(live.id); }
  });
  $("play").addEventListener("click", togglePlay);
  $("loop").addEventListener("change", (event) => { S.loop = event.target.checked; });
  $("scrub").addEventListener("input", (event) => seek(Number(event.target.value)));
  $("selclear").addEventListener("click", () => {
    S.sel = null;
    if (S.tab === "stats") render();
    else refreshCharts(false);
    paintTransport();
    writeHash();
  });
  addEventListener("keydown", (event) => {
    if (document.querySelector("dialog[open]")) return;
    if (["SELECT", "INPUT", "TEXTAREA"].includes(event.target.tagName) && event.target.id !== "scrub") return;
    if (event.key === " ") { event.preventDefault(); togglePlay(); }
    else if (event.key === "/") { event.preventDefault(); openTripPicker(); }
    else if (event.key === "ArrowRight") { event.preventDefault(); seek(S.t + 5); }
    else if (event.key === "ArrowLeft") { event.preventDefault(); seek(S.t - 5); }
  });
  let resizeTimer;
  // Sur téléphone, la barre d'adresse change la hauteur à chaque défilement : seule l'échelle compte.
  const layoutShape = () => `${uiScale()}|${innerWidth > 640 ? innerHeight : 0}`;
  let shape = layoutShape();
  new ResizeObserver(fitFooter).observe($("transport"));
  addEventListener("resize", () => {
    cachedScale = 0;
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      drawOverview();
      if (layoutShape() !== shape) {
        shape = layoutShape();
        if (S.info) render();
      }
    }, 120);
  });
}
function readHash() {
  const params = new URLSearchParams(location.hash.slice(1));
  const sel = params.get("sel");
  return {
    s: params.get("s"),
    tab: params.get("tab"),
    t: params.has("t") ? Number(params.get("t")) : undefined,
    v: params.has("v") ? Number(params.get("v")) : undefined,
    sel: sel ? sel.split(",").map(Number) : undefined,
    play: params.get("play") === "1",
  };
}
async function start() {
  setupEvents();
  const hash = readHash();
  if (TABS.includes(hash.tab)) S.tab = hash.tab;
  if (SPEEDS.includes(hash.v)) S.speed = hash.v;
  setupSpeeds();
  const live = await refreshSessions();
  const known = hash.s && S.sessions.find((s) => s.id === hash.s);
  const first = S.sessions.find(isTrip) || S.sessions.find((s) => s.samples);
  const target = known ? hash.s : live ? live.id : first ? first.id : null;
  if (target) await openSession(target, known ? { t: hash.t, sel: hash.sel } : {});
  else render();
  if (hash.play && S.info && !S.info.live) { S.playing = true; paintTransport(); }
  S.lastFrame = performance.now();
  requestAnimationFrame(tick);
  const poll = () => { if (!document.hidden) refreshSessions().catch(() => {}); }; // onglet en arrière-plan : rien à tenir à jour
  setInterval(poll, 3000);
  document.addEventListener("visibilitychange", poll);
  document.body.dataset.ready = "1";
}
window.addEventListener("error", (event) => {
  if (String(event.message).startsWith("ResizeObserver loop")) return; // avis du navigateur, pas une erreur du code
  const box = el("div", { class: "note", id: "fatal", text: `Interface error: ${event.message}` });
  $("view").prepend(box);
});
start().catch((error) => {
  $("view").replaceChildren(el("div", { class: "note", id: "fatal", text: `Could not start: ${error.message}` }));
});
