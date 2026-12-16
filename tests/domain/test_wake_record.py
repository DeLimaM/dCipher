"""Which version of a wake-up record is kept."""

import pytest

from dcipher.domain.board.status_block import StatusBlock
from dcipher.domain.board.wake_record import WakeRecord


def record(**fields):
    return WakeRecord(StatusBlock({"seq": 4, "boot": 40, "slept": "awake", **fields}))


def test_first_version_of_a_boot_is_dated_once():
    kept = record().dated("monday", None)
    assert kept.content.get("first_received") == kept.content.get("received") == "monday"
    complete = record(slept="bus_silent").dated("tuesday", kept)
    assert complete.content.get("first_received") == "monday" and complete.content.get("received") == "tuesday"


def test_only_a_record_that_says_more_replaces_the_kept_one():
    awake = record().dated("monday", None)
    complete = record(slept="bus_silent").dated("monday", None)
    assert not record().replaces(awake)  # the same one, sent again
    assert record(captures=1).replaces(awake)
    assert record(slept="bus_silent").replaces(awake)
    assert not record(captures=1).replaces(complete)  # an older version arriving late


@pytest.mark.parametrize("wakes", [None, "x", [1, {"seq": True, "boot": 1}, {"seq": 1}, {"seq": -1, "boot": 1}]])
def test_unreadable_records_left_out(wakes):
    assert WakeRecord.sent_in(StatusBlock({"wakes": wakes})) == []
