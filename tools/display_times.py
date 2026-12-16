"""Time to display every dashboard page, in real browsers, on the screens it is made for.

Usage: python tools/display_times.py <dashboard address> [trip id ...]
Needs `playwright` with its `webkit` and `firefox` builds, and Google Chrome. Each figure is in milliseconds, from the
address opened or the click to the second frame after the page is complete. `slow`: the same with a 4G-like network and
a processor four times slower (Chrome only).
"""

from __future__ import annotations

import argparse
import json
import urllib.request

from playwright.sync_api import Page, Playwright, sync_playwright

SCREENS = {
    "1920x1080 chrome": ("chrome", {"viewport": {"width": 1920, "height": 1080}}),
    "2560x1440 chrome": ("chrome", {"viewport": {"width": 2560, "height": 1440}}),
    "2560x1440 firefox": ("firefox", {"viewport": {"width": 2560, "height": 1440}}),
    "iPhone 15": ("webkit", "iPhone 15"),
    "iPhone XR": ("webkit", "iPhone XR"),
    "iPhone XR slow": ("chrome-slow", "iPhone XR"),
}
PAGES = ("dash", "meas", "stats", "diag")
# Resolves once the page is complete and two frames are painted, with the time since `start`.
SETTLED = """(start) => new Promise((resolve) => {
  const done = () => {
    const view = document.getElementById("view");
    if (!view) return false;
    const busy = view.classList.contains("waiting") || !view.childElementCount
      || view.querySelector(":scope > .loading");
    return document.body.dataset.ready && !busy;
  };
  const look = () => (done()
    ? requestAnimationFrame(() => requestAnimationFrame(() => resolve(Math.round(performance.now() - start))))
    : setTimeout(look, 5));
  look();
})"""


def after(page: Page, action: str) -> int:
    """Runs `action` in the page and times the display that follows."""
    script = f"async () => {{ const start = performance.now(); {action}; return await ({SETTLED})(start); }}"
    return int(page.evaluate(script))


def measure(page: Page, address: str, trip: str) -> dict[str, int]:
    """Every display of one trip: pages opened by their address, then reached by a click."""
    times = {}
    for name in PAGES:
        page.goto("about:blank")
        page.goto(f"{address}/#s={trip}&page={name}", wait_until="commit")
        times[f"open {name}"] = int(page.evaluate(SETTLED, 0))
    page.goto("about:blank")
    page.goto(f"{address}/#s={trip}&page=dash", wait_until="commit")
    page.evaluate(SETTLED, 0)
    page.wait_for_timeout(1500)  # neighbours loaded in the background
    for name in ("meas", "stats", "diag"):
        times[f"to {name}"] = after(page, f'goPage("{name}")')
    # A third of the trip, a new range each time: an answer already computed would time nothing.
    start = "S.duration / 3 + Math.random() * 60"
    times["selection 1/3"] = after(
        page, f'const a = {start}; S.sel = [a, a + S.duration / 3]; S.page = "stats"; render()'
    )
    times["all trips"] = after(page, 'goScope("all")')
    times["back to trip"] = after(page, 'goScope("trip")')
    if page.evaluate("Boolean(neighbours().older)"):
        times["older trip"] = after(page, "S.page = 'dash'; await openSession(neighbours().older.id)")
    return times


def run(play: Playwright, address: str, trips: list[str]) -> None:
    """Prints one table per trip."""
    columns: dict[str, dict[str, dict[str, int]]] = {trip: {} for trip in trips}
    for screen, (engine, options) in SCREENS.items():
        if engine.startswith("chrome"):
            browser = play.chromium.launch(channel="chrome")
        else:
            browser = getattr(play, engine).launch()
        context = browser.new_context(**(play.devices[options] if isinstance(options, str) else options))
        page = context.new_page()
        if engine == "chrome-slow":
            devtools = context.new_cdp_session(page)
            devtools.send("Emulation.setCPUThrottlingRate", {"rate": 4})
            network = {"offline": False, "latency": 50, "downloadThroughput": 2_500_000, "uploadThroughput": 1_000_000}
            devtools.send("Network.emulateNetworkConditions", network)
        for trip in trips:
            columns[trip][screen] = measure(page, address, trip)
        browser.close()
    for trip, by_screen in columns.items():
        print(f"\n{trip:16}" + "".join(f"{screen:>19}" for screen in by_screen))
        for row in next(iter(by_screen.values())):
            print(f"{row:16}" + "".join(f"{times.get(row, 0):>19}" for times in by_screen.values()))


def main() -> None:
    """Command line."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("address", help="e.g. http://127.0.0.1:8765")
    parser.add_argument("trips", nargs="*", help="trip ids; none: the longest and a median one")
    args = parser.parse_args()
    trips = args.trips
    if not trips:
        with urllib.request.urlopen(f"{args.address}/api/sessions") as answer:
            known = [s for s in json.load(answer)["sessions"] if s["kind"] == "trip"]
        known.sort(key=lambda s: s["samples"])
        trips = [known[-1]["id"], known[len(known) // 2]["id"]]
    with sync_playwright() as play:
        run(play, args.address, trips)


if __name__ == "__main__":
    main()
