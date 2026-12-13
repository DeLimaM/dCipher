/* Shared state, base functions, icons, formats, measure access, hover help. */
"use strict";

const SPEEDS = [0.25, 0.5, 1, 2, 4, 8, 16, 32];
const WINDOWS = [60, 120, 300]; // s: live window
const HOLD_CAP = 30; // s: a value is not extended beyond this, except for on-change frames (can:)
const SMOOTH_GAP = 1; // s: two samples further apart are not interpolated, the first one is held
const HASH_DELAY = 250;
const TIP_DELAY = 300; // ms of hover before showing help: simply moving the mouse over does not show it
const TRIPS_PAGE = 100;
const STATUS_LABEL = {
  unseen: "not seen yet", unverified: "unverified", reduced_scale: "reduced scale", refuted: "refuted",
};
const COUNTS_POLL_MS = 5000; // live link counters
const RATE_SPAN = 10; // s: live sample rate, over the last seconds
const ECO_LABEL = { eco: "Eco", normal: "Normal", mixed: "Mixed" };
const PICKED_KEY = "dcipher-picked";
const MAX_PICKED = 4;

const S = {
  meta: null, measures: {}, sessions: [], info: null, data: {}, catalog: {}, t0: 0, duration: 0, rowid: 0, version: 0,
  scope: "trip", page: "dash", lastPage: "dash",
  t: 0, hoverT: null, sel: null, zoom: null, win: 120, follow: false, playing: false, speed: 1,
  picked: ["speed", "rpm", "power", "pedal"], counts: null, countsTimer: null, statsTimer: null, lastSampleAt: 0,
  source: null, cache: new Map(), sessionsKey: "", openCount: 0, hashTimer: null, dirty: true, lastFrame: 0,
  extents: new Map(), nodes: null, lastTransport: 0, lastLayout: 0, relayout: false,
};

const $ = (id) => document.getElementById(id);

/* Writing the same value still costs a style recalculation: these functions only write what changes. */
function setText(node, text) { if (node.textContent !== text) node.textContent = text; }
function setHidden(node, hidden) { if (node.hidden !== hidden) node.hidden = hidden; }
function setPressed(node, on) { const v = String(!!on); if (node.getAttribute("aria-pressed") !== v) node.setAttribute("aria-pressed", v); }

/* Text always inserted with textContent: labels come from files. */
function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === "text") node.textContent = value;
    else if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (value !== undefined && value !== null && value !== false) node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children) if (child !== null && child !== undefined && child !== false) node.append(child);
  return node;
}

