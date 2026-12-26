"""Async client for the Yamaha NP560 XML remote-control API."""

from __future__ import annotations

import asyncio
import contextlib
import html
import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from collections.abc import Callable
from typing import Any
from xml.sax.saxutils import escape

import aiohttp

from .const import DEFAULT_TIMEOUT, MAX_PRESETS, TUNER_CONTROL_TAG

_ftfy_fix: Callable[[str], str] | None
try:
    from ftfy import fix_text as _ftfy_fix
except ImportError:  # optional; plain text cleanup still works
    _ftfy_fix = None

_LOGGER = logging.getLogger(__name__)

INPUT_NAMES = {
    "AirPlay": "AirPlay",
    "AUX1": "Aux 1",
    "AUX2": "Aux 2",
    "CD": "CD",
    "DIGITAL1": "Digital 1",
    "DIGITAL2": "Digital 2",
    "NET RADIO": "Net Radio",
    "TUNER": "Tuner",
    "USB": "USB",
}
EQ_BANDS = ("low", "mid", "high")


class NetworkPlayerApiError(Exception):
    """Raised when the device cannot be reached or returns an error."""


def _build(path: tuple[str, ...], value: str) -> str:
    """Wrap ``value`` in nested XML tags, e.g. <System><Volume>value</Volume></System>."""
    opening = "".join(f"<{tag}>" for tag in path)
    closing = "".join(f"</{tag}>" for tag in reversed(path))
    return f"{opening}{value}{closing}"


def _to_int(text: str | None) -> int | None:
    if text is None:
        return None
    try:
        return int(float(text.strip()))
    except ValueError:
        return None


# Auto Power Off: the tag was found by probing a CRX-N560D ("2 Hr", "8 Hr", ...).
# The other candidates are fallbacks for firmware variants.
AUTO_POWER_OFF_PATHS: tuple[tuple[str, ...], ...] = (
    ("System", "Power_Control", "Auto_Power_Standby"),
    ("System", "Power_Control", "Auto_Power_Down"),
    ("System", "Power_Control", "Auto_Power_Off"),
    ("System", "Misc", "Auto_Power_Down"),
    ("System", "Misc", "Auto_Power_Off"),
)
_AUTO_OFF_RE = re.compile(r"(\d{1,2})\s*h(?:r|rs|ours?)?", re.ASCII | re.IGNORECASE)


def _parse_auto_power_off(text: str | None) -> str | None:
    """Normalise a device value ("8H", "Off", ...) to "Off" or "<n> h"."""
    if text is None or not text.strip():
        return None
    if text.strip().lower() in ("off", "0"):
        return "Off"
    match = _AUTO_OFF_RE.fullmatch(text.strip()) or re.fullmatch(
        r"(\d{1,2})", text.strip(), re.ASCII
    )
    return f"{int(match.group(1))} h" if match else None


def _lower(text: str | None) -> str | None:
    if text is None or not text.strip():
        return None
    return text.strip().lower()


# Alarm times: exactly HH:MM, 00:00 to 23:59.
ALARM_TIME_RE = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d", re.ASCII)
_DEVICE_TIME_RE = re.compile(r"(\d{1,2}):(\d{1,2})(?::\d{1,2})?", re.ASCII)


def _normalize_time(text: str | None) -> str | None:
    """Return 'HH:MM' (00:00-23:59) or None for anything else, e.g. '24:00'."""
    if not text:
        return None
    match = _DEVICE_TIME_RE.fullmatch(text.strip())
    if not match:
        return None
    normalized = f"{int(match[1]):02d}:{int(match[2]):02d}"
    return normalized if ALARM_TIME_RE.fullmatch(normalized) else None


