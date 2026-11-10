/* Rendu général, barre de transport, boucle d'animation, lien partageable, direct. */
"use strict";

/* ---------- rendu général ---------- */
function liveHelp() {
  return el("div", { class: "note" }, el("strong", { text: "No trips yet. " }), "Plug in the board and start recording: the trip will appear here.", el("pre", { text: "voiture" }));
}
function render() {
  destroyCharts();
  clearInterval(S.statsTimer);
  S.lastLayout = performance.now();
  S.relayout = false;
  const view = $("view");
  view.replaceChildren();
  document.querySelectorAll("#tabs button").forEach((button) => button.setAttribute("aria-selected", String(button.dataset.tab === S.tab)));
  if (!S.info) {
    view.append(liveHelp());
    $("transport").hidden = true;
    return;
  }
  $("transport").hidden = S.tab === "overall"; // tous trajets confondus : pas de position dans un trajet
  const fail = (error) => view.replaceChildren(el("div", { class: "note", text: `Could not read: ${error.message}` }));
  if (S.tab !== "dashboard" && S.tab !== "charts") view.append(el("div", { class: "loading", text: "Loading…" }));
  if (S.tab === "dashboard") renderCockpit(view);
  else if (S.tab === "charts") renderCurves(view);
  else if (S.tab === "stats") {
    renderStats(view).catch(fail);
    if (S.info.live) S.statsTimer = setInterval(() => renderStats(view).catch(fail), 5000);
  } else if (S.tab === "overall") renderOverall(view).catch(fail);
  else if (S.tab === "compare") renderCompare(view).catch(fail);
  else renderQuality(view).catch(fail);
  refreshCharts(false);
  writeHash();
}
/* Laisse la place de la barre de lecture sous la page. Suivie par un observateur : la lire à chaque image forçait la mise en page. */
function fitFooter() {
  const footer = $("transport");
  const padding = footer.hidden ? "16px" : `${footer.offsetHeight + 16}px`;
  if (document.body.style.paddingBottom !== padding) document.body.style.paddingBottom = padding;
}
function paintTransport() {
  const scrub = $("scrub");
  const max = String(Math.max(S.duration, 0.1));
  if (scrub.max !== max) scrub.max = max;
  scrub.value = String(S.t);
  setText($("clock"), `${elapsed(S.t)} / ${elapsed(S.duration)}${S.duration ? ` · ${wall(S.t)}` : ""}`);
  const live = S.info && S.info.live;
  const play = $("play");
  setText(play, live ? (S.follow ? "Freeze" : "Resume") : S.playing ? "❚❚" : "▶︎");
  const action = S.playing ? "Pause" : "Play";
  if (play.getAttribute("aria-label") !== action) play.setAttribute("aria-label", action);
  setHidden($("speeds"), !!(live && S.follow));
  const band = $("selband");
  setHidden(band, !S.sel);
  if (S.sel && S.duration) {
    band.style.left = `${(100 * S.sel[0]) / S.duration}%`;
    band.style.width = `${(100 * (S.sel[1] - S.sel[0])) / S.duration}%`;
  }
  setText($("selinfo"), S.sel ? `${elapsed(S.sel[0])} – ${elapsed(S.sel[1])}` : "");
  setHidden($("selclear"), !S.sel);
}
function drawOverview() {
  const canvas = $("overview");
  const ratio = devicePixelRatio || 1;
  const width = canvas.clientWidth, height = canvas.clientHeight;
  if (!width) return;
  canvas.width = width * ratio;
  canvas.height = height * ratio;
  const ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  const line = resolve("speed") || resolve("rpm");
  if (!line || !S.duration) return;
  const name = line.measure.id;
  const series = S.data[line.s];
  const max = series.v.reduce((a, b) => (b > a ? b : a), 1);
  ctx.beginPath();
  ctx.moveTo(0, canvas.height);
  series.t.forEach((t, i) => ctx.lineTo((t / S.duration) * canvas.width, canvas.height - (series.v[i] / max) * canvas.height * 0.85));
  ctx.lineTo(canvas.width, canvas.height);
  ctx.closePath();
  ctx.globalAlpha = 0.5;
  ctx.fillStyle = typeColor(name === "speed" ? "speed" : "rpm");
  ctx.fill();
}
function setSelection(a, b) {
  const low = Math.max(0, Math.min(a, b)), high = Math.min(S.duration, Math.max(a, b));
  S.sel = high - low >= 1 ? [low, high] : null;
  if (S.sel && (S.t < low || S.t > high)) S.t = low;
  if (S.tab === "stats") render();
  else { refreshCharts(false); paintTiles(); }
  paintTransport();
  writeHash();
}
function seek(t) {
  S.t = Math.min(Math.max(t, 0), S.duration);
  if (S.info && S.info.live) S.follow = S.t >= S.duration - 1;
  paintFrame(true);
}
/* Courbes du tableau de bord : redessinées dès qu'elles ont bougé d'un pixel. Moins souvent qu'avant à ×1 (rien à montrer),
   plus souvent à ×32 (elles sautaient de 30 px), dans la limite de ce que l'appareil tient. */