/* ---------- icons: strokes only, text colour ---------- */
const ICONS = {
  speed: '<path d="M4.5 18a8.5 8.5 0 1 1 15 0"/><path d="M12 14l4.2-5"/><circle cx="12" cy="15" r="1.2"/>',
  rpm: '<circle cx="12" cy="12" r="8.5"/><path d="M12 12l3.4-4"/><path d="M12 3.5v2M3.5 12h2M20.5 12h-2M6 6l1.4 1.4M18 6l-1.4 1.4"/>',
  power: '<path d="M13 2.5L4.5 14H11l-1 7.5L19.5 10H13z"/>',
  torque: '<path d="M20.5 12a8.5 8.5 0 1 1-2.6-6.1"/><path d="M20.5 3.5V8h-4.5"/>',
  pedal: '<path d="M9 3h6l2 14H7z"/><path d="M8 21h8"/><path d="M10 7h4M9.6 11h4.8"/>',
  load: '<path d="M7 7h10l3 13H4z"/><circle cx="12" cy="4.5" r="1.8"/>',
  boost: '<circle cx="12" cy="12" r="1.8"/><path d="M12 10.2C12 6 14 3.5 17 3.5M13.8 12c4.2 0 6.7 2 6.7 5M12 13.8C12 18 10 20.5 7 20.5M10.2 12c-4.2 0-6.7-2-6.7-5"/>',
  rail: '<path d="M3 7h18"/><path d="M6 7v9l1.5 3 1.5-3V7M15 7v9l1.5 3 1.5-3V7"/>',
  fuel: '<path d="M5 21V5a2 2 0 0 1 2-2h6a2 2 0 0 1 2 2v16"/><path d="M3 21h14"/><path d="M7.5 8h5"/><path d="M15 9h2a2 2 0 0 1 2 2v5a1.6 1.6 0 0 0 3.2 0V9L19 6"/>',
  l100: '<path d="M12 2.8c3.4 4.2 5.6 7 5.6 10a5.6 5.6 0 0 1-11.2 0c0-3 2.2-5.8 5.6-10z"/><path d="M9.8 14a2.4 2.4 0 0 0 2.2 2.2"/>',
  coolant: '<path d="M10 14.5V5a2 2 0 0 1 4 0v9.5a4 4 0 1 1-4 0z"/><path d="M12 9v8"/>',
  wind: '<path d="M3 8h10.5a2.7 2.7 0 1 0-2.7-2.7"/><path d="M3 12h15a3 3 0 1 1-3 3"/><path d="M3 16h7"/>',
  intake: '<path d="M9 14.5V6a2 2 0 0 1 4 0v8.5a4 4 0 1 1-4 0z"/><path d="M17.5 6h3M17.5 10h3M17.5 14h3"/>',
  battery: '<rect x="2.5" y="7" width="17" height="10" rx="2"/><path d="M22 11v2"/><path d="M8 12h5M10.5 9.5v5"/>',
  lat: '<path d="M3.5 12h17"/><path d="M8 7.5L3.5 12 8 16.5M16 7.5l4.5 4.5-4.5 4.5"/>',
  long: '<path d="M12 3.5v17"/><path d="M7.5 8L12 3.5 16.5 8M7.5 16l4.5 4.5 4.5-4.5"/>',
  live: '<circle cx="12" cy="12" r="1.8"/><path d="M7.8 7.8a6 6 0 0 0 0 8.4M16.2 7.8a6 6 0 0 1 0 8.4M4.8 4.8a10.2 10.2 0 0 0 0 14.4M19.2 4.8a10.2 10.2 0 0 1 0 14.4"/>',
  trips: '<circle cx="6" cy="18" r="2.2"/><circle cx="18" cy="6" r="2.2"/><path d="M8.2 18H15a3.2 3.2 0 0 0 0-6.4H9a3.2 3.2 0 0 1 0-6.4h6.8"/>',
  all: '<path d="M18 4.5H6.5l6 7.5-6 7.5H18"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2.2M12 19.3v2.2M2.5 12h2.2M19.3 12h2.2M5.3 5.3l1.6 1.6M17.1 17.1l1.6 1.6M18.7 5.3l-1.6 1.6M6.9 17.1l-1.6 1.6"/>',
  moon: '<path d="M20 14.5A8.5 8.5 0 1 1 9.5 4a7 7 0 0 0 10.5 10.5z"/>',
  play: '<path d="M7 4.5l12.5 7.5L7 19.5z"/>',
  pause: '<path d="M8 4.5v15M16 4.5v15"/>',
  link: '<path d="M3 12h4l3-8 4 16 3-8h4"/>',
  leaf: '<path d="M5 19C5 10.5 10 5 20 4c0 10-5 15-14 15z"/><path d="M5 19l8-8"/>',
  eco: '<text x="12" y="15.6" text-anchor="middle" font-size="9.6" font-weight="700" font-family="B612, sans-serif" fill="currentColor" stroke="none">ECO</text>',
  flag: '<path d="M5 21V4M5 4h12l-2.2 4L17 12H5"/>',
  dist: '<path d="M8 3L5 21M16 3l3 18M12 5.5v3M12 11v3M12 16.5v3"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5.5l3.5 2"/>',
  idle: '<circle cx="12" cy="12" r="9"/><path d="M10 9v6M14 9v6"/>',
  cut: '<path d="M12 2.8c3.4 4.2 5.6 7 5.6 10a5.6 5.6 0 0 1-11.2 0c0-3 2.2-5.8 5.6-10z"/><path d="M3.5 3.5l17 17"/>',
  chev: '<path d="M6 9l6 6 6-6"/>',
  left: '<path d="M15 5l-7 7 7 7"/>',
  right: '<path d="M9 5l7 7-7 7"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
  cal: '<rect x="3.5" y="5" width="17" height="15" rx="2"/><path d="M3.5 10h17M8 3v4M16 3v4"/>',
  odo: '<path d="M3 17a9 9 0 0 1 18 0"/><path d="M7 14.5h2M11 11.5h2M15 14.5h2"/>',
  clutch: '<path d="M8 3h8l1.5 7h-11z"/><path d="M6 14h12l1 7H5z"/>',
  brake: '<rect x="3" y="8" width="18" height="8" rx="2"/><path d="M7 12h10"/>',
  inj: '<path d="M12 3v5M8.5 8h7l-1 6h-5zM12 14v7"/>',
  soot: '<path d="M7 18a4 4 0 0 1-.6-7.95A5.5 5.5 0 0 1 17 8.6 4.2 4.2 0 0 1 17.5 17z"/>',
  amb: '<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2.2M12 19.3v2.2M2.5 12h2.2M19.3 12h2.2M5.3 5.3l1.6 1.6M17.1 17.1l1.6 1.6M18.7 5.3l-1.6 1.6M6.9 17.1l-1.6 1.6"/>',
  stat: '<path d="M4 20h16M7 20v-8M12 20V5M17 20v-5"/>',
  grid: '<rect x="4" y="4" width="6.5" height="6.5" rx="1.2"/><rect x="13.5" y="4" width="6.5" height="6.5" rx="1.2"/><rect x="4" y="13.5" width="6.5" height="6.5" rx="1.2"/><rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1.2"/>',
  warn: '<path d="M12 3.5l9.5 16.5h-19z"/><path d="M12 10v4.5M12 17v.2"/>',
  board: '<rect x="4" y="6" width="16" height="12" rx="2"/><path d="M8 6V3.5M12 6V3.5M16 6V3.5M8 20.5V18M12 20.5V18M16 20.5V18"/>',
  // States: the cluster telltale when there is one (Sandero 2 handbook), otherwise the usual pictogram.
  key: '<circle cx="7.5" cy="12" r="3.8"/><path d="M11.3 12h9.2M17.5 12v3M20.5 12v2.5"/>',
  engine: '<path d="M3 10v6M3 13h2.5M5.5 10.5h2L9 8.5h6.5l1 1.5h1.5l1.5 2H21v-2.5v8.5v-2.5h-1.5L17.5 18H9l-1.5-2.5h-2zM10 5.5h4M12 5.5v3"/>',
  gearR: '<rect x="4" y="4" width="16" height="16" rx="3"/><path d="M10 16.5v-9h2.5a2.5 2.5 0 0 1 0 5H10M12.5 12.5l2.5 4"/>',
  gearN: '<rect x="4" y="4" width="16" height="16" rx="3"/><path d="M9.5 16.5v-9l5 9v-9"/>',
  kick: '<path d="M8.5 3.5h7l1.5 8.5H7z"/><path d="M12 14.5v5M9.5 17l2.5 2.5 2.5-2.5M4.5 21.5h15"/>',
  park: '<circle cx="12" cy="12" r="6.5"/><path d="M4.5 6.5a8.5 8.5 0 0 0 0 11M19.5 6.5a8.5 8.5 0 0 1 0 11M12 8.5v4.5M12 15.5v.2"/>',
  abs: '<circle cx="12" cy="12" r="7"/><path d="M3.8 6a9.5 9.5 0 0 0 0 12M20.2 6a9.5 9.5 0 0 1 0 12"/><path stroke-width="1.3" d="M7.6 14.5l1.4-5 1.4 5M8.1 13h1.8M11.5 14.5v-5h1.2a1.2 1.2 0 0 1 0 2.4h-1.2 1.4a1.3 1.3 0 0 1 0 2.6zM17 10.1a1.4 1.4 0 0 0-1.2-.6c-.8 0-1.3.5-1.3 1.2 0 1.5 2.7.9 2.7 2.4 0 .8-.6 1.4-1.4 1.4a1.6 1.6 0 0 1-1.4-.7"/>',
  blink: '<path d="M2.5 12L7.5 7v3h3v4h-3v3zM21.5 12L16.5 7v3h-3v4h3v3z"/>',
  lowbeam: '<path d="M13.5 6c4.3 0 7.3 2.7 7.3 6s-3 6-7.3 6z"/><path stroke-width="1.5" d="M3.5 8.4l7-1.6M3.5 11l7-1.6M3.5 13.6l7-1.6M3.5 16.2l7-1.6M3.5 18.8l7-1.6"/>',
  highbeam: '<path d="M13.5 6c4.3 0 7.3 2.7 7.3 6s-3 6-7.3 6z"/><path stroke-width="1.5" d="M3.5 6.8h7M3.5 9.4h7M3.5 12h7M3.5 14.6h7M3.5 17.2h7"/>',
  sidelight: '<path d="M10 8.5a3.5 3.5 0 0 0 0 7zM14 8.5a3.5 3.5 0 0 1 0 7z"/><path d="M2.5 8l3 1.5M2 12h3.5M2.5 16l3-1.5M21.5 8l-3 1.5M22 12h-3.5M21.5 16l-3-1.5"/>',
  fogfront: '<path d="M13.5 6c4.3 0 7.3 2.7 7.3 6s-3 6-7.3 6z"/><path stroke-width="1.5" d="M3 9.8l7.5-1.8M3 13.8l7.5-1.8M3 17.8l7.5-1.8M7 4.5c-1.4 2.5 1.4 5 0 7.5s1.4 5 0 7.5"/>',
  fogrear: '<path d="M10.5 6c-4.3 0-7.3 2.7-7.3 6s3 6 7.3 6z"/><path stroke-width="1.5" d="M13.5 8h7.5M13.5 12h7.5M13.5 16h7.5M17.5 4.5c-1.4 2.5 1.4 5 0 7.5s1.4 5 0 7.5"/>',
  doorFL: '<rect x="8" y="3" width="8" height="18" rx="3"/><path d="M9.5 7.5c1.7-.7 3.3-.7 5 0M9.5 17c1.7.6 3.3.6 5 0M8 7.5l-4.5 3.5"/>',
  doorFR: '<rect x="8" y="3" width="8" height="18" rx="3"/><path d="M9.5 7.5c1.7-.7 3.3-.7 5 0M9.5 17c1.7.6 3.3.6 5 0M16 7.5l4.5 3.5"/>',
  doorRL: '<rect x="8" y="3" width="8" height="18" rx="3"/><path d="M9.5 7.5c1.7-.7 3.3-.7 5 0M9.5 17c1.7.6 3.3.6 5 0M8 12.5L3.5 16"/>',
  doorRR: '<rect x="8" y="3" width="8" height="18" rx="3"/><path d="M9.5 7.5c1.7-.7 3.3-.7 5 0M9.5 17c1.7.6 3.3.6 5 0M16 12.5l4.5 3.5"/>',
  tailgate: '<path d="M5.2 16H2.5v-4.5M8 7h7l3.5 4.5 3 1V16h-2.7M8.8 16h6.4M8 7L3 5.5"/><circle cx="7" cy="16" r="1.8"/><circle cx="17" cy="16" r="1.8"/>',
  bonnet: '<path d="M5.2 16H2.5v-3.5l2.5-1 3-4.5h7l3.5 4.5M21.5 13.5V16h-2.7M8.8 16h6.4M18.5 11.5L22 8.5"/><circle cx="7" cy="16" r="1.8"/><circle cx="17" cy="16" r="1.8"/>',
  lock: '<rect x="5.5" y="10.5" width="13" height="10" rx="2"/><path d="M8.5 10.5V7.5a3.5 3.5 0 0 1 7 0v3M12 14.5v2.5"/>',
  fob: '<path d="M9 2.5h6a2 2 0 0 1 2 2v8a5 5 0 0 1-10 0v-8a2 2 0 0 1 2-2z"/><path d="M10.5 8V7a1.5 1.5 0 0 1 3 0v1"/><rect x="9.5" y="8" width="5" height="4" rx=".8"/><path d="M12 17.5v4"/>',
  belt: '<circle cx="12" cy="5" r="2.2"/><path d="M6.5 20.5v-6a5.5 5.5 0 0 1 11 0v6M15.8 9.8L9.2 20.5M4.5 20.5h15"/>',
  defrostR: '<rect x="3.5" y="5" width="17" height="14" rx="2"/><path d="M8.5 16c-1-1.3 1-2.7 0-4s1-2.7 0-4M12 16c-1-1.3 1-2.7 0-4s1-2.7 0-4M15.5 16c-1-1.3 1-2.7 0-4s1-2.7 0-4"/>',
  defrostF: '<path d="M3 6.5c6-2.5 12-2.5 18 0l-2 12c-4.7-1.3-9.3-1.3-14 0z"/><path d="M8.5 16c-1-1.3 1-2.7 0-4s1-2.7 0-4M12 15.5c-1-1.3 1-2.7 0-4s1-2.7 0-4M15.5 16c-1-1.3 1-2.7 0-4s1-2.7 0-4"/>',
  snow: '<path d="M12 3v18M4.2 7.5l15.6 9M4.2 16.5l15.6-9M9.6 4.6L12 6l2.4-1.4M9.6 19.4L12 18l2.4 1.4"/>',
  pulley: '<circle cx="7" cy="12" r="4.2"/><circle cx="7" cy="12" r="1.1"/><circle cx="18" cy="12" r="2.6"/><path d="M7 7.8l11 1.6M7 16.2l11-1.6"/>',
  fan: '<circle cx="12" cy="12" r="1.7"/><path d="M12 10.3c-1-2.7-.6-5.6 1.6-6.4 1.9.4 2 3.8-.3 6.6"/><path transform="rotate(120 12 12)" d="M12 10.3c-1-2.7-.6-5.6 1.6-6.4 1.9.4 2 3.8-.3 6.6"/><path transform="rotate(240 12 12)" d="M12 10.3c-1-2.7-.6-5.6 1.6-6.4 1.9.4 2 3.8-.3 6.6"/>',
  washer: '<path d="M3 5.5c6-2 12-2 18 0l-1.5 8c-5-1.2-10-1.2-15 0z"/><path d="M12 21v-3.5M10.3 17.5L8 15.3M13.7 17.5l2.3-2.2M12 15v-.2"/>',
  blinkL: '<path d="M2.5 12L9 5.5v4h6v5H9v4z"/>',
  blinkR: '<path d="M21.5 12L15 5.5v4H9v5h6v4z"/>',
  door: '<rect x="7.5" y="2.5" width="9" height="19" rx="4"/><path d="M8.8 8.5h6.4M9.3 17h5.4"/><path d="M7.5 9.5L3.5 13.5"/>',
  glow: '<ellipse cx="8.4" cy="12.5" rx="3.6" ry="4.6"/><ellipse cx="15.6" cy="12.5" rx="3.6" ry="4.6"/><path d="M2 16.5c1.6 0 2.6-1.4 2.8-4M19.2 12.5c.2 2.6 1.2 4 2.8 4"/>',
  oil: '<path d="M3 13l3-2h7l4 3 4.5-2.5-4 6H6l-3-2z"/><path d="M13 11V8.5H9V11M19.5 16.5v.5"/><path d="M21 18.5a1.2 1.2 0 1 1-2.4 0c0-.8 1.2-2 1.2-2s1.2 1.2 1.2 2z"/>',
  coolantw: '<path d="M12 3.5v9.2"/><path stroke-width="1.5" d="M12 5.5h3M12 8h2.2M12 10.5h3"/><circle cx="12" cy="15" r="2.2" fill="currentColor"/><path stroke-width="1.5" d="M2.5 15.6c1.2-.9 2.4-.9 3.6 0s2.4.9 3.6 0M14.3 15.6c1.2-.9 2.4-.9 3.6 0s2.4.9 3.6 0M2.5 19.6c1.5-1 3-1 4.5 0s3 1 4.5 0 3-1 4.5 0 3 1 4.5 0"/>',
  battlamp: '<rect x="2.5" y="7" width="19" height="12" rx="1.5"/><path d="M6 7V5h3v2M15 7V5h3v2M6 13h4M15 13h4M17 11v4"/>',
  airbag: '<circle cx="8" cy="5" r="2"/><path d="M5 20v-6.5a3 3 0 0 1 6 0V16l3 3"/><circle cx="17" cy="11" r="4"/>',
  esp: '<path d="M5.5 11.5l1.9-5.5h9.2l1.9 5.5v3.2h-13z"/><path d="M4 9.5h1.8M18.2 9.5H20"/><path stroke-width="1.5" d="M9.2 16.2c-2.4 1-2.4 2.5 0 3.5s2.4 2.5 0 3.5M16.8 16.2c-2.4 1-2.4 2.5 0 3.5s2.4 2.5 0 3.5"/>',
  multi: '<rect x="3" y="5" width="18" height="14" rx="3"/><path stroke-width="1.5" d="M5 13.5l2-2 1.5 3 2-6.5 2 7 1.5-4 1.5 2.5 1.5-4.5 1.5 4.5H19"/>',
  shiftUp: '<path fill="currentColor" stroke-width="1.2" d="M2.5 11.5L8 5l5.5 6.5h-3.3v5.5H5.8v-5.5z"/><circle cx="17" cy="11.8" r="2.3" fill="currentColor" stroke="none"/><path d="M17 14v3.6M13.5 18.2h7M14.5 20.6h5"/>',
  shiftDown: '<circle cx="7" cy="4.8" r="2.3" fill="currentColor" stroke="none"/><path d="M7 7v3.6M3.5 11.2h7M4.5 13.6h5"/><path fill="currentColor" stroke-width="1.2" d="M10.5 13h3.3V7.5h4.4V13h3.3L16 19.5z"/>',
  dpf: '<rect x="4" y="7" width="16" height="10" rx="2"/><path d="M8 7v10M12 7v10M16 7v10M2 12h2M20 12h2"/>',
};
// Icon of each measure (identifiers from measures.py).
const MEASURE_ICON = {
  speed: "speed", rpm: "rpm", power: "power", torque: "torque", pedal: "pedal", load: "load", clutch: "clutch", brake: "brake",
  boost: "boost", boost_sp: "boost", rail: "rail", baro: "rail", maf: "wind", fuel_lh: "fuel", fuel_l100: "l100", fuel_qty: "inj",
  coolant: "coolant", intake: "intake", ambient: "amb", battery: "battery", odometer: "odo", soot: "soot", lat_g: "lat", long_g: "long", eco: "eco",
  reverse: "gearR", neutral_gear: "gearN", clutch_touch: "clutch", shift: "shiftUp", brake_switch: "brake", handbrake: "park", kickdown: "kick",
  abs: "abs", engine_status: "engine", vehicle_state: "key", blinker: "blink", indicator_lamps: "blink", low_beam: "lowbeam", high_beam: "highbeam",
  position_lights: "sidelight", front_fog: "fogfront", rear_fog: "fogrear", driver_door: "doorFL", passenger_door: "doorFR",
  rear_left_door: "doorRL", rear_right_door: "doorRR", tailgate: "tailgate", hood: "bonnet", locked_outside: "fob",
  driver_door_locked: "lock", belt_driver: "belt", belt_passenger: "belt", fuel_low: "fuel", rear_defrost: "defrostR",
  front_defrost: "defrostF", ac_request: "snow", ac_compressor: "pulley", engine_fan: "fan", washer: "washer",
  mil: "engine", preheat: "glow", coolant_warning: "coolantw", dpf_warning: "dpf", oil_warning: "oil", lamp_check: "grid",
  airbag: "airbag", abs_fault: "abs", esp_fault: "esp", battery_warning: "battlamp", vehicle_warning: "multi",
};
const iconCache = new Map();
function icon(name, cls = "") {
  const key = `${name}|${cls}`;
  if (!iconCache.has(key)) {
    const box = document.createElement("template");
    box.innerHTML = `<svg class="ic ${cls}" viewBox="0 0 24 24" aria-hidden="true">${ICONS[name] || ""}</svg>`; // constant text from this file
    iconCache.set(key, box.content.firstChild);
  }
  return iconCache.get(key).cloneNode(true);
}
function setIcon(button, name) {
  if (button.dataset.icon === name) return;
  button.dataset.icon = name;
  const old = button.querySelector(":scope > svg");
  if (old) old.replaceWith(icon(name));
  else button.prepend(icon(name));
}

