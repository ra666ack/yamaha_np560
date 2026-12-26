"""A fake Yamaha NP560 speaking the XML remote-control protocol."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Any

DESC_XML = """<?xml version="1.0"?>
<root xmlns="urn:schemas-upnp-org:device-1-0"><device>
<friendlyName>Living Room</friendlyName><manufacturer>Yamaha Corporation</manufacturer>
<modelName>CRX-N560D</modelName><serialNumber>SER123</serialNumber>
<UDN>uuid:1234</UDN><UPC>0001</UPC></device></root>"""

SYSTEM_CONFIG = """<Config><Model_Name>CRX-N560D</Model_Name><System_ID>SER123</System_ID>
<Version>1.2.3</Version>
<Feature_Existence>TUNER,CD,NET RADIO,SPOTIFY,USB,AirPlay,SERVER,AUX1</Feature_Existence>
<Range_and_Step><Volume><Min>0</Min><Max>60</Max><Step>1</Step></Volume>
<Balance><Min>-10</Min><Max>10</Max><Step>1</Step></Balance>
<FL_Dimmer><Min>0</Min><Max>3</Max><Step>1</Step></FL_Dimmer>
<Bad><Min>1</Min><Max>1</Max></Bad></Range_and_Step></Config>"""

TUNER_CONFIG = """<Config><Feature_Availability>Ready</Feature_Availability><RDS>Exist</RDS>
<Range_and_Step><FM><Min>8750</Min><Max>10800</Max><Step>5</Step></FM></Range_and_Step></Config>"""

NETWORK_INFO = """<Info><IP_Address>192.168.1.50</IP_Address><Subnet_Mask>255.255.255.0</Subnet_Mask>
<Default_Gateway>192.168.1.1</Default_Gateway><DNS_Server_1>1.1.1.1</DNS_Server_1>
<DNS_Server_2>8.8.8.8</DNS_Server_2><MAC_Address>AABBCCDDEEFF</MAC_Address></Info>"""

NETWORK_IP = """<IP><DHCP>Off</DHCP><IP_Address>192.168.1.50</IP_Address>
<Subnet_Mask>255.255.255.0</Subnet_Mask><Default_Gateway>192.168.1.1</Default_Gateway>
<DNS_Server_1>1.1.1.1</DNS_Server_1><DNS_Server_2>8.8.8.8</DNS_Server_2></IP>"""

MAC_ADDRESS_FILTER = """<MAC_Address_Filter><Mode>Off</Mode><Address>
<Number_1>000000000000</Number_1><Number_2>AABBCCDDEEFF</Number_2>
<Number_3>000000000000</Number_3><Number_4>000000000000</Number_4>
<Number_5>000000000000</Number_5></Address></MAC_Address_Filter>"""

SERVICE_INFO = """<Info><Destination>BG</Destination></Info>"""

FM_PLAY = """<Play_Info><Feature_Availability>Ready</Feature_Availability><Band>FM</Band>
<FM><Preset><Preset_Sel>3</Preset_Sel></Preset><Tuning><Freq>9850</Freq></Tuning>
<Signal_Info><Tuned>Assert</Tuned></Signal_Info>
<Meta_Info><Program_Type>Pop</Program_Type><Program_Service>RADIO X</Program_Service>
<Radio_Text_A>Artist - Song</Radio_Text_A><Radio_Text_B>Hello</Radio_Text_B></Meta_Info></FM></Play_Info>"""

DAB_PLAY = """<Play_Info><Band>DAB</Band><DAB><ID>C221</ID><Status>Ready</Status>
<Preset><Preset_Sel>2</Preset_Sel></Preset>
<Signal_Info><Freq>174928</Freq><Off_Air>Negate</Off_Air><Quality>87</Quality>
<Bit_Rate>128</Bit_Rate><Category>Primary</Category><Audio_Mode>Stereo</Audio_Mode>
<DAB_PLUS>Assert</DAB_PLUS></Signal_Info>
<Meta_Info><Ch_Label>12B</Ch_Label><Ensemble_Label>BBC</Ensemble_Label>
<Service_Label>BBC R2</Service_Label><Program_Type>Pop</Program_Type><DLS>Now playing</DLS>
</Meta_Info></DAB></Play_Info>"""

AM_PLAY = """<Play_Info><Band>AM</Band><AM><Preset><Preset_Sel>1</Preset_Sel></Preset>
<Tuning><Freq>909</Freq></Tuning><Signal_Info><Tuned>Negate</Tuned></Signal_Info></AM></Play_Info>"""

PLAYER_PLAY = """<Play_Info><Playback_Info>Play</Playback_Info><Play_Time>10</Play_Time>
<Total_Time>200</Total_Time><Track_Number>2</Track_Number><Total_Tracks>9</Total_Tracks>
<Play_Mode><Shuffle>On</Shuffle><Repeat>All</Repeat></Play_Mode>
<Meta_Info><Artist>The Artist</Artist><Album>The Album</Album><Song>The Song</Song></Meta_Info>
<Album_ART><URL>/YamahaRemoteControl/art.jpg</URL></Album_ART></Play_Info>"""

NETRADIO_PLAY = """<Play_Info><Playback_Info>Play</Playback_Info>
<Meta_Info><Artist>Bayern 1</Artist><Album></Album><Song>Queen - Radio Ga Ga</Song></Meta_Info></Play_Info>"""

LIST_INFO = """<List_Info><Menu_Status>Ready</Menu_Status><Menu_Layer>2</Menu_Layer>
<Menu_Name>Stations</Menu_Name><Cursor_Position><Current_Line>1</Current_Line>
<Max_Line>3</Max_Line></Cursor_Position><Current_List>
<Line_1><Txt>Folder</Txt><Attribute>Container</Attribute></Line_1>
<Line_2><Txt>Station A</Txt><Attribute>Item</Attribute></Line_2>
<Line_3><Txt></Txt><Attribute>Item</Attribute></Line_3></Current_List></List_Info>"""

PRESETS = """<FM><Preset_Sel_Item><Item_1>1 : FM 95.40 MHz</Item_1>
<Item_2>2 : </Item_2><Item_3>3 : FM 98.50 MHz</Item_3></Preset_Sel_Item></FM>"""

PRESETS_DAB = """<DAB><Preset_Sel_Item><Item_1>1 : DAB BBC R2</Item_1></Preset_Sel_Item></DAB>"""


class FakeDevice:
    """State plus an XML dispatcher. ``handle`` returns (status, text)."""

    def __init__(self) -> None:
        self.state: dict[str, Any] = {
            "power": "On",
            "input": "NET RADIO",
            "volume": 20,
            "mute": "Off",
            "sleep": "Off",
            "eq_low": 1,
            "eq_mid": 0,
            "eq_high": -1,
            "balance": 2,
            "enhancer": "On",
            "dimmer": 2,
            "saving": "Normal",
            "auto_off": "8 Hr",
            "update": "Unavailable",
            "timer_mode": "Off",
            "timer_start": "06:30",
            "timer_repeat": "Once",
            "timer_volume": 15,
            "band": "FM",
            "fm_freq": 9850,
            "preset": 3,
            "play": PLAYER_PLAY,
            "network_name": "Living Room",
        }
        self.puts: list[tuple[tuple[str, ...], str]] = []
        self.fail = False  # every request -> HTTP 500
        self.fail_paths: set[tuple[str, ...]] = set()
        self.rc_paths: dict[tuple[str, ...], str] = {}
        self.garbage = False
        self.no_tuner_config = False
        self.no_desc = False
        self.requests: list[tuple[str, tuple[str, ...]]] = []

    # ------------------------------------------------------------ plumbing

    def handle(self, body: str) -> tuple[int, str]:
        if self.fail:
            return 500, ""
        if self.garbage:
            return 200, "<not-xml"
        root = ET.fromstring(body)
        cmd = root.get("cmd", "")
        path: list[str] = []
        node = root
        while len(node):
            node = node[0]
            path.append(node.tag)
        key = tuple(path)
        self.requests.append((cmd, key))
        if key in self.fail_paths:
            return 200, '<YAMAHA_AV RC="3"></YAMAHA_AV>'
        if cmd == "PUT":
            return self._put(root, key, node)
        inner = self._get(key)
        if inner is None:
            return 200, '<YAMAHA_AV RC="4"></YAMAHA_AV>'
        return 200, f'<YAMAHA_AV RC="0">{inner}</YAMAHA_AV>'

    @staticmethod
    def _wrap(path: tuple[str, ...], value: Any) -> str:
        return (
            "".join(f"<{p}>" for p in path)
            + str(value)
            + "".join(f"</{p}>" for p in reversed(path))
        )

    def _put(self, root: ET.Element, key: tuple[str, ...], leaf: ET.Element) -> tuple[int, str]:
        text = (leaf.text or "").strip()
        self.puts.append((key, text))
        s = self.state
        if key == ("System", "Power_Control", "Power"):
            s["power"] = "On" if text == "On" else "Standby"
        elif key == ("System", "Volume", "Mute"):
            s["mute"] = text
        elif key == ("System", "Volume", "Lvl"):
            if text.isdigit():
                s["volume"] = int(text)
        elif key == ("System", "Input", "Input_Sel"):
            s["input"] = text
        elif key[:3] == ("System", "Sound", "Equalizer"):
            s["eq_" + key[3].lower()] = int(text)
        elif key == ("System", "Sound", "Balance"):
            s["balance"] = int(text)
        elif key == ("System", "Sound", "Enhancer"):
            s["enhancer"] = text
        elif key == ("Tuner", "Play_Control", "Band"):
            s["band"] = text
        elif key[:4] == ("Tuner", "Play_Control", "Tuning", "FM") and text.isdigit():
            s["fm_freq"] = int(text)
        elif key[:3] == ("Tuner", "Play_Control", "Preset") and text.isdigit():
            s["preset"] = int(text)
        elif key == ("System", "Misc", "Timer", "Mode"):
            s["timer_mode"] = text
        elif key[:4] == ("System", "Misc", "Timer", "Param"):
            s["timer_start"] = (root.findtext(".//Start_Time") or "06:30")
            s["timer_volume"] = int(root.findtext(".//Lvl") or 0)
            s["timer_repeat"] = root.findtext(".//Repeat") or "Once"
        elif key == ("System", "Misc", "Display", "FL_Dimmer"):
            s["dimmer"] = int(text)
        elif key == ("System", "Power_Control", "Saving"):
            s["saving"] = text
        elif key == ("System", "Power_Control", "Auto_Power_Standby"):
            s["auto_off"] = text
        elif key == ("System", "Misc", "Network", "Network_Name"):
            s["network_name"] = text
        if key in self.rc_paths:
            return 200, f'<YAMAHA_AV RC="{self.rc_paths[key]}"></YAMAHA_AV>'
        return 200, '<YAMAHA_AV RC="0"></YAMAHA_AV>'

    def _get(self, key: tuple[str, ...]) -> str | None:
        s = self.state
        simple = {
            ("System", "Sound", "Equalizer", "Low"): s["eq_low"],
            ("System", "Sound", "Equalizer", "Mid"): s["eq_mid"],
            ("System", "Sound", "Equalizer", "High"): s["eq_high"],
            ("System", "Sound", "Balance"): s["balance"],
            ("System", "Sound", "Enhancer"): s["enhancer"],
            ("System", "Misc", "Display", "FL_Dimmer"): s["dimmer"],
            ("System", "Power_Control", "Saving"): s["saving"],
            ("System", "Power_Control", "Auto_Power_Standby"): s["auto_off"],
            ("System", "Misc", "Update", "Yamaha_Network_Site", "Status"): s["update"],
            ("System", "Misc", "Timer", "Mode"): s["timer_mode"],
            ("Tuner", "Play_Control", "Band"): s["band"],
            ("Tuner", "Play_Control", "Preset", s["band"], "Preset_Sel"): s["preset"],
            ("System", "Misc", "Network", "Network_Name"): s["network_name"],
        }
        if key in simple:
            if simple[key] is None:  # unsupported setting
                return None
            return self._wrap(key, simple[key])
        if key == ("System", "Config"):
            return self._wrap(key[:1], SYSTEM_CONFIG)
        if key == ("Tuner", "Config"):
            return None if self.no_tuner_config else self._wrap(key[:1], TUNER_CONFIG)
        if key == ("System", "Misc", "Network", "Info"):
            return self._wrap(key[:-1], NETWORK_INFO)
        if key == ("System", "Misc", "Network", "IP"):
            return self._wrap(key[:-1], NETWORK_IP)
        if key == ("System", "Misc", "Network", "MAC_Address_Filter"):
            return self._wrap(key[:-1], MAC_ADDRESS_FILTER)
        if key == ("System", "Service", "Info"):
            return self._wrap(key[:-1], SERVICE_INFO)
        if key == ("System", "Basic_Status"):
            return (
                f"<System><Basic_Status><Power_Control><Power>{s['power']}</Power>"
                f"<Sleep>{s['sleep']}</Sleep></Power_Control><Volume><Lvl><Val>{s['volume']}</Val>"
                f"</Lvl><Mute>{s['mute']}</Mute></Volume><Input><Input_Sel>{s['input']}"
                "</Input_Sel></Input></Basic_Status></System>"
            )
        if key == ("System", "Misc", "Timer", "Param"):
            return (
                "<System><Misc><Timer><Param>"
                f"<Start_Time>{s['timer_start']}</Start_Time><Repeat>{s['timer_repeat']}</Repeat>"
                f"<Volume><Lvl>{s['timer_volume']}</Lvl></Volume></Param></Timer></Misc></System>"
            )
        if key == ("Tuner", "Play_Info"):
            play = s["play"].replace(
                "<Preset_Sel>3</Preset_Sel>", f"<Preset_Sel>{s['preset']}</Preset_Sel>"
            )
            return "<Tuner>" + play + "</Tuner>"
        if key == ("Player", "Play_Info"):
            return "<Player>" + s["play"] + "</Player>"
        if key == ("Player", "List_Info"):
            return "<Player>" + LIST_INFO + "</Player>"
        if key == ("Tuner", "Play_Control", "Tuning", "FM"):
            return f"<Tuner><Play_Control><Tuning><FM><Freq>{s['fm_freq']}</Freq></FM></Tuning></Play_Control></Tuner>"
        if key[:3] == ("Tuner", "Play_Control", "Preset") and key[-1] == "Preset_Sel_Item":
            body = PRESETS if key[3] == "FM" else PRESETS_DAB
            return f"<Tuner><Play_Control><Preset>{body}</Preset></Play_Control></Tuner>"
        return None
