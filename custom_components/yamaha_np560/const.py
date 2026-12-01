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
