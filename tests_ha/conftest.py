"""Load the real integration into a Home Assistant instance.

The pump is faked at the two places the integration touches the network:
the status read (JebaoLocalCoordinator._read_once) and discovery. `pump`
lets a test take it off the network and bring it back.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.jebao_local.const import DOMAIN
from custom_components.jebao_local.jebao_gizwits.discovery import DiscoveredDevice

if sys.platform.startswith("win"):
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    # The event loop builds its wake-up pipe from loopback sockets, and the
    # Home Assistant test plugin blocks every socket, so on Windows the loop
    # cannot even start. Nothing here talks to the network.
    import pytest_socket

    pytest_socket.disable_socket = lambda *args, **kwargs: None

pytest_plugins = ["pytest_homeassistant_custom_component"]

ROOT = Path(__file__).resolve().parent.parent
STATUS = (ROOT / "fixtures" / "status_running_classic_flow35_freq47.bin").read_bytes()

# The wavemaker this project was built against (CLAUDE.md).
WAVEMAKER = "54114ccdac1e41c0bb17e222887c07ba"
DID = "8MEhvOWgj4RE7LgwO0zMh8"
HOST = "10.0.0.81"
MAC = "24ec4aeea4d4"


class Pump:
    """The fake pump's side of the conversation."""

    def __init__(self) -> None:
        self.online = True
        self.status = STATUS
        self.reads = 0

    async def read_once(self, *_args) -> bytes:
        self.reads += 1
        if not self.online:
            raise ConnectionRefusedError("pump is off the network")
        return self.status

    def device(self) -> DiscoveredDevice | None:
        if not self.online:
            return None
        return DiscoveredDevice(
            ip=HOST, did=DID, mac_hex=MAC, wifi_firmware="04D30Q29",
            product_key=WAVEMAKER, api_server="", version="4.1.4", extra=b"",
        )


@pytest.fixture(autouse=True)
def _enable(enable_custom_integrations):
    yield


@pytest.fixture
def pump(hass: HomeAssistant):
    """A fake pump, with the integration's network edges pointed at it."""
    fake = Pump()
    # http + frontend are dependencies only so the card can be served.
    hass.config.components.add("http")
    hass.config.components.add("frontend")

    async def discover_one(*_args, **_kwargs):
        return fake.device()

    async def recover(self) -> bool:
        return fake.online

    base = "custom_components.jebao_local"
    with (
        patch(f"{base}.coordinator.JebaoLocalCoordinator._read_once", fake.read_once),
        patch(f"{base}.coordinator.JebaoLocalCoordinator._try_recover_via_discovery", recover),
        patch(f"{base}.discover_one", discover_one),
        patch(f"{base}.async_register_card", AsyncMock()),
        patch(f"{base}.async_register_panel", AsyncMock()),
    ):
        yield fake


@pytest.fixture
def entry(hass: HomeAssistant) -> MockConfigEntry:
    config_entry = MockConfigEntry(
        domain=DOMAIN, title="Nano ALW-10", unique_id=DID,
        data={"host": HOST, "did": DID, "product_key": WAVEMAKER, "mac": MAC},
    )
    config_entry.add_to_hass(hass)
    return config_entry


async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
