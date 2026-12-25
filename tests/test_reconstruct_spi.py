"""Synthetic-data tests; these do not access a real firmware image or hardware."""
import importlib.util
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "reconstruct_spi.py"
spec = importlib.util.spec_from_file_location("reconstruct_spi", SCRIPT)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class ReconstructionTests(unittest.TestCase):
    def setUp(self):
        self.original = bytes([0xFF]) * m.SPI_SIZE
        self.fresh = bytearray(self.original)
        self.fresh[m.DXE_END + 12] = 0x42
        self.fresh[-1] = 0x81
        self.fresh = bytes(self.fresh)
        self.patched = bytearray(self.original[m.BIOS_START:m.BIOS_START + m.BIOS_SIZE])
        self.patched[0x58] = 0x17
        self.patched[0x87c98] = 0x33
        self.patched = bytes(self.patched)

    def test_exact_splice_and_layout(self):
        result, lo, hi, first, last, count = m.reconstruct(self.original, self.fresh, self.patched)
        self.assertEqual((lo, hi, first, last, count),
                         (0x11000, 0x98fff, 0x11058, 0x98c98, 2))
        self.assertEqual(result[:lo], self.fresh[:lo])
        self.assertEqual(result[hi+1:], self.fresh[hi+1:])
        self.assertEqual(result[m.BIOS_START:m.DXE_END], self.patched[:m.DXE_SIZE])
        self.assertEqual(len(result), m.SPI_SIZE)

    def test_sizes(self):
        for args in ((b'', self.fresh, self.patched),
                     (self.original, self.fresh[:-1], self.patched),
                     (self.original, self.fresh, self.patched[:-1])):
            with self.subTest(lengths=tuple(map(len, args))):
                with self.assertRaises(ValueError):
                    m.reconstruct(*args)

    def test_reject_outside_dxe(self):
        patched = bytearray(self.patched)
        patched[m.DXE_SIZE] = 0
        with self.assertRaisesRegex(ValueError, "outside"):
            m.reconstruct(self.original, self.fresh, patched)

    def test_reject_stale_dxe(self):
        fresh = bytearray(self.fresh)
        fresh[m.BIOS_START] = 0
        with self.assertRaisesRegex(ValueError, "Fresh DXE"):
            m.reconstruct(self.original, fresh, self.patched)

    def test_reject_descriptor_change(self):
        fresh = bytearray(self.fresh)
        fresh[0] = 0
        with self.assertRaisesRegex(ValueError, "prefix"):
            m.reconstruct(self.original, fresh, self.patched)

    def test_reject_no_changes(self):
        with self.assertRaisesRegex(ValueError, "No changed"):
            m.reconstruct(self.original, self.fresh,
                          self.original[m.BIOS_START:m.BIOS_START+m.BIOS_SIZE])

    def test_cli_and_refuse_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            for name, data in (("original", self.original), ("fresh", self.fresh),
                               ("patched", self.patched)):
                (root / name).write_bytes(data)
            args = [sys.executable, str(SCRIPT), "--original", str(root / "original"),
                    "--fresh", str(root / "fresh"), "--patched-bios", str(root / "patched"),
                    "--output", str(root / "out"), "--layout", str(root / "layout")]
            p = subprocess.run(args, capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual((root / "layout").read_text(), "00011000:00098fff dxe\n")
            self.assertEqual((root / "out").read_bytes(),
                             m.reconstruct(self.original, self.fresh, self.patched)[0])
            self.assertIn("Offline checks passed", p.stdout)
            p = subprocess.run(args, capture_output=True, text=True)
            self.assertNotEqual(p.returncode, 0)
            self.assertIn("refusing to overwrite", p.stderr)


if __name__ == "__main__":
    unittest.main()
