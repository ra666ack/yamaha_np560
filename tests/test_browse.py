"""Browser tests against a scripted list menu."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest
from homeassistant.components.media_player.errors import BrowseError
from homeassistant.exceptions import HomeAssistantError

from custom_components.yamaha_np560 import browse as B
from custom_components.yamaha_np560.api import NetworkPlayerApiError


class FakeMenu:
    """The player's list UI: a tree per source, a cursor and an 8-line window."""

    def __init__(self) -> None:
        self.trees: dict[str, dict[str, Any]] = {
            "NET RADIO": {"Favorites": {"Station A": None, "Station B": None}, "Top 40": None},
            "SERVER": {
                "Srv": {"Music": {"Artists": {"Album": {"Disc 1": {"Track 1": None}}}}},
            },
            "USB": {f"File {n:02d}": None for n in range(1, 71)},
        }
        self.source = "NET RADIO"
        self.path: list[str] = []
        self.window = 1
        self.cursor = 1
        self.played: list[str] = []
        self.busy = 0
        self.stuck_layer = False
        self.fail = False
        self.ignore_jump = False

    def _node(self) -> dict[str, Any]:
        node = self.trees[self.source]
        for part in self.path:
            node = node[part]
        return node

    async def async_get_list_info(self) -> dict[str, Any]:
        if self.fail:
            raise NetworkPlayerApiError("down")
        if self.busy:
            self.busy -= 1
            return {"menu_status": "busy", "menu_name": "x", "menu_layer": 1, "items": [],
                    "current_line": 1, "max_line": 1}
        names = list(self._node())
        items = []
        for k in range(8):
            idx = self.window - 1 + k
            if idx < len(names):
                value = self._node()[names[idx]]
                items.append({
                    "line_id": f"Line_{k + 1}",
                    "title": names[idx],
                    "attribute": "Container" if isinstance(value, dict) else "Item",
                })
        return {
            "menu_status": "ready",
            "menu_name": self.path[-1] if self.path else self.source,
            "menu_layer": 99 if self.stuck_layer else len(self.path) + 1,
            "current_line": self.cursor,
            "max_line": len(names),
            "items": items,
        }

    async def list_control(self, action: str, value: str) -> None:
        if self.fail:
            raise NetworkPlayerApiError("down")
        if action == "Jump_Line":
            if not self.ignore_jump:
                self.window = self.cursor = int(value)
        elif action == "Cursor" and value == "Return":
            if self.path:
                self.path.pop()
            self.window = self.cursor = 1
        elif action == "Direct_Sel":
            k = int(value.split("_")[1])
            name = list(self._node())[self.window - 1 + k - 1]
            if isinstance(self._node()[name], dict):
                self.path.append(name)
                self.window = self.cursor = 1
            else:
                self.played.append(name)

    async def set_source(self, source: str) -> None:
        self.source = source
        self.path = []
        self.window = self.cursor = 1


@pytest.fixture
def menu() -> FakeMenu:
    return FakeMenu()


@pytest.fixture
def browser(menu: FakeMenu, monkeypatch: pytest.MonkeyPatch) -> B.NetworkPlayerBrowser:
    async def no_sleep(_: float) -> None:
        return None

    monkeypatch.setattr(B.asyncio, "sleep", no_sleep)
    coordinator = MagicMock()
    coordinator.api_client = MagicMock(
        async_get_list_info=menu.async_get_list_info,
        list_control=menu.list_control,
        set_source=menu.set_source,
    )
    coordinator.data = {
        "input": "NET RADIO",
        "input_names": {"NET RADIO": "Net Radio", "SERVER": "Server", "USB": "USB", "CD": "CD"},
    }

    async def command(coro: Any, **kwargs: Any) -> None:
        await coro
        coordinator.data["input"] = menu.source

    coordinator.async_command = command
    coordinator.browser_active = False
    return B.NetworkPlayerBrowser(coordinator)


def titles(media: Any) -> list[str]:
    return [c.title for c in media.children]


