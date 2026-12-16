"""Lines of the wake-up journal that were there before."""

import json

from dcipher.domain.board.status_block import StatusBlock
from dcipher.domain.board.wake_record import WakeRecord
from dcipher.infrastructure.board.wake_journal import WakeJournal


def test_a_kept_line_only_needs_its_boot_to_survive(tmp_path):
    path = tmp_path / "wakes.jsonl"
    path.write_text('{"boot": 8}\n{"boot": 9, "slept": "forced"}\n{"seq": 3}\n')
    journal = WakeJournal(path)
    assert journal.save([WakeRecord(StatusBlock({"seq": 4, "boot": 10}))], "monday") == 4
    assert [json.loads(line)["boot"] for line in path.read_text().splitlines()] == [8, 9, 10]