async function api(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`${url} : ${response.status}`);
  return response.json();
}

/* ---------- formats ---------- */
const numberFormats = new Map();
function num(value, digits = 1) {
  if (value === null || value === undefined || Number.isNaN(value)) return "–";
  if (!numberFormats.has(digits)) numberFormats.set(digits, new Intl.NumberFormat("en-GB", { maximumFractionDigits: digits, minimumFractionDigits: digits }));
  const text = numberFormats.get(digits).format(value);
  return /^-0(\.0+)?$/.test(text) ? text.slice(1) : text;
}
function elapsed(seconds) {
  const total = Math.max(0, Math.floor(seconds));
  const h = Math.floor(total / 3600), m = Math.floor((total % 3600) / 60), s = total % 60;
  const pad = (n) => String(n).padStart(2, "0");
  return h ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
}
function duration(seconds) {
  if (seconds === null || seconds === undefined) return "–";
  const rounded = Math.round(seconds);
  if (rounded < 60) return `${rounded} s`;
  if (rounded < 600) return `${Math.floor(rounded / 60)} min ${String(rounded % 60).padStart(2, "0")}`;
  const m = Math.round(seconds / 60);
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")}`;
}
function wall(t) { return new Date((S.t0 + t) * 1000).toLocaleTimeString("en-GB"); }
function startOf(info) { return info.t0 ? new Date(info.t0 * 1000) : new Date(info.started); }
const HOUR_FORMAT = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit" });
const DAY_FORMAT = new Intl.DateTimeFormat("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric" });
const SHORT_DAY_FORMAT = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short" });
/* A board fact's text: each {key} of its value replaced by the local hour of times[key] (Unix seconds). */
function factText(fact) {
  const times = fact.times || {};
  return fact.value.replace(/\{(\w+)\}/g, (match, key) => (key in times ? HOUR_FORMAT.format(new Date(times[key] * 1000)) : match));
}
function tripHour(info) { return HOUR_FORMAT.format(startOf(info)); }
function tripDay(info) { return DAY_FORMAT.format(startOf(info)); }
function tripName(info) { return `${SHORT_DAY_FORMAT.format(startOf(info))} · ${tripHour(info)}`; }
function tripFacts(info) {
  if (!info.samples) return "no data";
  return info.kind === "trip" ? `${num(info.distance_km, 1)} km · ${duration(info.duration_s)}` : `stationary · ${duration(info.duration_s)}`;
}
/* The polling that went silent in this trip (info.silenced, one entry per episode), in one sentence; "" if none. */
function silencedText(info) {
  const lost = (info && info.silenced) || [];
  if (!lost.length) return "";
  const from = Math.min(...lost.map((s) => s.from));
  const until = lost.some((s) => s.to === null) ? "the end of the trip" : elapsed(Math.max(...lost.map((s) => s.to)));
  const names = [...new Set(lost.filter((s) => s.kind !== "unsent").map((s) => s.signal || s.request))];
  const parts = [];
  if (names.length) parts.push(`${names.length} polled signal${names.length > 1 ? "s" : ""} went silent (${names.join(", ")})`);
  if (lost.some((s) => s.kind === "unsent")) parts.push("the board could not send its requests");
  return `${parts.join("; ")}, from ${elapsed(from)} to ${until}`;
}

