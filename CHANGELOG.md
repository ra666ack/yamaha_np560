# Changelog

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
