import pathlib
import tempfile
import unittest

import numpy
from PIL import Image

from scenemeta.core import shots


def png(d, name, fill, size=(100, 10), patch=0):
    """A grey picture, with ``patch`` pixels of its first row white."""
    a = numpy.full((size[1], size[0], 3), fill, dtype=numpy.uint8)
    a[0, :patch] = 255
    p = pathlib.Path(d) / name
    Image.fromarray(a).save(p)
    return p


class DistinctTest(unittest.TestCase):
    def test_the_same_picture_is_kept_once(self):
        with tempfile.TemporaryDirectory() as d:
            ps = [png(d, f"{i}.png", 10) for i in range(3)]
            self.assertEqual(shots.distinct(ps), [0])

    def test_a_picture_that_differs_enough_is_kept(self):
        with tempfile.TemporaryDirectory() as d:
            ps = [png(d, "a.png", 10), png(d, "b.png", 10, patch=50),
                  png(d, "c.png", 10, patch=50)]
            self.assertEqual(shots.distinct(ps), [0, 1])

    def test_a_small_change_is_not_new(self):
        with tempfile.TemporaryDirectory() as d:
            # 1 pixel in 1000 differs: under the 2% limit
            ps = [png(d, "a.png", 10), png(d, "b.png", 10, patch=1)]
            self.assertEqual(shots.distinct(ps), [0])

    def test_changes_count_against_the_last_kept_not_the_last_seen(self):
        with tempfile.TemporaryDirectory() as d:
            # each step is 1.5%, together 3%
            ps = [png(d, "a.png", 10, size=(100, 10)),
                  png(d, "b.png", 10, patch=15),
                  png(d, "c.png", 10, patch=30)]
            self.assertEqual(shots.distinct(ps), [0, 2])

    def test_a_different_size_is_new(self):
        with tempfile.TemporaryDirectory() as d:
            ps = [png(d, "a.png", 10), png(d, "b.png", 10, size=(50, 10))]
            self.assertEqual(shots.distinct(ps), [0, 1])

    def test_empty_list_returns_empty(self):
        self.assertEqual(shots.distinct([]), [])

    def test_exact_permille_boundary_is_not_new(self):
        with tempfile.TemporaryDirectory() as d:
            # 20 pixels in 1000 == permille 20 (strict > required)
            ps = [png(d, "a.png", 10, size=(100, 10)),
                  png(d, "b.png", 10, size=(100, 10), patch=20),
                  png(d, "c.png", 10, size=(100, 10), patch=21)]
            self.assertEqual(shots.distinct(ps), [0, 2])


class MetaTest(unittest.TestCase):
    def test_a_shot_says_where_it_came_from(self):
        m = shots.meta(7, {"title": "x"}, "a500", 50,
                       [("01.png", 500, (320, 256))], "shots")
        self.assertEqual(m["shots"], [{"file": "01.png", "frame": 500,
                                       "seconds": 10.0, "width": 320,
                                       "height": 256}])
        self.assertEqual((m["schema"], m["id"], m["machine"]), (1, 7, "a500"))

    def test_the_entry_digest_follows_the_entry(self):
        self.assertNotEqual(shots.entry_digest({"a": 1}),
                            shots.entry_digest({"a": 2}))


class TodoTest(unittest.TestCase):
    FOUND = {1: {}, 2: {}, 3: {}}

    def test_those_without_screenshots_and_not_done(self):
        self.assertEqual(shots.todo(self.FOUND, None, {1, 2, 9}, {2}), [1])

    def test_named_ids_override_the_screenshot_filter(self):
        self.assertEqual(shots.todo(self.FOUND, [3], set(), set()), [3])

    def test_named_but_done_is_still_done(self):
        self.assertEqual(shots.todo(self.FOUND, [3], set(), {3}), [])


class PngSizeTest(unittest.TestCase):
    def test_width_and_height_from_the_header(self):
        with tempfile.TemporaryDirectory() as d:
            p = png(d, "a.png", 0, size=(704, 576))
            self.assertEqual(shots.png_size(p), (704, 576))

    def test_non_png_raises_value_error(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "bad.png"
            p.write_bytes(b"not a png file at all!")
            with self.assertRaises(ValueError):
                shots.png_size(p)


class HelpersTest(unittest.TestCase):
    def test_file_shots_copies_numbered_pngs_and_returns_sizes(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            src_a = png(root, "a.png", 10, size=(64, 32))
            src_b = png(root, "b.png", 20, size=(80, 40))
            dest = root / "out"
            filed = shots.file_shots(dest, [src_a, src_b])
            self.assertEqual(filed, [("01.png", (64, 32)), ("02.png", (80, 40))])
            self.assertTrue((dest / "01.png").is_file())
            self.assertTrue((dest / "02.png").is_file())

    def test_done_reads_ids_from_meta_files(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            shots.write_meta(root / "12", {"id": 12})
            shots.write_meta(root / "99", {"id": 99})
            (root / "55").mkdir()  # no meta.json
            self.assertEqual(shots.done(root), {12, 99})

    def test_checked_accepts_existing_dir_and_rejects_missing(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(shots.checked(d), pathlib.Path(d))
            with self.assertRaises(SystemExit):
                shots.checked(pathlib.Path(d) / "missing")

    def test_summary_formats_shots_and_reason(self):
        self.assertEqual(
            shots.summary(7, "Demo", {"status": "shots", "shots": [1, 2], "reason": ""}),
            "7 Demo: shots (2)")
        self.assertEqual(
            shots.summary(7, "Demo", {"status": "none", "shots": [], "reason": "crash"}),
            "7 Demo: none (crash)")

    def test_play_runs_and_logs_each_item(self):
        lines = []
        shots.play([1, 2, 3], lambda x: f"done {x}", jobs=2,
                   log=lambda s, flush=False: lines.append(s))
        self.assertEqual(lines, ["done 1", "done 2", "done 3"])
