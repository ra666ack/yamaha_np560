# IR codes of the Yamaha remote control ZG70420

Infrared codes of the remote control **ZG70420** that comes with the Yamaha
CRX-N560D / MCR-N560D network player, captured with a KY-022 IR receiver
(VS1838B, 38 kHz) on an ESP32-C3 Super Mini and the Arduino library
IRremote 4.x.

* **Protocol:** NEC (standard 8-bit address and 8-bit command)
* **Address:** `0x78` for every key
* **Transmission order:** the remote sends four bytes, each with its lowest bit first:
  address, ~address, command, ~command (the address `0x78` is sent first).
  `~` means *inverted* (bitwise NOT): every bit is flipped, so `0x78` becomes `0x87` and
  `0x00` becomes `0xFF` (the two always add up to `0xFF`). NEC sends each byte together with
  its inverse so the receiver can detect transmission errors.
* **Raw data:** the 32-bit number shown by IRremote. The byte sent first ends up on the right,
  so the raw value of a key is always `0x(~cmd)(cmd)8778`, the transmission order reversed.

All 43 keys were captured one by one. Each raw value was checked against its
address and command (inverted bytes match), and no command appears twice.
The codes were measured on one remote control and one player only.

## Codes

| Key | Command | Raw data |
|---|---|---|
| 0 | `0x10` | `0xEF108778` |
| 1 | `0x11` | `0xEE118778` |
| 2 | `0x12` | `0xED128778` |
| 3 | `0x13` | `0xEC138778` |
| 4 | `0x14` | `0xEB148778` |
| 5 | `0x15` | `0xEA158778` |
| 6 | `0x16` | `0xE9168778` |
| 7 | `0x17` | `0xE8178778` |
| 8 | `0x18` | `0xE7188778` |
| 9 | `0x19` | `0xE6198778` |
| Dimmer | `0xBA` | `0x45BA8778` |
| Display | `0x0A` | `0xF50A8778` |
| Down | `0x8F` | `0x708F8778` |
| Enter | `0xC1` | `0x3EC18778` |
| Home | `0x37` | `0xC8378778` |
| Input AUX | `0xDF` | `0x20DF8778` |
| Input CD | `0x4A` | `0xB54A8778` |
| Input Digital | `0x41` | `0xBE418778` |
| Input Net | `0x2A` | `0xD52A8778` |
| Input Radio | `0x4B` | `0xB44B8778` |
| Input USB | `0xBC` | `0x43BC8778` |
| Left (Previous) | `0x04` | `0xFB048778` |
| Memory | `0xB2` | `0x4DB28778` |
| Mute | `0x9C` | `0x639C8778` |
| Now Playing | `0xB8` | `0x47B88778` |
| Open/Close (CD tray) | `0x00` | `0xFF008778` |
| Option | `0x2B` | `0xD42B8778` |
| Play/Pause | `0x02` | `0xFD028778` |
| Power | `0x0F` | `0xF00F8778` |
| Preset + | `0x1B` | `0xE41B8778` |
| Preset − | `0x1C` | `0xE31C8778` |
| Repeat | `0x0C` | `0xF30C8778` |
| Return | `0xC0` | `0x3FC08778` |
| Right (Next) | `0x03` | `0xFC038778` |
| Shuffle | `0x07` | `0xF8078778` |
| Sleep | `0x4F` | `0xB04F8778` |
| Stop | `0x01` | `0xFE018778` |
| Timer | `0xA0` | `0x5FA08778` |
| Tuning + | `0xAA` | `0x55AA8778` |
| Tuning − | `0xA9` | `0x56A98778` |
| Up | `0x8E` | `0x718E8778` |
| Volume + | `0x1E` | `0xE11E8778` |
| Volume − | `0x1F` | `0xE01F8778` |

Holding a key down makes the remote repeat the code (shown as `Repeat` by
IRremote); only the first frame carries the key.

## Sending the codes over the network

The player accepts these keys over its HTTP interface, so no infrared transmitter is needed.
The integration's **Remote control** entity does this. The request is a POST to
`http://<player>/YamahaRemoteControl/ctrl`:

```xml
<YAMAHA_AV cmd="PUT"><System><Misc><Remote_Signal><Receive><Code>788700FF</Code></Receive></Remote_Signal></Misc></System></YAMAHA_AV>
```

The code is written in transmission order: address, inverted address, command, inverted command
(`78 87 00 FF` for Open/Close). The player answers `RC="0"` when it accepts the code.

## Reading the codes yourself

Wiring (KY-022 labels `G`, `R`, `Y`):

| KY-022 | ESP32-C3 Super Mini |
|---|---|
| `G` | GND |
| `R` | 3V3 |
| `Y` | GPIO4 |

Arduino IDE (board *ESP32C3 Dev Module*, *USB CDC On Boot: Enabled*,
library *IRremote* 4.x):

```cpp
#include <Arduino.h>
#include <IRremote.hpp>

#define IR_PIN 4

void setup() {
  Serial.begin(115200);
  IrReceiver.begin(IR_PIN, DISABLE_LED_FEEDBACK);
}

void loop() {
  if (IrReceiver.decode()) {
    IrReceiver.printIRResultShort(&Serial);
    IrReceiver.resume();
  }
}
```

With ESPHome the same receiver is:

```yaml
remote_receiver:
  pin:
    number: GPIO4
    inverted: true
    mode:
      input: true
      pullup: true
  dump: all
```
