"""Constants for the Yamaha NP560 integration."""

from datetime import timedelta

DOMAIN = "yamaha_np560"
CONF_SERIAL = "serial"

DEFAULT_TIMEOUT = 5  # seconds per HTTP request

SCAN_INTERVAL_ON = timedelta(seconds=5)
SCAN_INTERVAL_PLAYING = timedelta(seconds=3)  # while something is playing
SCAN_INTERVAL_OFF = timedelta(seconds=30)
# Sound / settings / timer values change rarely; re-read them this often (seconds).
SLOW_POLL_INTERVAL = 60
PRESET_EMPTY_RETRY = 10  # seconds before an empty preset list is read again
VOLUME_STEP_DELAY = 0.1  # seconds between two increments of a smooth volume change

# Protocol details taken from the original implementation. If a command is ignored
# by your device, these are the first things to adjust.
TUNER_CONTROL_TAG = "Tuner"  # element used for tuner preset PUT commands
PLAYBACK_NEXT = "next"  # Yamaha's spec may expect "Skip Fwd"
PLAYBACK_PREVIOUS = "prev"  # Yamaha's spec may expect "Skip Rev"

MAX_PRESETS = 40  # tuner presets per band

# Remote control keys of the Yamaha remote ZG70420 (NEC protocol, one address for
# every key). The player accepts them as a "remote signal" over HTTP.
REMOTE_ADDRESS = 0x78
REMOTE_KEYS: dict[str, int] = {
    "0": 0x10,
    "1": 0x11,
    "2": 0x12,
    "3": 0x13,
    "4": 0x14,
    "5": 0x15,
    "6": 0x16,
    "7": 0x17,
    "8": 0x18,
    "9": 0x19,
    "aux": 0xDF,
    "cd": 0x4A,
    "digital": 0x41,
    "dimmer": 0xBA,
    "display": 0x0A,
    "down": 0x8F,
    "eject": 0x00,
    "enter": 0xC1,
    "home": 0x37,
    "left": 0x04,
    "memory": 0xB2,
    "mute": 0x9C,
    "net": 0x2A,
    "now_playing": 0xB8,
    "option": 0x2B,
    "play_pause": 0x02,
    "preset_down": 0x1C,
    "preset_up": 0x1B,
    "radio": 0x4B,
    "repeat": 0x0C,
    "return": 0xC0,
    "right": 0x03,
    "shuffle": 0x07,
    "sleep": 0x4F,
    "standby": 0x0F,
    "stop": 0x01,
    "timer": 0xA0,
    "tuning_down": 0xA9,
    "tuning_up": 0xAA,
    "up": 0x8E,
    "usb": 0xBC,
    "volume_down": 0x1F,
    "volume_up": 0x1E,
}
# Other names for the same keys ("left" and "right" are the previous/next keys).
REMOTE_KEY_ALIASES: dict[str, str] = {
    "previous": "left",
    "next": "right",
    "input_aux": "aux",
    "input_cd": "cd",
    "input_digital": "digital",
    "input_net": "net",
    "input_radio": "radio",
    "input_usb": "usb",
}


def remote_code(key: str) -> str | None:
    """Return the 8-digit remote signal code of a key name, or None if unknown.

    The code is the NEC frame as four bytes: address, inverted address, command,
    inverted command.
    """
    name = key.strip().lower().replace(" ", "_").replace("-", "_")
    command = REMOTE_KEYS.get(REMOTE_KEY_ALIASES.get(name, name))
    if command is None:
        return None
    address = REMOTE_ADDRESS
    return f"{address:02X}{address ^ 0xFF:02X}{command:02X}{command ^ 0xFF:02X}"


_REMOTE_LABEL_OVERRIDES = {
    "aux": "AUX",
    "cd": "CD",
    "usb": "USB",
    "play_pause": "Play/Pause",
    "left": "Left (Previous)",
    "right": "Right (Next)",
}


def remote_label(key: str) -> str:
    """Display name of a remote key, for example ``input_cd`` -> ``Input CD``."""
    return _REMOTE_LABEL_OVERRIDES.get(key) or key.replace("_", " ").title()