async def test_root(browser) -> None:
    for content_id in (None, "", "root"):
        root = await browser.async_browse(content_id)
        assert titles(root) == ["Net Radio · active", "Server", "USB"]
    browser._coordinator.data["input_names"] = {"CD": "CD"}
    assert titles(await browser.async_browse(None)) == ["No browsable sources"]


async def test_browse_source_and_folder(browser, menu) -> None:
    page = await browser.async_browse("NET%20RADIO")
    assert titles(page) == ["Favorites", "Top 40"]
    assert page.children[1].can_play is True
    assert page.children[1].media_content_type == "station"

    sub = await browser.async_browse("NET%20RADIO/Favorites")
    assert titles(sub) == ["‹ Back", "Station A", "Station B"]
    assert sub.children[0].media_content_id == "NET%20RADIO"
    assert browser._coordinator.browser_active is False


async def test_browse_other_source_and_album_class(browser, menu) -> None:
    page = await browser.async_browse("SERVER/Srv/Music/Artists/Album")
    assert page.children[1].title == "Disc 1"
    assert page.children[1].media_class == "album"
    assert menu.source == "SERVER"
    # same folder again: no re-navigation needed
    again = await browser.async_browse("SERVER/Srv/Music/Artists/Album")
    assert titles(again) == titles(page)


async def test_pagination(browser, menu) -> None:
    first = await browser.async_browse("USB")
    assert titles(first)[0] == "File 01"
    assert titles(first)[-2] == "Next page ›"
    assert titles(first)[-1] == "Page 1 of 3 (70 items)"
    assert len([t for t in titles(first) if t.startswith("File")]) == 32

    second = await browser.async_browse("USB|33")
    assert titles(second)[0] == "‹ Previous page"
    assert second.children[0].media_content_id == "USB|1"
    assert second.media_content_id == "USB|33"
    last = await browser.async_browse("USB|65")
    assert "Next page ›" not in titles(last)
    assert len([t for t in titles(last) if t.startswith("File")]) == 6


async def test_parse_errors(browser) -> None:
    for bad in ("///", "USB|abc"):
        with pytest.raises(BrowseError):
            await browser.async_browse(bad)
    with pytest.raises(BrowseError) as err:
        await browser.async_browse("CD")
    assert err.value.translation_key == "source_not_browsable"
    assert browser._parse("USB|0") == (["USB"], 1)


async def test_browse_failures_reset_the_device(browser, menu) -> None:
    with pytest.raises(BrowseError) as err:
        await browser.async_browse("NET%20RADIO/Nope")
    assert err.value.translation_key == "folder_not_found"
    with pytest.raises(BrowseError) as err:
        await browser.async_browse("NET%20RADIO/Top%2040/x")
    assert err.value.translation_key == "not_a_folder"
    assert menu.path == []

    menu.fail = True
    with pytest.raises(BrowseError) as err:
        await browser.async_browse("NET%20RADIO")
    assert err.value.translation_key == "browse_failed"


async def test_play(browser, menu) -> None:
    await browser.async_play("NET%20RADIO/Favorites/Station%20B")
    assert menu.played == ["Station B"]
    await browser.async_play("NET%20RADIO/Top%2040")
    assert menu.played[-1] == "Top 40"
    # from another source: the browser switches source itself
    await browser.async_play("USB/File%2009")
    assert menu.source == "USB" and menu.played[-1] == "File 09"


async def test_play_errors(browser, menu) -> None:
    with pytest.raises(HomeAssistantError) as err:
        await browser.async_play("NET%20RADIO")
    assert err.value.translation_key == "not_playable"
    with pytest.raises(HomeAssistantError) as err:
        await browser.async_play("NET%20RADIO/Missing")
    assert err.value.translation_key == "item_not_found"
    with pytest.raises(HomeAssistantError) as err:
        await browser.async_play("NET%20RADIO/Favorites")
    assert err.value.translation_key == "not_playable"
    with pytest.raises(BrowseError):
        await browser.async_play("CD/x")


async def test_reset(browser, menu) -> None:
    menu.path = ["Favorites"]
    await browser.async_reset()
    assert menu.path == []
    assert browser._hw_path is None


async def test_reset_gives_up(browser, menu) -> None:
    menu.stuck_layer = True
    with pytest.raises(BrowseError) as err:
        await browser._reset_to_root()
    assert err.value.translation_key == "top_menu_failed"
    await browser._recover()  # swallowed


