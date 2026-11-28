# Yamaha NP560 (CRX-N560D) for Home Assistant

Local control of the Yamaha CRX-N560D / NP560 network player over its XML remote-control
API. No cloud account is needed; Home Assistant talks to the player on your network.
Reverse engineered from the official but discontinued Yamaha Network Player app.

## What you get

A media player with sources, volume, transport, shuffle/repeat, browsing of Net Radio /
Server / USB and the FM/DAB tuner (presets, scan, frequency slider), plus controls for
sound, display, standby mode, sleep timer, alarm and clock. Cover art and station logos
are looked up on the Internet, with a bundled fallback picture.

## Supported devices

* Tested on European version of the Yamaha CRX-N560D (NP560 network player) including DAB.
* Other Yamaha MusicCast-less players with the same `YamahaRemoteControl` XML API may work but are untested (e.g. NP-S2000, CD-N500, CD-N301).
* The player must be reachable on the network (UPnP on port 8080, control on port 80).
  In *Eco* standby the player switches its network off, so it cannot be woken from Home Assistant.

## Installation

**HACS (custom repository):** HACS → Integrations → ⋮ → Custom repositories → add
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
| Number | FM frequency, equalizer low/mid/high, balance, display dimmer, alarm volume, volume (disabled by default) |
| Select | Input, tuner band, tuner preset (stored presets only), repeat, standby mode, sleep timer, alarm repeat |
| Switch | Enhancer, shuffle, alarm, *Auto clock update*; power and mute (disabled by default) |
| Time | Alarm time |
| Button | Play, pause, stop, previous, next, rewind, fast forward, tuner search up/down, clock update, CD tray; volume +/- (disabled by default) |
| Sensor | Artist, song, play time, tuner frequency/station/station info/tuned, DAB id, quality, bitrate, category, audio mode, channel, ensemble |
| Binary sensor | Firmware update available (diagnostic) |

Entities you do not need can be disabled in the entity settings. The *Power*, *Mute*,
*Volume* and *Volume +/-* entities are disabled by default because the media player already covers them.

There are no service actions, triggers or conditions: everything is an entity.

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
