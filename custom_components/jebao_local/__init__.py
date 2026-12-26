"""The Jebao Local integration.

Coordinator lifetime pattern: created exactly once here, before platforms
are forwarded, and shared via hass.data. This is chrisc123's correct pattern
(jrigling's repo has each platform lazily create its own coordinator, a real
bug that leads to multiple redundant pollers for the same device)."""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.start import async_at_started

import logging

from homeassistant.const import CONF_HOST

from .const import CONF_MAC, DEFAULT_SCAN_INTERVAL, DISCOVERY_TIMEOUT, DOMAIN
from .coordinator import JebaoLocalCoordinator
from .jebao_gizwits.discovery import discover_one
from .off_timer import DATA_OFF_TIMERS, OffTimerManager
from .panel import async_register_card, async_register_panel
from .services import async_register_services

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [
    Platform.FAN, Platform.SWITCH, Platform.SELECT, Platform.NUMBER,
    Platform.BINARY_SENSOR, Platform.SENSOR, Platform.BUTTON,
]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    scan_interval = entry.options.get("scan_interval", DEFAULT_SCAN_INTERVAL)
    coordinator = JebaoLocalCoordinator(hass, entry, scan_interval)
    await coordinator.async_load_schema()
    # Not async_config_entry_first_refresh(): that raises ConfigEntryNotReady
    # when the pump does not answer, which leaves the entry "retrying setup"
    # with no entities at all. A pump that is unreachable when Home Assistant
    # starts is then the one pump with no Connectivity sensor, no last-contact
    # time and no outage on record - and it vanished from the card entirely,
    # which is how this was found. Everything an entity needs to exist comes
    # from the bundled schema, not from the pump, so the entry can always
    # load: the controls show as unavailable, the diagnostics describe the
    # outage, and normal polling picks the pump up when it comes back.
    await coordinator.async_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Idempotent (checked internally) - safe to call for every config entry,
    # including the second/third pump added to the same HA instance.
    await async_register_card(hass)
    await async_register_panel(hass)

    # Timed-off state is per-Home-Assistant, not per-entry, so the manager
    # is created once and loaded from .storage before any service can run.
    manager = hass.data.get(DATA_OFF_TIMERS)
    if manager is None:
        manager = OffTimerManager(hass)
        hass.data[DATA_OFF_TIMERS] = manager
        await manager.async_load()

    async_register_services(hass)

    # Re-arm (or immediately honour) any timer that was pending across a
    # restart. Deferred to "started" so every config entry has had a
    # chance to register its coordinator first - otherwise a timer whose
    # device loads later would be dropped as unknown.
    async def _resume(_event=None) -> None:
        await manager.async_resume_all(
            {c.did: c for c in hass.data.get(DOMAIN, {}).values() if hasattr(c, "did")}
        )

    async_at_started(hass, _resume)

    # Ask the pump about itself, in the background so it never delays
    # startup or fails setup if the pump is briefly unreachable. Two things
    # come back: its firmware version, for the device page, and its MAC -
    # entries added before the MAC was captured during discovery have none
    # stored, so their device page shows no MAC while newer ones do.
    entry.async_create_background_task(
        hass, _async_read_device_facts(hass, entry, coordinator), f"{DOMAIN}_device_facts"
    )
    return True


async def _async_read_device_facts(
    hass: HomeAssistant, entry: ConfigEntry, coordinator: JebaoLocalCoordinator
) -> None:
    """One directed discovery probe: firmware for the device page, and the
    MAC for entries that predate it being stored.

    Persisting a MAC updates the entry, which triggers the update listener
    and reloads it - that's what gets the MAC onto the device registry
    entry. It only ever happens once per entry, since afterwards CONF_MAC is
    set; the firmware is picked up by the reloaded entry's own probe.
    """
    host = entry.data.get(CONF_HOST)
    if not host:
        return
    try:
        device = await discover_one(host, timeout=DISCOVERY_TIMEOUT)
    except OSError as err:
        _LOGGER.debug("Device facts: probing %s failed: %s", host, err)
        return
    if device is None:
        _LOGGER.debug("Device facts: %s did not answer discovery, will retry next start", host)
        return
    if not entry.data.get(CONF_MAC) and device.mac_hex:
        _LOGGER.info("Filling in the missing MAC for %s (%s)", entry.title, host)
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_MAC: device.mac_hex}
        )
        return
    coordinator.note_device(device)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        coordinator: JebaoLocalCoordinator = hass.data[DOMAIN].pop(entry.entry_id)
        await coordinator.async_close()
    return unload_ok


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
