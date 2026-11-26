import struct
import unittest

from pedal2midi import Processor, osc_message


class ProcessorTest(unittest.TestCase):
    def make(self, **kw):
        args = dict(raw_min=0, raw_max=4095, rate=250, smoothing_ms=0, deadzone=0.0)
        args.update(kw)
        return Processor(**args)

    def test_endpoints(self):
        p = self.make()
        self.assertEqual(p.process(0), 0)
        self.assertEqual(p.process(4095), 127)
        self.assertEqual(p.process(0), 0)

    def test_deadzone_reaches_ends(self):
        p = self.make(deadzone=0.02)
        self.assertEqual(p.process(4000), 127)
        self.assertEqual(p.process(60), 0)

    def test_hysteresis_suppresses_jitter(self):
        p = self.make()
        step = 4095 / 127
        base = 64 * step
        self.assertEqual(p.process(base), 64)
        # wobble of +-0.6 step around 64 must not send anything
        for d in (0.6, -0.6, 0.6, -0.6):
            self.assertIsNone(p.process(base + d * step))
        self.assertEqual(p.process(base + 1.0 * step), 65)

    def test_invert(self):
        p = self.make(invert=True)
        self.assertEqual(p.process(0), 127)

    def test_smoothing_converges(self):
        p = self.make(smoothing_ms=15)
        p.process(0)
        out = None
        for _ in range(500):
            v = p.process(4095)
            out = v if v is not None else out
        self.assertEqual(out, 127)

    def test_hires(self):
        p = self.make(steps=16384)
        self.assertEqual(p.process(4095), 16383)


class OscTest(unittest.TestCase):
    def test_message_layout(self):
        m = osc_message("/pedal", 0.5)
        self.assertEqual(m[:8], b"/pedal\0\0")
        self.assertEqual(m[8:12], b",f\0\0")
        self.assertEqual(struct.unpack(">f", m[12:])[0], 0.5)
        self.assertEqual(len(m) % 4, 0)


if __name__ == "__main__":
    unittest.main()
