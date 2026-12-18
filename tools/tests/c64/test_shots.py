import io
import pathlib
import tempfile
import types
import unittest
from unittest import mock

import numpy
from PIL import Image

from scenemeta.c64 import machines, shots, swapwait


def png_bytes(fill, size=(40, 20), patch=0):
    a = numpy.full((size[1], size[0], 3), fill, dtype=numpy.uint8)
    a[0, :patch] = 255
    buf = io.BytesIO()
    Image.fromarray(a).save(buf, format="PNG")
    return buf.getvalue()


def log(shot_ids, basic=()):
    """A run of one sample per second, with pictures at ``shot_ids``."""
    samples = [swapwait.Sample(i * 1_000_000, 0, 0, str(i)) for i in range(10)]
    return types.SimpleNamespace(samples=samples, basic=set(basic),
                                 pictures=[(i, b"") for i in shot_ids])


class ChosenTest(unittest.TestCase):
    def test_pictures_of_moving_samples_are_chosen(self):
        # sample 0 has nothing to differ from
        self.assertEqual(shots.chosen(log([0, 3, 6]), types.SimpleNamespace(
            ended_cycles=None)), [(1, 3_000_000), (2, 6_000_000)])

    def test_the_basic_prompt_is_not_a_picture_of_the_production(self):
        self.assertEqual(shots.chosen(log([3, 6], basic={3}),
                                      types.SimpleNamespace(ended_cycles=None)),
                         [(1, 6_000_000)])

    def test_nothing_after_the_production_ended(self):
        self.assertEqual(shots.chosen(log([3, 6]), types.SimpleNamespace(
            ended_cycles=4_000_000)), [(0, 3_000_000)])


class CaptureTest(unittest.TestCase):
    PROD = types.SimpleNamespace(id=42, title="Demo", links=[("csdb", "x.d64")])

    def _best(self, verdict_str, pictures, ended_cycles=None, basic=()):
        samples = [swapwait.Sample(i * 1_000_000, 0, 0, f"h{i}") for i in range(6)]
        run_log = types.SimpleNamespace(samples=samples, basic=set(basic),
                                        pictures=pictures)
        v = types.SimpleNamespace(verdict=verdict_str, ended_cycles=ended_cycles)
        return types.SimpleNamespace(machine="pal_1541", verdict=v, log=run_log)

    def test_no_variants_returns_none_with_problems(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(shots.media, "variants",
                                  return_value=([], ["no d64"])):
            res = shots.capture(self.PROD, pathlib.Path(d))
        self.assertEqual((res["status"], res["reason"], res["shots"]),
                         ("none", "no d64", []))

    def test_non_working_verdict_returns_none(self):
        best = self._best("crash", [])
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(shots.media, "variants",
                                  return_value=([object()], [])), \
                mock.patch.object(shots.sweep, "climb",
                                  return_value=([best], best)):
            res = shots.capture(self.PROD, pathlib.Path(d))
        self.assertEqual((res["status"], res["reason"], res["shots"]),
                         ("none", "did not run: crash", []))

    def test_no_alive_pictures_returns_none(self):
        # Sample 0 is not alive (nothing prior to differ from).
        best = self._best("works", [(0, png_bytes(10))])
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(shots.media, "variants",
                                  return_value=([object()], [])), \
                mock.patch.object(shots.sweep, "climb",
                                  return_value=([best], best)):
            res = shots.capture(self.PROD, pathlib.Path(d))
        self.assertEqual((res["status"], res["reason"], res["shots"]),
                         ("none", "no picture worth keeping", []))

    def test_happy_path_files_distinct_alive_shots_with_metadata(self):
        p_a = png_bytes(10, size=(40, 20))
        p_b = png_bytes(200, size=(40, 20))
        # Picture 0 (sample 1, p_a): distinct + alive -> kept
        # Picture 1 (sample 2, p_a): duplicate of p_a -> dropped
        # Picture 2 (sample 4, p_b): distinct + alive -> kept
        best = self._best("works", [(1, p_a), (2, p_a), (4, p_b)])
        m = machines.BY_NAME["pal_1541"]
        fps = m.hz / m.cycles_per_frame
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(shots.media, "variants",
                                  return_value=([object()], [])), \
                mock.patch.object(shots.sweep, "climb",
                                  return_value=([best], best)):
            out = pathlib.Path(d)
            res = shots.capture(self.PROD, out)
            self.assertEqual(res["status"], "shots")
            self.assertEqual(res["machine"], "pal_1541")
            self.assertEqual(len(res["shots"]), 2)
            f0 = int(1_000_000 // m.cycles_per_frame)
            f1 = int(4_000_000 // m.cycles_per_frame)
            self.assertEqual(res["shots"], [
                {"file": "01.png", "frame": f0, "seconds": round(f0 / fps, 1),
                 "width": 40, "height": 20},
                {"file": "02.png", "frame": f1, "seconds": round(f1 / fps, 1),
                 "width": 40, "height": 20},
            ])
            self.assertTrue((out / "42" / "01.png").is_file())
            self.assertTrue((out / "42" / "02.png").is_file())


class RunAndCliTest(unittest.TestCase):
    def test_run_writes_meta_and_respects_named_filter(self):
        import json
        p1 = types.SimpleNamespace(id=1, title="One", links=[])
        p2 = types.SimpleNamespace(id=2, title="Two", links=[])
        fake_res = {"schema": 1, "id": 1, "status": "none", "reason": "r",
                    "source": "entry", "entry": "abc", "machine": "",
                    "captured": "2026-12-18", "shots": []}

        def fake_capture(prod, out):
            return {**fake_res, "id": prod.id}

        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(shots, "capture", side_effect=fake_capture), \
                mock.patch.object(shots.demozoo, "ids_without_screenshots",
                                  return_value={1}):
            out = pathlib.Path(d)
            lines = []
            shots.run([p1, p2], out, jobs=1, named=False,
                      log=lambda s, flush=False: lines.append(s))
            self.assertEqual(lines, ["1 One: none (r)"])
            self.assertTrue((out / "1" / "meta.json").is_file())
            self.assertFalse((out / "2" / "meta.json").exists())
            self.assertEqual(json.loads((out / "1" / "meta.json").read_text())["id"], 1)

            # named=True overrides ids_without_screenshots, still skips done (id 1).
            lines.clear()
            shots.run([p1, p2], out, jobs=1, named=True,
                      log=lambda s, flush=False: lines.append(s))
            self.assertEqual(lines, ["2 Two: none (r)"])
            self.assertTrue((out / "2" / "meta.json").is_file())

    def test_cli_shots_requires_out_and_bypasses_store(self):
        import os
        from scenemeta.c64 import __main__ as c64_main

        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(SystemExit):
                c64_main.main(["shots"])

        prods = [types.SimpleNamespace(id=7, title="Seven")]
        with mock.patch.object(c64_main.cli, "open_store") as open_store, \
                mock.patch.object(c64_main.cli, "selected", return_value=prods), \
                mock.patch.object(c64_main.shots, "run", return_value=0) as run:
            rc = c64_main.main(["shots", "--out", "/tmp", "--ids", "7", "--jobs", "2"])
        self.assertEqual(rc, 0)
        open_store.assert_not_called()
        run.assert_called_once_with(prods, "/tmp", jobs=2, named=True)


if __name__ == "__main__":
    unittest.main()
