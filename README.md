# pedal2midi

Turns an expression pedal (a potentiometer in a TRS jack) into MIDI CC messages, and optionally OSC.
It runs on a **BeagleBone Black** or a **Raspberry Pi**. Pd, SuperCollider, a DAW or an external
synth can all receive the pedal.

```
pedal ──► ADC ──► pedal2midi ──┬─► virtual MIDI port "pedal2midi"   (Pd / SC / anything local)
                               ├─► USB MIDI gadget  (board shows up as a MIDI device on your laptop)
                               ├─► USB MIDI interface → DIN synths
                               └─► OSC /pedal 0..1   (SC / Pd, finer than 7-bit MIDI)
```

## Which board?

| | BeagleBone Black | Raspberry Pi 4/5 |
|---|---|---|
| ADC | **Built in** (7 ch, 12-bit) | None, add an ADS1115 (I²C) or MCP3008 (SPI) |
| Pd | Fine (`apt install puredata-core`) | Fine |
| SuperCollider | OK for moderate patches. Run `scsynth`/`sclang` headless (Bela is built on a BBB) | Comfortable, with headroom for heavy patches |
| Audio out | **No analog audio**, needs a USB audio interface or an audio cape | Headphone jack (noisy). A USB interface or audio HAT is better |

**Recommendation:** use the BBB if your patches are modest, since the pedal plugs straight into it.
Use a Pi 4/5 if you want lots of SuperCollider voices, effects or GUIs.
The code is the same on both boards: Linux exposes either ADC as an IIO device.

## Wiring

Most expression pedals (Roland/Boss/Moog style) use **Tip = wiper, Ring = supply, Sleeve = ground**.
Yamaha and Korg swap tip and ring. If the pedal only works over half its travel, swap them.

**M-Audio EX-P:** use its polarity switch instead of rewiring. Run `--calibrate 10`. If the range is tiny
or covers only half the travel, flip the switch and calibrate again. If toe-down reads low, add `--invert`.
On the BBB wiring below every contact is at 0 V or 1.8 V, so trying both switch positions is safe.

### BeagleBone Black: max 1.8 V on the AIN pins!

Feeding 3.3 V or 5 V into an AIN pin will damage the ADC. Power the pedal from the ADC's own 1.8 V reference:

![Wiring: Ring to P9_32 VDD_ADC (1.8 V), Sleeve to P9_34 GNDA_ADC, Tip through 1 kΩ to P9_39 AIN0, with 100 nF from AIN0 to GNDA_ADC](docs/wiring-bbb.svg)

| TRS | BBB pin |
|---|---|
| Ring (supply) | **P9_32** VDD_ADC (1.8 V) |
| Sleeve (ground) | **P9_34** GNDA_ADC |
| Tip (wiper) | **P9_39** AIN0, through a 1 kΩ resistor. Add 100 nF from AIN0 to GNDA_ADC to reduce noise |

Check the ADC: `python3 pedal2midi.py --list` should list `TI-am335x-adc` with `in_voltage0_raw`.
If it doesn't appear, add `uboot_overlay_addr4=BB-ADC-00A0.dtbo` to `/boot/uEnv.txt` and reboot.

### Raspberry Pi + ADS1115 (recommended for the Pi)

| TRS | ADS1115 |
|---|---|
| Ring | VDD (3.3 V from the Pi, pin 1) |
| Sleeve | GND |
| Tip | A0 |

The ADS1115's SDA and SCL go to Pi GPIO2 and GPIO3. Add to `/boot/firmware/config.txt` and reboot:
```
dtparam=i2c_arm=on
dtoverlay=ads1115,addr=0x48,cha_enable
```
For an MCP3008 use `dtparam=spi=on` and `dtoverlay=mcp3008,spi0-0-present` instead.
Run `--list` to confirm which `iio:deviceN` / `in_voltageN_raw` to use.

## Copy to the BeagleBone

![BeagleBone connections: mini-USB to your computer for power and SSH, Ethernet for internet, USB-A for an audio interface, P9 pins 32/34/39 for the pedal](docs/connections-bbb.svg)

