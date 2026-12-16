import threading

from dcipher.infrastructure.definitions.definitions_parser import DefinitionsParser
from dcipher.logger.poller import Poller, PollStats
from dcipher.logger.sim import SimulatedEcu

DEFS = DefinitionsParser().parse("""
version: 1
ecu: {tx_id: 0x7E0, rx_id: 0x7E8}
poll: {min_interval: 0.1, timeout: 0.05}
signals:
  - {name: rpm, obd_pid: 0x0C, bytes: 2, formula: "(A*256+B)/4", period: 0.2}
  - {name: coolant, obd_pid: 0x05, bytes: 1, formula: "A-40", period: 1.0}
  - {name: absent, obd_pid: 0x0A, bytes: 1, formula: "A", period: 1.0}
  - {name: inj, uds_did: 0x2001, bytes: 2, formula: "A", period: 1.0}
  - {name: retired, obd_pid: 0x0D, bytes: 1, formula: "A", period: 1.0, poll: false}
""")


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class FakeStop(threading.Event):
    """stop.wait(x) advances the simulated clock instead of sleeping."""

    def __init__(self, clock):
        super().__init__()
        self.clock = clock

    def wait(self, timeout=None):
        self.clock.t += timeout or 0
        return self.is_set()


def sleeper(clock):
    def sleep(seconds):
        clock.t += seconds

    return sleep


def make(client, clock, events=None):
    on_event = events.append if events is not None else (lambda e: None)
    return Poller(DEFS, client, on_event=on_event, clock=clock, wall=clock, sleep=sleeper(clock))


class SimClient:
    def __init__(self, clock, answer=True):
        self.ecu = SimulatedEcu()
        self.clock = clock
        self.answer = answer
        self.sent = []
        self.times = []

    def request(self, payload, timeout):
        self.sent.append(payload)
        self.times.append(self.clock.t)
        self.clock.t += 0.01
        return self.ecu.respond(payload, self.clock.t) if self.answer else None


def test_identify_and_schedule():
    clock = FakeClock()
    events = []
    client = SimClient(clock)
    poller = make(client, clock, events)
    ident = poller.identify()
    assert client.sent[:6] == [b"\x09\x02", b"\x09\x04", b"\x09\x0a", b"\x01\x00", b"\x01\x20", b"\x01\x40"]
    assert client.sent[6:] == [bytes([0x22, 0xF1, d]) for d in range(0x80, 0xA0)]
    assert {0x0C, 0x05, 0x5E} <= poller.supported and 0x0A not in poller.supported
    assert (ident.vin, ident.calid, ident.ecu_name) == ("SIMULATEUR0000001", "SIMCAL0001", "ECM-SIMULATEUR")
    assert ident.uds[0xF187] == "SIM-0000000000" and ident.uds[0xF18C] == "SN0000000001"
    assert ident.uds[0xF186] == "01" and ident.uds[0xF190] == "SIMULATEUR0000001"
    assert ident.uds_refused[0xF180] == 0x31 and 0xF187 not in ident.uds_refused
    assert ident.uds_silent == [] and ident.uds_stopped is None
    assert poller.identity is ident
    assert [e.kind for e in events] == ["uds_scan"]
    # paced identification: at least min_interval between two requests
    gaps = [b - a for a, b in zip(client.times, client.times[1:], strict=False)]
    assert min(gaps) >= 0.1 - 1e-9
    first_poll = len(client.times)
    stats = poller.run(FakeStop(clock), duration=10.0)
    assert client.times[first_poll] - client.times[first_poll - 1] >= 0.1 - 1e-9  # paced transition
    assert [e.detail for e in events if e.kind == "unsupported_signal"] == ["absent (PID 0A)"]
    rpm, coolant, inj = (stats.per_signal[n] for n in ("rpm", "coolant", "inj"))
    assert "absent" not in stats.per_signal and "retired" not in stats.per_signal  # poll: false, never asked
    assert b"\x01\x0d" not in client.sent
    # 10 s: 5 + 1 + 1 = 7 req/s requested, below the ceiling of 10 req/s (0.1 s min)
    assert 48 <= rpm.requests <= 51 and 9 <= coolant.requests <= 11 and 9 <= inj.requests <= 11
    assert rpm.misses == 0
    assert 4.5 < stats.rate("rpm") <= 5.1
    assert stats.rate("absent") == 0.0


def test_no_answer_everything_polled_and_misses_counted():
    clock = FakeClock()
    events = []
    poller = make(SimClient(clock, answer=False), clock, events)
    ident = poller.identify()
    assert poller.supported is None and ident.supported_pids is None
    assert [e.kind for e in events] == ["no_answer"] * 4 + ["uds_scan"]
    assert ident.uds_silent == [0xF180, 0xF181, 0xF182]
    assert "silent in a row" in ident.uds_stopped
    stats = poller.run(FakeStop(clock), duration=2.0)
    assert set(stats.per_signal) == {"rpm", "coolant", "absent", "inj"}
    assert stats.per_signal["rpm"].misses == stats.per_signal["rpm"].requests > 0
    assert any(e.kind == "miss" for e in events)