/* ---------- data ---------- */
function indexAt(xs, t) {
  let low = 0, high = xs.length - 1, found = -1;
  while (low <= high) {
    const mid = (low + high) >> 1;
    if (xs[mid] <= t) { found = mid; low = mid + 1; } else high = mid - 1;
  }
  return found;
}
function hasSignal(name) { return !!(S.data[name] && S.data[name].t.length); }
function isOnChange(name) { return String((S.catalog[name] || {}).source || "").startsWith("can:"); }
function statusOf(name) { return (S.catalog[name] || {}).status || ""; }
function valueAt(name, t) {
  const series = S.data[name];
  if (!series || !series.t.length) return null;
  const found = indexAt(series.t, t);
  if (found < 0 || (t - series.t[found] > HOLD_CAP && !isOnChange(name))) return null;
  return series.v[found];
}
/* Like valueAt, but linear between the sample before t and the next one when they are at most SMOOTH_GAP apart: a
   gauge then moves at the display rate instead of jumping at the sample rate. After the last sample (live), held. */
function smoothAt(name, t) {
  const held = valueAt(name, t);
  if (held === null) return null;
  const series = S.data[name], found = indexAt(series.t, t), t0 = series.t[found], t1 = series.t[found + 1];
  if (t1 === undefined || t1 - t0 > SMOOTH_GAP || t1 <= t0) return held;
  return held + ((series.v[found + 1] - held) * (t - t0)) / (t1 - t0);
}
/* The source of this measure in the open session: the first one present. */
function resolve(id) {
  const measure = S.measures[id];
  if (!measure) return null;
  const source = measure.sources.find((x) => hasSignal(x.s));
  if (!source) return null;
  return { measure, s: source.s, k: source.k ?? 1, b: source.b || 0, valid: source.valid || null, skip: source.skip || [] };
}
/* Raw value in the measure's unit; null outside `valid` (switch unavailable or invalid) or in `skip`. */
function scaledOf(line, raw) {
  if (raw === null || raw === undefined || (line.valid && !line.valid.includes(raw)) || (line.skip || []).includes(raw)) return null;
  const value = raw * line.k + line.b;
  return line.measure.cap !== undefined && value > line.measure.cap ? line.measure.cap : value;
}
/* Value of a measure at t; interpolated for a `smooth` measure, unless its source filters raw values (`valid`, `skip`):
   a value between two raw states means nothing. */
