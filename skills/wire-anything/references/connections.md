# Finding which pins connect

Look before you ask. Search the user's files in this order. Stop at the first source that covers every connection, and use later ones to fill gaps.

## 1. A KiCad netlist or schematic

- A `.net` file can be the project's `netlist` directly. The tool joins each net with the shortest tree.
- Its refs and pin numbers must match your placed boards and pads: name boards by their schematic refs (U1, J2), or rename.
- From a `.kicad_sch` only: ask the user to export a netlist (KiCad: File > Export > Netlist), or read the schematic's nets yourself.
- Pins on parts you didn't place are listed in `skipped_pins` in result.json. Check that list: it is often a part you forgot.

## 2. A Fritzing sketch (.fzz)

For a breadboard build, convert it directly (see [breadboard.md](breadboard.md)). For an enclosure, list what is connected and write your own wiring table:

```bash
wire-anything fritzing SKETCH.fzz --list > connections.csv
```

The CSV on stdout has `from,to,net`, one row per connection, as `part.pin` using the sketch's part titles (`LED1`, `Part2`). Lines on stderr list each part, its module and whether its pin names were found, plus notes.

- Jumper wires, breadboard strips and rails are already merged away: each net is what is electrically joined.
- **Pins named `connector0` are unknown.** Fritzing core parts (LEDs, resistors, switches, the Arduino Uno) carry no pin names in the .fzz. Never guess them. Ask the user, or ask them to hover the pin in Fritzing.
- `+3V3@connector204` means the part has several pins with that name; the suffix tells them apart.
- A row joining two pins of the **same part with the same name** (`Part2.+3V3@connector204,Part2.+3V3@connector205`) is usually joined on the board already. Don't wire it.
- Map the sketch's part titles to your project's refs and pin names, using `wire-anything pins project.json`.

## 3. The firmware

Pin numbers in the code say which GPIO does what. Patterns:

| Platform | Look for |
|---|---|
| Arduino | `#define LED_PIN 5`, `const int TRIG = 9;`, `pinMode(…)`, `Wire.begin(sda, scl)`, `SerialN.begin(baud, config, rx, tx)`, `SPI.begin(sck, miso, mosi, ss)`, library constructors with pin arguments |
| ESP-IDF | `gpio_num_t`, `GPIO_NUM_21`, `i2c_config_t` `.sda_io_num`, `#define` in `sdkconfig` or `Kconfig` |
| MicroPython | `Pin(5)`, `I2C(0, sda=Pin(21), scl=Pin(22))`, `UART(1, tx=…, rx=…)` |
| CircuitPython | `board.D5`, `board.GP15`, `busio.I2C(board.SCL, board.SDA)` |
| Zephyr | the devicetree overlay: `&i2c0 { sda-gpios = …; }` |
| QMK keyboards | `info.json` or `keyboard.json`: `matrix_pins` `rows` and `cols`, `diode_direction`; older `config.h`: `MATRIX_ROW_PINS` |

The code gives the controller's side. The other end (which pin of the sensor) comes from the part: SDA goes to SDA, a button's GPIO goes to one leg and GND to the other, and so on ([wiring-rules.md](wiring-rules.md)).

**Firmware names are often chip port names, not board labels** (QMK's `D7` on a Pro Micro is the pin labelled `D6`). See the mapping in [wiring-rules.md](wiring-rules.md).

## 4. The README, build notes or a pinout picture

Pin tables in a README or a wiring diagram image. Read images if you can. If two sources disagree (a README says one pin order, `info.json` another), follow the one the firmware uses, and tell the user.

## When to ask

Ask the user one clear question, rather than guess, when the answer changes which pin connects where:
- a firmware pin you can't map to a board label;
- which leg of an RGB LED or a switch is which;
- which key sits at which matrix position;
- two sources that disagree;
- how to tie a control pin (enable, gain, mode, address, channel select) that the firmware doesn't settle. Leaving it unconnected is a choice too.

Also ask, before routing, for what changes the geometry and the model can't show:
- **where each board and loose lead sits**, when the model has no posts or cut-outs to read it from. Ask in the model's x and y (mm from its 0,0 corner) and name which edge is which: "front" and "back" mean different things to different people;
- **whether a board is mounted upside down**, such as a display facing out through the lid ([boards-and-pads.md](boards-and-pads.md));
- **which wire they will use** ([wiring-rules.md](wiring-rules.md#wire-size)).

Don't ask about things you can measure in the model or look up in a datasheet. Write every assumption in the `note` column and list them in your hand-back.