class NetworkPlayerApiClient:
    """Talk to the Yamaha network player. Stateless apart from a request lock."""

    def __init__(self, host: str, session: aiohttp.ClientSession) -> None:
        self._host = host
        self._session = session
        self._ctrl_url = f"http://{host}/YamahaRemoteControl/ctrl"
        # The device handles only one request at a time reliably.
        self._lock = asyncio.Lock()
        self._auto_off_path: tuple[str, ...] | None = None
        self._auto_off_probed = False

    # ------------------------------------------------------------------ core

    async def _request(self, cmd: str, body: str) -> ET.Element:
        payload = f'<YAMAHA_AV cmd="{cmd}">{body}</YAMAHA_AV>'
        async with self._lock:
            try:
                async with self._session.post(
                    self._ctrl_url,
                    data=payload,
                    timeout=aiohttp.ClientTimeout(total=DEFAULT_TIMEOUT),
                ) as resp:
                    resp.raise_for_status()
                    text = await resp.text()
                root = ET.fromstring(text)
            except (aiohttp.ClientError, TimeoutError, ET.ParseError) as err:
                raise NetworkPlayerApiError(
                    f"{cmd} request to {self._host} failed: {err}"
                ) from err

        rc = root.get("RC")
        if rc not in (None, "0"):
            raise NetworkPlayerApiError(f"Device returned error code {rc}")
        return root

    async def _get_text(self, *path: str) -> str | None:
        root = await self._request("GET", _build(path, "GetParam"))
        node = root.find(f".//{path[-1]}")
        if node is None or node.text is None:
            return None
        return node.text.strip() or None

    async def _put(self, path: tuple[str, ...], value: Any, raw: bool = False) -> None:
        body = str(value) if raw else escape(str(value))
        await self._request("PUT", _build(path, body))

    # --------------------------------------------------------------- getters

    async def async_get_static_info(self) -> dict[str, Any]:
        """Device identity, capabilities and network info (read once)."""
        info: dict[str, Any] = {}
        info.update(await self._async_get_presentation_info())
        info.update(await self._async_get_system_config())
        info.update(await self._async_get_network_info())
        with contextlib.suppress(NetworkPlayerApiError):
            info.update(await self._async_get_network_name())
        with contextlib.suppress(NetworkPlayerApiError):
            info.update(await self._async_get_mac_filter())
        with contextlib.suppress(NetworkPlayerApiError):
            info.update(await self._async_get_destination())
        if "TUNER" in info.get("input_names", {}):
            with contextlib.suppress(NetworkPlayerApiError):
                info.update(await self._async_get_tuner_config())
        with contextlib.suppress(NetworkPlayerApiError):
            info.update(await self.async_get_firmware_update())
        return info

    async def async_get_firmware_update(self) -> dict[str, Any]:
        """Firmware update status as reported by the player (checked once at start-up)."""
        root = await self._request(
            "GET",
            _build(
                ("System", "Misc", "Update", "Yamaha_Network_Site", "Status"),
                "GetParam",
            ),
        )
        status = _txt(root, ".//Status").lower()
        if not status:
            raise NetworkPlayerApiError("Firmware update status missing in response")
        negative = ("unavailable", "not available", "no update", "none", "not")
        return {
            "firmware_update": status,
            "firmware_update_available": "available" in status
            and not any(word in status for word in negative),
        }

    async def _async_get_presentation_info(self) -> dict[str, Any]:
        """Read the UPnP description. Optional: failures are not fatal."""
        url = f"http://{self._host}:8080/MediaRenderer/desc.xml"
        try:
            async with self._session.get(
                url, timeout=aiohttp.ClientTimeout(total=DEFAULT_TIMEOUT)
            ) as resp:
                resp.raise_for_status()
                root = ET.fromstring(await resp.text())
        except (aiohttp.ClientError, TimeoutError, ET.ParseError) as err:
            _LOGGER.debug("Could not read UPnP description: %s", err)
            return {}

        device = root.find(".//{*}device")
        if device is None:
            return {}
        udn = device.findtext("{*}UDN")
        return {
            "network_name": device.findtext("{*}friendlyName"),
            "manufacturer": device.findtext("{*}manufacturer"),
            "udn": udn.strip().removeprefix("uuid:") if udn else None,
            "upc": device.findtext("{*}UPC"),
        }

    async def _async_get_system_config(self) -> dict[str, Any]:
        root = await self._request("GET", _build(("System", "Config"), "GetParam"))
        conf = root.find(".//Config")
        if conf is None:
            raise NetworkPlayerApiError("System config missing in response")

        features = conf.findtext("Feature_Existence") or ""
        input_names = {
            item: INPUT_NAMES.get(item, item.capitalize())
            for item in (part.strip() for part in features.split(","))
            if item
        }

        ranges: dict[str, dict[str, int]] = {}
        for unit in conf.findall(".//Range_and_Step/*"):
            key = "dimmer" if unit.tag == "FL_Dimmer" else unit.tag.lower()
            low = _to_int(unit.findtext("Min"))
            high = _to_int(unit.findtext("Max"))
            step = _to_int(unit.findtext("Step")) or 1
            if low is not None and high is not None and high > low:
                ranges[key] = {"min": low, "max": high, "step": step}

        return {
            "model_name": conf.findtext("Model_Name"),
            "serial_number": conf.findtext("System_ID"),
            "firmware_version": conf.findtext("Version"),
            "input_names": input_names,
            "ranges": ranges,
        }

    async def _async_get_tuner_config(self) -> dict[str, Any]:
        """Tuner capabilities: availability, RDS and the FM range (read once).

        The device reports FM in units of 10 kHz (8750 = 87.50 MHz, step 5 = 50 kHz).
        """
        root = await self._request("GET", _build(("Tuner", "Config"), "GetParam"))
        conf = root.find(".//Config")
        if conf is None:
            raise NetworkPlayerApiError("Tuner config missing in response")

        tuner: dict[str, Any] = {
            "available": _lower(conf.findtext("Feature_Availability")) == "ready",
            "rds": _lower(conf.findtext("RDS")) == "exist",
        }
        fm = conf.find("Range_and_Step/FM")
        if fm is not None:
            low = _to_int(fm.findtext("Min"))
            high = _to_int(fm.findtext("Max"))
            step = _to_int(fm.findtext("Step"))
            if low is not None and high is not None and step:
                tuner["fm_range"] = {
                    "min": low / 100,
                    "max": high / 100,
                    "step": step / 100,
                    "unit": "MHz",
                }
        return {"tuner_config": tuner}

    async def _async_get_network_info(self) -> dict[str, Any]:
        root = await self._request(
            "GET", _build(("System", "Misc", "Network", "Info"), "GetParam")
        )
        info = root.find(".//Info")
        if info is None:
            return {}
        result: dict[str, Any] = {
            tag.lower(): info.findtext(tag)
            for tag in (
                "IP_Address",
                "Subnet_Mask",
                "Default_Gateway",
                "DNS_Server_1",
                "DNS_Server_2",
            )
        }
        mac = (info.findtext("MAC_Address") or "").strip()
        if mac:
            result["mac_address"] = ":".join(
                mac[i : i + 2] for i in range(0, len(mac), 2)
            )
        with contextlib.suppress(NetworkPlayerApiError):
            ip_root = await self._request(
                "GET", _build(("System", "Misc", "Network", "IP"), "GetParam")
            )
            ip_node = ip_root.find(".//IP")
            dhcp = (ip_node.findtext("DHCP") or "").strip() if ip_node is not None else ""
            if dhcp:
                result["dhcp"] = dhcp
        return result

    async def _async_get_network_name(self) -> dict[str, Any]:
        """The network name shown in the Yamaha app and set by "Rename" on the Web Control page."""
        name = await self._get_text("System", "Misc", "Network", "Network_Name")
        return {"network_name": name} if name else {}

    async def _async_get_mac_filter(self) -> dict[str, Any]:
        """Status of the MAC address filter (read-only: configured by the Yamaha app)."""
        root = await self._request(
            "GET",
            _build(("System", "Misc", "Network", "MAC_Address_Filter"), "GetParam"),
        )
        node = root.find(".//MAC_Address_Filter")
        if node is None:
            return {}
        mode = (node.findtext("Mode") or "").strip()
        addresses = []
        for raw in (child.text or "" for child in node.findall("Address/*")):
            raw = raw.strip()
            if raw and set(raw) != {"0"}:
                addresses.append(":".join(raw[i : i + 2] for i in range(0, len(raw), 2)))
        return {
            "mac_filter_mode": mode or None,
            "mac_filter_addresses": ", ".join(addresses),
        }

    async def _async_get_destination(self) -> dict[str, Any]:
        """The market/region code the player was set up for (System/Service/Info)."""
        root = await self._request(
            "GET", _build(("System", "Service", "Info"), "GetParam")
        )
        destination = _txt(root, ".//Destination")
        return {"destination": destination} if destination else {}

    async def set_network_name(self, name: str) -> None:
        """Rename the player (1-15 characters, as on the Web Control "Rename" page)."""
        await self._put(("System", "Misc", "Network", "Network_Name"), name)

    async def async_get_basic_status(self) -> dict[str, Any]:
        """Power, sleep, mute, input and volume."""
        root = await self._request(
            "GET", _build(("System", "Basic_Status"), "GetParam")
        )
        status: dict[str, Any] = {
            "power": None,
            "sleep": None,
            "mute": None,
            "input": None,
            "volume": None,
        }
        for node in root.iter():
            text = (node.text or "").strip()
            if node.tag == "Lvl":
                status["volume"] = _to_int(text or node.findtext("Val"))
            elif not text:
                continue
            elif node.tag == "Power":
                status["power"] = text.lower()
            elif node.tag == "Sleep":
                status["sleep"] = text.lower()
            elif node.tag == "Mute":
                status["mute"] = text.lower()
            elif node.tag == "Input_Sel":
                status["input"] = text
        return status

    async def async_get_sound(self) -> dict[str, Any]:
        """Equalizer, balance, enhancer and display dimmer."""
        return {
            "eq_low": _to_int(
                await self._get_text("System", "Sound", "Equalizer", "Low")
            ),
            "eq_mid": _to_int(
                await self._get_text("System", "Sound", "Equalizer", "Mid")
            ),
            "eq_high": _to_int(
                await self._get_text("System", "Sound", "Equalizer", "High")
            ),
            "balance": _to_int(await self._get_text("System", "Sound", "Balance")),
            "enhancer": _lower(await self._get_text("System", "Sound", "Enhancer")),
            "dimmer": _to_int(
                await self._get_text("System", "Misc", "Display", "FL_Dimmer")
            ),
        }

    async def async_get_settings(self) -> dict[str, Any]:
        """Standby mode and firmware update status."""
        return {
            "auto_power_off": await self._async_get_auto_power_off(),
            "standby_mode": _lower(
                await self._get_text("System", "Power_Control", "Saving")
            ),
            "firmware_update": _lower(
                await self._get_text(
                    "System", "Misc", "Update", "Yamaha_Network_Site", "Status"
                )
            ),
        }

    async def _async_get_auto_power_off(self) -> str | None:
        """Read Auto Power Off; the (undocumented) command is probed once."""
        paths = (
            (self._auto_off_path,)
            if self._auto_off_path
            else (() if self._auto_off_probed else AUTO_POWER_OFF_PATHS)
        )
        for path in paths:
            try:
                value = _parse_auto_power_off(await self._get_text(*path))
            except NetworkPlayerApiError:
                continue
            if value is not None:
                self._auto_off_path = path
                self._auto_off_probed = True
                return value
        self._auto_off_probed = True
        return None

    async def async_get_timer(self) -> dict[str, Any]:
        """Alarm timer."""
        mode = _lower(await self._get_text("System", "Misc", "Timer", "Mode"))
        root = await self._request(
            "GET", _build(("System", "Misc", "Timer", "Param"), "GetParam")
        )
        param = root.find(".//Param")
        start = repeat = volume = None
        if param is not None:
            start = _normalize_time(param.findtext("Start_Time"))
            repeat = _lower(param.findtext("Repeat"))
            vol_node = param.find("Volume")
            if vol_node is not None:
                volume = _to_int(
                    vol_node.findtext("Lvl")
                    or (vol_node[0].text if len(vol_node) else vol_node.text)
                )
        return {
            "timer_mode": mode,
            "timer_start": start,
            "timer_repeat": repeat,
            "timer_volume": volume,
        }

    # --------------------------------------------------------------- setters

    async def set_power(self, state: bool) -> None:
        await self._put(
            ("System", "Power_Control", "Power"), "On" if state else "Standby"
        )

    async def set_mute(self, state: bool) -> None:
        await self._put(("System", "Volume", "Mute"), "On" if state else "Off")

    async def set_volume(self, value: int) -> None:
        await self._put(("System", "Volume", "Lvl"), int(value))

    async def step_volume(self, direction: str) -> None:
        """direction is 'Up' or 'Down'."""
        await self._put(("System", "Volume", "Lvl"), direction)

    async def set_source(self, source: str) -> None:
        await self._put(("System", "Input", "Input_Sel"), source)

    async def set_clock(self, now: datetime) -> None:
        await self._put(
            ("System", "Misc", "Clock", "Param"), now.strftime("%Y:%m:%d:%H:%M:%S")
        )

    async def send_remote_signal(self, code: str) -> None:
        """Send a remote-control key as an 8-digit hex code (as the IR remote would)."""
        await self._put(("System", "Misc", "Remote_Signal", "Receive", "Code"), code)

    async def toggle_cd_tray(self) -> None:
        await self._put(("System", "Misc", "Tray"), "Open/Close")

    async def set_sleep_timer(self, value: str) -> None:
        await self._put(("System", "Power_Control", "Sleep"), value)

    async def set_enhancer(self, state: bool) -> None:
        await self._put(("System", "Sound", "Enhancer"), "On" if state else "Off")

    async def set_auto_power_off(self, option: str) -> None:
        """Set Auto Power Off to "Off" or "<n> h" (device format: "Off", "2 Hr", ...)."""
        path = self._auto_off_path or AUTO_POWER_OFF_PATHS[0]
        value = "Off" if option.lower() == "off" else f"{int(option.split()[0])} Hr"
        await self._put(path, value)

    async def set_standby_mode(self, mode: str) -> None:
        await self._put(("System", "Power_Control", "Saving"), mode.capitalize())

    async def set_equalizer(self, band: str, value: int) -> None:
        if band not in EQ_BANDS:
            raise ValueError(f"Unknown equalizer band: {band}")
        await self._put(("System", "Sound", "Equalizer", band.capitalize()), int(value))

    async def set_balance(self, value: int) -> None:
        await self._put(("System", "Sound", "Balance"), int(value))

    async def set_dimmer(self, value: int) -> None:
        await self._put(("System", "Misc", "Display", "FL_Dimmer"), int(value))

    async def set_alarm_param(self, start_time: str, volume: int, repeat: str) -> None:
        if not ALARM_TIME_RE.fullmatch(start_time):
            raise ValueError(f"Invalid alarm time: {start_time!r}")
        body = (
            f"<Start_Time>{escape(start_time)}</Start_Time>"
            f"<Volume><Lvl>{int(volume)}</Lvl></Volume>"
            f"<Repeat>{escape(repeat.capitalize())}</Repeat>"
        )
        await self._put(("System", "Misc", "Timer", "Param"), body, raw=True)

    async def set_alarm_mode(self, state: bool) -> None:
        await self._put(("System", "Misc", "Timer", "Mode"), "On" if state else "Off")

    # ------------------------------------------------------- media / browsing

    async def async_get_play_info(self, tag: str) -> dict[str, Any]:
        """Now-playing info. The tuner has its own tree, every other source uses Player."""
        if tag == "TUNER":
            root = await self._request(
                "GET", _build(("Tuner", "Play_Info"), "GetParam")
            )
            result = _empty_play()
            info = root.find(".//Play_Info")
            if info is not None:
                _parse_tuner(info, result)
            return result

        root = await self._request("GET", _build(("Player", "Play_Info"), "GetParam"))
        result = _empty_play()
        info = root.find(".//Play_Info")
        if info is not None:
            _parse_player(info, result, self._host, netradio=tag == "NET_RADIO")
        return result

    async def async_get_list_info(self) -> dict[str, Any]:
        """Current browse list of NET RADIO / SERVER."""
        root = await self._request("GET", _build(("Player", "List_Info"), "GetParam"))
        result: dict[str, Any] = {
            "menu_name": None,
            "menu_layer": 1,
            "menu_status": None,
            "current_line": 1,
            "max_line": 1,
            "items": [],
        }
        info = root.find(".//List_Info")
        if info is None:
            return result

        result["menu_name"] = clean_text(info.findtext("Menu_Name")) or None
        result["menu_layer"] = _to_int(info.findtext("Menu_Layer")) or 1
        result["menu_status"] = _lower(info.findtext("Menu_Status"))
        cursor = info.find("Cursor_Position")
        if cursor is not None:
            result["current_line"] = _to_int(cursor.findtext("Current_Line")) or 1
            result["max_line"] = _to_int(cursor.findtext("Max_Line")) or 1
        listing = info.find("Current_List")
        if listing is not None:
            for line in listing:
                title = clean_text(line.findtext("Txt"))
                if line.tag.startswith("Line_") and title:
                    result["items"].append(
                        {
                            "line_id": line.tag,
                            "title": title,
                            "attribute": (line.findtext("Attribute") or "").strip(),
                        }
                    )
        return result

    async def list_control(self, action: str, value: str) -> None:
        """action: Jump_Line, Direct_Sel (value 'Line_n'), Cursor ('Return') or Page ('Up'/'Down')."""
        await self._put(("Player", "List_Control", action), value)

    async def start_playback(self) -> None:
        await self._put(("Player", "Play_Control", "Playback"), "Play")

    async def player_control(self, command: str) -> None:
        """Player control.

        Stop, Pause, Play, Prev, Next, Fast_Reverse_Start, Fast_Forward_Start,
        Fast_Reverse_End, Fast_Forward_End (any capitalisation).
        """
        value = "_".join(part.capitalize() for part in command.split("_"))
        await self._put(("Player", "Play_Control", "Playback"), value)

    async def set_playback(self, tag: str, command: str) -> None:
        """Transport command for the active player source."""
        await self.player_control(command)

    async def set_shuffle(self) -> None:
        """Send Shuffle command (the device only toggles)."""
        await self._put(("Player", "Play_Control", "Play_Mode", "Shuffle"), "Toggle")

    async def set_repeat(self) -> None:
        """Send Repeat command (the device only toggles)."""
        await self._put(("Player", "Play_Control", "Play_Mode", "Repeat"), "Toggle")

    async def async_set_repeat_mode(self, tag: str, wanted: str) -> None:
        """Toggle until the player reports ``wanted`` ('off' / 'one' / 'all')."""
        for _ in range(3):
            await self.set_repeat()
            await asyncio.sleep(0.5)
            if (await self.async_get_play_info(tag)).get("repeat") == wanted:
                return

    async def set_tuner_preset(self, preset: int, band: str = "FM") -> None:
        band = (band or "FM").upper()
        await self._put(
            (TUNER_CONTROL_TAG, "Play_Control", "Preset", band, "Preset_Sel"),
            int(preset),
        )

    async def async_get_tuner_fm_frequency(self) -> float | None:
        """Current FM frequency in MHz (device reports 10 kHz units: 9850 -> 98.50)."""
        root = await self._request(
            "GET",
            _build((TUNER_CONTROL_TAG, "Play_Control", "Tuning", "FM"), "GetParam"),
        )
        raw = _to_int(root.findtext(".//Freq"))
        return None if raw is None else raw / 100

    async def set_tuner_fm_frequency(self, frequency: str | float) -> None:
        """Set FM frequency. Format: 100.50 -> 10050"""
        raw = round(float(frequency) * 100)
        await self._put(
            (TUNER_CONTROL_TAG, "Play_Control", "Tuning", "FM", "Freq"), raw
        )

    async def async_get_tuner_preset(self, band: str) -> int | None:
        """Currently selected preset number of ``band`` (None = no preset)."""
        band = band.upper()
        root = await self._request(
            "GET",
            _build(
                (TUNER_CONTROL_TAG, "Play_Control", "Preset", band, "Preset_Sel"),
                "GetParam",
            ),
        )
        number = _to_int(root.findtext(".//Preset_Sel"))
        return number if number else None

    async def async_get_tuner_presets(self, band: str) -> dict[int, str]:
        """Stored presets of ``band`` as {number: label}; empty slots are left out."""
        return (await self.async_get_tuner_preset_table(band))[0]

    async def async_get_tuner_preset_table(
        self, band: str
    ) -> tuple[dict[int, str], int]:
        """Stored presets of ``band`` and the number of slots the player reports."""
        band = band.upper()
        root = await self._request(
            "GET",
            _build(
                (TUNER_CONTROL_TAG, "Play_Control", "Preset", band, "Preset_Sel_Item"),
                "GetParam",
            ),
        )
        items = root.find(f".//{band}/Preset_Sel_Item")
        if items is None:
            return {}, 0
        return parse_presets(items), min(len(items), MAX_PRESETS)

    async def async_get_tuner_band(self) -> str | None:
        """Active tuner band ('FM' / 'DAB' / 'AM')."""
        root = await self._request(
            "GET", _build((TUNER_CONTROL_TAG, "Play_Control", "Band"), "GetParam")
        )
        return _txt(root, ".//Band").upper() or None

    async def set_tuner_band(self, band: str) -> None:
        await self._put((TUNER_CONTROL_TAG, "Play_Control", "Band"), band.upper())

    async def set_tuner_search(self, band: str, direction: str) -> None:
        """Send tuner search command.

        FM: Up / Down (step) or Auto Up / Auto Down (seek the next station).
        DAB: Up / Auto Up -> next service, Down / Auto Down -> previous service.
        """
        if band == "FM":
            await self._put(
                (TUNER_CONTROL_TAG, "Play_Control", "Tuning", "FM", "Freq"),
                str(direction).title(),
            )
        elif band == "DAB":
            if direction in ("Up", "Auto Up"):
                direction = "Next"
            elif direction in ("Down", "Auto Down"):
                direction = "Prev"
            await self._put(
                (TUNER_CONTROL_TAG, "Play_Control", "Service"), str(direction).title()
            )
        else:
            _LOGGER.warning("Unknown tuner band: %s", band)