def test_identify_stops_on_broken_chain():
    clock = FakeClock()

    class Partial(SimClient):
        def request(self, payload, timeout):
            if payload == b"\x01\x20":
                return None
            return super().request(payload, timeout)

    poller = make(Partial(clock), clock)
    poller.identify(uds=False)
    assert poller.supported is not None and max(poller.supported) <= 0x20


def test_stop_event_and_empty():
    clock = FakeClock()
    stop = FakeStop(clock)
    stop.set()
    poller = Poller(DEFS, SimClient(clock), clock=clock, wall=clock)
    assert poller.run(stop).per_signal["rpm"].requests == 0
    assert PollStats().rate("x") == 0.0


def test_min_interval_caps_request_rate():
    fast = DefinitionsParser().parse("""
version: 1
ecu: {tx_id: 0x7E0, rx_id: 0x7E8}
poll: {min_interval: 0.1, timeout: 0.05}
signals:
  - {name: a, obd_pid: 0x0C, bytes: 2, formula: A, period: 0.05}
  - {name: b, obd_pid: 0x0D, bytes: 1, formula: A, period: 0.05}
""")
    clock = FakeClock()
    stats = Poller(fast, SimClient(clock), clock=clock, wall=clock).run(FakeStop(clock), duration=10.0)
    total = sum(s.requests for s in stats.per_signal.values())
    assert 90 <= total <= 101  # capped at 10 req/s despite 40 req/s requested
    assert abs(stats.per_signal["a"].requests - stats.per_signal["b"].requests) <= 1


def test_uds_not_supported_stops_scan():
    clock = FakeClock()

    class NoUds(SimClient):
        def request(self, payload, timeout):
            if payload[0] == 0x22:
                self.sent.append(payload)
                return b"\x7f\x22\x11"
            return super().request(payload, timeout)

    client = NoUds(clock)
    ident = make(client, clock).identify()
    assert [p for p in client.sent if p[0] == 0x22] == [b"\x22\xf1\x80"]
    assert ident.uds_refused == {0xF180: 0x11} and "not supported" in ident.uds_stopped


def test_uds_silence_resets_and_foreign_reply_ignored():
    clock = FakeClock()

    class Flaky(SimClient):
        def request(self, payload, timeout):
            if payload == b"\x22\xf1\x80":
                return None
            if payload == b"\x22\xf1\x81":
                return b"\x62\xf1\x99\x00"  # unexpected identifier: ignored
            return super().request(payload, timeout)

    ident = make(Flaky(clock), clock).identify()
    assert ident.uds_silent == [0xF180] and ident.uds_stopped is None
    assert 0xF181 not in ident.uds and 0xF181 not in ident.uds_refused
    assert 0xF187 in ident.uds


def test_identify_without_uds():
    clock = FakeClock()
    client = SimClient(clock)
    make(client, clock).identify(uds=False)
    assert not any(p[0] == 0x22 for p in client.sent)


class ClientScripte:
    """Answers according to the requested service; counts requests per payload."""

    def __init__(self, clock, reponses):
        self.clock = clock
        self.reponses = reponses
        self.sent = []

    def request(self, payload, timeout):
        self.sent.append(payload)
        self.clock.t += 0.01
        return self.reponses(payload)


def lancer(reponses, duree=20.0):
    clock = FakeClock()
    events = []
    client = ClientScripte(clock, reponses)
    poller = make(client, clock, events)
    poller.supported = {0x0C, 0x05, 0x0A}
    stats = poller.run(FakeStop(clock), duree)
    return client, stats, events


def test_identifiant_hors_plage_abandonne_apres_trois_refus():
    def reponses(payload):
        return bytes([0x7F, 0x22, 0x31]) if payload[0] == 0x22 else bytes([0x41, payload[1], 0, 0])

    client, stats, events = lancer(reponses)
    assert client.sent.count(bytes([0x22, 0x20, 0x01])) == 3
    inj = stats.per_signal["inj"]
    assert (inj.requests, inj.answers, inj.refused, inj.misses) == (3, 0, 3, 0)
    assert [e.detail for e in events if e.kind == "signal_dropped"] == ["inj"]
    assert [e.detail for e in events if e.kind == "refused"] == ["inj nrc=0x31"] * 3
    assert stats.per_signal["rpm"].answers > 0


def test_autre_refus_compte_mais_ne_retire_pas_le_signal():
    client, stats, events = lancer(lambda payload: bytes([0x7F, payload[0], 0x11]))
    assert client.sent.count(bytes([0x22, 0x20, 0x01])) > 3
    assert stats.per_signal["inj"].misses == 0
    assert stats.per_signal["inj"].refused == stats.per_signal["inj"].requests
    assert not [e for e in events if e.kind == "signal_dropped"]


def test_refus_sans_code_ne_plante_pas():
    _, stats, events = lancer(lambda payload: bytes([0x7F]), duree=2.0)
    assert stats.per_signal["rpm"].refused > 0
    assert "rpm nrc=0x00" in [e.detail for e in events if e.kind == "refused"]


def test_tous_les_signaux_abandonnes_termine_la_boucle():
    client, _, events = lancer(lambda payload: bytes([0x7F, payload[0], 0x31]), duree=1000.0)
    assert len(client.sent) == 3 * 4
    assert len([e for e in events if e.kind == "signal_dropped"]) == 4
