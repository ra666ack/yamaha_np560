"""Fixtures for the Yamaha NP560 tests."""

from __future__ import annotations

import asyncio
import types
from collections.abc import AsyncGenerator, Generator
from typing import Any
from unittest.mock import patch

import pytest
from aiohttp import ClientConnectionError
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.yamaha_np560 import api, coordinator, remote
from custom_components.yamaha_np560.const import CONF_SERIAL, DOMAIN

from .fake_device import DESC_XML, FakeDevice

HOST = "192.168.1.50"
CTRL_URL = f"http://{HOST}/YamahaRemoteControl/ctrl"
DESC_URL = f"http://{HOST}:8080/MediaRenderer/desc.xml"

_real_sleep = asyncio.sleep


async def _fast_sleep(delay: float, *args: Any) -> None:
    await _real_sleep(0)


_fast_asyncio = types.SimpleNamespace(sleep=_fast_sleep, Lock=asyncio.Lock)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Allow loading the custom integration."""


@pytest.fixture(autouse=True)
def fast_sleep() -> Generator[None]:
    """Skip the delays the integration inserts for the slow hardware."""
    with (
        patch.object(coordinator, "asyncio", _fast_asyncio),
        patch.object(api, "asyncio", _fast_asyncio),
        patch.object(remote, "asyncio", _fast_asyncio),
    ):
        yield


@pytest.fixture(autouse=True)
def no_artwork_lookup(request: pytest.FixtureRequest) -> Generator[None]:
    """Internet lookups are tested separately; elsewhere they find nothing."""
    if request.module.__name__.endswith("test_artwork"):
        yield
        return
    from custom_components.yamaha_np560.artwork import ArtworkResolver

    async def _none(self: Any, query: Any) -> None:
        return None

    with patch.object(ArtworkResolver, "async_resolve", _none):
        yield


@pytest.fixture
def device(aioclient_mock: AiohttpClientMocker) -> FakeDevice:
    """A fake player wired into the mocked HTTP session."""
    dev = FakeDevice()

    async def _ctrl(method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        status, text = dev.handle(data)
        return AiohttpClientMockResponse(method, url, status=status, text=text)

    async def _desc(method: str, url: Any, data: Any) -> AiohttpClientMockResponse:
        if dev.no_desc:
            raise ClientConnectionError("no route")
        return AiohttpClientMockResponse(method, url, text=DESC_XML)

    aioclient_mock.post(CTRL_URL, side_effect=_ctrl)
    aioclient_mock.get(DESC_URL, side_effect=_desc)
    return dev


@pytest.fixture
def entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title=f"Yamaha NP560 ({HOST})",
        unique_id="SER123",
        data={CONF_HOST: HOST, CONF_SERIAL: "SER123"},
    )


@pytest.fixture
async def integration(
    hass: HomeAssistant, entry: MockConfigEntry, device: FakeDevice
) -> AsyncGenerator[MockConfigEntry]:
    """Set the integration up against the fake player."""
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    yield entry
    if entry.state.recoverable:
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


async def refresh(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Poll the fake device now and let background work finish."""
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)


def put_keys(device: FakeDevice) -> list[tuple[str, ...]]:
    return [key for key, _ in device.puts]
