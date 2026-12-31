"""A pump that is unreachable - at startup, or later - in a real Home Assistant.

This is the situation behind three rounds of "the card still can't find my
pump": two pumps were offline when Home Assistant started, their entries sat
in "retrying setup" with no entities at all, and a card pointed at one of
them had nothing to find.
"""
from __future__ import annotations

from datetime import timedelta

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.jebao_local.const import DOMAIN
from custom_components.jebao_local.diagnostics import async_get_config_entry_diagnostics

from .conftest import DID, HOST, MAC, setup


def _states(hass: HomeAssistant, entry) -> dict[str, object]:
    """role -> state, for every entity of the entry that has a state."""
    out = {}
    for reg in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id):
        state = hass.states.get(reg.entity_id)
        if state is not None:
            out[reg.unique_id.split("_", 1)[1].lower()] = state
    return out


async def _poll(hass: HomeAssistant, minutes: float = 1) -> None:
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=minutes))
    await hass.async_block_till_done()


async def test_a_reachable_pump_loads_and_tags_its_entities(hass, pump, entry):
    await setup(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    states = _states(hass, entry)
    assert states["connectivity"].state == "on"
    assert states["reliability"].state == "100.0"
    assert states["fan"].attributes["jebao_did"] == DID
    assert states["fan"].attributes["jebao_role"] == "fan"


async def test_a_pump_that_is_down_at_startup_still_loads(hass, pump, entry):
    pump.online = False
    await setup(hass, entry)

    assert entry.state is ConfigEntryState.LOADED, "the entry is back to 'retrying setup'"
    states = _states(hass, entry)
    # Its controls exist and say they are unavailable...
    assert states["fan"].state == "unavailable"
    # ...and the entities whose job is describing the outage do so.
    assert states["connectivity"].state == "off"
    assert states["connectivity"].attributes["jebao_did"] == DID
    assert states["dropouts"].attributes["last_failure"] == "off_network"
    assert states["dropouts"].attributes["offline_since"]
    # Offline at startup is not a drop: nothing was working to lose.
    assert not hass.states.async_all("persistent_notification")


async def test_it_comes_back_without_a_reload(hass, pump, entry):
    pump.online = False
    await setup(hass, entry)
    pump.online = True
    await _poll(hass)

    states = _states(hass, entry)
    assert states["connectivity"].state == "on"
    assert states["fan"].state != "unavailable"
    assert states["fan"].attributes["jebao_role"] == "fan"


async def test_the_outage_figures_keep_moving_while_it_is_down(hass, pump, entry, freezer):
    await setup(hass, entry)
    pump.online = False
    await _poll(hass)
    first = _states(hass, entry)["connectivity"].attributes["downtime_seconds"]

    for _ in range(5):
        freezer.tick(timedelta(minutes=1))
        await _poll(hass)
    later = _states(hass, entry)
    assert later["connectivity"].attributes["downtime_seconds"] > first + 200
    assert float(later["reliability"].state) < 100.0


async def test_the_notification_waits_then_clears_on_recovery(hass, pump, entry, freezer):
    events = []
    hass.bus.async_listen("jebao_local_dropout", lambda e: events.append("dropout"))
    hass.bus.async_listen("jebao_local_reconnected", lambda e: events.append("reconnected"))
    await setup(hass, entry)
    notifications = lambda: hass.data.get("persistent_notification", {})  # noqa: E731

    pump.online = False
    await _poll(hass)
    assert events == ["dropout"], "the event is immediate"
    assert not notifications(), "the notification waits five minutes by default"

    for _ in range(7):
        freezer.tick(timedelta(minutes=1))
        await _poll(hass)
    assert len(notifications()) == 1

    pump.online = True
    freezer.tick(timedelta(minutes=1))
    await _poll(hass)
    assert events == ["dropout", "reconnected"]
    assert not notifications(), "recovery should clear it"


async def test_firmware_and_hardware_reach_the_device_page(hass, pump, entry):
    await setup(hass, entry)
    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, DID)})
    assert device.sw_version == "4.1.4"
    assert device.hw_version == "04D30Q29"


async def test_the_options_form_offers_the_notification_settings(hass, pump, entry):
    await setup(hass, entry)
    form = await hass.config_entries.options.async_init(entry.entry_id)
    assert form["type"] == "form"
    fields = {str(key) for key in form["data_schema"].schema}
    assert {"scan_interval", "dropout_notify", "dropout_notify_after"} <= fields

    result = await hass.config_entries.options.async_configure(
        form["flow_id"],
        {"scan_interval": 10, "dropout_notify": False, "dropout_notify_after": 0},
    )
    await hass.async_block_till_done()
    assert result["type"] == "create_entry"
    # Saving reloads the entry; the new coordinator has the new settings.
    coordinator = hass.data[DOMAIN][entry.entry_id]
    assert coordinator.notify_enabled is False
    assert coordinator.notify_after_s == 0


async def test_diagnostics_download_for_an_offline_pump(hass, pump, entry):
    import json

    pump.online = False
    await setup(hass, entry)
    out = await async_get_config_entry_diagnostics(hass, entry)
    text = json.dumps(out, default=str)
    assert DID.lower() not in text.lower() and MAC not in text.lower()
    assert out["coordinator"]["last_update_success"] is False
    assert out["dropouts"]["last_failure"] == "off_network"
    assert any(e["role"] == "connectivity" and e["state"] == "off" for e in out["entities"])


async def test_the_address_is_on_the_device_page_even_for_an_offline_pump(hass, pump, entry):
    """It comes from the config entry, so a pump that has never answered
    still shows where Home Assistant is looking for it."""
    pump.online = False
    await setup(hass, entry)
    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, DID)})
    assert device.model_id == f"IP {HOST}"


async def test_the_address_follows_a_pump_that_moves(hass, pump, entry):
    await setup(hass, entry)
    # What rediscovery and the DHCP flow both do when a pump turns up on a
    # new address: update the entry, which reloads it.
    hass.config_entries.async_update_entry(entry, data={**entry.data, "host": "10.0.0.99"})
    await hass.async_block_till_done()
    device = dr.async_get(hass).async_get_device(identifiers={(DOMAIN, DID)})
    assert device.model_id == "IP 10.0.0.99"
    assert device.configuration_url.startswith("http://10.0.0.99")