function valueOf(id, t) {
  const line = resolve(id);
  if (!line) return null;
  const smooth = line.measure.smooth && !line.valid && !line.skip.length;
  return scaledOf(line, (smooth ? smoothAt : valueAt)(line.s, t));
}
/* First value of the session in the measure's unit, skipped raw values left aside. */
function firstValue(id) {
  const line = resolve(id);
  if (!line) return null;
  for (const raw of S.data[line.s].v) {
    const value = scaledOf(line, raw);
    if (value !== null) return value;
  }
  return null;
}
/* A state stands out (pressed, open, lamp on) when its value is one of the measure's `on` values. */
function isLit(id, t) {
  const value = valueOf(id, t);
  return value !== null && ((S.measures[id] || {}).on || []).includes(value);
}
/* Spans [start, end, value] of constant value within [v0, v1]. A frame seen on change holds until the next one; a
   polled value holds HOLD_CAP seconds at most; a value outside `valid` or in `skip` ends the span. */
function segmentsOf(id, v0, v1) {
  const line = resolve(id);
  if (!line) return [];
  const { t, v } = S.data[line.s];
  const step = isOnChange(line.s);
  const out = [];
  let cur = null, last = 0;
  const close = (end) => { if (end > cur[0]) out.push([cur[0], end, cur[1]]); cur = null; };
  for (let i = Math.max(indexAt(t, v0), 0); i < t.length && t[i] <= v1; i++) {
    const value = scaledOf(line, v[i]);
    if (cur && !step && t[i] - last > HOLD_CAP) close(last + HOLD_CAP);
    if (cur && value !== cur[1]) close(t[i]);
    if (value !== null) { if (!cur) cur = [Math.max(t[i], v0), value]; last = t[i]; }
  }
  if (cur) close(Math.min(v1, step ? Math.max(S.duration, last) : last + HOLD_CAP));
  return out;
}
/* Spans [start, end] within [v0, v1] where `test(value)` holds. */
function runsWhere(id, v0, v1, test) {
  return unionRuns([segmentsOf(id, v0, v1).filter((seg) => test(seg[2])).map(([a, b]) => [a, b])]);
}
/* First, last, lowest and highest value of a measure over [v0, v1], the value held at v0 included. */
function windowSpan(id, v0, v1) {
  const line = resolve(id);
  if (!line) return null;
  const { t, v } = S.data[line.s];
  let span = null;
  for (let i = Math.max(indexAt(t, v0), 0); i < t.length && t[i] <= v1; i++) {
    const value = scaledOf(line, v[i]);
    if (value === null) continue;
    if (!span) span = { first: value, last: value, low: value, high: value };
    span.last = value;
    if (value < span.low) span.low = value;
    if (value > span.high) span.high = value;
  }
  return span;
}
/* Median of the points per `width`-wide column, as [x, y, x, y...] at the column centres. Points sorted by x. */
function bucketMedians(xs, ys, width) {
  const out = [];
  let i = 0;
  while (i < xs.length) {
    const bucket = Math.floor(xs[i] / width);
    const values = [];
    for (; i < xs.length && Math.floor(xs[i] / width) === bucket; i++) values.push(ys[i]);
    values.sort((a, b) => a - b);
    const mid = values.length >> 1;
    out.push((bucket + 0.5) * width, values.length % 2 ? values[mid] : (values[mid - 1] + values[mid]) / 2);
  }
  return out;
}
/* Union of several lists of spans, sorted and merged. */
function unionRuns(lists) {
  const all = lists.flat().sort((a, b) => a[0] - b[0]);
  const out = [];
  for (const [a, b] of all) {
    const last = out[out.length - 1];
    if (last && a <= last[1]) last[1] = Math.max(last[1], b);
    else out.push([a, b]);
  }
  return out;
}
function typeOf(id) { return (S.measures[id] || {}).type || "neutral"; }
function titleOf(id) {
  const m = S.measures[id];
  if (!m) return id;
  const line = resolve(id);
  const status = line && statusOf(line.s);
  return `${m.title}${m.unit ? ` (${m.unit})` : ""}${status ? ` · ${STATUS_LABEL[status] || status}` : ""}${line ? "" : " · no signal"}`;
}
function fmt(id, value) { return num(value, (S.measures[id] || {}).digits ?? 1); }
function stateText(id, value) {
  if (value === null) return "–";
  const labels = (S.measures[id] || {}).labels || {};
  return labels[value] ?? String(value);
}

