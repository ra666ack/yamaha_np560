<p align="left">
  <img src="https://raw.githubusercontent.com/ra666ack/yamaha_np560/main/custom_components/yamaha_np560/brand/icon@2x.png" alt="Yamaha NP560 icon" width="128">
</p>

# Yamaha CRX-N560D / MCR-N560D for Home Assistant

[![Install via HACS](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=ra666ack&repository=yamaha_np560&category=Integration)
[![Active installs](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fanalytics.home-assistant.io%2Fcustom_integrations.json&query=%24.yamaha_np560.total&label=active%20installs&color=41BDF5)](https://analytics.home-assistant.io/custom_integrations.json)
[![GitHub release](https://img.shields.io/github/v/release/ra666ack/yamaha_np560)](https://github.com/ra666ack/yamaha_np560/releases)
[![CI](https://github.com/ra666ack/yamaha_np560/actions/workflows/ci.yml/badge.svg)](https://github.com/ra666ack/yamaha_np560/actions/workflows/ci.yml)
[![Hassfest](https://github.com/ra666ack/yamaha_np560/actions/workflows/hassfest.yml/badge.svg)](https://github.com/ra666ack/yamaha_np560/actions/workflows/hassfest.yml)

Local control of the Yamaha CRX-N560D / MCR-N560D network player over its XML remote-control
API. No cloud account is needed; Home Assistant talks to the player on your network.

## What you get

A media player with sources, volume, transport, shuffle/repeat, browsing of Net Radio /
Server / USB and the FM/DAB tuner (presets, scan, frequency slider), plus controls for
sound, display, standby mode, sleep timer, alarm and clock. Cover art and station logos
are looked up on the Internet, with a bundled fallback picture.

## Supported devices

* Yamaha CRX-N560D / MCR-N560D (Suffix D indicates the version that includes DAB). Other Yamaha MusicCast-less players with the
  same `YamahaRemoteControl` XML API may work but are untested. Tested on European version with DAB.
  AM tuner band not available therefore may not work.
* The player must be reachable on the network (UPnP on port 8080, control on port 80).
  In *Eco* standby the player switches its network off, so it cannot be woken from Home Assistant.

## Installation

**Marketplace (custom repository):** Marketplace → ⋮ → Custom repositories → add
`https://github.com/ra666ack/yamaha_np560` as *Integration* → install → restart Home Assistant.

**Manual:** copy `custom_components/yamaha_np560` into your `config/custom_components/` folder
and restart Home Assistant.

Then **Settings → Devices & services → Add integration → Yamaha NP560**. Players are also
found automatically through SSDP; confirm the discovered player.

## Configuration parameters

| Parameter | Where | Description |
|-----------|-------|-------------|
| Host | setup and *Reconfigure* | IP address or host name of the player. Use a fixed address (DHCP reservation). |

Change the host later with **⋮ → Reconfigure** on the integration entry. The player's serial
number must stay the same, so a different player is rejected.

## Removal

**Settings → Devices & services → Yamaha NP560 → ⋮ → Delete.** All entities and the device
are removed. Remove the folder / HACS entry afterwards if you no longer need the integration.

## Data updates

The player is polled (`local_polling`): every 3 s while something is playing, every 5 s
when on and idle, every 30 s in standby. Values that rarely change (equalizer, balance,
dimmer, alarm, standby mode, tuner presets) are refreshed every 60 s. After you change a
value in Home Assistant it is shown immediately and kept for up to 6 s until the player
confirms it. The firmware status is read once at start-up.

## Entities

| Platform | Entities |
|----------|----------|
| Media player | Power, volume, mute, source (Net Radio, Server, USB, CD, AirPlay, Spotify, Aux/Digital, *Tuner FM*, *Tuner DAB*), play/pause/stop/next/previous, shuffle, repeat, browse & play, tuner presets and scan, cover art |
| Number | FM frequency, equalizer low/mid/high, balance, display dimmer, alarm volume, volume |
| Select | Input (unavailable in standby), tuner band, tuner preset (stored presets only; FM and DAB presets show the station name once it has been tuned), repeat, standby mode, auto power off, sleep timer, alarm repeat |
| Switch | Enhancer, shuffle, alarm, *Auto clock update*, power, mute |
| Time | Alarm time |
| Button | Play, pause, stop, previous, next, rewind, fast forward, tuner search up/down, clock update, CD tray, volume +/-, and one button for each of the 43 remote control keys |
| Sensor | Artist, song, play time, tuner frequency/station/station info/tuned, DAB id, quality, bitrate, category, audio mode, channel, ensemble |
| Remote | The keys of the player's own remote control (ZG70420), sent over the network (`remote.send_command`) |
| Binary sensor | Firmware update available (diagnostic) |

All entities are enabled by default. Entities you do not need can be disabled in the entity settings.

There are no integration-specific service actions, triggers or conditions: everything is an entity. The remote entity uses Home Assistant's standard `remote.send_command` action.

## Examples

Turn the player on at a fixed time, tuned to a preset:

```yaml
automation:
  - alias: Morning radio
    triggers:
      - trigger: time
        at: "06:45:00"
    actions:
      - action: media_player.turn_on
        target: {entity_id: media_player.living_room}
      - action: media_player.select_source
        target: {entity_id: media_player.living_room}
        data: {source: Tuner FM}
      - action: select.select_option
        target: {entity_id: select.living_room_tuner_preset}
        data: {option: "3: 98.50 MHz"}
      - action: media_player.volume_set
        target: {entity_id: media_player.living_room}
        data: {volume_level: 0.25}
```

Scan to the next FM station: `media_player.play_media` with `media_content_type: scan`,
`media_content_id: up` (or `down`) while the tuner is the active source. Play a stored
preset with `media_content_type: preset` and the preset number as `media_content_id`.

Keep the device clock correct: switch **Auto clock update** on; the clock is set whenever the
player is switched on.

## Remote control keys

The keys are grouped in their own device, **Remote control**, which hangs below the player in
*Devices & services*. It holds the **Remote control** entity and one button for each of the 43
keys, so the keys can be pressed from a dashboard.

The **Remote control** entity sends the keys of the player's own remote control (ZG70420) over
the network, as if you pressed them on the remote. This reaches functions that have no other
control, for example Memory, Option, Home, Return, the cursor keys, Display and Timer. Use
`remote.send_command`; several keys can be sent in one call, and `num_repeats` and
`delay_secs` work as usual.

```yaml
action: remote.send_command
target: {entity_id: remote.living_room_remote_control}
data:
  command: [home, down, down, enter]
  delay_secs: 0.5
```

Key names (case does not matter; spaces and hyphens count as underscores): `0` to `9`, `aux`,
`cd`, `digital`, `dimmer`, `display`, `down`, `eject`, `enter`, `home`, `left` (also
`previous`), `memory`, `mute`, `net`, `now_playing`, `option`, `play_pause`, `preset_down`,
`preset_up`, `radio`, `repeat`, `return`, `right` (also `next`), `shuffle`, `sleep`, `standby`,
`stop`, `timer`, `tuning_down`, `tuning_up`, `up`, `usb`, `volume_down`, `volume_up`. The input
keys also work with the prefix `input_` (for example `input_cd`). An unknown name is rejected and nothing is
sent. The codes are listed in [docs/ir-codes-ZG70420.md](docs/ir-codes-ZG70420.md). The
player does not report what a key did, so the state is read back afterwards.

## Use cases

* Wake-up radio with the player's own alarm (alarm switch, time, volume, repeat).
* Browse Net Radio favourites, a DLNA server or USB stick from the media browser.
* Show cover art and track information on a dashboard.
* Switch the player off when nobody is home.

## Cover art and privacy

Cover art, station logos and CD titles are fetched from the Internet (iTunes search,
radio-browser.info, MusicBrainz, Cover Art Archive). Only artist / song / station / album
names leave your network, never your address or other data. Fetching is restricted to
HTTPS, public addresses and a fixed list of lookup hosts, with size and time limits.
Pictures from the player itself are read from the player over HTTP.

## Known limitations

* The player only offers *toggle* commands for shuffle and repeat; the integration toggles until the wanted state is reached.
* Only one client should browse at a time; polling pauses while the browser is walking the player's menus.
* The alarm entities keep their values in standby but cannot be changed until the player is on.
* In Eco standby the player is not reachable and cannot be switched on from Home Assistant.
* The firmware update status is only read at start-up; installing updates is done on the player.
* DAB services are changed with scan up/down; there is no DAB service list.

## Troubleshooting

* **Cannot connect during setup:** open `http://<host>:8080/MediaRenderer/desc.xml` in a browser; it must show a Yamaha device. Check the address and that network standby is not *Eco*.
* **Entities unavailable:** the player is off, in Eco standby or unreachable. Many controls are unavailable in standby by design.
* **No cover art:** the player has to report an artist and a title; the lookup then runs in the background. Net radio stations without track information show the station logo.
* **Picture or icon not updated:** the brand icon needs a full Home Assistant restart and a browser cache refresh.
* **Diagnostics:** *Devices & services → Yamaha NP560 → ⋮ → Download diagnostics* (addresses and serial number are redacted). Enable `custom_components.yamaha_np560: debug` in `logger` for details.

## Development

```bash
pip install -r requirements_test.txt
pytest --cov=custom_components.yamaha_np560
mypy --strict custom_components/yamaha_np560
```

The integration's quality scale status is in `custom_components/yamaha_np560/quality_scale.yaml`.