_PRESET_TAG_RE = re.compile(r"(\d+)$")
_PRESET_TEXT_RE = re.compile(r"^\s*(\d+)\s*[:.\-]\s*(.*)$")
_EMPTY_PRESET = frozenset(
    {"", "-", "--", "---", "not used", "empty", "no preset", "unused"}
)


def parse_presets(items: ET.Element) -> dict[int, str]:
    """Stored presets from <Preset_Sel_Item>. Entries read like '1 : FM 95.40 MHz'.

    The number comes from the text ('N : ...') or, failing that, the tag (Item_N)
    or the position. Slots without a station are skipped.
    """
    presets: dict[int, str] = {}
    for index, item in enumerate(items, start=1):
        text = clean_text(item.text)
        number = index
        if match := _PRESET_TEXT_RE.match(text):
            number, text = int(match.group(1)), match.group(2).strip()
        elif match := _PRESET_TAG_RE.search(item.tag):
            number = int(match.group(1))
        label = re.sub(r"^(FM|DAB|AM)\s+", "", text).strip()
        if label.lower() in _EMPTY_PRESET or not 1 <= number <= MAX_PRESETS:
            continue
        presets[number] = label
    return presets


# ---------------------------------------------------------------- parsing


# Control characters, and the invisible format characters that can reorder or hide
# text (zero-width, bidi overrides/isolates, BOM, line and paragraph separators).
_UNSAFE_TEXT_RE = re.compile(
    "[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u2064\u2066-\u2069\ufeff]"
)
MAX_TEXT_LENGTH = 200