/* Extremes of a signal over the whole session, in the measure's unit: widens the curve scale. */
function extentOf(line) {
  const key = `${line.s}|${line.k}|${line.b}|${S.version}`;
  let found = S.extents.get(key);
  if (!found) {
    let low = Infinity, high = -Infinity;
    for (const raw of S.data[line.s].v) {
      const v = scaledOf(line, raw);
      if (v === null) continue;
      if (v < low) low = v;
      if (v > high) high = v;
    }
    found = low <= high ? [low, high] : null;
    if (S.extents.size > 200) S.extents.clear();
    S.extents.set(key, found);
  }
  return found;
}
function niceStep(span, count) {
  const raw = span / Math.max(count, 1);
  const power = 10 ** Math.floor(Math.log10(raw));
  const f = raw / power;
  return (f < 1.5 ? 1 : f < 2.25 ? 2 : f < 3.5 ? 2.5 : f < 7.5 ? 5 : 10) * power;
}
function niceTicks(low, high, count = 3) {
  const step = niceStep(high - low, count);
  const ticks = [];
  for (let v = Math.ceil(low / step - 1e-9) * step; v <= high + step * 1e-6; v += step) ticks.push(Math.abs(v) < step * 1e-9 ? 0 : +v.toPrecision(12));
  return ticks;
}
/* Scale of a measure: the catalogue one, widened to the trip values (except `clip`); otherwise that of the values. */
function scaleOf(id) {
  const measure = S.measures[id];
  const line = resolve(id);
  const extent = line ? extentOf(line) : null;
  let low, high;
  if (measure && measure.range) {
    [low, high] = measure.range;
    if (extent && !measure.clip) { low = Math.min(low, extent[0]); high = Math.max(high, extent[1]); }
  } else if (extent) {
    const pad = Math.max((extent[1] - extent[0]) * 0.1, 10 ** -((measure && measure.digits) || 0) * 5);
    low = extent[0] - pad; high = extent[1] + pad;
  } else { low = 0; high = 1; }
  return { low, high, ticks: niceTicks(low, high, 3) };
}

