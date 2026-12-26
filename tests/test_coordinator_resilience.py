"""Connection handling in the coordinator.

Written from a real failure on a live install: repeated
`ConnectionResetError: [Errno 104] Connection reset by peer` during
authenticate(), surfacing as HA's "Unexpected error fetching ... data"
with a full traceback (SPEC.md Phase 24). Two separate bugs were behind
that, both covered here:

1. A session whose connect() succeeded but authenticate() failed was
   never closed, and one whose read failed was discarded without
   closing. Every failed poll leaked a TCP connection to a device that
   tolerates very few.
2. The post-rediscovery read sat outside any exception handler, so a
   failure there escaped raw instead of becoming UpdateFailed.

Connections ARE held between operations (SPEC.md Phase 29). A previous
version opened one per operation on the theory that the protocol's ~4s
heartbeat was mandatory; measured against real hardware that was wrong -
an idle session survives 90s untouched - and re-handshaking cost 87% of
every poll. What these tests assert is the property that actually keeps
sockets from leaking: a *failure* always closes and drops the session,
so the next attempt reconnects instead of reusing a dead socket.

Needs the real `homeassistant` package; skips cleanly without it.
"""
import asyncio
import sys
from pathlib import Path

import pytest

pytest.importorskip("homeassistant")

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from homeassistant.helpers.update_coordinator import UpdateFailed  # noqa: E402

from custom_components.jebao_local.coordinator import JebaoLocalCoordinator  # noqa: E402
from custom_components.jebao_local.jebao_gizwits.session import ProtocolError  # noqa: E402


class FakeSession:
    """Records whether it was closed, so leaks are detectable."""

    instances: list["FakeSession"] = []

    def __init__(self, ip, port=None):
        self.ip = ip
        self.closed = False
        self.connected = False
        self.authenticated = False
        FakeSession.instances.append(self)

    # behaviour knobs, set by the tests via FakeSession.behaviour
    behaviour: dict = {}

    async def connect(self):
        if self.behaviour.get("connect_fails"):
            raise ConnectionResetError(104, "Connection reset by peer")
        self.connected = True

    async def authenticate(self):
        if self.behaviour.get("auth_fails"):
            raise ConnectionResetError(104, "Connection reset by peer")
        self.authenticated = True

    async def read_status(self):
        if self.behaviour.get("read_hangs"):
            await asyncio.sleep(3600)
        if self.behaviour.get("read_fails"):
            raise ConnectionResetError(104, "Connection reset by peer")
        return b"\x00" * 512

    async def send_control(self, payload):
        if self.behaviour.get("write_fails_times", 0) > 0:
            self.behaviour["write_fails_times"] -= 1
            raise ConnectionResetError(104, "Connection reset by peer")

    async def close(self):
        self.closed = True


def make_coordinator(monkeypatch, **behaviour):
    """A coordinator with its HA plumbing and session class stubbed out."""
    import custom_components.jebao_local.coordinator as mod

    FakeSession.instances = []
    FakeSession.behaviour = behaviour
    monkeypatch.setattr(mod, "GizwitsSession", FakeSession)

    coordinator = JebaoLocalCoordinator.__new__(JebaoLocalCoordinator)
    coordinator.host = "10.0.0.5"
    coordinator._session = None
    coordinator.did = "testdid"
    coordinator.schema = _FakeSchema()
    coordinator.logger = mod._LOGGER
    coordinator.dropouts = mod.DropoutTracker()
    # __new__ skips __init__, so anything the poll path reads has to be set
    # here too - this one was added with the dropout alerts and broke every
    # successful-poll test until it was mirrored.
    coordinator._dropout_announced = False
    return coordinator


class _FakeSchema:
    def decode_status(self, raw):
        return {"ok": True}


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


# --- the socket leak -----------------------------------------------------


def test_failed_authenticate_closes_the_socket(monkeypatch):
    c = make_coordinator(monkeypatch, auth_fails=True)

    async def use():
        async with c._session_scope():
            pass

    with pytest.raises(ConnectionResetError):
        run(use())
    assert len(FakeSession.instances) == 1
    assert FakeSession.instances[0].connected, "connect() ran, so there is a socket to leak"
    assert FakeSession.instances[0].closed, "socket leaked - this is what exhausts the pump"


def test_successful_polls_reuse_one_connection(monkeypatch):
    """The whole point of the speed fix: the handshake is ~718ms against a
    ~110ms read, so polls must not re-do it."""
    c = make_coordinator(monkeypatch)
    for _ in range(4):
        assert run(c._async_update_data()) == {"ok": True}
    assert len(FakeSession.instances) == 1, "re-handshaking on every poll"
    assert not FakeSession.instances[0].closed, "session should still be open"


