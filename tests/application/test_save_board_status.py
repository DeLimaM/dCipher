"""Order of the writes when a status arrives, without any file."""

from functools import partial

import pytest

from dcipher.application.board import save_board_status
from dcipher.domain.board.status import StatusBlock

NOW = 1_800_000_000.0


class Memory:
    """Every port at once: notes what it is asked to keep, in order."""

    def __init__(self):
        self.calls = []
        self.last = None

    def port(self, name):
        return type("Port", (), {"save": self.noting(name), "add": self.noting(name), "read": lambda _: self.last})()

    def noting(self, name):
        def note(_, kept, *rest):
            self.calls.append(name)
            if name == "status":
                self.last = kept
            return 5 if name == "wakes" else None

        return note

    def action(self):
        ports = {name: self.port(name) for name in ("wakes", "boots", "memory")}
        return partial(save_board_status, **ports, last_status=self.port("status"))


def test_last_status_kept_after_everything_drawn_from_it():
    memory = Memory()
    action = memory.action()
    assert action(StatusBlock({"boot": 1, "heap": {}, "wakes": []}), NOW) == 5
    assert memory.calls == ["wakes", "boots", "memory", "status"]
    assert memory.last.content.values == {"boot": 1, "heap": {}, "received": "2027-01-15T08:00:00.000+00:00"}


@pytest.mark.parametrize(
    ("message", "calls"),
    [
        ({"boot": 1}, ["wakes", "status"]),  # same boot
        ({"boot": 2}, ["wakes", "boots", "status"]),
        ({"boot": 1, "heap": {"refused": 0}}, ["wakes", "memory", "status"]),
        ({}, ["wakes", "status"]),
    ],
)
def test_histories_only_get_what_concerns_them(message, calls):
    memory = Memory()
    action = memory.action()
    action(StatusBlock({"boot": 1}), NOW)
    memory.calls.clear()
    action(StatusBlock(message), NOW + 30)
    assert memory.calls == calls
