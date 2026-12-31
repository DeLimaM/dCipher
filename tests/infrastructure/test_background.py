"""When the trips are made, with the clock in hand and nothing real behind."""

import logging
import threading
from types import SimpleNamespace

import pytest

from dcipher.infrastructure.background import RETRY_S, SILENCE_S, BackgroundTrips

CARD = "0a0b0c0d"


class Bench:
    """The work asked for, noted in `done`; `failing` holds what must fail."""

    def __init__(self, cards=(), stale=()):
        self.now, self.done, self.failing, self.stale = 1000.0, [], set(), list(stale)
        archive = SimpleNamespace(run=lambda card: self._do(f"cut {card}"))
        library = SimpleNamespace(to_make=lambda: list(self.stale), recording=lambda trip_id: trip_id)
        self.trips = BackgroundTrips(
            list(cards),
            archive,
            library,
            SimpleNamespace(make=self._make),
            lambda: self._do("overview"),
            lambda: self.now,
        )

    def _do(self, name):
        self.done.append(name)
        if name in self.failing:
            raise OSError("disk full")

    def _make(self, trip_id, recording):
        self._do(f"make {recording}")
        self.stale.remove(trip_id)

    def work(self):
        """Everything there is to do at this instant."""
        self.done.clear()
        while self.trips.work():
            pass
        return self.done


def test_at_the_start_every_card_then_the_old_trips_then_the_overview():
    bench = Bench(cards=["1", "2"], stale=["b", "a"])
    assert bench.work() == ["cut 1", "cut 2", "make b", "make a", "overview"]
    assert bench.work() == ["overview"]


def test_a_card_is_cut_once_the_board_is_silent():
    bench = Bench()
    bench.trips.expect(CARD)
    bench.now += SILENCE_S - 1
    assert bench.work() == ["overview"]
    bench.trips.expect(CARD)  # it goes on: the silence starts again
    bench.now += 1
    assert bench.work() == ["overview"]
    bench.now += SILENCE_S - 1
    assert bench.work() == [f"cut {CARD}", "overview"] and bench.work() == ["overview"]


def test_the_end_of_the_upload_is_the_end_of_the_wait():
    bench = Bench()
    bench.trips.upload_over()
    assert bench.work() == ["overview"]
    bench.trips.expect(CARD)
    bench.trips.upload_over()
    assert bench.work() == [f"cut {CARD}", "overview"]


def test_what_failed_is_tried_again_later_without_holding_up_the_rest(caplog):
    bench = Bench(cards=[CARD], stale=["b", "a"])
    bench.failing = {f"cut {CARD}", "make b"}
    assert bench.work() == [f"cut {CARD}", "make b", "make a", "overview"]
    assert f"trips of card {CARD} not made" in caplog.text and "trip b not made" in caplog.text
    bench.now += RETRY_S - 1
    assert bench.work() == ["overview"]
    bench.now += 1
    bench.failing = {"make b"}
    assert bench.work() == [f"cut {CARD}", "make b", "overview"]
    bench.now += RETRY_S
    bench.failing = set()
    assert bench.work() == ["make b", "overview"] and bench.work() == ["overview"]


def test_a_card_that_sends_more_after_a_failure_waits_for_its_silence():
    bench = Bench()
    bench.trips.expect(CARD)
    bench.trips.upload_over()
    bench.failing = {f"cut {CARD}"}
    failing, bench._do = bench._do, lambda name: (bench.trips.expect(CARD), failing(name))
    bench.trips.work()  # a chunk arrives during the cutting that fails
    bench._do = failing
    bench.failing = set()
    bench.now += SILENCE_S
    assert bench.work() == [f"cut {CARD}", "overview"]


@pytest.mark.parametrize("asked", ["expect", "upload_over"])
def test_the_thread_wakes_up_for_new_work_and_stops_when_asked(asked, caplog):
    caplog.set_level(logging.CRITICAL)
    bench, over = Bench(), threading.Event()
    bench._do = lambda name: over.set() if name.startswith("cut") else None
    bench.trips.start()
    try:
        bench.trips.expect(CARD)
        if asked == "expect":
            bench.now += SILENCE_S
            bench.trips.expect("ffffffff")  # wakes the thread: the first card is due
        else:
            bench.trips.upload_over()
        assert over.wait(5)
    finally:
        bench.trips.stop()
    assert not bench.trips._thread.is_alive()
