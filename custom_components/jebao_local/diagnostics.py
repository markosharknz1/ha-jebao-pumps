"""Download Diagnostics for a Jebao pump (device page > ⋮ > Download diagnostics).

Written after three rounds of screenshots were needed to work out why the
card could not see a pump. Everything asked for in those rounds is here in
one file: what Home Assistant has registered for the pump, what its entities
are called now, whether they have a state, what the pump last reported, and
the outage history.

The pump's cloud id and MAC are redacted - they identify the physical unit
and are not needed to diagnose anything. The LAN address is kept: it is a
private address, and "which IP was it on" is often the question.
"""
from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import REDACTED, async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.loader import async_get_integration
from homeassistant.util import dt as dt_util

from .const import CONF_DID, CONF_MAC, DOMAIN
from .dropouts import DAY_S, WEEK_S
from .panel import CARD_VERSION

TO_REDACT = {CONF_DID, CONF_MAC, "did", "mac", "unique_id", "identifiers", "connections"}


def _jsonable(value: Any) -> Any:
    """Decoded status holds raw bytes (schedule slots, the clock)."""
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex()
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    return value


def _secrets(entry: ConfigEntry) -> list[str]:
    """The strings that identify the physical unit, in every form they
    turn up in: the id as issued and lowercased (entity ids), the MAC bare
    and colon-separated."""
    found = []
    did = str(entry.data.get(CONF_DID) or "")
    if did:
        found += [did, did.lower()]
    mac = str(entry.data.get(CONF_MAC) or "").replace(":", "").lower()
    if len(mac) == 12:
        found += [mac, ":".join(mac[i : i + 2] for i in range(0, 12, 2))]
    return found


def _scrub(value: Any, secrets: list[str]) -> Any:
    """Redacting by key is not enough. The pump's id is also *inside*
    strings - a never-renamed entity is jebao_<id>_<role>, and the "cannot
    reach ..." error names it - so it is taken out of every string, keys
    included."""
    if isinstance(value, str):
        lowered = value.lower()
        for secret in secrets:
            at = lowered.find(secret.lower())
            while at != -1:
                value = value[:at] + REDACTED + value[at + len(secret) :]
                lowered = value.lower()
                at = lowered.find(secret.lower())
        return value
    if isinstance(value, dict):
        return {_scrub(k, secrets): _scrub(v, secrets) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub(v, secrets) for v in value]
    return value


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    coordinator = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    integration = await async_get_integration(hass, DOMAIN)
    now = dt_util.utcnow()

    out: dict[str, Any] = {
        "integration_version": str(integration.version),
        "card_version": CARD_VERSION,
        "entry": {
            "title": entry.title,
            "state": str(entry.state),
            "data": dict(entry.data),
            "options": dict(entry.options),
        },
    }

    if coordinator is None:
        # Not loaded (disabled, or failed before a coordinator existed) -
        # the registry sections below are still worth having.
        out["coordinator"] = None
    else:
        tracker = coordinator.dropouts
        schema = coordinator.schema
        out["coordinator"] = {
            "host": coordinator.host,
            "firmware": coordinator.firmware,
            "hardware": coordinator.hardware,
            "poll_interval_s": (
                coordinator.update_interval.total_seconds()
                if coordinator.update_interval
                else None
            ),
            "last_update_success": coordinator.last_update_success,
            "last_exception": repr(coordinator.last_exception)
            if coordinator.last_exception
            else None,
            "notify": {
                "enabled": coordinator.notify_enabled,
                "after_s": coordinator.notify_after_s,
            },
        }
        out["product"] = {
            "name": schema.name_en,
            "product_key": coordinator.product_key,
            "attributes": [
                {"name": a.name, "type": a.data_type, "writable": a.writable}
                for a in schema.attrs
            ],
        }
        out["dropouts"] = {
            "count": tracker.count,
            **tracker.as_attributes(),
            "uptime_24h": tracker.uptime_pct(now, DAY_S),
            "uptime_7d": tracker.uptime_pct(now, WEEK_S),
            "outages_24h": tracker.outages_in_window(now, DAY_S),
            "outages_7d": tracker.outages_in_window(now, WEEK_S),
        }
        out["status"] = _jsonable(coordinator.data)

    # What Home Assistant has on file - this is what the card discovers
    # pumps from, so it is what you want when the card and the integration
    # disagree about what exists.
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    out["devices"] = [
        {
            "name": device.name,
            "name_by_user": device.name_by_user,
            "model": device.model,
            "sw_version": device.sw_version,
            "hw_version": device.hw_version,
            "disabled_by": device.disabled_by,
            "area_id": device.area_id,
        }
        for device in devices
    ]
    entities = []
    for reg in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id):
        state = hass.states.get(reg.entity_id)
        entities.append(
            {
                "entity_id": reg.entity_id,
                # The role is what the card keys on; the did in front of it
                # is the part that identifies the unit.
                "role": reg.unique_id.split("_", 1)[1] if "_" in reg.unique_id else None,
                "disabled_by": reg.disabled_by,
                "state": state.state if state is not None else None,
                "tagged": bool(
                    state is not None
                    and state.attributes.get("jebao_did")
                    and state.attributes.get("jebao_role")
                ),
            }
        )
    out["entities"] = sorted(entities, key=lambda e: e["entity_id"])

    return _scrub(async_redact_data(out, TO_REDACT), _secrets(entry))
