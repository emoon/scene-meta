"""Unit tests for archive extraction safety and ADF decoding helpers."""

import gzip
import pathlib
import tempfile
import unittest

from scenemeta.amiga import archive, media

ADF = media.CYLINDERS * media.CYL_BYTES


class ArchiveMediaHardeningTest(unittest.TestCase):
    def _tmpdir(self):
        d = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(media._rmtree, d)
        return d

    def test_as_adf_cache_key_atomic_rename_and_corrupt_adz_cleanup(self):
        d = self._tmpdir()
        work = d / "work"
        a_dir, b_dir = d / "a", d / "b"
        a_dir.mkdir()
        b_dir.mkdir()
        adz_a = a_dir / "disk.adz"
        adz_b = b_dir / "disk.adz"
        adz_a.write_bytes(gzip.compress(b"DOS\0" + b"\0" * (ADF - 4)))
        adz_b.write_bytes(gzip.compress(b"DOS\1" + b"\0" * (ADF - 4)))
        out_a = media._as_adf(adz_a, work)
        out_b = media._as_adf(adz_b, work)
        self.assertIsNotNone(out_a)
        self.assertIsNotNone(out_b)
        self.assertNotEqual(out_a, out_b)
        self.assertEqual(out_a.read_bytes()[:4], b"DOS\0")
        self.assertEqual(out_b.read_bytes()[:4], b"DOS\1")
        bad = d / "bad.adz"
        bad.write_bytes(b"not-gzip-data")
        self.assertIsNone(media._as_adf(bad, work))
        self.assertEqual(list((work / "adf").glob("*.tmp")), [])

    def test_parse_xdftool_entry_handles_spaces_in_filenames(self):
        line = "My Demo File.exe   12345  ----rwed  01.01.1993 12:00:00"
        self.assertEqual(media._parse_xdftool_entry(line), ("My Demo File.exe", False))
        dir_line = "Sub Dir Name         DIR  ----rwed  01.01.1993 12:00:00"
        self.assertEqual(media._parse_xdftool_entry(dir_line), ("Sub Dir Name", True))

    def test_volume_name_supports_hd_adf_sector_1760(self):
        hd = bytearray(1802240)
        root_off = 1760 * 512
        hd[root_off:root_off + 4] = b"\0\0\0\x02"
        hd[root_off + 432] = 6
        hd[root_off + 433:root_off + 439] = b"HDDisk"
        self.assertEqual(media.volume_name(bytes(hd)), "HDDisk")

    def test_strip_symlinks_removes_host_symlinks(self):
        d = self._tmpdir()
        real = d / "real.bin"
        real.write_bytes(b"ok")
        link = d / "evil_link"
        link.symlink_to("/etc/passwd")
        archive._strip_symlinks(d)
        self.assertTrue(real.is_file())
        self.assertFalse(link.exists())
        self.assertFalse(link.is_symlink())
