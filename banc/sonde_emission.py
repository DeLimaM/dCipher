#!/usr/bin/env python3
"""Sonde d'émission : nos requêtes atteignent-elles le bus, et qui répond ?

SocketCAN renvoie en local ce qu'on émet : voir 7E0 dans une capture ne prouve
pas que la trame est sortie. Cette sonde parle directement au pont en slcan,
émet deux requêtes OBD 01 00 (0x7DF puis 0x7E0) et lit après chacune les
indicateurs du firmware (commande F), que can0 ne remonte pas.

À lancer par moi, jamais par Claude, can0 démonté :

    sudo banc/pont.sh down
    logger/.venv/bin/python banc/sonde_emission.py --transmit-on-real-bus

Le pont est refermé à la fin dans tous les cas.
"""

from __future__ import annotations

import argparse
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import serial

from ecu_logger.whitelist import check_request, check_tx_id

REQUETES = ((0x7DF, bytes([0x01, 0x00])), (0x7E0, bytes([0x01, 0x00])))
PADDING = 0x55
FLAG_AVERTISSEMENT = 0x04
FLAG_DEBORDEMENT = 0x08
FLAG_PASSIF = 0x20
FLAG_ERREUR_BUS = 0x80
FLAGS_ERREUR = FLAG_AVERTISSEMENT | FLAG_PASSIF | FLAG_ERREUR_BUS
ATTENTE_REPONSE = 0.3
ATTENTE_COMMANDE = 0.1
TRAME = re.compile(r"^t([0-9A-F]{3})([0-8])([0-9A-F]*)$")
ETAT = re.compile(r"^F([0-9A-F]{2})$")


@dataclass
class Lecture:
    """Ce que le pont a renvoyé pendant une fenêtre d'écoute."""

    trames: list[tuple[int, str]] = field(default_factory=list)
    acceptes: int = 0
    refus: int = 0
    etats: list[int] = field(default_factory=list)
    reste: bytes = b""

    def absorber(self, donnees: bytes) -> None:
        tampon = self.reste + donnees
        self.refus += tampon.count(b"\a")
        morceaux = tampon.replace(b"\a", b"").split(b"\r")
        self.reste = morceaux.pop()
        for morceau in morceaux:
            jeton = morceau.decode("ascii", "replace")
            if jeton == "z":
                self.acceptes += 1
            elif etat := ETAT.match(jeton):
                self.etats.append(int(etat.group(1), 16))
            elif trame := TRAME.match(jeton):
                octets = int(trame.group(2)) * 2
                self.trames.append((int(trame.group(1), 16), trame.group(3)[:octets]))


@dataclass
class Resultat:
    tx_id: int
    acceptee: bool
    flags: int | None
    reponses: list[tuple[int, str]]
    trames_vues: int


def trame_requete(tx_id: int, service_pid: bytes) -> bytes:
    """Requête ISO-TP en trame unique, passée par la liste blanche du logger."""
    check_tx_id(tx_id)
    check_request(service_pid)
    donnees = bytes([len(service_pid)]) + service_pid
    donnees = donnees.ljust(8, bytes([PADDING]))
    return f"t{tx_id:03X}8{donnees.hex().upper()}\r".encode("ascii")


def ecouter(ser, duree: float) -> Lecture:
    lecture = Lecture()
    fin = time.monotonic() + duree
    while time.monotonic() < fin:
        lecture.absorber(ser.read(4096))
    return lecture


def ouvrir(ser, attente: float) -> None:
    ser.write(b"C\rS6\rO\r")
    if ecouter(ser, attente).refus:
        raise RuntimeError("the bridge refused to open in normal mode")
    ser.write(b"F\r")  # efface les indicateurs avant la première émission
    ecouter(ser, attente)


def sonder(
    ser,
    attente_reponse: float = ATTENTE_REPONSE,
    attente_commande: float = ATTENTE_COMMANDE,
) -> list[Resultat]:
    ouvrir(ser, attente_commande)
    resultats = []
    for tx_id, requete in REQUETES:
        ser.write(trame_requete(tx_id, requete))
        lecture = ecouter(ser, attente_reponse)
        ser.write(b"F\r")
        suite = ecouter(ser, attente_commande)
        trames = lecture.trames + suite.trames
        etats = lecture.etats + suite.etats
        resultats.append(
            Resultat(
                tx_id=tx_id,
                acceptee=lecture.acceptes > 0,
                flags=etats[-1] if etats else None,
                reponses=[t for t in trames if t[0] >= 0x700],
                trames_vues=len(trames),
            )
        )
    return resultats


def verdict(r: Resultat) -> str:
    if r.reponses:
        return "response received: the ECU talks on this address"
    if not r.acceptee:
        return "request refused by the bridge: nothing was sent"
    if r.flags is None:
        return "bridge state unreadable: no conclusion possible"
    if r.flags & FLAGS_ERREUR:
        return "bus error reported in this window, no response: transmission not confirmed"
    return "frame sent with no reported error, but nothing answers on this address"


def afficher(resultats: list[Resultat]) -> None:
    for r in resultats:
        flags = "unreadable" if r.flags is None else f"0x{r.flags:02X}"
        acceptee = "yes" if r.acceptee else "no"
        print(f"0x{r.tx_id:03X}: accepted={acceptee}  flags={flags}  frames seen={r.trames_vues}")
        for ident, donnees in r.reponses:
            print(f"    response 0x{ident:03X}: {donnees}")
        print(f"    → {verdict(r)}")


def can0_monte(racine: Path = Path("/sys/class/net")) -> bool:
    return (racine / "can0").exists()


def main(argv: list[str] | None = None) -> int:  # pragma: no cover - matériel
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("port", nargs="?", default="/dev/ttyACM0")
    parser.add_argument(
        "--transmit-on-real-bus",
        action="store_true",
        help="required: sends two OBD requests",
    )
    args = parser.parse_args(argv)
    if not args.transmit_on_real_bus:
        parser.error("--transmit-on-real-bus is required")
    if can0_monte():
        print("can0 is up: run « sudo banc/pont.sh down » first", file=sys.stderr)
        return 1

    with serial.Serial(args.port, 115200, timeout=0.05) as ser:
        try:
            afficher(sonder(ser))
        finally:
            ser.write(b"C\r")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
