import pytest

from dcipher.domain.signals.forbidden_request import ForbiddenRequest
from dcipher.domain.signals.whitelist import check_request, check_tx_id


@pytest.mark.parametrize(
    "payload",
    [
        b"\x01\x0c",
        b"\x01\x0c\x0d\x05\x0b\x10\x5e",
        b"\x03",
        b"\x09\x02",
        b"\x22\xf1\x90",
        b"\x22\xf1\x90\xf1\x87",
        b"\x19\x02\xff",
    ],
)
def test_allowed(payload):
    check_request(payload)


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (b"", "empty"),
        (b"\x01" + bytes(7), "bytes"),
        (b"\x04", "clear DTCs"),
        (b"\x2e\xf1\x90\x00", "WriteDataByIdentifier"),
        (b"\x31\x01\x02\x03", "RoutineControl"),
        (b"\x27\x01", "SecurityAccess"),
        (b"\x11\x01", "ECUReset"),
        (b"\x14\xff\xff\xff", "ClearDiagnosticInformation"),
        (b"\x34\x00", "RequestDownload"),
        (b"\x10\x03", "DiagnosticSessionControl"),
        (b"\x85\x02", "not allowed"),
        (b"\x01", "1 to 6 PIDs"),
        (b"\x03\x00", "no parameter"),
        (b"\x09", "InfoType"),
        (b"\x09\x02\x00", "InfoType"),
        (b"\x22\xf1", "2-byte"),
        (b"\x22\xf1\x90\x00", "2-byte"),
        (b"\x19", "sub-function"),
    ],
)
def test_forbidden(payload, message):
    with pytest.raises(ForbiddenRequest, match=message):
        check_request(payload)


@pytest.mark.parametrize("can_id", [0x7DF, 0x7E0, 0x7E7])
def test_tx_id_allowed(can_id):
    check_tx_id(can_id)


@pytest.mark.parametrize("can_id", [0x7E8, 0x7DE, 0x123, 0x18DB33F1])
def test_tx_id_forbidden(can_id):
    with pytest.raises(ForbiddenRequest):
        check_tx_id(can_id)
