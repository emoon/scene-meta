"""Unit tests for archive extraction safety and ADF decoding helpers."""

import gzip
import pathlib
import subprocess
import tempfile
import unittest
import unittest.mock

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

    def test_parse_xdftool_line_handles_spaces_and_indentation(self):
        line = "My Demo File.exe   12345  ----rwed  01.01.1993 12:00:00"
        self.assertEqual(media._parse_xdftool_line(line), (0, "My Demo File.exe", False))
        dir_line = "Sub Dir Name         DIR  ----rwed  01.01.1993 12:00:00"
        self.assertEqual(media._parse_xdftool_line(dir_line), (0, "Sub Dir Name", True))
        indented = "  1                 385416  ----r-ed  23.11.1992 12:45:34.32"
        self.assertEqual(media._parse_xdftool_line(indented), (2, "1", False))
        dotdot = "  ..                   DIR  ----rwed  23.11.1992 12:45:34.32"
        self.assertIsNone(media._parse_xdftool_line(dotdot))

    def test_xdftool_file_paths_tracks_indentation_and_skips_summary(self):
        listing = "\n".join([
            "El Traductor                  VOLUME  --------  16.04.1996 17:45:41.32  DOS0:ofs #512",
            "  1                           385416  ----r-ed  23.11.1992 12:45:34.32",
            "  c                              DIR  ----rwed  16.04.1996 17:46:30.00",
            "    Type                        2284  --p-rwed  13.08.1988 19:03:25.34",
            "  libs                           DIR  ----rwed  16.04.1996 17:46:30.00",
            "    sub                          DIR  ----rwed  16.04.1996 17:46:30.00",
            "      foo.library               4096  ----rwed  16.04.1996 17:46:30.00",
            "  My Dir                         DIR  ----rwed  16.04.1996 17:46:30.00",
            "    My File.exe                 1024  ----rwed  16.04.1996 17:46:30.00",
            "  ..                             DIR  ----rwed  16.04.1996 17:46:30.00",
            "  after.exe                     2048  ----rwed  16.04.1996 17:46:30.00",
            "  __BadBlocks                    512  ----rwed  16.04.1996 17:43:07.26",
            "sum:          1654  827Ki        846848",
        ])
        self.assertEqual(
            list(media._xdftool_file_paths(listing)),
            ["1", "c/Type", "libs/sub/foo.library", "My Dir/My File.exe", "after.exe"],
        )
        self.assertEqual(list(media._xdftool_file_paths("")), [])
        dirs_only = "\n".join([
            "Vol                           VOLUME  --------  16.04.1996 17:45:41.32  DOS0:ofs #512",
            "  empty                          DIR  ----rwed  16.04.1996 17:46:30.00",
            "sum:             2    1Ki          1024",
        ])
        self.assertEqual(list(media._xdftool_file_paths(dirs_only)), [])

    def test_unpack_disk_falls_back_to_per_file_on_unpack_error(self):
        d = self._tmpdir()
        adf = d / "disk.adf"
        adf.write_bytes(b"DOS\0")
        listing = "\n".join([
            "  1                           1024  ----rwed  01.01.1993 12:00:00",
            "  bad                         1024  ----rwed  01.01.1993 12:00:00",
            "  s                            DIR  ----rwed  01.01.1993 12:00:00",
            "    startup-sequence            17  ----rwed  01.01.1993 12:00:00",
        ])
        reads = []

        def fake_run(cmd, **kwargs):
            op = cmd[2]
            if op == "unpack":
                raise subprocess.CalledProcessError(3, cmd)
            if op == "list":
                return subprocess.CompletedProcess(cmd, 0, stdout=listing, stderr="")
            if op == "read":
                rel, dst = cmd[3], pathlib.Path(cmd[4])
                reads.append(rel)
                if rel == "bad":
                    dst.write_bytes(b"partial")
                    raise subprocess.CalledProcessError(3, cmd)
                dst.write_bytes(f"data:{rel}".encode())
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
            raise AssertionError(f"unexpected xdftool op: {op}")

        with unittest.mock.patch("subprocess.run", side_effect=fake_run):
            tree = media._unpack_disk(adf, d / "box")

        self.assertEqual(tree, d / "box" / "files")
        self.assertEqual(reads, ["1", "bad", "s/startup-sequence"])
        self.assertEqual((tree / "1").read_bytes(), b"data:1")
        self.assertEqual((tree / "s" / "startup-sequence").read_bytes(), b"data:s/startup-sequence")
        self.assertFalse((tree / "bad").exists())

    def test_unpack_disk_per_file_returns_none_on_list_error_or_zero_extracted(self):
        d = self._tmpdir()
        adf = d / "disk.adf"
        adf.write_bytes(b"DOS\0")
        with unittest.mock.patch("subprocess.run", side_effect=subprocess.CalledProcessError(1, ["xdftool"])):
            self.assertIsNone(media._unpack_disk_per_file(adf, d / "t1"))

        listing = "  only  512  ----rwed  01.01.1993 12:00:00\n"

        def fail_reads(cmd, **kwargs):
            if cmd[2] == "list":
                return subprocess.CompletedProcess(cmd, 0, stdout=listing, stderr="")
            raise subprocess.CalledProcessError(3, cmd)

        with unittest.mock.patch("subprocess.run", side_effect=fail_reads):
            self.assertIsNone(media._unpack_disk_per_file(adf, d / "t2"))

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
