#!/usr/bin/env python3
"""pedal2midi - read an expression pedal through an ADC and send MIDI CC (and/or OSC).

Works on:
  * BeagleBone Black  - built-in AM335x ADC (12-bit, 1.8 V max!) via Linux IIO
  * Raspberry Pi      - ADS1115 / MCP3008 enabled with a dtoverlay, also via Linux IIO
  * anywhere          - `--source sim` for testing without hardware

Outputs:
  * an ALSA/CoreMIDI virtual port named "pedal2midi" (Pd, SuperCollider, DAWs connect to it)
  * optionally existing MIDI ports (USB MIDI interface, USB gadget "f_midi", ...)
  * optionally OSC over UDP (`/pedal <float 0..1>`), handy for SuperCollider / Pd
"""
import argparse
import glob
import json
import math
import os
import random
import signal
import socket
import struct
import sys
import time

IIO_ROOT = "/sys/bus/iio/devices"
DEFAULT_CAL = os.path.expanduser("~/.config/pedal2midi/calibration.json")


# --------------------------------------------------------------------------- sources

class IIOSource:
    """Reads /sys/bus/iio/devices/<device>/in_voltage<N>_raw."""

    def __init__(self, device, channel):
        base = device if device.startswith("/") else os.path.join(IIO_ROOT, device)
        self.path = os.path.join(base, f"in_voltage{channel}_raw")
        self.fd = os.open(self.path, os.O_RDONLY)

    def read(self):
        for _ in range(3):
            try:
                return int(os.pread(self.fd, 32, 0))
            except (OSError, ValueError):
                # the BBB ADC driver occasionally returns EAGAIN/EBUSY; just retry
                time.sleep(0.0005)
        return None

    def close(self):
        os.close(self.fd)


class SimSource:
    """Slow sine sweep plus noise, for testing on a laptop."""

    def __init__(self, raw_max=4095, period=6.0, noise=6):
        self.raw_max, self.period, self.noise = raw_max, period, noise
        self.t0 = time.monotonic()

    def read(self):
        phase = (time.monotonic() - self.t0) / self.period
        v = (0.5 - 0.5 * math.cos(2 * math.pi * phase)) * self.raw_max
        return int(min(self.raw_max, max(0, v + random.uniform(-self.noise, self.noise))))

    def close(self):
        pass


def list_iio():
    devs = sorted(glob.glob(os.path.join(IIO_ROOT, "iio:device*")))
    if not devs:
        print(f"No IIO devices under {IIO_ROOT}.")
        print("  BBB: make sure the ADC overlay is loaded (BB-ADC-00A0 / ti_am335x_adc).")
        print("  Pi : enable your ADC in /boot/firmware/config.txt (see README).")
        return
    for d in devs:
        try:
            with open(os.path.join(d, "name")) as f:
                name = f.read().strip()
        except OSError:
            name = "?"
        chans = sorted(os.path.basename(p) for p in glob.glob(os.path.join(d, "in_voltage*_raw")))
        print(f"{os.path.basename(d)}  ({name})")
        for c in chans:
            print(f"    {c}")