async def test_busy_and_drift(browser, menu) -> None:
    menu.busy = 3
    info = await browser._get_list()
    assert info is not None and info["menu_status"] == "ready"
    menu.busy = 99
    assert await browser._get_list(retries=3) is None
    with pytest.raises(BrowseError) as err:
        await browser._sync(["NET RADIO"])
    assert err.value.translation_key == "player_busy"

    menu.busy = 0
    menu.cursor = 5
    info = await browser._get_list(expected_line=1)  # nudges the cursor back
    assert info["current_line"] == 1
    menu.ignore_jump = True
    menu.cursor = 5
    assert await browser._get_list(expected_line=1, retries=2) is None


async def test_page_jump_failure(browser, menu) -> None:
    menu.ignore_jump = True
    menu.cursor = 5
    with pytest.raises(BrowseError) as err:
        await browser._page(["NET RADIO"], 1)
    assert err.value.translation_key == "jump_failed"


async def test_page_interrupted_and_empty(browser, menu, monkeypatch) -> None:
    menu.trees["USB"] = {f"F{n}": None for n in range(40)}
    real = browser._jump_and_read
    calls = 0

    async def flaky(line: int, retries: int = 10) -> Any:
        nonlocal calls
        calls += 1
        return None if calls == 3 else await real(line, retries)

    monkeypatch.setattr(browser, "_jump_and_read", flaky)
    await browser._ensure_source("USB")
    page = await browser._page(["USB"], 1)
    assert len([c for c in page.children if c.title.startswith("F")]) == 16  # stopped at index 17

    menu.trees["USB"] = {}
    monkeypatch.undo()
    page = await browser._page(["USB"], 1)
    assert titles(page) == ["No items available"]


async def test_source_switch_not_ready(browser, menu, monkeypatch) -> None:
    menu.trees["USB"] = {}
    monkeypatch.setattr(B, "LIST_TIMEOUT", 0.02)
    with pytest.raises(BrowseError) as err:
        await browser.async_browse("USB")
    assert err.value.translation_key == "source_not_ready"


async def test_sync_root_not_ready(browser, menu, monkeypatch) -> None:
    menu.trees["NET RADIO"] = {}
    monkeypatch.setattr(B, "LIST_TIMEOUT", 0.02)
    with pytest.raises(BrowseError) as err:
        await browser._sync(["NET RADIO", "x"])
    assert err.value.translation_key == "source_not_ready"


async def test_folder_timeout(browser, menu, monkeypatch) -> None:
    original_wait = browser._wait_folder_open
    monkeypatch.setattr(
        browser, "_wait_folder_open", lambda previous: original_wait(previous, timeout=0.02)
    )
    await browser._ensure_source("NET RADIO")
    original = menu.list_control

    async def ignore_select(action: str, value: str) -> None:
        if action != "Direct_Sel":
            await original(action, value)

    browser._coordinator.api_client.list_control = ignore_select
    with pytest.raises(BrowseError) as err:
        await browser._enter_folder("Favorites")
    assert err.value.translation_key == "folder_timeout"


async def test_stale_pointer_then_open(browser, menu, monkeypatch) -> None:
    replies = [
        {"menu_status": "ready", "menu_name": "N", "menu_layer": 2, "current_line": 4, "items": []},
        {"menu_status": "ready", "menu_name": "N", "menu_layer": 2, "current_line": 1, "items": []},
    ]

    async def info() -> dict[str, Any]:
        return replies.pop(0)

    browser._coordinator.api_client.async_get_list_info = info
    assert await browser._wait_folder_open(("M", 1)) is True


def test_helpers() -> None:
    assert B._line_number("Line_7") == 7
    assert B._line_number("weird") == 1
    assert B._is_busy({"menu_status": "busy", "menu_name": "x"})
    assert B._is_busy({"menu_status": "ready", "menu_name": "Please wait..."})
    assert not B._is_busy({"menu_status": "ready", "menu_name": None})
    assert B._encode(["a b", "c/d"]) == "a%20b/c%2Fd"
