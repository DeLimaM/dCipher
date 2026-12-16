# All trips: totals across every trip

Code: `domain/analysis/` (`TripTotals`: one trip, `AllTrips`: their sum, `EngineMap`), `application/trips/`
(`SumUpTrip`, `ShowAllTrips`), `web/dashboard/all_trips_presenter.py`, route `GET /api/overall`, UI
`web/dashboard/static/stats.js` (`renderAll`), same layout as a single trip's Stats.
Tests: `tests/dashboard/test_dash.py`, "tous trajets confondus" section.

## What is counted

- **Finished trips only** (at least 0.2 km, like the selector's Trips filter). Incomplete trips (still being received,
  or cut off before their end) and stationary or empty tests are shown in the header, not added up.
- Totals: trips, distance (integrated speed), odometer (last value, difference since the first trip: it includes
  unrecorded trips), driving time and engine-running time, idle, fuel cut-off, average speed while moving.
- **Average consumption = litres ÷ kilometres over the trips whose fuel is known only**: the 66A counter (80 mm³ per
  count, Renault's CAN list), otherwise the injected quantity, as in Stats. The indicator says how many trips come
  from the injected quantity.
- Eco mode weighted by the time during which the mode is known.
- Speed as a continuous histogram: the 1 km/h cells of the speed range regrouped per 5 km/h (`SpeedProfile.of_bins`).
- Time per band (rpm, speed, pedal, boost) and engine map, added up. A band or the map that does not cover every trip
  says so ("5 of 9 trips": boost is missing from listen-only trips).
- **Records**, one click from their trip: longest trip and drive, top speed (at its instant), lowest and highest
  consumption over 3 km or more (`RECORD_MIN_KM`), coldest engine at the start.
- **Week**: one row per weekday, one column per starting hour (at least 8 shown), disc area = km, in the browser's time
  zone; click = the longest trip of the cell.
- **Trips**: L/100 km against distance (square root scale), one disc per trip, darker the colder the engine at the
  start (`coolant_start`, first water temperature of the trip), bigger the longer; the all-trips average dashed;
  click = open the trip.
- Measurement ranges: min, p05, median, p95, max, time-weighted mean and standard deviation, shape of the distribution
  (from the same additive cells), number of trips that have
  the measurement, status of the current definitions. **Clicking a min or a max opens the trip at that instant** in
  Dashboard.
- **Percentiles from additive histograms**: each trip counts its time per fixed-width bin in the measurement's unit
  (`PERCENTILE_STEP`, `ValueBins`); the total adds the bins up and reads p05, median and p95 from their sum
  (`ValueBins.quantile`, precision: half a bin, bounded by the actual min and max). No measurement is reread.

## Computation and cache

- Each trip is summarised once per file version (`SumUpTrip`, key file + `stamp`); summaries are then
  added up without rereading measurements. The merged response is kept too, key = versions of every trip included +
  statuses: one more trip only recomputes its own summary, then the merge (~100 ms for 50 trips).
- Both are kept in memory and on disk, in `<sessions>/.cache/` (`infrastructure/tripcache/`), so a restart or a deployment
  recomputes nothing: an entry also carries a fingerprint of the code that computed it (`CodeFingerprint`, over the folders of `ANSWER_CODE`) and goes stale
  when that code changes. On the NAS the dashboard reads the sessions folder read-only: the reception service fills
  the cache (`PrepareAnswers`, every minute, in its own thread) and removes the entries of deleted trips. On the laptop the
  dashboard writes it itself.
- The whole response then goes through `ResponseCache` (gzip, ETag).
- Measurements read for these totals bypass the cache of the 4 open trips (the scan would evict them otherwise); they
  are taken from that cache if the trip was just opened.
- Engine map: the vertical scale is only known at the end. Each trip counts its time in fine bins (5 Nm, 2 %,
  0.05 bar), then grouped in whole packs (16 rows at most): a fine bin never straddles two rows. Axis: the quantity
  available in the most trips, torque first.
- Extreme instants **rounded to the millisecond, like those of `session_data`**: otherwise the tile would show the
  previous sample.
- The page redraws when the trip list changes (a trip arrives or ends).
- Until the reception service has prepared a new trip (a minute at most), the NAS dashboard computes it in memory on
  the first call.
