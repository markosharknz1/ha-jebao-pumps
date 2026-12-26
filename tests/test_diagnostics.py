"""Download Diagnostics.

Its job is to answer, in one file, what took three rounds of screenshots to
establish when the card could not see a pump - so the tests are about it
being complete, safe to post in a bug report, and still producing something
when the thing being diagnosed is that the pump never loaded.
"""
import json
import sys
from datetime import timedelta
from pathlib import Path

import pytest

pytest.importorskip("homeassistant")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from custom_components.jebao_local import diagnostics as diag  # noqa: E402
from custom_components.jebao_local.const import DOMAIN  # noqa: E402
from custom_components.jebao_local.dropouts import DropoutTracker  # noqa: E402
from custom_components.jebao_local.jebao_gizwits.schema import load_by_product_key  # noqa: E402

WAVEMAKER = "54114ccdac1e41c0bb17e222887c07ba"
DID = "8MEhvOWgj4RE7LgwO0zMh8"
MAC = "24ec4aeea4d4"


class _Obj:
    def __init__(self, **fields):
        self.__dict__.update(fields)


class _States:
    def __init__(self, states):
        self._states = states

    def get(self, entity_id):
        return self._states.get(entity_id)


def _coordinator():
    tracker = DropoutTracker()
    return _Obj(
        host="10.0.0.81", firmware="4.1.4", hardware="04D30Q29", did=DID, product_key=WAVEMAKER,
        update_interval=timedelta(seconds=10), last_update_success=False,
        last_exception=RuntimeError(f"Cannot reach {DID} at 10.0.0.81"), notify_enabled=True, notify_after_s=300,
        schema=load_by_product_key(WAVEMAKER), dropouts=tracker,
        data={"Flow": 80, "AutoTime00": b"\x08\x00\x0c\x00\x04\x64\x32\x00"},
    )


@pytest.fixture
def run_diagnostics(monkeypatch):
    entry = _Obj(
        entry_id="e1", title="Nano ALW-10", state="loaded",
        data={"host": "10.0.0.81", "did": DID, "product_key": WAVEMAKER, "mac": MAC},
        options={"scan_interval": 10},
    )
    registry_entities = [
        _Obj(entity_id="fan.nano_alw_10_fan", unique_id=f"{DID}_fan", disabled_by=None),
        _Obj(entity_id="sensor.nano_alw_10_last_contact", unique_id=f"{DID}_last_contact", disabled_by=None),
        _Obj(entity_id="sensor.nano_alw_10_flow_2", unique_id=f"{DID}_flow", disabled_by="user"),
        # Never renamed, so its id still carries the (lowercased) pump id.
        _Obj(entity_id=f"sensor.jebao_{DID.lower()}_state", unique_id=f"{DID}_state", disabled_by=None),
    ]
    states = {
        "fan.nano_alw_10_fan": _Obj(state="unavailable", attributes={}),
        "sensor.nano_alw_10_last_contact": _Obj(
            state="2026-12-01T10:00:00+00:00",
            attributes={"jebao_did": DID, "jebao_role": "last_contact"},
        ),
    }
    device = _Obj(
        name="Local Wavemaker a4d4", name_by_user="Nano ALW-10", model="Local Wavemaker",
        sw_version="4.1.4", hw_version="04D30Q29", disabled_by=None, area_id="nano",
    )

    async def _integration(hass, domain):
        return _Obj(version="0.9.0")

    monkeypatch.setattr(diag, "async_get_integration", _integration)
    monkeypatch.setattr(diag.dr, "async_get", lambda hass: None)
    monkeypatch.setattr(diag.dr, "async_entries_for_config_entry", lambda reg, eid: [device])
    monkeypatch.setattr(diag.er, "async_get", lambda hass: None)
    monkeypatch.setattr(diag.er, "async_entries_for_config_entry", lambda reg, eid: registry_entities)

    async def _run(coordinator="default"):
        loaded = _coordinator() if coordinator == "default" else coordinator
        hass = _Obj(
            data={DOMAIN: {"e1": loaded} if loaded is not None else {}},
            states=_States(states),
        )
        return await diag.async_get_config_entry_diagnostics(hass, entry)

    return _run


@pytest.mark.asyncio
async def test_it_is_plain_json(run_diagnostics):
    """Home Assistant serialises the result - raw schedule bytes would fail."""
    out = await run_diagnostics()
    text = json.dumps(out)
    assert out["status"]["AutoTime00"] == "0800" "0c00" "0464" "3200"
    assert "integration_version" in out and "card_version" in out
    assert text


@pytest.mark.asyncio
async def test_the_unit_is_not_identifiable_from_it(run_diagnostics):
    """It is meant to be pasted into a bug report."""
    text = json.dumps(await run_diagnostics())
    assert DID.lower() not in text.lower(), "the pump's cloud id leaked"
    assert MAC not in text and "24:ec:4a" not in text.lower(), "the MAC leaked"
    # The LAN address is private and is often exactly what is being asked.
    assert "10.0.0.81" in text


@pytest.mark.asyncio
async def test_it_shows_what_the_card_would_see(run_diagnostics):
    out = await run_diagnostics()
    by_id = {e["entity_id"]: e for e in out["entities"]}
    fan = by_id["fan.nano_alw_10_fan"]
    assert (fan["role"], fan["state"], fan["tagged"]) == ("fan", "unavailable", False)
    assert by_id["sensor.nano_alw_10_last_contact"]["tagged"] is True
    # An entity with no state at all is the case that hid a pump from the card.
    disabled = by_id["sensor.nano_alw_10_flow_2"]
    assert (disabled["state"], disabled["disabled_by"]) == (None, "user")
    assert out["devices"][0]["name_by_user"] == "Nano ALW-10"
    assert out["devices"][0]["sw_version"] == "4.1.4"
    assert out["devices"][0]["hw_version"] == "04D30Q29"


@pytest.mark.asyncio
async def test_it_carries_the_outage_history_and_why_polling_fails(run_diagnostics):
    out = await run_diagnostics()
    assert out["coordinator"]["last_update_success"] is False
    # The error names the pump by id - the reason redacting by key alone
    # was not enough.
    assert "Cannot reach" in out["coordinator"]["last_exception"]
    assert "10.0.0.81" in out["coordinator"]["last_exception"]
    assert {"count", "recent", "uptime_24h", "uptime_7d", "last_failure"} <= set(out["dropouts"])


@pytest.mark.asyncio
async def test_it_still_works_when_the_pump_never_loaded(run_diagnostics):
    out = await run_diagnostics(coordinator=None)
    assert out["coordinator"] is None
    assert len(out["entities"]) == 4, "the registry is the useful part in that case"
    json.dumps(out)
