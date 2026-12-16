from dcipher.domain.signals.identification import UDS_ID_NAMES, UDS_ID_RANGE, Identification


def test_names_cover_range():
    assert set(UDS_ID_NAMES) == set(UDS_ID_RANGE)
    assert UDS_ID_NAMES[0xF190] == "VIN"


def test_render():
    assert Identification.render(b"8200123456  \x00\x00") == "8200123456"
    assert Identification.render(b"\xff\xffABC") == "ABC"
    assert Identification.render(b"VF1ABCDEFGH12345U") == "VF1ABCDEFGH12345U"  # final "U" kept
    assert Identification.render(b"\x01") == "01"
    assert Identification.render(b"AB\x01") == "414201"
    assert Identification.render(b"") == "(empty)"
    assert Identification.render(b"\x00\x00") == "0000"


def test_report_full():
    ident = Identification(
        vin="VF1TEST",
        calid="CAL1",
        ecu_name="ECM",
        supported_pids={0x0C, 0x05},
        uds={0xF187: "8200", 0xF18A: "BOSCH"},
        uds_refused={0xF180: 0x31, 0xF181: 0x31, 0xF18C: 0x33, 0xF199: 0x99},
        uds_silent=[0xF19E],
        uds_stopped="raison",
    )
    text = ident.report()
    assert "VIN (09 02)            : VF1TEST" in text
    assert "2 — 05 0C" in text
    assert "F187 VehicleManufacturerSparePartNumber" in text and "BOSCH" in text
    assert "refused NRC 31 (identifier out of range): F180 F181" in text
    assert "NRC 33 (security access required): F18C" in text
    assert "NRC 99 (refused): F199" in text
    assert "no response: F19E" in text and "scan stopped: raison" in text
    assert ident.summary() == "read=F187,F18A refused=F180:31,F181:31,F18C:33,F199:99 silent=F19E stopped=raison"


def test_report_empty():
    ident = Identification()
    text = ident.report()
    assert text.count("no response") == 4
    assert ident.summary() == "read=- refused=- silent=-"
