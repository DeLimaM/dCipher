"""Validation du pont slcan sur la vraie carte, SANS voiture branchée (J0).

Parle slcan directement au port série (pas de slcand) et vérifie :
version, refus des vitesses ≠ 500 kbit/s, écoute seule qui refuse d'émettre,
auto-test TWAI (émission sans ACK + réception de ses propres trames, ce qui
valide GPIO15/16 et le transceiver), garde lecture seule, horodatage, rafale.

Condition (vérifiée le 07/11) : sans bus, il faut 120 Ω entre H et L, donc le cavalier
120R FERMÉ pendant ce test : 17/20 ouvert, tout passe fermé. Explication probable : la
ligne revient trop lentement au niveau récessif. À ROUVRIR avant la voiture.

Usage (venv du logger, pyserial) :
    logger/.venv/bin/python firmware/test/banc_autotest.py --sans-voiture /dev/ttyACM0
"""

from __future__ import annotations

import argparse
import sys
import time

import serial

OK, BELL = b"\r", b"\a"
FLAG_BUS_ERROR = 0x80
REQ_OK = "t7DF80201000000000000"  # 01 00 : PIDs supportés (autorisé)
REQ_FORBIDDEN = "t7DF80104000000000000"  # mode 04 : effacement des défauts (interdit)


class Bridge:
    def __init__(self, port: str) -> None:
        self.ser = serial.Serial(port, 115200, timeout=0.05)  # débit ignoré par l'USB natif

    def cmd(self, text: str, wait: float = 0.15) -> bytes:
        self.ser.reset_input_buffer()
        self.ser.write(text.encode() + b"\r")
        self.ser.flush()
        deadline = time.monotonic() + wait
        out = b""
        while time.monotonic() < deadline:
            out += self.ser.read(256)
        return out

    def close(self) -> None:
        self.cmd("C")
        self.ser.close()


def tokens(raw: bytes) -> list[bytes]:
    """Découpe en réponses : chaque ligne terminée par CR, ou un BELL isolé."""
    out, cur = [], b""
    for b in raw:
        c = bytes([b])
        if c == BELL:
            out.append(BELL)
        elif c == OK:
            out.append(cur + OK)
            cur = b""
        else:
            cur += c
    return out


def etat_f(reponse: bytes) -> int:
    """Indicateurs d'une réponse « Fxx\\r » ; -1 (tous les bits) si illisible."""
    try:
        return int(reponse[1:3], 16) if reponse.startswith(b"F") else -1
    except ValueError:
        return -1


def main() -> int:  # noqa: PLR0915 — scénario de test linéaire
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("port")
    p.add_argument("--sans-voiture", action="store_true", required=True, help="confirme qu'aucun bus n'est branché")
    args = p.parse_args()

    b = Bridge(args.port)
    results: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: object = "") -> None:
        results.append((name, ok, repr(detail)))
        print(f"[{'OK ' if ok else 'ÉCHEC'}] {name}  {detail!r}")

    try:
        b.cmd("C")
        r = b.cmd("V")
        check("version", r == b"V0100\r", r)
        r = b.cmd("N")
        check("numéro de série", r == b"NVECU\r", r)
        r = b.cmd("S5")
        check("250 kbit/s refusé", r == BELL, r)
        r = b.cmd("S6")
        check("500 kbit/s accepté", r == OK, r)

        r = b.cmd("L")
        check("ouverture écoute seule", r == OK, r)
        r = b.cmd(REQ_OK)
        check("écoute seule : émission refusée", r == BELL, r)
        r = b.cmd("C")
        check("fermeture", r == OK, r)

        # Sans bus, personne n'acquitte : le firmware doit réessayer puis renoncer.
        r = b.cmd("O")
        check("ouverture normale", r == OK, r)
        r = tokens(b.cmd(REQ_OK, wait=0.5))
        check("sans ACK : émission acceptée", b"z\r" in r, r)
        r = b.cmd("F")
        check("sans ACK : erreur de bus signalée", etat_f(r) & FLAG_BUS_ERROR != 0, r)
        time.sleep(0.3)
        r = b.cmd("F")
        check("sans ACK : réémission bornée, plus d'erreur nouvelle", etat_f(r) & FLAG_BUS_ERROR == 0, r)
        r = b.cmd("C")
        check("fermeture après échec", r == OK, r)

        r = b.cmd("Y")
        check("ouverture auto-test", r == OK, r)
        r = tokens(b.cmd(REQ_OK, wait=0.4))
        check("auto-test : émission acceptée", b"z\r" in r, r)
        check("auto-test : trame relue (GPIO15/16 + transceiver)", (REQ_OK + "\r").encode() in r, r)
        r = tokens(b.cmd(REQ_FORBIDDEN, wait=0.4))
        check("garde : mode 04 refusé et non émis", r == [BELL], r)
        r = tokens(b.cmd("t1238DEADBEEF00000000", wait=0.4))
        check("garde : ID hors diagnostic refusé", r == [BELL], r)

        b.cmd("Z1")
        r = tokens(b.cmd(REQ_OK, wait=0.4))
        echoed = [t for t in r if t.startswith(REQ_OK.encode())]
        check("horodatage : 4 chiffres hexa ajoutés", len(echoed) == 1 and len(echoed[0]) == len(REQ_OK) + 5, r)
        b.cmd("Z0")

        r = b.cmd("F")
        check("état F lisible", r.startswith(b"F") and r.endswith(b"\r"), r)

        n = 200
        b.ser.reset_input_buffer()
        b.ser.write(((REQ_OK + "\r") * n).encode())
        b.ser.flush()
        time.sleep(1.5)
        r = tokens(b.ser.read(1 << 16))
        accepted = r.count(b"z\r")
        refused = r.count(BELL)
        echoes = r.count((REQ_OK + "\r").encode())
        check(
            f"rafale de {n} d'un bloc : toutes acceptées et relues (contrôle de flux USB)",
            accepted == n and refused == 0 and echoes == n,
            {"acceptées": accepted, "refusées": refused, "relues": echoes},
        )
    finally:
        b.close()

    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} vérifications réussies")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
