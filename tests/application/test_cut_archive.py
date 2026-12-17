"""Cutting the archive into trips when the storage fails, without any file."""

import pytest

from dcipher.application.ports.storage_error import StorageError
from dcipher.application.ports.written_piece import WrittenPiece
from dcipher.application.reception.cut_archive import RETRY_SECONDS, CutArchive
from dcipher.domain.dating.arrival import Arrival

CARD = "0badcafe"
NOW = 1_800_000_000.0
PIECE = WrittenPiece("0000000001", 0, b"")


class Cutter:
    """Notes its calls; `failures` are raised in turn by `received` and `resume`."""

    def __init__(self, calls, failures):
        self.calls, self.failures = calls, failures

    def _called(self, name):
        self.calls.append(name)
        if self.failures:
            raise self.failures.pop(0)

    def received(self, piece, arrival):
        self._called("received")

    def resume(self):
        self._called("resume")

    def settle(self, now):
        self.calls.append("settle")

    def close(self):
        self.calls.append("close")

    def session_ids(self):
        return {"20270115T080000Z"}


@pytest.fixture
def calls():
    return []


@pytest.mark.parametrize("failure", [StorageError("disk I/O error"), OSError("disk full"), MemoryError()])
def test_a_failing_card_waits_then_starts_again_from_the_archive(calls, failure):
    action = CutArchive(lambda card: Cutter(calls, [failure] if not calls else []))
    with pytest.raises(type(failure)):
        action.execute(CARD, [PIECE], Arrival(1, 0, NOW))
    action.settle(NOW + RETRY_SECONDS - 1)  # too early: its state is unknown, nothing is asked of it
    assert calls == ["received"]
    action.settle(NOW + RETRY_SECONDS)
    assert calls == ["received", "close", "resume", "settle"]
    action.settle(NOW + RETRY_SECONDS + 10)
    assert calls[4:] == ["settle"] and action.open_trips() == {"20270115T080000Z"}


def test_a_card_whose_cutter_cannot_be_opened_is_tried_again(calls):
    def open_cutter(card):
        calls.append("open")
        if len(calls) == 1:
            raise StorageError("disk I/O error")
        return Cutter(calls, [])

    action = CutArchive(open_cutter)
    with pytest.raises(StorageError):
        action.execute(CARD, [PIECE], Arrival(1, 0, NOW))
    action.settle(NOW + RETRY_SECONDS)
    assert calls == ["open", "open", "resume", "settle"]