def read_filtered(src):
    """Median of 3 samples - kills single-sample spikes cheaply."""
    vals = [v for v in (src.read(), src.read(), src.read()) if v is not None]
    if not vals:
        return None
    vals.sort()
    return vals[len(vals) // 2]


# --------------------------------------------------------------------------- processing

class Processor:
    """raw ADC value -> calibrated, smoothed, curved, quantized value with hysteresis.

    process() returns an int in [0, steps-1] when a new value should be sent, else None.
    """

    def __init__(self, raw_min, raw_max, rate, smoothing_ms=15.0, curve=1.0,
                 invert=False, steps=128, hysteresis=0.75, deadzone=0.02):
        if raw_max == raw_min:
            raise ValueError("raw_min and raw_max must differ")
        self.lo, self.hi = raw_min, raw_max
        self.alpha = 1.0 if smoothing_ms <= 0 else 1.0 - math.exp(-1000.0 / (rate * smoothing_ms))
        self.curve, self.invert = curve, invert
        self.steps, self.hysteresis, self.deadzone = steps, hysteresis, deadzone
        self.y = None
        self.last = None

    def normalize(self, raw):
        x = (raw - self.lo) / (self.hi - self.lo)
        dz = self.deadzone
        x = (x - dz) / (1.0 - 2.0 * dz)  # make sure heel/toe reliably reach the ends
        return min(1.0, max(0.0, x))

    def process(self, raw):
        x = self.normalize(raw)
        self.y = x if self.y is None else self.y + self.alpha * (x - self.y)
        y = 1.0 - self.y if self.invert else self.y
        y = y ** self.curve
        pos = y * (self.steps - 1)
        q = int(round(pos))
        top = self.steps - 1
        if (self.last is None
                or (q != self.last and abs(pos - self.last) >= self.hysteresis)
                or (q != self.last and q in (0, top))):
            self.last = q
            return q
        return None


# --------------------------------------------------------------------------- sinks

class MidiSink:
    def __init__(self, virtual_name, port_patterns, channel, cc, hires):
        try:
            import rtmidi
        except ImportError:
            sys.exit("python-rtmidi is missing: sudo apt install python3-rtmidi  (or pip install python-rtmidi)")
        self.status = 0xB0 | ((channel - 1) & 0x0F)
        self.cc, self.hires = cc, hires
        self.outs = []
        if virtual_name:
            m = rtmidi.MidiOut(name=virtual_name)
            m.open_virtual_port(virtual_name)
            self.outs.append(m)
        for pat in port_patterns:
            m = rtmidi.MidiOut(name=virtual_name or "pedal2midi")
            ports = m.get_ports()
            idx = next((i for i, p in enumerate(ports) if pat.lower() in p.lower()), None)
            if idx is None:
                sys.exit(f"No MIDI output matching {pat!r}. Available: {ports}")
            m.open_port(idx, virtual_name or "pedal2midi")
            print(f"MIDI out -> {ports[idx]}")
            self.outs.append(m)

    def send(self, q):
        if self.hires:  # 14-bit: MSB on cc, LSB on cc+32
            msgs = [[self.status, self.cc, q >> 7], [self.status, self.cc + 32, q & 0x7F]]
        else:
            msgs = [[self.status, self.cc, q]]
        for m in self.outs:
            for msg in msgs:
                m.send_message(msg)

    def close(self):
        for m in self.outs:
            m.close_port()


def osc_message(address, value):
    def pad(b):
        return b + b"\0" * (4 - len(b) % 4)
    return pad(address.encode()) + pad(b",f") + struct.pack(">f", value)


class OscSink:
    def __init__(self, target, address):
        host, _, port = target.rpartition(":")
        self.addr = (host or "127.0.0.1", int(port))
        self.path = address
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    def send(self, value):
        try:
            self.sock.sendto(osc_message(self.path, value), self.addr)
        except OSError:
            pass  # receiver not running yet - ignore


# --------------------------------------------------------------------------- calibration

def load_cal(path):
    try:
        with open(path) as f:
            c = json.load(f)
        return int(c["min"]), int(c["max"])
    except (OSError, ValueError, KeyError):
        return None


def calibrate(src, seconds, path):
    print(f"Calibrating for {seconds:.0f}s - rock the pedal fully heel-to-toe several times...")
    lo, hi = None, None
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        v = read_filtered(src)
        if v is not None:
            lo = v if lo is None else min(lo, v)
            hi = v if hi is None else max(hi, v)
            print(f"\r  now {v:6d}   min {lo:6d}   max {hi:6d}   ", end="", flush=True)
        time.sleep(0.005)
    print()
    if lo is None or hi - lo < 50:
        sys.exit("Range too small - is the pedal wired correctly? Nothing saved.")
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w") as f:
        json.dump({"min": lo, "max": hi}, f)
    print(f"Saved min={lo} max={hi} to {path}")


# --------------------------------------------------------------------------- main

def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Expression pedal (voltage) -> MIDI CC / OSC")
    g = p.add_argument_group("input")
    g.add_argument("--source", choices=["iio", "sim"], default="iio")
    g.add_argument("--device", default="iio:device0", help="IIO device (default iio:device0)")
    g.add_argument("--channel", type=int, default=0, help="ADC channel, e.g. 0 = AIN0 (default 0)")
    g.add_argument("--rate", type=float, default=250.0, help="sample rate in Hz (default 250)")
    g.add_argument("--list", action="store_true", help="list IIO ADC devices/channels and exit")

    g = p.add_argument_group("calibration / response")
    g.add_argument("--calibrate", type=float, metavar="SECONDS", help="record pedal range and save it")
    g.add_argument("--cal-file", default=DEFAULT_CAL)
    g.add_argument("--raw-min", type=int, help="override calibrated minimum")
    g.add_argument("--raw-max", type=int, help="override calibrated maximum (BBB: 4095)")
    g.add_argument("--smoothing", type=float, default=15.0, help="low-pass time constant in ms (default 15)")
    g.add_argument("--curve", type=float, default=1.0, help="response exponent: 1 linear, >1 slower start, <1 faster start")
    g.add_argument("--invert", action="store_true", help="reverse pedal direction")
    g.add_argument("--hysteresis", type=float, default=0.75, help="steps of movement needed to send (default 0.75)")
    g.add_argument("--deadzone", type=float, default=0.02, help="fraction trimmed at each end (default 0.02)")

    g = p.add_argument_group("MIDI output")
    g.add_argument("--midi-channel", type=int, default=1, help="1-16 (default 1)")
    g.add_argument("--cc", type=int, default=11, help="controller number (default 11 = expression)")
    g.add_argument("--hires", action="store_true", help="14-bit CC (MSB on cc, LSB on cc+32); cc must be < 32")
    g.add_argument("--virtual-name", default="pedal2midi", help="virtual port name ('' to disable)")
    g.add_argument("--midi-out", action="append", default=[], metavar="NAME",
                   help="also send to an existing port whose name contains NAME (repeatable)")
    g.add_argument("--no-midi", action="store_true", help="disable MIDI entirely")

    g = p.add_argument_group("OSC output")
    g.add_argument("--osc", metavar="HOST:PORT", help="send OSC, e.g. 127.0.0.1:57120 for SuperCollider")
    g.add_argument("--osc-address", default="/pedal")

    p.add_argument("--print", action="store_true", help="print values as they are sent")
    a = p.parse_args(argv)
    if not 1 <= a.midi_channel <= 16:
        p.error("--midi-channel must be 1-16")
    if not 0 <= a.cc <= (31 if a.hires else 127):
        p.error("--cc must be 0-31 with --hires, else 0-127")
    return a


def main(argv=None):
    a = parse_args(argv)
    if a.list:
        list_iio()
        return

    src = SimSource() if a.source == "sim" else IIOSource(a.device, a.channel)

    if a.calibrate:
        try:
            calibrate(src, a.calibrate, a.cal_file)
        finally:
            src.close()
        return

    cal = load_cal(a.cal_file) or (0, 4095)
    raw_min = a.raw_min if a.raw_min is not None else cal[0]
    raw_max = a.raw_max if a.raw_max is not None else cal[1]
    steps = 16384 if a.hires else 128
    proc = Processor(raw_min, raw_max, a.rate, a.smoothing, a.curve, a.invert,
                     steps, a.hysteresis, a.deadzone)

    midi = None if a.no_midi else MidiSink(a.virtual_name, a.midi_out, a.midi_channel, a.cc, a.hires)
    osc = OscSink(a.osc, a.osc_address) if a.osc else None
    if not midi and not osc and not a.print:
        sys.exit("Nothing to do: MIDI disabled and no --osc/--print given.")

    running = True

    def stop(*_):
        nonlocal running
        running = False
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    where = "sim" if a.source == "sim" else src.path
    print(f"pedal2midi: {where}  range {raw_min}..{raw_max}  ch {a.midi_channel} cc {a.cc}"
          f"{' (14-bit)' if a.hires else ''}{'  osc ' + a.osc if osc else ''}", flush=True)

    period = 1.0 / a.rate
    nxt = time.monotonic()
    try:
        while running:
            raw = read_filtered(src)
            if raw is not None:
                q = proc.process(raw)
                if q is not None:
                    if midi:
                        midi.send(q)
                    if osc:
                        osc.send(q / (steps - 1))
                    if a.print:
                        print(f"raw {raw:6d} -> {q}", flush=True)
            nxt += period
            delay = nxt - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            else:
                nxt = time.monotonic()  # fell behind; don't try to catch up
    finally:
        src.close()
        if midi:
            midi.close()


if __name__ == "__main__":
    main()
