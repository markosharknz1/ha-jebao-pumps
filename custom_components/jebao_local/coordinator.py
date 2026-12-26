"""Data update coordinator for a single Jebao pump/light/etc over LAN.

Pattern borrowed from reviewing two existing community integrations
(chrisc123/jebao_aqua-homeassistant, jrigling/homeassistant-jebao): one
coordinator instance per config entry, created exactly once in
__init__.py:async_setup_entry and shared via hass.data - never created
per-platform (jrigling's repo has a real bug where each platform lazily
creates its own coordinator, causing up to 5 redundant pollers per device).
Self-healing IP-recovery-via-rediscovery is borrowed from jrigling's
coordinator, which handles DHCP lease changes moving the pump's IP.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_DID,
    CONF_MAC,
    CONF_PRODUCT_KEY,
    DEFAULT_NOTIFY_AFTER_MINUTES,
    DISCOVERY_TIMEOUT,
    DOMAIN,
    OPT_NOTIFY,
    OPT_NOTIFY_AFTER,
    SESSION_TIMEOUT,
)
from .jebao_gizwits.discovery import DiscoveredDevice, discover
from .jebao_gizwits.schema import DatapointSchema, load_by_product_key
from time import monotonic

from homeassistant.util.dt import utcnow

from .dropouts import DropoutTracker
from .jebao_gizwits.session import GizwitsSession, ProtocolError

_LOGGER = logging.getLogger(__name__)


class JebaoLocalCoordinator(DataUpdateCoordinator[dict[str, object]]):
    # Defaults live on the class, not only in __init__: the resilience tests
    # build a coordinator with __new__ to skip the Home Assistant plumbing,
    # and every attribute the poll path reads that was set only in __init__
    # has broken them (twice, once in a release). A class default cannot be
    # skipped.
    _dropout_announced = False  # a dropout event is outstanding
    _dropout_notified = False  # ...and its notification has been raised
    notify_enabled = True
    notify_after_s = DEFAULT_NOTIFY_AFTER_MINUTES * 60
    # Firmware version and hardware string, as the pump reports them in a
    # discovery reply.
    firmware: str | None = None
    hardware: str | None = None

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, scan_interval: int) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}-{entry.data[CONF_DID]}",
            update_interval=timedelta(seconds=scan_interval),
        )
        self.entry = entry
        self.host: str = entry.data["host"]
        self.did: str = entry.data[CONF_DID]
        self.product_key: str = entry.data[CONF_PRODUCT_KEY]
        # Absent on entries created before this field was added - MAC is
        # only used for the device page's "Connections" display (see
        # entity.py), so it's fine for it to just not show up there.
        self.mac: str | None = entry.data.get(CONF_MAC)
        # Loaded by async_load_schema() (see __init__.py:async_setup_entry) -
        # load_by_product_key() does blocking file I/O (Path.read_text), so
        # it can't run directly here in a synchronous __init__ called from
        # an async context; HA's event-loop guard flags it if it does.
        self.schema: DatapointSchema = None  # type: ignore[assignment]
        self._session: GizwitsSession | None = None
        self.dropouts = DropoutTracker()
        self.notify_enabled = bool(entry.options.get(OPT_NOTIFY, True))
        self.notify_after_s = 60 * int(
            entry.options.get(OPT_NOTIFY_AFTER, DEFAULT_NOTIFY_AFTER_MINUTES)
        )

    async def async_load_schema(self) -> None:
        self.schema = await self.hass.async_add_executor_job(load_by_product_key, self.product_key)

    @asynccontextmanager
    async def _session_scope(self) -> AsyncIterator[GizwitsSession]:
        """Hand out the live session, opening one if we don't have it.

        The connection is kept between operations. An earlier version
        opened and closed one per operation, on the theory that the
        protocol's heartbeat (0x0015/0x0016, "every 4s" per PROTOCOL.md)
        was mandatory and an idle session would be dropped. Measured
        against real hardware, that was wrong: a session sits idle for at
        least 90 seconds with no heartbeat and still reads fine. The
        connection resets that prompted the change were the socket leak
        fixed separately, not idle timeouts.

        It matters because the handshake is expensive on these devices -
        connect ~114ms and authenticate ~599ms against a read of ~110ms,
        so re-handshaking made 87% of every poll pure overhead.

        On any failure the session is closed and dropped, so the next
        attempt reconnects rather than reusing a dead socket - that, not
        short-lived connections, is what stops sockets leaking.
        """
        session = await self._ensure_session()
        try:
            yield session
        except BaseException:
            await self._drop_session()
            raise

    async def _ensure_session(self) -> GizwitsSession:
        if self._session is None:
            session = GizwitsSession(self.host)
            try:
                await session.connect()
                await session.authenticate()
            except BaseException:
                # connect() may have succeeded before authenticate() failed;
                # without this the socket is never closed and never
                # reachable again, which is what leaked a connection per
                # failed poll to a device that tolerates very few.
                await session.close()
                raise
            self._session = session
        return self._session

    async def _drop_session(self) -> None:
        """Close and forget the session. Clearing the reference without
        closing leaks the socket just as surely."""
        session, self._session = self._session, None
        if session is not None:
            await session.close()

    async def async_read_status(self) -> dict[str, object]:
        """Read the pump now and publish the result, bypassing the debounce.

        A write is followed by async_request_refresh, which Home Assistant
        holds back for up to ten seconds after a previous refresh. Anything
        that needs to know what the pump holds *now* - confirming a schedule
        write landed - cannot wait on that, and should not read stale data.
        """
        data = self.schema.decode_status(await self._read_once())
        self.async_set_updated_data(data)
        return data

    async def _read_once(self) -> bytes:
        """One connect+authenticate+read+close, bounded by a timeout.

        Home Assistant does not time out a coordinator update, so an
        unbounded read on a half-open socket would stall this pump's
        polling until a restart.
        """
        async with asyncio.timeout(SESSION_TIMEOUT):
            async with self._session_scope() as session:
                return await session.read_status()

    async def _async_update_data(self) -> dict[str, object]:
        # Three attempts: on the live session, again on a fresh one (the
        # usual fix for a socket the pump dropped while we held it), and
        # finally after rediscovery in case it moved. _session_scope drops
        # the session on any failure, so each retry reconnects. Every
        # attempt is guarded; the post-rediscovery read once sat outside
        # any handler, so a failure there escaped as an "Unexpected error
        # fetching ... data" traceback instead of a plain UpdateFailed.
        last_err: Exception | None = None
        # Why a failure failed. Reads failing only tells us the pump won't
        # hold a TCP session; whether it is even on the network is not known
        # until the rediscovery attempt below, which refines this. The
        # distinction is the useful one: "not on the LAN" points at power,
        # the AP or a DHCP lease, while "on the LAN but won't talk" is the
        # firmware-hang signature (see the .81 pump, SPEC.md).
        failure_kind = "no_response"
        for attempt in range(3):
            if attempt == 2:
                _LOGGER.debug("Read failed for %s, trying rediscovery", self.did)
                try:
                    recovered = await self._try_recover_via_discovery()
                except (OSError, ProtocolError) as err:
                    last_err = err
                    failure_kind = "unknown"
                    break
                if not recovered:
                    failure_kind = "off_network"
                    break
            started = monotonic()
            try:
                raw = await self._read_once()
            except (OSError, ProtocolError, TimeoutError) as err:
                last_err = err
                _LOGGER.debug(
                    "Read attempt %d failed for %s (%s): %s", attempt + 1, self.did, self.host, err
                )
                continue
            self.dropouts.record_success(
                utcnow(), latency_ms=int((monotonic() - started) * 1000)
            )
            # Only announce recovery if we actually reported a dropout - a pump
            # that was merely offline at startup set offline_since without an
            # announce, and must not emit a spurious "reconnected".
            if self._dropout_announced:
                self._dropout_announced = False
                self._announce_dropout(offline=False)
            return self.schema.decode_status(raw)

        # Only a transition from a working state counts as a dropout worth
        # announcing: last_contact is None before the very first success (and
        # before the restart-seed runs), so a pump that's simply offline at
        # startup stays quiet.
        seen_before = self.dropouts.last_contact is not None
        was_online = self.dropouts.offline_since is None
        now = utcnow()
        self.dropouts.record_failure(now, failure_kind)
        if was_online and seen_before:
            self._dropout_announced = True
            self._announce_dropout(offline=True)
        self._maybe_notify_dropout(now)
        if not was_online:
            self._refresh_diagnostics()
        raise UpdateFailed(f"Cannot reach {self.did} at {self.host}: {last_err}") from last_err

    def _refresh_diagnostics(self) -> None:
        """Let the always-available diagnostics re-read during an outage.

        Home Assistant only tells a coordinator's entities about a failed
        poll when it follows a successful one; a second, third, hundredth
        failure is silent. That is right for the controls, which are simply
        unavailable, and wrong for the entities whose whole job is describing
        the outage: without this the downtime, the failure kind and the
        uptime figures all freeze at the moment the pump dropped.
        """
        if getattr(self, "_listeners", None):
            self.async_update_listeners()

    def _maybe_notify_dropout(self, now) -> None:
        """Raise the "pump offline" notification once the outage has lasted
        long enough to be worth interrupting someone for.

        The event fires the moment a pump drops, for automations that want
        it. The notification is for people, and a pump whose WiFi blips for
        thirty seconds every night trains them to dismiss it unread - at
        which point it no longer protects the tank on the night a return
        pump really does stay down.
        """
        if not self._dropout_announced or self._dropout_notified or not self.notify_enabled:
            return
        since = self.dropouts.offline_since
        if since is None or (now - since).total_seconds() < self.notify_after_s:
            return
        self._dropout_notified = True
        from homeassistant.components import persistent_notification

        label = self._label()
        persistent_notification.async_create(
            self.hass,
            f"{label} has dropped off the network - control and status are "
            "lost (the pump keeps running its stored program). Check its "
            "power and WiFi.",
            title="Jebao pump offline",
            notification_id=self._notification_id(),
        )

    def _label(self) -> str:
        from .naming import default_device_name

        return default_device_name(self.schema.name_en, self.mac, self.did)

    def _notification_id(self) -> str:
        return f"{DOMAIN}_dropout_{self.did}"

    def _announce_dropout(self, *, offline: bool) -> None:
        """Fire an event when this pump drops off the network or returns, so
        a drop is actively surfaced - not just logged on the diagnostic
        sensors. The pump keeps running its stored program; only our
        control/telemetry is lost. The notification for people is raised
        separately, once the outage has lasted (see _maybe_notify_dropout)."""
        label = self._label()
        if offline:
            _LOGGER.warning("Jebao %s (%s) dropped off the network", label, self.did)
            self.hass.bus.async_fire(
                f"{DOMAIN}_dropout", {"did": self.did, "name": label, "host": self.host}
            )
        else:
            _LOGGER.info("Jebao %s (%s) is back online", label, self.did)
            self.hass.bus.async_fire(
                f"{DOMAIN}_reconnected", {"did": self.did, "name": label, "host": self.host}
            )
            if self._dropout_notified:
                self._dropout_notified = False
                from homeassistant.components import persistent_notification

                persistent_notification.async_dismiss(self.hass, self._notification_id())

    def note_device(self, device: DiscoveredDevice) -> None:
        """Take what a discovery reply says about this pump.

        The reply carries the module's firmware version and hardware string
        (4.1.4 and 04D30Q29 on the wavemaker this was built against - see
        CLAUDE.md), which were parsed and thrown away. On the device page
        they answer "is it only the pumps on one firmware that drop?" at a
        glance. Written straight to the device registry rather than through
        the config entry, so it does not cost a reload - and a pump that
        takes an update shows the new version the next time it is seen.
        """
        firmware, hardware = device.version or None, device.wifi_firmware or None
        if (firmware, hardware) == (self.firmware, self.hardware) or not (firmware or hardware):
            return
        self.firmware, self.hardware = firmware, hardware
        from homeassistant.helpers import device_registry as dr

        registry = dr.async_get(self.hass)
        entry = registry.async_get_device(identifiers={(DOMAIN, self.did)})
        if entry is None:
            return
        changes = {}
        if firmware and entry.sw_version != firmware:
            changes["sw_version"] = firmware
        if hardware and entry.hw_version != hardware:
            changes["hw_version"] = hardware
        if changes:
            registry.async_update_device(entry.id, **changes)

    async def _try_recover_via_discovery(self) -> bool:
        """The pump's IP may have changed (DHCP lease renewal). Broadcast
        discovery and, if we find this did at a new address, adopt it and
        persist the change into the config entry."""
        devices = await discover(timeout=DISCOVERY_TIMEOUT)
        for device in devices:
            if device.did == self.did and getattr(self, "hass", None) is not None:
                self.note_device(device)
            if device.did == self.did and device.ip != self.host:
                _LOGGER.info("Jebao device %s moved %s -> %s, updating", self.did, self.host, device.ip)
                self.host = device.ip
                new_data = dict(self.entry.data)
                new_data["host"] = device.ip
                self.hass.config_entries.async_update_entry(self.entry, data=new_data)
                return True
            if device.did == self.did:
                return True  # same IP, device is just slow/temporarily unreachable
        return False

    async def async_write(self, changes: dict[str, object]) -> None:
        """Write one or more attributes, then refresh state to reflect it.

        Note: writes are only confirmed correct for byte-type (uint8, e.g.
        Flow/Frequency-style) and the SwitchON bit-type attribute on the
        wavemaker this project was built against - see
        jebao_gizwits/schema.py::load_by_product_key's docstring. Also see
        SPEC.md: a successful write to a bit-type attribute is not always
        reflected back correctly by read_status() for a manually-toggled
        pump - the coordinator's next refresh may not show the change even
        though the device applied it.
        """
        from .jebao_gizwits.control import build_control_payload

        payload = build_control_payload(self.schema, changes)
        # One retry: unlike a read, a failed write is worth attempting
        # again rather than waiting for the next poll, since the user is
        # sitting there expecting the pump to do something.
        for attempt in range(2):
            try:
                async with asyncio.timeout(SESSION_TIMEOUT):
                    async with self._session_scope() as session:
                        await session.send_control(payload)
                break
            except (OSError, ProtocolError, TimeoutError):
                if attempt == 1:
                    raise
        await self.async_request_refresh()

    async def async_close(self) -> None:
        await self._drop_session()