/* Min, median, mean and max of a measure over [a, b], samples as received; kept as long as nothing changes. */
const statsCache = new Map();
function rangeStats(id, a, b) {
  const line = resolve(id);
  if (!line || !(b > a)) return null;
  const key = `${id}|${a}|${b}|${S.version}|${S.info && S.info.id}`;
  if (statsCache.has(key)) return statsCache.get(key);
  const { t, v } = S.data[line.s];
  let i = indexAt(t, a);
  if (i < 0) i = 0;
  else if (t[i] < a && a - t[i] > HOLD_CAP && !isOnChange(line.s)) i += 1;
  const values = [];
  let low = Infinity, high = -Infinity, lowT = null, highT = null, sum = 0;
  for (; i < t.length && t[i] <= b; i++) {
    const value = scaledOf(line, v[i]);
    if (value === null) continue;
    values.push(value);
    sum += value;
    if (value < low) { low = value; lowT = Math.max(t[i], a); }
    if (value > high) { high = value; highT = Math.max(t[i], a); }
  }
  let found = null;
  if (values.length) {
    values.sort((x, y) => x - y);
    found = { min: low, max: high, mean: sum / values.length, med: values[values.length >> 1], minT: lowT, maxT: highT };
  }
  if (statsCache.size > 400) statsCache.clear();
  statsCache.set(key, found);
  return found;
}

