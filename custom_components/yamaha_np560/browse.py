"""Browse and play NET RADIO / SERVER / USB content on the Yamaha NP560.

Navigation is stateful on the device: browsing moves the player's own list
cursor, so only one client may browse at a time (guarded by a lock).

Timing is calibrated from a Wireshark capture of the official app: instead of
fixed sleeps we poll the list until the device reports it is ready, wait for
the cursor to reset after opening a folder, and re-sync the cursor if it
drifts.

Content IDs are paths of URL-quoted item names, e.g. ``SERVER/Srv07/Music``
(``|33`` appended for a page offset). Names are looked up in the live list, so
IDs stay valid even when the list is longer than one device page.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import logging
import time
from typing import Any
from urllib.parse import quote, unquote

from homeassistant.components.media_player.browse_media import BrowseMedia
from homeassistant.components.media_player.const import MediaClass, MediaType
from homeassistant.components.media_player.errors import BrowseError
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN
from .api import NetworkPlayerApiError, source_kind

_LOGGER = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Timing constants (calibrated from Wireshark capture of the official app)
# ---------------------------------------------------------------------------
# After set_source the device takes 2.1 s (SERVER) to 3.9 s (NET RADIO) to
# populate the list; we poll rather than sleep a fixed amount.
POLL_INTERVAL = 0.3   # s — official app polls List_Info every ~280-300 ms
JUMP_SETTLE = 0.4     # s — avg 363 ms between Jump_Line and next Get_List_Info
DIRECT_SETTLE = 0.4   # s — avg 438 ms between Direct_Sel and next Get_List_Info
BUSY_BACKOFF = 0.3    # s — back-off while the device reports busy/loading
FOLDER_TIMEOUT = 8    # s — max wait for a folder to open
LIST_TIMEOUT = 10     # s — max wait for a source list to populate

DEVICE_PAGE = 8       # lines the device shows at once (Line_1 .. Line_8)
PAGE_SIZE = 32        # items per Home Assistant page (4 device pages)
MAX_SCAN_LINES = 512  # upper bound when searching a list for an item
MAX_RESET_STEPS = 12
BROWSABLE_KINDS = ("netradio", "server", "usb")
_BUSY_WORDS = ("busy", "loading", "please wait")


def _encode(parts: list[str]) -> str:
    return "/".join(quote(p, safe="") for p in parts)


def _line_number(line_id: str) -> int:
    try:
        return int(line_id.rsplit("_", 1)[1])
    except (IndexError, ValueError):
        return 1


def _is_busy(info: dict[str, Any]) -> bool:
    name = (info.get("menu_name") or "").lower()
    return info.get("menu_status") == "busy" or any(w in name for w in _BUSY_WORDS)


def _info_row(title: str, content_id: str = "info") -> BrowseMedia:
    """A non-expandable, non-playable placeholder row (media type 'info')."""
    return BrowseMedia(
        title=title,
        media_class=MediaClass.DIRECTORY,
        media_content_id=content_id,
        media_content_type="info",
        can_play=False,
        can_expand=False,
    )


def _folder_row(title: str, content_id: str) -> BrowseMedia:
    return BrowseMedia(
        title=title,
        media_class=MediaClass.DIRECTORY,
        media_content_id=content_id,
        media_content_type="folder",
        can_play=False,
        can_expand=True,
    )


class NetworkPlayerBrowser:
    """Translate the player's list API into Home Assistant BrowseMedia."""

    def __init__(self, coordinator: Any) -> None:
        self._coordinator = coordinator
        self._lock = asyncio.Lock()
        # Folder path the device is believed to be in; None = unknown.
        self._hw_path: list[str] | None = None

    # ------------------------------------------------------------------
    # Shortcuts
    # ------------------------------------------------------------------

    @property
    def _api(self) -> Any:
        return self._coordinator.api_client

    @property
    def _data(self) -> dict[str, Any]:
        return self._coordinator.data or {}

    @asynccontextmanager
    async def _session(self) -> AsyncIterator[None]:
        """Serialize device access and let the coordinator pause its polling."""
        async with self._lock:
            self._coordinator.browser_active = True
            try:
                yield
            finally:
                self._coordinator.browser_active = False

    def _browsable_sources(self) -> dict[str, str]:
        names: dict[str, str] = self._data.get("input_names", {})
        return {k: v for k, v in names.items() if source_kind(k) in BROWSABLE_KINDS}

    @staticmethod
    def _parse(content_id: str) -> tuple[list[str], int]:
        """'a/b%2Fc|33' -> (['a', 'b/c'], 33)."""
        clean, _, offset_str = content_id.partition("|")
        try:
            offset = max(1, int(offset_str)) if offset_str else 1
        except ValueError as err:
            raise BrowseError(
                translation_domain=DOMAIN,
                translation_key="invalid_item",
                translation_placeholders={"item": content_id},
            ) from err
        parts = [unquote(p) for p in clean.split("/") if p]
        if not parts:
            raise BrowseError(
                translation_domain=DOMAIN,
                translation_key="invalid_item",
                translation_placeholders={"item": content_id},
            )
        return parts, offset

    def _check_source(self, source_id: str) -> None:
        if source_id not in self._browsable_sources():
            raise BrowseError(
                translation_domain=DOMAIN,
                translation_key="source_not_browsable",
                translation_placeholders={"source": source_id},
            )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def async_reset(self) -> None:
        """Return the device list UI to its top-level menu."""
        async with self._session():
            await self._recover()

    async def async_browse(self, content_id: str | None) -> BrowseMedia:
        """Browse the media library."""
        if not content_id or content_id == "root":
            return self._root()

        path, offset = self._parse(content_id)
        self._check_source(path[0])

        async with self._session():
            try:
                await self._sync(path)
                return await self._page(path, offset)
            except BrowseError:
                await self._recover()
                raise
            except (NetworkPlayerApiError, HomeAssistantError) as err:
                await self._recover()
                raise BrowseError(
                    translation_domain=DOMAIN,
                    translation_key="browse_failed",
                    translation_placeholders={"error": str(err)},
                ) from err

    async def async_play(self, media_id: str) -> None:
        """Navigate to a browsed item and start it (Direct_Sel, like the app)."""
        path, _ = self._parse(media_id)
        if len(path) < 2:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="not_playable",
                translation_placeholders={"item": media_id},
            )
        self._check_source(path[0])
        folders, name = path[:-1], path[-1]

        async with self._session():
            try:
                await self._sync(folders)
                found = await self._find(name)
                if found is None:
                    raise HomeAssistantError(
                        translation_domain=DOMAIN,
                        translation_key="item_not_found",
                        translation_placeholders={"item": name},
                    )
                item, _info = found
                if item["attribute"] == "Container":
                    raise HomeAssistantError(
                        translation_domain=DOMAIN,
                        translation_key="not_playable",
                        translation_placeholders={"item": name},
                    )
                await self._api.list_control("Direct_Sel", item["line_id"])
                # Official app waits ~430-500 ms after Direct_Sel before polling.
                await asyncio.sleep(DIRECT_SETTLE)
            except (NetworkPlayerApiError, HomeAssistantError):
                await self._recover()
                raise

    # ------------------------------------------------------------------
    # Hardware navigation
    # ------------------------------------------------------------------

    async def _recover(self) -> None:
        """Forget the cached position and best-effort return to the top menu."""
        self._hw_path = None
        try:
            await self._reset_to_root()
        except (NetworkPlayerApiError, HomeAssistantError) as err:
            _LOGGER.debug("Reset after error failed: %s", err)

    async def _get_list(
        self, expected_line: int | None = None, retries: int = 10
    ) -> dict[str, Any] | None:
        """Fetch List_Info once the device is not busy, nudging a drifted cursor."""
        for _ in range(retries):
            info: dict[str, Any] = await self._api.async_get_list_info()

            if _is_busy(info):
                await asyncio.sleep(BUSY_BACKOFF)
                continue

            if expected_line is not None and info["current_line"] != expected_line:
                _LOGGER.debug(
                    "Syncing: device at line %s, want %s — nudging jump",
                    info["current_line"], expected_line,
                )
                await self._api.list_control("Jump_Line", str(expected_line))
                await asyncio.sleep(POLL_INTERVAL)
                continue

            return info
        return None

    async def _jump_and_read(self, line: int, retries: int = 10) -> dict[str, Any] | None:
        await self._api.list_control("Jump_Line", str(line))
        # Official app waits ~363 ms (avg) between Jump_Line and Get_List_Info.
        await asyncio.sleep(JUMP_SETTLE)
        return await self._get_list(expected_line=line, retries=retries)

    async def _wait_list_ready(self, timeout: float = LIST_TIMEOUT) -> bool:
        """Poll until the device reports a non-busy, populated list."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            info = await self._api.async_get_list_info()
            if not _is_busy(info) and info["items"]:
                return True
            await asyncio.sleep(POLL_INTERVAL)
        return False

    async def _reset_to_root(self) -> None:
        """Return to the top-level list of the current source (menu layer 1)."""
        _LOGGER.debug("Resetting Yamaha navigation to ROOT")
        info = None
        for _ in range(MAX_RESET_STEPS):
            info = await self._get_list()
            if info is None or info["menu_layer"] <= 1:
                break
            await self._api.list_control("Cursor", "Return")
            await asyncio.sleep(POLL_INTERVAL)
        else:
            info = await self._get_list()
            if info is not None and info["menu_layer"] > 1:
                raise BrowseError(
                    translation_domain=DOMAIN,
                    translation_key="top_menu_failed",
                )
        self._hw_path = None

    async def _ensure_source(self, source_id: str) -> None:
        if (self._data.get("input") or "").upper() == source_id.upper():
            return
        _LOGGER.debug("Switching hardware source to %s", source_id)
        await self._coordinator.async_command(
            self._api.set_source(source_id), refresh="basic"
        )
        self._hw_path = None
        # No fixed sleep — poll until the device has populated the list.
        if not await self._wait_list_ready(LIST_TIMEOUT):
            raise BrowseError(
                translation_domain=DOMAIN,
                translation_key="source_not_ready",
                translation_placeholders={"source": source_id},
            )

    async def _sync(self, path: list[str]) -> None:
        """Make the device show the list at ``path`` (source first, then folders)."""
        source_id = path[0]
        await self._ensure_source(source_id)

        info = await self._get_list()
        if info is None:
            raise BrowseError(
                translation_domain=DOMAIN,
                translation_key="player_busy",
            )

        if self._hw_path == path and info["menu_layer"] == len(path):
            return  # already there (e.g. paging inside one folder)

        if not (self._hw_path == [source_id] and info["menu_layer"] == 1):
            await self._reset_to_root()
            if not await self._wait_list_ready(LIST_TIMEOUT):
                raise BrowseError(
                    translation_domain=DOMAIN,
                    translation_key="source_not_ready",
                    translation_placeholders={"source": source_id},
                )
        self._hw_path = [source_id]

        for folder in path[1:]:
            await self._enter_folder(folder)
            self._hw_path = [*self._hw_path, folder]

    async def _enter_folder(self, name: str) -> None:
        found = await self._find(name)
        if found is None:
            raise BrowseError(
                translation_domain=DOMAIN,
                translation_key="folder_not_found",
                translation_placeholders={"folder": name},
            )
        item, info = found
        if item["attribute"] != "Container":
            raise BrowseError(
                translation_domain=DOMAIN,
                translation_key="not_a_folder",
                translation_placeholders={"item": name},
            )

        previous = (info["menu_name"], info["menu_layer"])
        await self._api.list_control("Direct_Sel", item["line_id"])

        if not await self._wait_folder_open(previous):
            raise BrowseError(
                translation_domain=DOMAIN,
                translation_key="folder_timeout",
                translation_placeholders={"folder": name},
            )

    async def _wait_folder_open(
        self, previous: tuple[str | None, int], timeout: float = FOLDER_TIMEOUT
    ) -> bool:
        """Wait until the folder changed and the device reset its cursor to line 1.

        Official app observed ~350-660 ms between Direct_Sel and the next
        Get_List_Info.
        """
        deadline = time.monotonic() + timeout
        line = -1
        while time.monotonic() < deadline:
            info = await self._api.async_get_list_info()
            line = info["current_line"]
            if not _is_busy(info):
                changed = (info["menu_name"], info["menu_layer"]) != previous
                if changed and line == 1:
                    return True
                if changed:
                    _LOGGER.debug("Stale pointer: folder changed but line is %s", line)
            await asyncio.sleep(POLL_INTERVAL)
        _LOGGER.warning("Timeout: device stuck at line %s after folder change", line)
        return False

    async def _find(self, name: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
        """Scan the current list for ``name``.

        Returns (item, page info) and leaves the device on the page that holds
        the item, so ``Direct_Sel`` with ``item['line_id']`` can follow at once.
        """
        target = name.strip().lower()

        info = await self._jump_and_read(1)
        if info is None:
            return None
        max_line = info["max_line"]

        for start in range(1, min(max_line, MAX_SCAN_LINES) + 1, DEVICE_PAGE):
            if start > 1:
                info = await self._jump_and_read(start)
            if info is None:
                continue
            for item in info["items"]:
                if item["title"].strip().lower() == target:
                    return item, info
        return None

    # ------------------------------------------------------------------
    # BrowseMedia construction
    # ------------------------------------------------------------------

    def _root(self) -> BrowseMedia:
        current = (self._data.get("input") or "").upper()
        children = [
            BrowseMedia(
                title=f"{name} · active" if sid.upper() == current else name,
                media_class=MediaClass.DIRECTORY,
                media_content_id=_encode([sid]),
                media_content_type="folder",
                can_play=False,
                can_expand=True,
            )
            for sid, name in self._browsable_sources().items()
        ] or [_info_row("No browsable sources")]
        return BrowseMedia(
            title="Yamaha NP560",
            media_class=MediaClass.DIRECTORY,
            media_content_id="root",
            media_content_type="folder",
            can_play=False,
            can_expand=True,
            children_media_class=MediaClass.DIRECTORY,
            children=children,
        )

    async def _page(self, path: list[str], start_at: int) -> BrowseMedia:
        """Fetch up to PAGE_SIZE items from the current list."""
        base = _encode(path)
        kind = source_kind(path[0])
        _LOGGER.debug("Paginating %s starting at index %s", base, start_at)

        info = await self._jump_and_read(start_at)
        if info is None:
            await self._api.list_control("Jump_Line", "1")
            raise BrowseError(
                translation_domain=DOMAIN,
                translation_key="jump_failed",
                translation_placeholders={"line": str(start_at)},
            )

        max_line = info["max_line"]
        menu_name = info["menu_name"] or path[-1]
        layer = info["menu_layer"]
        end_at = min(start_at + PAGE_SIZE, max_line + 1)
        children: list[BrowseMedia] = []

        for idx in range(start_at, end_at, DEVICE_PAGE):
            if idx > start_at:
                info = await self._jump_and_read(idx, retries=5)
                if info is None:
                    _LOGGER.warning("Pagination interrupted at index %s", idx)
                    break
            for item in info["items"]:
                if idx + _line_number(item["line_id"]) - 1 > max_line:
                    continue  # stale line past the end of the list
                children.append(self._child(item, base, kind, layer))

        if not children:
            children.append(_info_row("No items available"))

        if start_at > 1:
            children.insert(
                0,
                _folder_row("‹ Previous page", f"{base}|{max(1, start_at - PAGE_SIZE)}"),
            )
        if end_at <= max_line:
            children.append(_folder_row("Next page ›", f"{base}|{end_at}"))
        if max_line > PAGE_SIZE:
            page = (start_at - 1) // PAGE_SIZE + 1
            pages = (max_line - 1) // PAGE_SIZE + 1
            children.append(
                _info_row(f"Page {page} of {pages} ({max_line} items)", "page_info")
            )
        if len(path) > 1:
            children.insert(0, _folder_row("‹ Back", _encode(path[:-1])))

        return BrowseMedia(
            title=menu_name,
            media_class=MediaClass.DIRECTORY,
            media_content_id=f"{base}|{start_at}" if start_at > 1 else base,
            media_content_type="folder",
            can_play=False,
            can_expand=True,
            children=children,
        )

    @staticmethod
    def _child(item: dict[str, Any], base: str, kind: str, layer: int) -> BrowseMedia:
        child_id = f"{base}/{quote(item['title'], safe='')}"
        if item["attribute"] == "Container":
            is_album = kind == "server" and layer > 4
            return BrowseMedia(
                title=item["title"],
                media_class=MediaClass.ALBUM if is_album else MediaClass.DIRECTORY,
                media_content_id=child_id,
                media_content_type="album" if is_album else "folder",
                can_play=False,
                can_expand=True,
            )
        return BrowseMedia(
            title=item["title"],
            media_class=MediaClass.TRACK,
            media_content_id=child_id,
            media_content_type="station" if kind == "netradio" else MediaType.MUSIC,
            can_play=True,
            can_expand=False,
        )