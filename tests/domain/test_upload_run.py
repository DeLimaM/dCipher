"""How the last upload went, from the statuses of the board."""

from datetime import UTC, datetime

from dcipher.domain.board.board_status import BoardStatus
from dcipher.domain.board.status_block import StatusBlock
from dcipher.domain.board.upload_run import UploadRun

T0 = 1_790_000_000


def status(at, unsent, done=None, boot=1, **fields):
    """A status received `at` seconds after T0; uploading if `done` is given."""
    content = {"received": datetime.fromtimestamp(T0 + at, UTC).isoformat(), "boot": boot, "ssid": "box", **fields}
    if done is not None:
        content |= {"state": "uploading", "upload_done": done}
    if unsent is not None:
        content["archive"] = {"unsent": unsent}
    return BoardStatus(StatusBlock(content))


def run(started, ended, sent, left):
    return UploadRun(T0 + started, T0 + ended, sent, left, "box")


def test_no_upload():
    assert UploadRun.latest([]) is None
    assert UploadRun.latest([status(0, 0), status(30, 0)]) is None


def test_finished_upload_ends_with_the_status_after_it():
    statuses = [status(0, 100), status(1, 100, 0), status(31, 40, 60), status(45, 0)]
    assert UploadRun.latest(statuses) == run(1, 45, 100, 0)


def test_upload_cut_before_its_end():
    cut = [status(0, 100, 0), status(30, 70, 30)]
    assert UploadRun.latest(cut) == run(0, 30, 30, 70)
    next_boot = status(60, 0, boot=2)
    assert UploadRun.latest([*cut, next_boot]) == run(0, 30, 30, 70)


def test_first_status_seen_after_the_start():
    assert UploadRun.latest([status(0, 90, 10), status(30, 0)]) == run(0, 30, 100, 0)


def test_only_the_last_upload_counts():
    statuses = [status(0, 100, 0, boot=1), status(30, 60, 40, boot=1), status(60, 60, 0, boot=2), status(90, 0, boot=2)]
    assert UploadRun.latest(statuses) == run(60, 90, 60, 0)


def test_a_retry_is_the_same_upload_but_a_later_stop_is_another():
    retried = [status(0, 100, 0), status(30, 80), status(60, 80, 0), status(90, 0)]
    assert UploadRun.latest(retried) == run(0, 90, 100, 0)
    later = [status(0, 100, 0), status(30, 80, 20), status(3000, 500, 0), status(3030, 0)]
    assert UploadRun.latest(later) == run(3000, 3030, 500, 0)


def test_recording_again_does_not_change_how_the_upload_ended():
    assert UploadRun.latest([status(0, 100, 0), status(30, 70, 30), status(60, 75)]) == run(0, 30, 30, 70)


def test_unreadable_statuses_are_left_out():
    undated = status(0, 100, 0, received="?")
    assert UploadRun.latest([undated, status(0, None, 0)]) is None
    assert UploadRun.latest([undated, status(30, 50, 50), status(60, None)]) == run(30, 30, 50, 50)
