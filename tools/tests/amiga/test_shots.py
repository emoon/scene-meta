import json
import pathlib
import tempfile
import unittest
from unittest import mock

from scenemeta.amiga import shots
from scenemeta.amiga.emulator import Sample
from scenemeta.core import shots as core_shots
from scenemeta.core.errors import BadEntry, CannotPlay


def sample(frame, pc=0x40000000, dmacon=0x39F):
    return Sample(frame=frame, pc=pc, dmacon=dmacon, bplcon0=0, resets=0,
                  df0="", shot="")


ROM, SHELL_DMA = 0xF813A2, 0x3F0


class ChosenTest(unittest.TestCase):
    def test_only_kept_pictures_of_alive_samples(self):
        s = [sample(f) for f in (250, 500, 750, 1000)]
        alive = [False, True, True, True]
        self.assertEqual(shots.chosen(s, alive, {0, 1, 3}),
                         [(1, 500), (3, 1000)])

    def test_nothing_alive_nothing_chosen(self):
        s = [sample(250)]
        self.assertEqual(shots.chosen(s, [False], {0}), [])


class RunningTest(unittest.TestCase):
    def test_a_demo_that_exits_to_the_shell_ends_there(self):
        s = [sample(250), sample(500), sample(750, ROM, SHELL_DMA),
             sample(1000, ROM, SHELL_DMA)]
        self.assertEqual(shots.running(s), 2)

    def test_a_demo_waiting_in_rom_with_sound_is_still_running(self):
        s = [sample(250), sample(500, ROM, 0x39F)]
        self.assertEqual(shots.running(s), 2)

    def test_a_run_that_never_left_rom_is_all_kept(self):
        # An OS-friendly demo waits in exec: that is not the shell.
        s = [sample(250, ROM, SHELL_DMA), sample(500, ROM, SHELL_DMA)]
        self.assertEqual(shots.running(s), 2)

    def test_the_shell_is_not_picked_even_if_it_looks_alive(self):
        s = [sample(250), sample(500, ROM, SHELL_DMA)]
        self.assertEqual(shots.chosen(s, [True, True], {0, 1}), [(0, 250)])


class CannotPlayTest(unittest.TestCase):
    def one(self, entry, error, text):
        """``_one`` raises ``error``; returns the meta filed, or None."""
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(shots.player.machines, "require_rom"), \
                mock.patch.object(shots.player.workbench, "require_libs"), \
                mock.patch.object(shots.player.media, "variants",
                                  return_value=([], ["x"])), \
                mock.patch.object(shots.player.emulator, "run") as run:
            out = pathlib.Path(d)
            with self.assertRaisesRegex(error, text):
                shots._one(7, {"title": "x", **entry}, "a500", out)
            run.assert_not_called()
            filed = out / "7" / core_shots.META
            return json.loads(filed.read_text()) if filed.exists() else None

    def test_an_error_is_reported_and_leaves_the_production_undone(self):
        # A meta.json would mark it done: no media is not "no shots".
        self.assertIsNone(self.one({}, CannotPlay, "no media: x"))

    def test_an_entry_that_is_the_error_is_filed_as_one(self):
        # It is not played again until somebody changes it.
        entry = {"events": [{"at": 10, "key": "bogus"}]}
        filed = self.one(entry, BadEntry, "'bogus'")
        self.assertEqual(
            (filed["status"], filed["machine"], filed["shots"]),
            ("error", "a500", []))
        self.assertIn("no way to press key 'bogus'", filed["reason"])
        self.assertEqual(filed["entry"],
                         core_shots.entry_digest({"title": "x", **entry}))


class CaptureTest(unittest.TestCase):
    def _write_png(self, path, fill, size=(40, 20), patch=0):
        import numpy
        from PIL import Image
        a = numpy.full((size[1], size[0], 3), fill, dtype=numpy.uint8)
        a[0, :patch] = 255
        Image.fromarray(a).save(path)

    def _run_capture(self, samples, verdicts_works, verdict_str, png_specs):
        import types

        def fake_play(prod, entry, default, keep=None):
            for idx, fill, patch in png_specs:
                self._write_png(keep / f"{idx:04d}.png", fill, patch=patch)
            log = types.SimpleNamespace(samples=samples, system_copper=0)
            v = types.SimpleNamespace(works=verdicts_works, verdict=verdict_str)
            return types.SimpleNamespace(machine="a500", log=log, verdict=v)

        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(shots.player, "play", side_effect=fake_play):
            out = pathlib.Path(d)
            res = shots.capture(7, {"title": "Demo"}, "a500", out)
            files = sorted(p.name for p in (out / "7").glob("*.png")) if (out / "7").exists() else []
            return res, files

    def test_happy_path_dedupes_and_keeps_more_than_12_alive_frames(self):
        # 15 samples: 0..14; samples 1..14 are alive (distinct shot hashes/frames),
        # with sample 3 duplicating sample 2's PNG to verify core.distinct deduping,
        # leaving 13 distinct alive frames (> old MAX_SHOTS = 12 cap).
        samples = [
            Sample(frame=(i + 1) * 250, pc=0x40000000, dmacon=0x39F,
                   bplcon0=0x4200, resets=0, df0="", shot=f"h{i}")
            for i in range(15)
        ]
        # Distinct fills/patches for 0..14 except index 3 matches index 2.
        specs = [(i, (i * 17) % 256, 0) for i in range(15)]
        specs[3] = (3, specs[2][1], specs[2][2])
        alive = [False] + [True] * 14
        with mock.patch.object(shots.verdict, "alive_flags", return_value=alive):
            res, files = self._run_capture(samples, True, "works", specs)
        self.assertEqual(res["status"], "shots")
        self.assertEqual(res["machine"], "a500")
        self.assertEqual(len(res["shots"]), 13)
        self.assertEqual(len(files), 13)
        self.assertEqual(files[0], "01.png")
        self.assertEqual(files[-1], "13.png")
        # Sample 1 -> frame 500 (10.0s), sample 3 skipped as duplicate of sample 2.
        self.assertEqual(res["shots"][0], {
            "file": "01.png", "frame": 500, "seconds": 10.0,
            "width": 40, "height": 20,
        })
        frames = [s["frame"] for s in res["shots"]]
        self.assertNotIn(1000, frames)  # sample 3's frame dropped as duplicate
        self.assertEqual(frames[-1], 15 * 250)

    def test_non_working_verdict_returns_none(self):
        samples = [sample(250)]
        res, files = self._run_capture(samples, False, "crash", [(0, 10, 0)])
        self.assertEqual((res["status"], res["reason"], res["shots"]),
                         ("none", "did not run: crash", []))
        self.assertEqual(files, [])

    def test_no_alive_pictures_returns_none(self):
        samples = [sample(250), sample(500)]
        with mock.patch.object(shots.verdict, "alive_flags",
                               return_value=[False, False]):
            res, files = self._run_capture(samples, True, "works",
                                           [(0, 10, 0), (1, 200, 0)])
        self.assertEqual((res["status"], res["reason"], res["shots"]),
                         ("none", "no picture worth keeping", []))
        self.assertEqual(files, [])
