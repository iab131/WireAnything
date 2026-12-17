# Wiring rules: turning connections into a correct wiring table

The router checks geometry only. It never checks voltage, current or what a pin does. These rules are yours to apply.

## The wiring table

`wiring.csv`, one row per wire. Only `from` and `to` are required.

```
from,to,colour,awg,diameter_mm,note
ESP.3V3,BME.VIN,red,,,sensor power
ESP.14,BME.GND,black,,,ground (ESP pin 14 is one of its three GND pins)
ESP.IO21,BME.SDI,blue,,,I2C data: the Adafruit board labels SDA as SDI
ESP.IO22,BME.SCK,yellow,,,I2C clock: the Adafruit board labels SCL as SCK
JACK.+,RELAY.COM,red,20,,lamp supply: 1.5 A
```

The first four rows are the wiring of the example project `wire_anything/examples/esp32-bme280-box`, which routes and passes. Note the board's own labels: this breakout calls its I2C pins SDI and SCK, so `BME.SDA` would not exist.

- **Use real pin names only.** Take every name from `wire-anything pins project.json`, then run `wire-anything check project.json`. It lists every unknown or ambiguous name at once, with close matches.
- A pin is `REF.number` (`ESP.25`), or `REF.label` (`ESP.IO21`) when that label appears once on its board. A label that appears several times, like `GND`, must be named by number. `check` lists the matching numbers.
- **Several wires may end on one pin.** They are soldered together there, and the router fans them out. This is normal for power and ground.
- **Write every assumption in `note`**, and tell the user about it.

## Ground

Every device that exchanges signals with another (a board, a sensor, a button, a buzzer, a motor driver) needs a ground wire back to the same ground. This holds when they run from different supplies too, such as a board on USB and a motor driver on a battery.
- With one controller and several devices, give each device its own wire to the controller's nearest GND pin.
- When devices sit side by side, chaining ground from one device to the next is fine and shorter.

## Buses

- **I2C:** SDA to SDA, SCL to SCL. Several devices share the same two lines: chain them, or star them from the controller.
- **UART:** crosses over. TX to RX, RX to TX, plus ground.
- **SPI:** MOSI to MOSI (also called SDI, COPI or DIN), MISO to MISO (SDO, CIPO), SCK to SCK. Each device gets its own chip-select pin.

## Voltage

- Never join a 5 V output to a 3.3 V-only input. If the user's design does this, say so before routing.
- Power a 3.3 V sensor from the controller's 3V3 pin, not 5V, unless its breakout has its own regulator (VIN pins usually do).

## Firmware names are not board labels

Firmware often names pins by the chip's port, not by what is printed on the board. Using the firmware name directly wires the wrong pin with no error.

- **Arduino `7` on an Uno** is the pin labelled `D7`. But **QMK `D7` on a Pro Micro** is the chip's port PD7, which is the pin labelled `D6`.
- ATmega32U4 Pro Micro (`sparkfun-pro-micro`), chip port to label and pin number: D3=TXO (1), D2=RXI (2), D1=D2/SDA (5), D0=D3/SCL (6), D4=D4 (7), C6=D5 (8), D7=D6 (9), E6=D7 (10), B4=D8 (11), B5=D9 (12), B6=D10 (13), B2=D16/MOSI (14), B3=D14/MISO (15), B1=D15/SCK (16), F7=A0 (17), F6=A1 (18), F5=A2 (19), F4=A3 (20).
- A label is the whole printed text: `PM.D2/SDA`, not `PM.SDA`. When a label is awkward, use the pin number (`PM.5`).
- ESP32 `GPIO21` is labelled `IO21` on the DevKitC and `D21` or `21` on many clones. Check the board's label with `wire-anything boards --show KEY`.

If you cannot map a firmware name to a pin with certainty, ask the user. This is the one kind of guess that silently gives a wrong build.

## Colours

Colour names the router knows: red, black, orange, blue, yellow, green, white, purple, brown, grey (or gray). The MCP `set_wires` tool accepts only red, black, blue, green, yellow, orange, purple and white.

- Red for power, black for ground, one colour per signal. The router lays red and black wires first.
- With two supplies, red for the higher voltage and orange for the other (5 V red, 3.3 V orange).
- With more signals than colours, repeat a colour and say which is which in `note`. A keyboard can use one colour for all rows and another for all columns.

## Wire size

**Ask which wire the user will use, and set the project default, `wire_diameter_mm`, to its outer diameter.** Every wire's thickness counts when the tool checks that the wires fit under the lid, so a guessed size can pass a build that won't close. Signal wires and small supplies (a sensor's 3.3 V, a button, a small buzzer) use that default.

Wires that carry real current (a battery, motors, servos, LED strips, a lamp, a heater) need a thicker wire. Ask the user for the current, or for the wire they plan to buy. For short runs inside a box:

| Current | AWG |
|---|---|
| up to 0.5 A | 26 |
| 1 A | 24 |
| 2 A | 22 |
| 3 A | 20 |
| 5 A | 18 |

Give the size as `awg` (18, 20, 22, 24 or 26 only), which the tool turns into an outer diameter for common PVC hookup wire:

| AWG | outer diameter |
|---|---|
| 18 | 2.0 mm |
| 20 | 1.8 mm |
| 22 | 1.6 mm |
| 24 | 1.4 mm |
| 26 | 1.3 mm |

Any other wire (30 AWG wire-wrap, silicone wire, enamelled wire) needs its real outer diameter in `diameter_mm`, from its datasheet or the user's own measurement. Don't guess it.

A custom pad's height uses the project's default wire size. If a thick wire ends on a custom pad, raise that pad by the difference in radius.

## Nets with three or more pins

Chain the pins in the order a person would solder them, or give a KiCad netlist, which the tool turns into the shortest tree itself.

## Pins left unconnected

List every control pin you leave open (enable, shutdown, gain, mode, address, channel select) and what it does when open. If the user's sources settle it (firmware settings count, such as an I2C address or a reset pin set to -1), follow them. If not, ask. If the user doesn't know either, use the board's default and tell them how to check it.

## Common circuits

- **Button:** one leg to a GPIO, the other to GND, when the firmware uses `INPUT_PULLUP`. With `INPUT` and an external resistor, wire the resistor too.
- **LED:** GPIO, then a resistor, then the LED's long leg (anode); the short leg (cathode) to GND.
- **Relay module switching a DC load:** supply + to COM, NO to the load's +, the load's − back to the supply's −. Module DC+ to 5V, DC− to GND, IN to a GPIO.
- **Key matrix (keyboard):** no power and no ground. Chain each row through one side of its switches (through the diodes), and each column through the other side. With COL2ROW (QMK's default), the diode's band faces the row.
- **A cable leaving the box:** give it a custom pad at the hole, named for the cable (`CABLE.DIN`), and say the length outside the box is not included.

## Electrical problems to raise with the user

The tool checks none of these. Say so in your hand-back when you see one:
- An LED strip or servos powered from a board's 3V3 or 5V pin. A board's regulator gives a few hundred mA at most.
- A relay coil or motor fed straight from a GPIO.
- A motor whose stall current is above its driver's continuous rating (a TB6612 gives 1.2 A per channel, 3.2 A in short peaks). Short stalls are fine; a jammed wheel overheats the driver.
- A buzzer that draws more than about 20 mA from a GPIO. A passive piezo is fine; a magnetic buzzer needs a transistor.
- 12 V into a board's VIN on a board whose regulator is rated lower.