def clean_text(text: str | None, limit: int = MAX_TEXT_LENGTH) -> str:
    """Text from the player, made safe to show.

    Repairs mojibake (Ã¶ -> ö), decodes HTML entities, drops control and invisible
    direction characters, folds whitespace to single spaces and bounds the length.
    """
    if not text:
        return ""
    with contextlib.suppress(UnicodeEncodeError, UnicodeDecodeError):
        text = text.encode("latin-1").decode("utf-8")
    if _ftfy_fix is not None:
        text = _ftfy_fix(text)
    text = _UNSAFE_TEXT_RE.sub("", html.unescape(text))
    return " ".join(text.split())[:limit]


def _txt(node: ET.Element | None, path: str) -> str:
    target = node.find(path) if node is not None else None
    return clean_text(target.text) if target is not None else ""


def _asserted(node: ET.Element | None, path: str) -> bool | None:
    value = _txt(node, path).lower()
    if not value:
        return None
    return value in ("assert", "on", "true", "1")


_DAB_BLOCKS: dict[int, str] = {
    174928: "5A",
    176640: "5B",
    178352: "5C",
    180064: "5D",
    181936: "6A",
    183648: "6B",
    185360: "6C",
    187072: "6D",
    188928: "7A",
    190640: "7B",
    192352: "7C",
    194064: "7D",
    195936: "8A",
    197648: "8B",
    199360: "8C",
    201072: "8D",
    202928: "9A",
    204640: "9B",
    206352: "9C",
    208064: "9D",
    209936: "10A",
    211648: "10B",
    213360: "10C",
    215072: "10D",
    216928: "11A",
    218640: "11B",
    220352: "11C",
    222064: "11D",
    223936: "12A",
    225648: "12B",
    227360: "12C",
    229072: "12D",
    230784: "13A",
    232496: "13B",
    234208: "13C",
    235776: "13D",
    237488: "13E",
    239200: "13F",
}