Only the pedal and the mini-USB cable are needed to start. Ethernet gets the board online for `apt install`.
The audio interface matters only once a Pd or SuperCollider patch makes sound. With it plugged in, power
the board from a 5 V 2 A barrel supply, since mini-USB alone may not supply enough current.

Plug the BBB into your computer with the mini-USB cable. It shows up as a network device, so SSH works
over that cable. Wait about a minute for it to boot, then find its address:

```sh
ssh debian@192.168.6.2        # newer images (macOS/Linux)
ssh debian@192.168.7.2        # older images, or Windows
ssh debian@beaglebone.local   # if the board is on your network via Ethernet
```

The default password on most images is `temppwd`. Some newer images ask you to set one on first boot.

Copy the project. Run this from the folder that contains `voltage_to_midi`, using the address that worked:

```sh
scp -r voltage_to_midi debian@192.168.6.2:~/
```

To push changes later, run the same `scp` again. If `rsync` is installed on the board,
`rsync -av voltage_to_midi/ debian@192.168.6.2:~/voltage_to_midi/` copies only what changed.

> Don't run `scripts/usb-midi-gadget.sh` while connected over USB. It takes over the USB port and
> your SSH session over USB stops working. Connect over Ethernet first.

On a Raspberry Pi the steps are the same, with `pi@raspberrypi.local` (or the user you set in Raspberry Pi Imager).

## Install

On the board (`apt` needs internet; Ethernet is the easiest way to get it):

```sh
cd ~/voltage_to_midi
sudo apt update && sudo apt install -y python3-rtmidi   # or: pip install python-rtmidi
python3 -m unittest test_pedal2midi                     # sanity check
sudo mkdir -p /opt/pedal2midi && sudo cp pedal2midi.py /opt/pedal2midi/
```

## Use

```sh
python3 pedal2midi.py --list                     # find your ADC channel
python3 pedal2midi.py --calibrate 10             # rock the pedal heel↔toe; saves the range
python3 pedal2midi.py --print                    # CC 11 on channel 1, prints what it sends
python3 pedal2midi.py --cc 4 --midi-channel 2 --curve 1.5 --invert
python3 pedal2midi.py --hires --cc 11            # 14-bit CC (11 + 43)
python3 pedal2midi.py --osc 127.0.0.1:57120      # also send OSC to SuperCollider
python3 pedal2midi.py --midi-out "USB MIDI"      # also send to a hardware MIDI interface
python3 pedal2midi.py --source sim --print       # test on a laptop without hardware
```

Signal path per sample: median-of-3 → calibration → end deadzones → one-pole low-pass (`--smoothing` ms)
→ curve → quantize with hysteresis. A noisy ADC therefore doesn't produce a flood of
alternating CC values. If values still flicker, raise `--hysteresis` or `--smoothing`.

Run at boot: edit the flags and `User=` in `pedal2midi.service`, then
`sudo cp pedal2midi.service /etc/systemd/system/ && sudo systemctl enable --now pedal2midi`.

### Board as a USB MIDI device for your laptop

`sudo scripts/usb-midi-gadget.sh up`, then run `pedal2midi.py --midi-out f_midi`.
On a BBB this replaces the default USB-networking gadget; read the script header first.

## Pd and SuperCollider

**SuperCollider:** open `examples/pedal.scd`. It picks up MIDI via `MIDIIn.connectAll` and listens for OSC
on `/pedal`. Run pedal2midi with `--osc 127.0.0.1:57120`.

**Pd:** open `examples/pedal.pd`, which has both a `[ctlin 11 1]` and an OSC receiver.
- OSC (no routing needed): run pedal2midi with `--osc 127.0.0.1:9000`.
- MIDI: start `pd -alsamidi`, then connect the ports: `aconnect -l`, then `aconnect pedal2midi 'Pure Data'`.

## Tests

```sh
python3 -m unittest -v test_pedal2midi
```
