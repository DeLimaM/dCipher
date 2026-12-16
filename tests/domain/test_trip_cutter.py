"""Trip cutting: the only rule, applied on the NAS."""

from dcipher.domain.trip.cut import Cut
from dcipher.domain.trip.trip_cutter import CUT_AFTER_S, TripCutter

RPM = 0x186


def regime(tr_min):
    return (tr_min * 8).to_bytes(2, "big") + bytes(6)


def test_debut_au_premier_regime():
    c = TripCutter()
    assert c.feed(1.0, 0x354, b"\x00\x00") == []
    assert c.feed(2.0, RPM, regime(0)) == []
    assert c.feed(3.0, RPM, regime(299)) == []
    assert c.feed(4.0, RPM, regime(800)) == [Cut(True, 4.0)]
    assert c.feed(4.1, RPM, regime(800)) == []


def test_trame_de_regime_trop_courte_ignoree():
    c = TripCutter()
    assert c.feed(1.0, RPM, b"\xff") == [] and not c.in_trip


def test_start_stop_ne_coupe_pas():
    c = TripCutter()
    c.feed(0.0, RPM, regime(800))
    assert c.feed(CUT_AFTER_S - 0.1, RPM, regime(0)) == []
    assert c.feed(CUT_AFTER_S - 0.05, RPM, regime(800)) == [] and c.in_trip


def test_moteur_coupe_assez_longtemps():
    c = TripCutter()
    c.feed(10.0, RPM, regime(800))
    assert c.feed(10.0 + CUT_AFTER_S, RPM, regime(0)) == [Cut(False, 10.0)]
    assert not c.in_trip


def test_donnees_manquantes_puis_redemarrage_deux_trajets():
    c = TripCutter()
    c.feed(10.0, RPM, regime(800))
    assert c.feed(500.0, RPM, regime(800)) == [Cut(False, 10.0), Cut(True, 500.0)]


def test_temps_qui_recule_ne_se_recolle_pas():
    c = TripCutter()
    c.feed(100.0, RPM, regime(800))
    assert c.feed(50.0, RPM, regime(800)) == [Cut(False, 100.0), Cut(True, 50.0)]


def test_arret_force():
    c = TripCutter()
    assert c.stop() is None
    c.feed(7.0, RPM, regime(800))
    assert c.stop() == Cut(False, 7.0) and c.stop() is None