def dab_block(mhz: float) -> str:
    """DAB channel block for a frequency in MHz (174.928 -> '5A'); else 'x.xxx MHz'."""
    return _DAB_BLOCKS.get(round(mhz * 1000), f"{mhz:.3f} MHz")


def format_frequency(
    band: str | None, value: float, unit: str | None = "MHz", with_band: bool = True
) -> str:
    """FM: 2 decimals, DAB: 3 decimals, AM: none (e.g. 'FM 98.50 MHz')."""
    digits = {"FM": 2, "DAB": 3}.get(band or "", 0 if unit == "kHz" else 2)
    text = f"{value:.{digits}f}"
    return f"{band} {text} {unit}" if band and with_band else f"{text} {unit}"


def _empty_play() -> dict[str, Any]:
    return {
        "meta": {},
        "position": None,
        "duration": None,
        "track": None,
        "total_tracks": None,
        "shuffle": None,
        "repeat": None,
        "playback": None,
        "frequency": None,
        "preset": None,
        "band": None,
        "freq_value": None,
        "freq_unit": None,
        "tuned": None,
        "dab": {},
        "art_url": None,
        "raw": {},
    }


def _parse_tuner(info: ET.Element, result: dict[str, Any]) -> None:
    band = _txt(info, "Band").upper()
    result["band"] = band or None
    meta = result["meta"]

    def put(key: str, value: str) -> None:
        if value:
            meta[key] = value

    if (fm := info.find("FM")) is not None and band in ("", "FM"):
        result["band"] = "FM"
        result["preset"] = _txt(fm, "Preset/Preset_Sel") or None
        raw = _to_int(_txt(fm, "Tuning/Freq"))
        if raw is not None:
            result.update(freq_value=raw / 100, freq_unit="MHz")
        result["tuned"] = _asserted(fm, "Signal_Info/Tuned")
        put("genre", _txt(fm, "Meta_Info/Program_Type"))
        put("station", _txt(fm, "Meta_Info/Program_Service"))
        put("song", _txt(fm, "Meta_Info/Radio_Text_A"))
        put("description", _txt(fm, "Meta_Info/Radio_Text_B"))
    elif (am := info.find("AM")) is not None and band in ("", "AM"):
        result["band"] = "AM"
        result["preset"] = _txt(am, "Preset/Preset_Sel") or None
        raw = _to_int(_txt(am, "Tuning/Freq"))
        if raw is not None:
            result.update(freq_value=raw, freq_unit="kHz")
        result["tuned"] = _asserted(am, "Signal_Info/Tuned")
    elif (dab := info.find("DAB")) is not None:
        result["band"] = "DAB"
        result["preset"] = _txt(dab, "Preset/Preset_Sel") or None
        sig = dab.find("Signal_Info")
        raw = _to_int(_txt(sig, "Freq"))
        if raw is not None:
            result.update(freq_value=raw / 1000, freq_unit="MHz")
        off_air = _txt(sig, "Off_Air").lower()
        result["tuned"] = (off_air == "negate") if off_air else None
        result["dab"] = {
            "id": _txt(dab, "ID"),
            "status": _txt(dab, "Status"),
            "quality": _to_int(_txt(sig, "Quality")),
            "bitrate": _to_int(_txt(sig, "Bit_Rate")),
            "category": _txt(sig, "Category"),
            "audio_mode": _txt(sig, "Audio_Mode"),
            "plus": _asserted(sig, "DAB_PLUS"),
            "channel": _txt(dab, "Meta_Info/Ch_Label"),
            "ensemble": _txt(dab, "Meta_Info/Ensemble_Label"),
        }
        put("genre", _txt(dab, "Meta_Info/Program_Type"))
        put("station", _txt(dab, "Meta_Info/Service_Label"))
        put("song", _txt(dab, "Meta_Info/DLS"))

    if result["freq_value"] is not None and result["band"]:
        result["frequency"] = format_frequency(
            result["band"], result["freq_value"], result["freq_unit"]
        )
    result["playback"] = (
        "play" if result["tuned"] else "stop" if result["tuned"] is False else None
    )
    result["raw"] = _leaf_tags(info)
    _LOGGER.debug("Tuner play info: %s", result["raw"])