def test_closing_the_coordinator_releases_the_session(monkeypatch):
    c = make_coordinator(monkeypatch)
    run(c._async_update_data())
    run(c.async_close())
    assert FakeSession.instances[0].closed
    assert c._session is None


def test_a_failed_read_drops_the_session_so_the_next_try_reconnects(monkeypatch):
    """A socket the pump dropped under us must not be reused - this is
    what keeps a persistent connection safe."""
    c = make_coordinator(monkeypatch, read_fails=True)
    monkeypatch.setattr(c, "_try_recover_via_discovery", _async_return(False))
    with pytest.raises(UpdateFailed):
        run(c._async_update_data())
    assert len(FakeSession.instances) >= 2, "should have reconnected between attempts"
    assert all(s.closed for s in FakeSession.instances), "a failed session was left open"


def test_repeated_failures_do_not_accumulate_open_sockets(monkeypatch):
    c = make_coordinator(monkeypatch, auth_fails=True)
    # Stub rediscovery, or each poll spends the real UDP discovery window.
    monkeypatch.setattr(c, "_try_recover_via_discovery", _async_return(False))
    for _ in range(5):
        with pytest.raises(UpdateFailed):
            run(c._async_update_data())
    assert FakeSession.instances, "expected sessions to have been attempted"
    assert all(s.closed for s in FakeSession.instances), (
        f"{sum(not s.closed for s in FakeSession.instances)} sockets left open"
    )


# --- failures become UpdateFailed, not a raw traceback -------------------


def test_unreachable_pump_raises_updatefailed_not_connectionreset(monkeypatch):
    c = make_coordinator(monkeypatch, auth_fails=True)
    monkeypatch.setattr(c, "_try_recover_via_discovery", _async_return(True))
    with pytest.raises(UpdateFailed):
        run(c._async_update_data())


def test_failure_after_successful_rediscovery_is_still_updatefailed(monkeypatch):
    """The exact shape of the reported bug: rediscovery says the pump is
    there, the retry then fails anyway, and that read used to sit outside
    any handler."""
    c = make_coordinator(monkeypatch, read_fails=True)
    monkeypatch.setattr(c, "_try_recover_via_discovery", _async_return(True))
    with pytest.raises(UpdateFailed):
        run(c._async_update_data())


def test_rediscovery_failing_is_also_updatefailed(monkeypatch):
    c = make_coordinator(monkeypatch, read_fails=True)

    async def boom():
        raise OSError("network down")

    monkeypatch.setattr(c, "_try_recover_via_discovery", boom)
    with pytest.raises(UpdateFailed):
        run(c._async_update_data())


def test_a_recovered_pump_still_returns_data(monkeypatch):
    """A transient failure must not be turned into a hard error: the
    second attempt, with a fresh session, should succeed."""
    c = make_coordinator(monkeypatch, read_fails=True)

    async def stop_failing():
        FakeSession.behaviour["read_fails"] = False
        return True

    monkeypatch.setattr(c, "_try_recover_via_discovery", stop_failing)
    assert run(c._async_update_data()) == {"ok": True}


# --- the hang ------------------------------------------------------------


def test_a_hung_read_times_out_instead_of_stalling_forever(monkeypatch):
    """HA puts no timeout around a coordinator update, so without our own
    one a half-open socket stops this pump updating until a restart."""
    import custom_components.jebao_local.coordinator as mod

    monkeypatch.setattr(mod, "SESSION_TIMEOUT", 0.05)
    c = make_coordinator(monkeypatch, read_hangs=True)
    monkeypatch.setattr(c, "_try_recover_via_discovery", _async_return(False))
    with pytest.raises(UpdateFailed):
        run(c._async_update_data())


# --- writes --------------------------------------------------------------


def test_write_retries_once_with_a_fresh_session(monkeypatch):
    c = make_coordinator(monkeypatch, write_fails_times=1)
    sent = []

    async def fake_refresh():
        sent.append("refreshed")

    monkeypatch.setattr(c, "async_request_refresh", fake_refresh)
    import custom_components.jebao_local.jebao_gizwits.control as control

    monkeypatch.setattr(control, "build_control_payload", lambda schema, changes: b"\x01")
    run(c.async_write({"SwitchON": True}))
    assert sent == ["refreshed"], "write should have succeeded on the retry"
    assert FakeSession.instances[0].closed, "the failed session must be closed, not reused"


def test_write_that_keeps_failing_propagates(monkeypatch):
    c = make_coordinator(monkeypatch, write_fails_times=99)
    import custom_components.jebao_local.jebao_gizwits.control as control

    monkeypatch.setattr(control, "build_control_payload", lambda schema, changes: b"\x01")
    with pytest.raises(ConnectionResetError):
        run(c.async_write({"SwitchON": True}))
    assert all(s.closed for s in FakeSession.instances)


