"""Real trips, from the archive the board sends to what the dashboard answers, against the expected figures.

The trips stay out of the repository: `tools/fetch_reference.sh` copies them from the NAS into REFERENCE_TRIPS. Without
them, these tests are skipped. `reference_trips.json` holds the figures; after a change meant to move them, rewrite it
with DCIPHER_UPDATE_REFERENCE=1 and read its diff.
"""

import json
import os
from pathlib import Path

import pytest
from test_nas_use_cases import Board, Nas

from dcipher.infrastructure.tripformat.trip_parser import TripParser

REFERENCE_TRIPS = Path(
    os.environ.get("DCIPHER_REFERENCE_TRIPS", Path.home() / ".cache" / "voiture-ecu" / "reference-trips")
)
EXPECTED = Path(__file__).with_name("reference_trips.json")
# What each one is there for: the ECU's injected quantity; the fuel counter alone; a request that went silent on the
# road; the four-request list, boost at 17 a second.
NAMES = ("ecu-quantity", "counter-only", "polling-paused", "short-poll-list")


def rounded(value):
    """Six significant digits: the last ones depend on the order of additions."""
    if isinstance(value, float):
        return float(f"{value:.6g}")
    if isinstance(value, dict):
        return {key: rounded(v) for key, v in value.items()}
    return [rounded(v) for v in value] if isinstance(value, list) else value


def figures(nas):
    """What a page shows of the only trip, without its dates."""
    (trip,) = nas.trips()
    path = f"/api/session/{trip['id']}"
    stats, data, events = nas.get(f"{path}/stats"), nas.get(f"{path}/data"), nas.get(f"{path}/events")
    kept = ("distance_km", "top_speed", "l100", "eco", "coolant_start", "kind", "samples", "events", "duration_s")
    return rounded(
        {
            "trip": {key: trip[key] for key in kept} | {"silenced": trip["silenced"], "incomplete": trip["incomplete"]},
            "kpis": stats["kpis"],
            "measures": {row["id"]: [row["min"], row["mean"], row["max"]] for row in stats["table"]},
            "points": {name: len(series["t"]) for name, series in sorted(data["signals"].items())},
            "events": events["counts"],
            "overall": nas.get("/api/overall")["totals"],
        }
    )


def layout(expected):
    """JSON with one line per figure: a diff reads measure by measure."""
    blocks = []
    for name, sections in sorted(expected.items()):
        for section, values in sorted(sections.items()):
            lines = ",\n".join(f"  {json.dumps(k)}: {json.dumps(v)}" for k, v in sorted(values.items()))
            blocks.append((name, f" {json.dumps(section)}: {{\n{lines}\n }}"))
    trips = {name: ",\n".join(text for owner, text in blocks if owner == name) for name in sorted(expected)}
    return "{\n" + ",\n".join(f"{json.dumps(name)}: {{\n{text}\n}}" for name, text in trips.items()) + "\n}\n"


@pytest.mark.reference
@pytest.mark.parametrize("name", NAMES)
def test_real_trip_gives_the_expected_figures(tmp_path, name):
    source = REFERENCE_TRIPS / f"{name}.bin"
    if not source.exists():
        pytest.skip(f"no {source}: tools/fetch_reference.sh")
    body = source.read_bytes()
    nas = Nas(tmp_path / "data")
    try:
        board = Board(nas)
        board.record(body)
        board.send()
        nas.settle()
        (published,) = nas.sessions.glob("*.bin")
        assert TripParser.parse(published.read_bytes()).frames == TripParser.parse(body).frames
        found = figures(nas)
    finally:
        nas.stop()
    expected = json.loads(EXPECTED.read_text(encoding="utf-8")) if EXPECTED.exists() else {}
    if os.environ.get("DCIPHER_UPDATE_REFERENCE"):
        EXPECTED.write_text(layout({**expected, name: found}), encoding="utf-8")
        return
    assert found == expected[name]