def _parse_player(
    info: ET.Element, result: dict[str, Any], host: str, netradio: bool = False
) -> None:
    meta = result["meta"]
    for tag, key in (("Artist", "artist"), ("Album", "album"), ("Song", "song")):
        if value := _txt(info, f"Meta_Info/{tag}") or _txt(info, tag):
            meta[key] = value
    # AirPlay and some firmware versions use other tag names (e.g. Artist_Name,
    # Track_Name, Title): fall back to any leaf tag that looks like one.
    for node in info.iter():
        text = clean_text(node.text)
        name = node.tag.lower()
        if (
            len(node)
            or not text
            or any(w in name for w in ("number", "total", "time", "url"))
        ):
            continue
        if "artist" in name:
            meta.setdefault("artist", text)
        elif "album" in name:
            meta.setdefault("album", text)
        elif any(w in name for w in ("song", "title", "track")):
            meta.setdefault("song", text)
    if netradio:
        # Streams report the station as "Artist" and "Artist - Title" as "Song".
        if station := meta.pop("artist", None):
            meta["station"] = station
        # Keep "Artist - Title" together as the song; the split parts are only
        # used for the cover lookup.
        song = meta.get("song", "")
        if " - " in song:
            artist, _, title = song.partition(" - ")
            meta["track_artist"], meta["track_title"] = artist.strip(), title.strip()
    result["playback"] = _playback_state(_txt(info, "Playback_Info"))
    result["position"] = _to_int(_txt(info, "Play_Time"))
    result["duration"] = _to_int(_txt(info, "Total_Time"))
    result["track"] = _to_int(_txt(info, "Track_Number"))
    result["total_tracks"] = _to_int(_txt(info, "Total_Tracks"))
    shuffle = (_txt(info, "Play_Mode/Shuffle") or _txt(info, "Shuffle")).lower()
    if shuffle:
        result["shuffle"] = shuffle not in ("off", "false", "0")
    repeat = (_txt(info, "Play_Mode/Repeat") or _txt(info, "Repeat")).lower()
    if repeat:
        result["repeat"] = repeat
    art_format = _txt(info, "Album_ART/Format").upper()
    # "YMF" is the player's own encrypted picture format: nothing can display it.
    if (
        url := _txt(info, "Album_ART/URL") or _txt(info, ".//URL")
    ) and art_format != "YMF":
        result["art_url"] = f"http://{host}{url}" if url.startswith("/") else url
    result["raw"] = _leaf_tags(info)
    _LOGGER.debug("Player play info: %s", result["raw"])


