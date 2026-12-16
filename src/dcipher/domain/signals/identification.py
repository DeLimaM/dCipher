"""ECU identification: OBD mode 09 and UDS 0x22 F180–F19F.

Identifier names: ISO 14229-1 annex C, taken from udsoncan
(`udsoncan/common/dids.py`).
"""

from dataclasses import dataclass, field

UDS_ID_RANGE = range(0xF180, 0xF1A0)

UDS_ID_NAMES: dict[int, str] = {
    0xF180: "BootSoftwareIdentification",
    0xF181: "ApplicationSoftwareIdentification",
    0xF182: "ApplicationDataIdentification",
    0xF183: "BootSoftwareFingerprint",
    0xF184: "ApplicationSoftwareFingerprint",
    0xF185: "ApplicationDataFingerprint",
    0xF186: "ActiveDiagnosticSession",
    0xF187: "VehicleManufacturerSparePartNumber",
    0xF188: "VehicleManufacturerECUSoftwareNumber",
    0xF189: "VehicleManufacturerECUSoftwareVersionNumber",
    0xF18A: "SystemSupplierIdentifier",
    0xF18B: "ECUManufacturingDate",
    0xF18C: "ECUSerialNumber",
    0xF18D: "SupportedFunctionalUnits",
    0xF18E: "VehicleManufacturerKitAssemblyPartNumber",
    0xF18F: "ISOSAEReservedStandardized",
    0xF190: "VIN",
    0xF191: "VehicleManufacturerECUHardwareNumber",
    0xF192: "SystemSupplierECUHardwareNumber",
    0xF193: "SystemSupplierECUHardwareVersionNumber",
    0xF194: "SystemSupplierECUSoftwareNumber",
    0xF195: "SystemSupplierECUSoftwareVersionNumber",
    0xF196: "ExhaustRegulationOrTypeApprovalNumber",
    0xF197: "SystemNameOrEngineType",
    0xF198: "RepairShopCodeOrTesterSerialNumber",
    0xF199: "ProgrammingDate",
    0xF19A: "CalibrationRepairShopCodeOrCalibrationEquipmentSerialNumber",
    0xF19B: "CalibrationDate",
    0xF19C: "CalibrationEquipmentSoftwareNumber",
    0xF19D: "ECUInstallationDate",
    0xF19E: "ODXFile",
    0xF19F: "Entity",
}

# Mode 09 infotypes read at identification → event type
OBD_TEXT_INFOTYPES: dict[int, str] = {0x02: "vin", 0x04: "calid", 0x0A: "ecu_name"}

NRC_NAMES: dict[int, str] = {
    0x11: "service not supported",
    0x12: "sub-function not supported",
    0x13: "incorrect length or format",
    0x22: "conditions not met",
    0x31: "identifier out of range",
    0x33: "security access required",
    0x7E: "sub-function not supported in this session",
    0x7F: "service not supported in this session",
}

# Padding of identification text fields. Not 0x55: that is "U", which
# can end a VIN or a part number.
PADDING = b"\x00\x20\xff"


@dataclass
class Identification:
    """What the calculator says about itself: VIN, calibration, name, supported PIDs."""

    vin: str | None = None
    calid: str | None = None
    ecu_name: str | None = None
    supported_pids: set[int] | None = None
    uds: dict[int, str] = field(default_factory=dict)
    uds_refused: dict[int, int] = field(default_factory=dict)
    uds_silent: list[int] = field(default_factory=list)
    uds_stopped: str | None = None

    def summary(self) -> str:
        """One-line summary for the `event` table."""
        ok = ",".join(f"{d:04X}" for d in self.uds)
        refused = ",".join(f"{d:04X}:{n:02X}" for d, n in self.uds_refused.items())
        silent = ",".join(f"{d:04X}" for d in self.uds_silent)
        stop = f" stopped={self.uds_stopped}" if self.uds_stopped else ""
        return f"read={ok or '-'} refused={refused or '-'} silent={silent or '-'}{stop}"

    def report(self) -> str:
        """Readable identification sheet."""
        lines = ["== Identification =="]
        lines.append(f"VIN (09 02)            : {self.vin or 'no response'}")
        lines.append(f"Calibration (09 04)    : {self.calid or 'no response'}")
        lines.append(f"ECU name (09 0A)       : {self.ecu_name or 'no response'}")
        if self.supported_pids is None:
            lines.append("Supported PIDs (01)    : no response")
        else:
            pids = " ".join(f"{p:02X}" for p in sorted(self.supported_pids))
            lines.append(f"Supported PIDs (01)    : {len(self.supported_pids)} — {pids}")
        lines.append("UDS 0x22 F180–F19F     :")
        for did, value in self.uds.items():
            lines.append(f"  {did:04X} {UDS_ID_NAMES.get(did, '?'):<45} {value}")
        if self.uds_refused:
            by_nrc: dict[int, list[int]] = {}
            for did, nrc in self.uds_refused.items():
                by_nrc.setdefault(nrc, []).append(did)
            for nrc, dids in by_nrc.items():
                label = NRC_NAMES.get(nrc, "refused")
                lines.append(f"  refused NRC {nrc:02X} ({label}): {' '.join(f'{d:04X}' for d in dids)}")
        if self.uds_silent:
            lines.append(f"  no response: {' '.join(f'{d:04X}' for d in self.uds_silent)}")
        if self.uds_stopped:
            lines.append(f"  scan stopped: {self.uds_stopped}")
        return "\n".join(lines)

    @staticmethod
    def render(data: bytes) -> str:
        """ASCII text if printable once the padding is removed, hexadecimal otherwise."""
        core = data.strip(PADDING)
        if core and all(0x20 <= byte < 0x7F for byte in core):
            return core.decode("ascii")
        return data.hex().upper() or "(empty)"
