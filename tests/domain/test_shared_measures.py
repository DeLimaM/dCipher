"""The values of the measures on the examples that the page is held to as well (tests/js/measures.test.mjs): a figure of
the Stats page is that of a track."""

import json
from pathlib import Path

import pytest

from dcipher.domain.analysis.measure_catalog import MEASURES
from dcipher.domain.analysis.measures import Measure, MeasureSource
from dcipher.domain.analysis.series import TripSeries
from dcipher.domain.analysis.statistics import ValueStats

EXAMPLES = json.loads((Path(__file__).parents[1] / "shared" / "measures.json").read_text(encoding="utf-8"))


def measure_of(form):
    """The measure that the browser receives as `form`."""
    sources = tuple(
        MeasureSource(
            source["s"],
            factor=source.get("k", 1.0),
            offset=source.get("b", 0.0),
            valid=tuple(source["valid"]) if "valid" in source else None,
            skip=tuple(source.get("skip", ())),
            rest=source.get("rest"),
        )
        for source in form["sources"]
    )
    measure = Measure("shown", "Shown", "neutral", "", 1, "Engine", sources, cap=form.get("cap"))
    sent = measure.to_json()
    assert {key: sent[key] for key in form} == json.loads(json.dumps(form), object_hook=_with_tuples)
    return measure


def _with_tuples(form):
    return {key: tuple(value) if key in ("valid", "skip") else value for key, value in form.items()}


@pytest.mark.parametrize("example", EXAMPLES, ids=lambda example: example["title"])
def test_a_measure_has_the_same_values_on_the_server_and_in_the_page(example):
    measure = measure_of(example["measure"])
    samples = {name: (signal["t"], signal["v"]) for name, signal in example["signals"].items()}
    series = TripSeries(samples, frozenset(example["on_change"]))
    for t, value in example["at"]:
        assert series.measure_column(measure, t, 1) == [value], f"at {t} s"
    source = series.source_of(measure)
    for span in example["over"]:
        found = None
        if source is not None:
            cap = series.cap(source.signal)
            found = ValueStats.over(*series.counted(measure, source), span["from"], span["to"], cap)
        if span["min"] is None:
            assert found is None, span
            continue
        scaled = vars(found.scaled(measure, source))
        named = {**scaled, "min_t": scaled["min_ts"], "max_t": scaled["max_ts"]}
        expected = {key: value for key, value in span.items() if key not in ("from", "to")}
        assert {key: named[key] for key in expected} == expected


def test_the_page_and_the_server_take_the_same_source():
    """The page takes the first source received, the server the first one with a usable value: the same, as long as no
    source to choose from has values to leave aside."""
    for measure in MEASURES:
        if len(measure.sources) > 1:
            assert all(source.valid is None and not source.skip for source in measure.sources), measure.id
