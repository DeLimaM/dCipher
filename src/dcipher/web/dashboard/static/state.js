/* What the page shows at this moment, shared by every module. */

/**
 * @typedef {{ s: string, k?: number, b?: number, valid?: number[], skip?: number[], rest?: number }} Source a recorded
 *   signal `s` that gives a measure: raw value × `k` + `b`; see `MeasureSource` (measures.py) for the others
 * @typedef {{
 *   id: string, title: string, type: string, unit: string, digits: number, group: string, sources: Source[], short?: string,
 *   counter?: boolean, ref?: string, range?: Span, clip?: boolean, cap?: number, smooth?: boolean, warn?: number, crit?: number,
 *   low?: number, state?: boolean, labels?: Record<string, string>, on?: number[],
 * }} Measure one physical quantity; see `Measure` (measures.py)
 * @typedef {{ t: number[], v: number[], p?: number }} Series the samples of a signal: seconds since the start, raw values
 * @typedef {{ source?: string, status?: string }} SignalFacts
 * @typedef {{ kind: string, from: number, to: number | null, signal?: string, request?: string }} Silence a polling that stopped
 * @typedef {{
 *   id: string, kind: string, revision: string, started: string, t0: number | null, samples: number, duration_s: number | null,
 *   distance_km: number | null, l100: number | null, coolant_start: number | null, top_speed: number | null, eco: string,
 *   seen: string[], silenced?: Silence[], defs_version: string,
 * }} Trip
 * @typedef {{ session: Trip, t0: number, signals: Record<string, Series>, catalog: Record<string, SignalFacts> }} TripData
 * @typedef {[number, number]} Span from and to, seconds since the start of the trip
 */

export const S = {
  /** @type {{ defs_version: string } | null} */
  meta: null,
  /** @type {Record<string, Measure>} */
  measures: {},
  /** @type {Trip[]} the most recent first */
  sessions: [],
  sessionsKey: "", // changes with the list of trips

  /* The open trip. */
  /** @type {Trip | null} */
  info: null,
  /** @type {Record<string, Series>} */
  data: {},
  /** @type {Record<string, SignalFacts>} */
  catalog: {},
  t0: 0, // Unix seconds
  duration: 0,
  version: 0, // changes with the data
  openCount: 0,
  /** @type {Map<string, TripData>} the last trips opened */
  cache: new Map(),
  /** @type {Map<string, Span | null>} */
  extents: new Map(),
  /** @type {{ key: string, data: any } | null} the totals of all trips, for one list of trips */
  overall: null,

  /* What is shown of it. */
  scope: "trip", // or "all"
  page: "dash",
  chosen: "speed", // measure of the distribution
  picked: ["speed", "rpm", "power", "pedal"], // tracks
  t: 0,
  /** @type {number | null} the instant under the pointer */
  hoverT: null,
  /** @type {Span | null} */
  sel: null,
  /** @type {Span | null} */
  zoom: null,
  /** @type {Span | null} the zoom being dragged */
  dragZoom: null,
  follow: 0, // seconds shown around the playback, 0: the whole trip
  playing: false,
  speed: 1,

  /* Painting. */
  dirty: true,
  lastFrame: 0,
  lastTransport: 0,
  /** @type {ReturnType<typeof setTimeout> | undefined} */
  hashTimer: undefined,
  /** @type {Record<string, any[]> | null} the nodes painted on each frame, each with the measure that it shows */
  nodes: null,
};