def _async_return(value):
    async def _inner():
        return value

    return _inner


# --- what the diagnostics record about a poll -------------------------------
# Latency and the *kind* of failure are what separate "interference" from
# "the AP rebooted" from "the pump's firmware hung", so they are worth
# pinning at the coordinator level rather than only in the tracker.


def test_a_successful_poll_records_its_round_trip_time(monkeypatch):
    c = make_coordinator(monkeypatch)
    run(c._async_update_data())
    assert c.dropouts.last_latency_ms is not None
    assert c.dropouts.last_latency_ms >= 0


def test_a_pump_that_vanished_from_the_network_is_recorded_as_off_network(monkeypatch):
    """Discovery can't find it either - power, the AP, or a DHCP lease."""
    c = make_coordinator(monkeypatch, read_fails=True)
    monkeypatch.setattr(c, "_try_recover_via_discovery", _async_return(False))
    with pytest.raises(UpdateFailed):
        run(c._async_update_data())
    assert c.dropouts.failure_kind == "off_network"


def test_a_pump_that_answers_discovery_but_not_tcp_is_recorded_as_no_response(monkeypatch):
    """The firmware-hang signature: it's on the LAN, it just won't talk."""
    c = make_coordinator(monkeypatch, read_fails=True)
    monkeypatch.setattr(c, "_try_recover_via_discovery", _async_return(True))
    with pytest.raises(UpdateFailed):
        run(c._async_update_data())
    assert c.dropouts.failure_kind == "no_response"


def test_an_outage_logs_which_kind_of_failure_it_was(monkeypatch):
    c = make_coordinator(monkeypatch, read_fails=True)
    monkeypatch.setattr(c, "_try_recover_via_discovery", _async_return(False))
    with pytest.raises(UpdateFailed):
        run(c._async_update_data())

    # ...and now it comes back.
    FakeSession.behaviour = {}
    monkeypatch.setattr(c, "_try_recover_via_discovery", _async_return(True))
    run(c._async_update_data())

    assert c.dropouts.events[-1]["kind"] == "off_network"
    assert c.dropouts.failure_kind is None, "kind should clear once it is back"


# --- telling people a pump has dropped ---------------------------------------
# The event fires the moment a pump drops; the notification waits until the
# outage has lasted. None of this path had a test before, and it is the part
# that is supposed to get someone to look at a tank.


class _Bus:
    def __init__(self):
        self.fired = []

    def async_fire(self, name, data=None):
        self.fired.append(name)


class _Hass:
    def __init__(self):
        self.bus = _Bus()


@pytest.fixture
def announcing(monkeypatch):
    """A coordinator wired to a fake bus, fake notifications and a clock
    the test can move."""
    import custom_components.jebao_local.coordinator as mod
    from datetime import datetime, timedelta, timezone

    from homeassistant.components import persistent_notification

    c = make_coordinator(monkeypatch)
    c.hass = _Hass()
    c.mac = "aabbccddeeff"
    c.schema.name_en = "Local Wavemaker (WiFi+BLE)"
    monkeypatch.setattr(c, "_try_recover_via_discovery", _async_return(False))

    clock = {"now": datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)}
    monkeypatch.setattr(mod, "utcnow", lambda: clock["now"])

    raised, dismissed = [], []
    monkeypatch.setattr(
        persistent_notification, "async_create",
        lambda hass, message, title=None, notification_id=None: raised.append(notification_id),
    )
    monkeypatch.setattr(
        persistent_notification, "async_dismiss",
        lambda hass, notification_id: dismissed.append(notification_id),
    )

    def poll(ok, minutes=0):
        clock["now"] += timedelta(minutes=minutes)
        FakeSession.behaviour = {} if ok else {"read_fails": True}
        if ok:
            return run(c._async_update_data())
        with pytest.raises(UpdateFailed):
            run(c._async_update_data())

    c.poll, c.raised, c.dismissed, c.fired = poll, raised, dismissed, c.hass.bus.fired
    poll(True)  # it has been seen working, so a drop is a real drop
    return c


def test_the_event_fires_as_soon_as_a_pump_drops(announcing):
    announcing.poll(False)
    assert announcing.fired == ["jebao_local_dropout"]


def test_the_notification_waits_for_the_outage_to_last(announcing):
    c = announcing
    c.notify_after_s = 300
    c.poll(False)
    c.poll(False, minutes=2)
    assert c.raised == [], "notified for an outage shorter than the threshold"
    c.poll(False, minutes=4)  # six minutes down now
    assert len(c.raised) == 1