/* ---------- hover help ----------
   Any element carrying data-tip shows that text in #tip, on hover after TIP_DELAY or on keyboard focus: help
   stays out of the page until it is looked for. */
const hoverTip = { owner: null, pending: null, timer: 0 };
function tipOwner(node) { return node && node.closest ? node.closest("[data-tip]") : null; }
function showHoverTip(owner) {
  const tip = $("tip");
  if (!owner.dataset.tip) return;
  // A modal dialog goes above everything: the bubble must go inside it to stay visible.
  const host = owner.closest("dialog[open]") || document.body;
  if (tip.parentNode !== host) host.append(tip);
  tip.replaceChildren(owner.dataset.tip);
  tip.className = "tip text";
  tip.hidden = false;
  hoverTip.owner = owner;
  // Below the element, centred, above if there is no room; never outside the window.
  const margin = 8;
  const box = owner.getBoundingClientRect(), size = tip.getBoundingClientRect();
  const left = Math.min(Math.max(box.left + (box.width - size.width) / 2, margin), innerWidth - size.width - margin);
  const below = box.bottom + margin;
  const top = below + size.height <= innerHeight - margin ? below : Math.max(box.top - margin - size.height, margin);
  tip.style.left = `${left}px`;
  tip.style.top = `${top}px`;
}
function hideHoverTip() {
  clearTimeout(hoverTip.timer);
  hoverTip.pending = null;
  if (!hoverTip.owner) return;
  hoverTip.owner = null;
  const tip = $("tip");
  tip.hidden = true;
  tip.className = "tip";
  if (tip.parentNode !== document.body) document.body.append(tip);
}
// Pointer events rather than mouse events: a tap on a touch screen also sends mouseover, which would leave a bubble
// behind. Only a mouse or a pen shows the help on hover.
document.addEventListener("pointerover", (event) => {
  if (event.pointerType === "touch") return;
  const owner = tipOwner(event.target);
  if (!owner || owner === hoverTip.owner || owner === hoverTip.pending) return;
  hideHoverTip();
  hoverTip.pending = owner;
  hoverTip.timer = setTimeout(() => {
    hoverTip.pending = null;
    if (owner.isConnected) showHoverTip(owner);
  }, TIP_DELAY);
});
document.addEventListener("pointerout", (event) => {
  const owner = tipOwner(event.target);
  if (!owner || owner.contains(event.relatedTarget)) return;
  if (owner === hoverTip.owner || owner === hoverTip.pending) hideHoverTip();
});
document.addEventListener("focusin", (event) => {
  const owner = tipOwner(event.target);
  if (owner && owner.matches(":focus-visible")) { hideHoverTip(); showHoverTip(owner); }
});
document.addEventListener("focusout", (event) => { if (tipOwner(event.target) === hoverTip.owner) hideHoverTip(); });
// The bubble has a fixed position: it would not follow scrolling. A click closes it too (touch screen).
addEventListener("scroll", hideHoverTip, { passive: true, capture: true });
document.addEventListener("pointerdown", hideHoverTip);
document.addEventListener("close", hideHoverTip, true); // closing a dialog (Escape included)