def _leaf_tags(info: ET.Element) -> dict[str, str]:
    return {
        n.tag.lower(): clean_text(n.text)
        for n in info.iter()
        if len(n) == 0 and n.text and n.text.strip()
    }


_META_KEYS = {
    "Artist": "artist",
    "Station": "song",
    "Radio_Text_A": "song",
    "Album": "album",
    "Song": "song",
    "Track": "song",
    "Program_Service": "station",
    "Program_Type": "genre",
    "Radio_Text_B": "description",
}
_KINDS = {
    "NETRADIO": "netradio",
    "SERVER": "server",
    "SPOTIFY": "spotify",
    "TUNER": "tuner",
    "USB": "usb",
    "CD": "cd",
    "AIRPLAY": "airplay",
}
PLAY_INFO_KINDS = {"spotify", "netradio", "server", "tuner", "cd", "usb", "airplay"}


def _playback_state(text: str | None) -> str | None:
    value = (text or "").strip().lower()
    if value in ("play", "assert"):
        return "play"
    if value == "pause":
        return "pause"
    return "stop" if value else None


def source_kind(input_id: str | None) -> str:
    """'NET RADIO' / 'NET_RADIO' -> 'netradio'; unknown inputs -> 'other'."""
    key = (input_id or "").upper().replace(" ", "").replace("_", "")
    return _KINDS.get(key, "other")


def source_tag(input_id: str) -> str:
    """Input id -> XML element name ('NET RADIO' -> 'NET_RADIO')."""
    return input_id.replace(" ", "_")
