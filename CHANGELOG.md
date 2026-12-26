# Changelog

## 1.0.17 - 2026-12-26

### Added
- **Network Name** text field (Rename): sets the player's network name over the network — the same setting as "Rename" on the player's own Web Control page (`http://<player-ip>/`), and the name shown in the Yamaha app. Applying a new name takes the player's web server about 30 seconds; the new value is shown right away but is not read back from the device.
- Diagnostic sensors **DHCP**, **Destination** (the market/region the player was set up for) and **MAC Filter Mode** / **MAC Filter Addresses** (status of the player's MAC address filter, configured by the official Network Player app; read-only here).
- The **Network Name** diagnostic sensor and the device name are now also read from the player's own network API (`System/Misc/Network/Network_Name`), not only from its UPnP description, so they stay correct if the UPnP value is stale or the description is unreachable.

### Investigated
- "Use Accessory" (the 5V DC Out socket, Option → System Config on the player) has no network API: after testing several hundred path/parameter combinations and reviewing the player's own Web Control Center source code, no command for it was found anywhere in the network API. It can only be set from the player's own remote control or front panel.

## 1.0.16 - 2026-12-24

### Added
- Diagnostic sensors **UDN** and **UPC** (read from the player's UPnP description; the UDN is shown without the `uuid:` prefix), next to the other device information.

### Changed
- `docs/ir-codes-ZG70420.md`: explains that `~` means the inverted byte (for example `0x78` and `0x87`).

## 1.0.15 - 2026-12-20

### Changed
- The maximum number of tuner presets per band is now 30 (it was 40), as on the player. Preset up/down counts through 30 slots when the player lists none.
- `docs/ir-codes-ZG70420.md`: the description of the code layout now states the transmission order (address first) and how IRremote shows it.

## 1.0.14 - 2026-12-20

### Changed
- Remote control keys renamed: **Standby** is now **Power** (`power`) and **Eject** is now **Open/Close** (`open_close`).
- The remote keys are now only buttons in the **Remote control** device, plus the new action `yamaha_np560.send_remote_keys` (target: the media player; `keys`, `repeat`, `delay`). The **Remote control** entity of 1.0.13 is removed: as a remote entity it always showed on/off controls, which suggested that it switches the player. The entities of 1.0.13 that no longer exist (the remote entity and the buttons with old key names, such as `input_cd`) are removed automatically.

## 1.0.13 - 2026-12-20

### Added
- **Remote control** device below the player, with a button for each of the 43 keys of the player's own remote control (ZG70420) and the remote entity described below, so the keys can be pressed from a dashboard.
- **Remote control** entity: sends the 43 keys of the player's own remote control (ZG70420) over the network with Home Assistant's standard `remote.send_command` action (for example `memory`, `option`, `home`, `up`, `enter`, `return`, `dimmer`, `timer`). Several keys, repeats and a delay between keys are supported; an unknown key name is rejected before anything is sent. The entity also turns the player on and off.
- `docs/ir-codes-ZG70420.md`: the infrared codes of the remote (NEC, address 0x78) and how to read them, linked from the README.

## 1.0.12 - 2026-12-04

### Fixed
- Spotify: no progress bar and no play time any more. The player always reports 0 as the play time of this input, so the media player shows neither position nor length, and the Play Time sensor is empty. Other sources are unchanged.

## 1.0.11 - 2026-12-04

### Fixed
- Passes Home Assistant's `hassfest` check, which the HACS default list requires: the manifest keys are sorted as required, the error messages in `translations/en.json` use the required `message` format, and placeholders no longer sit inside quotes.

### Added
- A `hassfest` workflow in `.github/workflows` that runs the same check on every push.

## 1.0.10 - 2026-12-02

### Added
- Track length for the progress bar: the player does not report one for Server, USB, Spotify and AirPlay, so the length is taken from the online (iTunes) lookup that already finds the cover. It is only used when artist and title match exactly and the length is plausible (10 s to 3 h); the player's own length always wins. Radio streams and the tuner have no length.

## 1.0.9 - 2026-12-02

### Fixed
- Text from the player is cleaned before it is shown: the browser (menu name and list lines) and all player information (station, artist, album, song, radio text) lose control characters and invisible direction/zero-width characters, whitespace is folded to single spaces, and text is limited to 200 characters. The browser lines now also get the character-encoding repair that the player information already had.

## 1.0.8 - 2026-12-02

### Added
- Read-only diagnostic sensors for everything the player reports about itself: model, firmware version, serial number, network name, IP address, subnet mask, default gateway, DNS servers 1 and 2, and MAC address. Change the network settings in the player's own menu.

## 1.0.7 - 2026-12-02

### Changed
- DAB presets show channel and station ID, for example "2: BBC R2 (5A • C221)", because one channel (ensemble) holds many stations.
- The Tuner Preset select compares the station ID: when another station of the same channel is tuned, the preset is no longer shown as selected (so it can be chosen again), and a learned DAB preset is no longer overwritten by it. A preset is learned again when it is selected on the player.

## 1.0.6 - 2026-12-01

### Fixed
- FM without an RDS station name no longer shows the preset number (for example "#2") as the artist in the media player; it shows the frequency only.
- Tuner Preset select: after tuning away from a preset (seek, manual frequency) no preset is shown as selected, so the preset can be chosen again. Home Assistant does not send a command when the already selected entry is clicked again; this was the reason a click on the active preset seemed to be ignored.

## 1.0.5 - 2026-12-01

### Changed
- Volume changes are smooth: a jump (slider, volume_set, big moves) is sent one increment at a time (100 ms apart) instead of one leap. It does not block: the first step is sent at once and the rest runs in the background. A new volume, or a Volume +/- press, while a change is under way just moves the target, so you can change your mind at any time. Volume +/- and the media player's volume up/down now step relative to where the volume is heading (and accumulate when pressed quickly).
- DAB presets shown with the DAB channel (for example "1: Bayern 3 (5A)"), also for names stored by an earlier test version.

## 1.0.4 - 2026-11-30

### Fixed
- Media player and binary sensor also load on Home Assistant versions that do not yet provide `MediaPlayerDeviceClass` / `BinarySensorDeviceClass` in their `const` modules (this made the GitHub CI tests fail).
- The Tuner Preset select (and the browser's preset list) is no longer empty on DAB. The player returns 30 empty DAB preset slots, so the presets are now collected while you tune them: each DAB preset you select appears in the list with its station name and is remembered across restarts. Presets are also read again right after a band change, and an empty list is retried after 10 s instead of 60 s.
- The Tuner Preset select always offers every preset slot the player has (30 on DAB), empty ones as "5: (empty)", so it stays available when nothing is stored yet. Choosing an empty slot does nothing.

### Added
- FM and DAB presets show the station name when it is known: "3: Bayern 3 (98.50 MHz)" for FM and "1: Bayern 3 (5A)" for DAB, where 5A is the DAB channel (instead of "1: ID110") in the Tuner Preset select and in the media browser. The name (FM: RDS, DAB: service label) is learned while a preset is tuned, remembered across restarts, and only used while the preset still holds the same entry. Presets without a known name keep the device's own label ("3: 98.50 MHz", "1: ID110").

## 1.0.3 - 2026-11-29

### Fixed
- Entities that earlier versions disabled by default (Power, Mute, Volume, Volume +/-, ...) are enabled again on setup. Entities you disabled yourself stay disabled.

### Added
- Select "Auto Power Off" (Off, 2 h, 4 h, 8 h, 12 h) for the player's automatic power-off timer (`System/Power_Control/Auto_Power_Standby`). Verified on a CRX-N560D: Off, 2, 4, 8 and 12 h.

## 1.0.2 - 2026-11-29

### Changed
- Tuner (FM/DAB): the radio station is shown as the artist in the media player; band, frequency and preset moved to the album line. The tuner reports the content type "music" (the artist line is not shown for "channel") and the station as media channel.
- Tuner browse entries (scan up/down, presets) use the music note instead of the TV icon.

## 1.0.1 - 2026-11-29

### Changed
- Power switch, Mute switch, Volume number, Volume +/- buttons are enabled by default again. Entities that were disabled by the integration are enabled automatically after the update.
- Browse menu and tuner scan entries use plain text instead of emoji (for example "Net Radio · active", "‹ Back", "Next page ›").
- Volume sliders (Volume and Alarm Volume numbers) show whole numbers; the media player volume moves in whole percent steps.
- Inpul select entity disabled in standby

### Fixed
- Artist, album and song are shown with AirPlay (media content type is now music).
- Shuffle and repeat are no longer offered while playing Spotify or AirPlay, where the player does not support them.
- Encrypted `YMF` pictures from the player are ignored; the Internet cover or the Yamaha default picture is used instead (fixes the title card replacing the artwork on Server).
- Optimistic values (volume, power, input, ...) could be dropped early when cover art or a partial refresh arrived, making the entity jump back to the old value until the next poll.

### Added
- Quality scale file, README, tests (140, 98 % coverage), strict typing, reconfigure flow, GitHub Actions CI.

## 1.0.0
- Initial release: media player with tuner (FM/DAB), Net Radio, Server, USB, CD, AirPlay and Spotify; browsing; cover art and station logos; alarm, clock, sound and display controls; firmware update sensor.