function chartsDue(now, force) {
  if (force) return true;
  if (now - S.lastChartPaint < S.chartGap) return false;
  const [u] = S.charts;
  if (!u) return false;
  return S.dirty || (Math.abs(S.t - S.lastChartT) * u.bbox.width) / uPlot.pxRatio / S.win >= 1;
}
function paintFrame(force) {
  const now = performance.now();
  if (S.relayout && now - S.lastLayout > 1000) {
    if (S.tab === "dashboard" || S.tab === "charts") render();
    S.relayout = false;
  }
  if (force || now - S.lastTilePaint > 200) {
    S.lastTilePaint = now;
    paintTiles();
    paintTransport();
    writeHash(true);
  }
  if (S.tab === "dashboard" && chartsDue(now, force)) {
    S.lastChartPaint = now;
    S.lastChartT = S.t;
    S.chartsJustPainted = true;
    refreshCharts(S.dirty);
    S.dirty = false;
  } else if (S.dirty && now - S.lastChartPaint > 1000) {
    S.lastChartPaint = now;
    refreshCharts(true);
    S.dirty = false;
  } else placeOverlays();
}
function tick(now) {
  const elapsedMs = now - S.lastFrame;
  S.lastFrame = now;
  if (S.chartsJustPainted) {
    // Une image qui suit un dessin et qui a pris du retard espace les suivants : le rendu reste fluide sur un appareil lent.
    S.chartsJustPainted = false;
    S.chartGap = Math.min(Math.max(elapsedMs * CHART_BUDGET, CHART_GAP_MIN), CHART_GAP_MAX);
  }
  if (S.info) {
    if (S.info.live && S.follow) {
      S.t = S.duration;
    } else if (S.playing) {
      const end = S.sel ? S.sel[1] : S.duration;
      S.t += (elapsedMs / 1000) * S.speed;
      if (S.t >= end) {
        if (S.loop) S.t = S.sel ? S.sel[0] : 0;
        else { S.t = end; S.playing = false; }
      }
    }
    if (S.playing || S.follow || S.dirty) paintFrame(false);
  }
  requestAnimationFrame(tick);
}
function togglePlay() {
  if (!S.info) return;
  if (S.info.live) {
    S.follow = !S.follow;
    S.playing = false;
    if (S.follow) S.t = S.duration;
  } else {
    if (!S.playing && S.t >= (S.sel ? S.sel[1] : S.duration) - 0.05) S.t = S.sel ? S.sel[0] : 0;
    S.playing = !S.playing;
  }
  paintTransport();
}
function writeHash(onlyTime) {
  if (!S.info) return;
  clearTimeout(S.hashTimer);
  if (onlyTime) {
    // Une écriture une fois le mouvement arrêté : le navigateur limite le nombre de replaceState et ralentit au-delà.
    if (!S.playing) S.hashTimer = setTimeout(writeHash, HASH_DELAY);
    return;
  }
  const params = new URLSearchParams({ s: S.info.id, tab: S.tab, t: S.t.toFixed(1) });
  if (S.speed !== 1) params.set("v", S.speed);
  if (S.sel) params.set("sel", `${S.sel[0].toFixed(1)},${S.sel[1].toFixed(1)}`);
  history.replaceState(null, "", `#${params}`);
}
/* ---------- direct ---------- */
function closeStream() {
  if (S.source) { S.source.close(); S.source = null; }
}
function openStream() {
  closeStream();
  const source = new EventSource(`/api/session/${encodeURIComponent(S.info.id)}/live?after=${S.rowid}`);
  source.onmessage = (event) => {
    const { rowid, samples } = JSON.parse(event.data);
    S.rowid = rowid;
    for (const [t, name, value] of samples) {
      let series = S.data[name];
      if (!series) { series = S.data[name] = { t: [], v: [] }; S.relayout = true; } // nouvelle mesure : la placer
      series.t.push(t);
      series.v.push(value);
      if (t > S.duration) S.duration = t;
    }
    if (S.follow) S.t = S.duration;
    S.dirty = true;
  };
  source.addEventListener("ended", async () => {
    closeStream();
    await refreshSessions();
    const again = S.sessions.find((s) => s.id === S.info.id);
    if (again) { S.info = again; }
    S.follow = false;
    paintTrip();
    drawOverview();
    paintTransport();
  });
  S.source = source;
}
