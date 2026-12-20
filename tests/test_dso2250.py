import os
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from dso2250 import extract_firmware, scope  # noqa: E402


def fake_table(n, base):
    """n 16-byte data records + EOF, in the driver's 22-byte layout (synthetic data)."""
    out = b""
    for i in range(n):
        out += struct.pack("<HHB", 16, base + 16 * i, 0) + bytes([i] * 16) + b"\0"
    return out + struct.pack("<HHB", 0, 0, 1) + bytes(17)


class TestFirmware(unittest.TestCase):
    def test_extract_and_read_back(self):
        blob = b"MZ" + bytes(100) + fake_table(10, 0x100) + bytes(40) + fake_table(60, 0)
        with tempfile.TemporaryDirectory() as d:
            drv = os.path.join(d, "fake.sys")
            with open(drv, "wb") as f:
                f.write(blob)
            extract_firmware.main([drv, "--out", d])
            fw = scope.read_ihex(os.path.join(d, "dso2250_firmware.hex"))
            ld = scope.read_ihex(os.path.join(d, "dso2250_loader.hex"))
        self.assertEqual(len(fw), 60)            # the larger table is the firmware
        self.assertEqual(len(ld), 10)
        self.assertEqual(fw[3], (48, bytes([3] * 16)))


class TestProtocol(unittest.TestCase):
    def test_trigger_index(self):
        self.assertEqual(scope.trigger_index(0), 0)
        self.assertEqual(scope.trigger_index(1), 1)
        self.assertEqual(scope.trigger_index(2), 3)
        self.assertEqual(scope.trigger_index(3), 2)

    def test_split_channels(self):
        raw = bytes([20, 10, 21, 11, 22, 12])    # CH2, CH1 pairs
        self.assertEqual(scope.split_channels(raw, 0), ([10, 11, 12], [20, 21, 22]))
        self.assertEqual(scope.split_channels(raw, 1), ([11, 12, 10], [21, 22, 20]))

    def test_gain(self):
        # vendor DLL: gain code (0, 2, 3) per 1-2-5 step; relay A below 1 V/div, B below 100 mV/div
        self.assertEqual(scope.gain_settings(5), (3, False, False, 8))
        self.assertEqual(scope.gain_settings(1), (0, False, False, 6))
        self.assertEqual(scope.gain_settings(0.5), (3, True, False, 5))
        self.assertEqual(scope.gain_settings(0.01), (0, True, True, 0))

    def test_downsampler(self):
        self.assertEqual(scope.downsampler_for(1e9), (1, 100e6))
        self.assertEqual(scope.downsampler_for(10e6), (10, 10e6))
        self.assertEqual(scope.downsampler_for(1)[0], 65536)

    def test_simulated_capture(self):
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "sim")
            scope.main(["capture", "--simulate", "-t", "100us", "-o", out])
            with open(out + ".csv") as f:
                rows = [line for line in f if not line.startswith("#")]
        self.assertEqual(rows[0].strip(), "time_s,ch1_V,ch2_V,ch1_raw,ch2_raw")
        self.assertEqual(len(rows), 1 + scope.RECORD)


if __name__ == "__main__":
    unittest.main()