def test_the_notification_is_raised_once_per_outage(announcing):
    c = announcing
    c.notify_after_s = 0
    for _ in range(4):
        c.poll(False, minutes=1)
    assert len(c.raised) == 1
    assert c.fired == ["jebao_local_dropout"]


def test_a_threshold_of_zero_notifies_immediately(announcing):
    announcing.notify_after_s = 0
    announcing.poll(False)
    assert len(announcing.raised) == 1


def test_a_blip_shorter_than_the_threshold_never_notifies(announcing):
    c = announcing
    c.notify_after_s = 300
    c.poll(False)
    c.poll(True, minutes=1)
    assert c.raised == [] and c.dismissed == []
    # The event pair still tells automations it happened.
    assert c.fired == ["jebao_local_dropout", "jebao_local_reconnected"]


def test_recovery_clears_the_notification_it_raised(announcing):
    c = announcing
    c.notify_after_s = 0
    c.poll(False)
    c.poll(True, minutes=10)
    assert c.dismissed == c.raised and len(c.dismissed) == 1
    # ...and the next outage gets a notification of its own.
    c.poll(False, minutes=1)
    assert len(c.raised) == 2


def test_notifications_can_be_switched_off_without_losing_the_event(announcing):
    c = announcing
    c.notify_enabled = False
    c.notify_after_s = 0
    c.poll(False)
    c.poll(False, minutes=30)
    assert c.raised == []
    assert c.fired == ["jebao_local_dropout"]


def test_a_pump_that_was_never_seen_working_stays_quiet(monkeypatch):
    """Offline at startup is not a drop - nothing was working to lose."""
    c = make_coordinator(monkeypatch, read_fails=True)
    c.hass = _Hass()
    c.notify_after_s = 0
    monkeypatch.setattr(c, "_try_recover_via_discovery", _async_return(False))
    with pytest.raises(UpdateFailed):
        run(c._async_update_data())
    assert c.hass.bus.fired == []


def test_diagnostics_keep_updating_while_a_pump_stays_down(announcing):
    """Home Assistant only tells entities about a failed poll when it
    follows a good one, so the downtime and uptime figures froze at the
    moment of the drop."""
    c = announcing
    nudges = []
    c._listeners = {object(): None}
    c.async_update_listeners = lambda: nudges.append(1)
    c.poll(False)
    assert nudges == [], "the first failure is announced by Home Assistant itself"
    c.poll(False, minutes=1)
    c.poll(False, minutes=1)
    assert len(nudges) == 2


# --- firmware ----------------------------------------------------------------


class _Registry:
    def __init__(self, sw_version=None, hw_version=None):
        self.device = type(
            "Device", (), {"id": "dev1", "sw_version": sw_version, "hw_version": hw_version}
        )()
        self.updates = []

    def async_get_device(self, identifiers):
        return self.device

    def async_update_device(self, device_id, **changes):
        self.updates.append(changes)
        for key, value in changes.items():
            setattr(self.device, key, value)


def _discovered(hardware="04D30Q29", firmware="4.1.4"):
    from custom_components.jebao_local.jebao_gizwits.discovery import DiscoveredDevice

    return DiscoveredDevice(
        ip="10.0.0.5", did="testdid", mac_hex="aabbccddeeff", wifi_firmware=hardware,
        product_key="0" * 32, api_server="", version=firmware, extra=b"",
    )


def test_firmware_from_a_discovery_reply_reaches_the_device_page(monkeypatch):
    from homeassistant.helpers import device_registry as dr

    c = make_coordinator(monkeypatch)
    c.hass = _Hass()
    registry = _Registry()
    monkeypatch.setattr(dr, "async_get", lambda hass: registry)

    c.note_device(_discovered())
    assert (c.firmware, c.hardware) == ("4.1.4", "04D30Q29")
    assert registry.updates == [{"sw_version": "4.1.4", "hw_version": "04D30Q29"}]

    # Seeing the same versions again is not worth a registry write...
    c.note_device(_discovered())
    assert len(registry.updates) == 1
    # ...but an updated pump shows its new firmware, and only that changes.
    c.note_device(_discovered(firmware="4.1.6"))
    assert registry.updates[-1] == {"sw_version": "4.1.6"}


def test_a_reply_with_no_versions_changes_nothing(monkeypatch):
    from homeassistant.helpers import device_registry as dr

    c = make_coordinator(monkeypatch)
    c.hass = _Hass()
    registry = _Registry(sw_version="known")
    monkeypatch.setattr(dr, "async_get", lambda hass: registry)
    c.note_device(_discovered(hardware="", firmware=""))
    assert c.firmware is None and registry.updates == []
