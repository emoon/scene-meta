import csv
import pathlib
import tempfile
import unittest
from unittest import mock

from scenemeta import document, merge, validate
from scenemeta.amiga import framerate, gate, player, replay, store
from scenemeta.core import gatelog
from scenemeta.core.errors import CannotPlay


def _write_trace(path: pathlib.Path, rows: list[tuple[int, int, list[int]]]):
    """Write a minimal trace.csv with (solid, alert, 32-cell-values) per frame."""
    header = ["frame", "solid", "alert"] + [f"v{i}" for i in range(32)]
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        for frame, (solid, alert, cells) in enumerate(rows, start=1):
            w.writerow([frame, solid, f"{alert:x}"] + [f"{c:08x}" for c in cells])


class AnalyzeTraceTest(unittest.TestCase):
    def _tmp_trace(self, rows) -> pathlib.Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = pathlib.Path(tmp.name) / "trace.csv"
        _write_trace(p, rows)
        return p

    def test_empty_and_single_frame_traces(self):
        p = self._tmp_trace([])
        r = framerate.analyze_trace(p)
        self.assertEqual(r["frames"], 0)
        self.assertEqual(r["p50"], 0.0)
        self.assertFalse(r["had_alert"])

        p1 = self._tmp_trace([(0, 0x80000004, [0] * 32)])
        r1 = framerate.analyze_trace(p1)
        self.assertEqual(r1["frames"], 1)
        self.assertTrue(r1["had_alert"])

        p_no = self._tmp_trace([(0, 0xFFFFFFFF, [0] * 32)])
        self.assertFalse(framerate.analyze_trace(p_no)["had_alert"])

    def test_steady_10fps_and_copper_bar_resistance(self):
        # 600 frames = 6 windows of 100 frames (12 s).
        # Cells 0..3 change every frame (50 Hz copper bar overlay).
        # Cells 4..19 (16 cells) change every 5th frame (10 fps main effect).
        rows = []
        for f in range(601):
            cells = [0] * 32
            for c in range(4):
                cells[c] = f
            for c in range(4, 20):
                cells[c] = f // 5
            rows.append((0, 0, cells))
        r = framerate.analyze_trace(self._tmp_trace(rows))
        self.assertEqual(r["active_s"], 12.0)
        self.assertAlmostEqual(r["p50"], 10.0, delta=0.5)
        self.assertEqual(r["pct_under_15"], 100.0)
        self.assertFalse(r["had_alert"])

    def test_solid_windows_are_skipped(self):
        rows = []
        # 200 solid frames + 400 active frames at 25 fps
        for f in range(601):
            if f < 200:
                rows.append((1, 0, [f] * 32))
            else:
                v = f // 2
                rows.append((0, 0, [v] * 16 + [0] * 16))
        r = framerate.analyze_trace(self._tmp_trace(rows))
        self.assertEqual(r["active_s"], 8.0)
        self.assertAlmostEqual(r["p50"], 25.0, delta=0.5)

    def test_sustained_filter_drops_isolated_boot_blip(self):
        rows = []
        # Window 0: isolated 2-fps boot blip; Windows 1-2: static; Windows 3-5: 25 fps
        for f in range(601):
            if f < 100:
                v = f // 25
                rows.append((0, 0, [v] * 8 + [0] * 24))
            elif f < 300:
                rows.append((0, 0, [99] * 32))
            else:
                v = f // 2
                rows.append((0, 0, [v] * 16 + [0] * 16))
        p = self._tmp_trace(rows)
        r_sust = framerate.analyze_trace(p, sustained=True)
        r_raw = framerate.analyze_trace(p, sustained=False)
        self.assertEqual(r_raw["active_s"], 8.0)
        self.assertEqual(r_sust["active_s"], 6.0)
        self.assertEqual(r_sust["raw_active_s"], 8.0)
        self.assertAlmostEqual(r_sust["p50"], 25.0, delta=0.5)


class ClassifyTest(unittest.TestCase):
    def _m(self, p50, active_s, had_alert=False, p90=None):
        return {
            "p50": p50,
            "p90": p90 if p90 is not None else p50,
            "active_s": active_s,
            "had_alert": had_alert,
        }

    def test_promote_clear_fps_gain(self):
        outcome, _ = framerate.classify_comparison(self._m(8.5, 160), self._m(48.2, 164))
        self.assertEqual(outcome, "promote")

    def test_promote_precalc_rescue(self):
        outcome, reason = framerate.classify_comparison(self._m(1.2, 6), self._m(25.0, 158))
        self.assertEqual(outcome, "promote")
        self.assertIn("precalc", reason)

    def test_regress_on_alert_or_active_drop(self):
        o1, _ = framerate.classify_comparison(self._m(8.0, 100), self._m(40.0, 100, had_alert=True))
        self.assertEqual(o1, "regress")
        o2, _ = framerate.classify_comparison(self._m(25.0, 156), self._m(41.8, 16))
        self.assertEqual(o2, "regress")
        o3, _ = framerate.classify_comparison(self._m(15.0, 74), self._m(2.0, 0))
        self.assertEqual(o3, "regress")

    def test_even_for_non_cpu_bound_or_already_smooth(self):
        o1, _ = framerate.classify_comparison(self._m(3.5, 104), self._m(2.0, 84))
        self.assertEqual(o1, "even")
        o2, _ = framerate.classify_comparison(self._m(44.1, 152), self._m(43.8, 158))
        self.assertEqual(o2, "even")

    def test_needs_compare(self):
        self.assertTrue(framerate.needs_compare(self._m(12.0, 100)))
        self.assertTrue(framerate.needs_compare(self._m(30.0, 4)))
        self.assertFalse(framerate.needs_compare(self._m(25.0, 100)))


class StoreFramerateTest(unittest.TestCase):
    def test_put_get_and_filter_by_machine(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = store.Store(pathlib.Path(tmp.name) / "scene.db")
        self.addCleanup(db.close)

        entry = {"title": "Sustain", "machine": "a1200_fast"}
        base = {"frames": 9000, "active_s": 160.0, "p10": 6.0, "p25": 7.5,
                "p50": 8.5, "p90": 12.5, "pct_under_15": 92.0, "pct_under_25": 95.0}
        fast = {"frames": 9000, "active_s": 164.0, "p10": 35.0, "p25": 45.0,
                "p50": 48.2, "p90": 50.0, "pct_under_15": 0.0, "pct_under_25": 2.0}

        db.put_framerate(18447, "a1200_fast", entry, base)
        db.put_framerate(18447, "a1200_060", entry, fast)

        got = db.framerate(18447, "a1200_060")
        self.assertIsNotNone(got)
        self.assertEqual(got[1]["p50"], 48.2)
        self.assertEqual(len(db.framerates()), 2)
        self.assertEqual(list(db.framerates("a1200_060")), [(18447, "a1200_060")])

        table = framerate.format_report(
            [(18447, entry, "a1200_fast", base, fast)], "a1200_060")
        self.assertIn("promote", table)
        self.assertIn("Sustain", table)

    def test_run_preserves_base_on_compare_failure_and_respects_cache_settings(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = store.Store(pathlib.Path(tmp.name) / "scene.db")
        self.addCleanup(db.close)

        entry = {"title": "Test", "machine": "a1200"}
        base_res = {
            "frames": 9000, "active_s": 80.0, "p10": 6.0, "p25": 7.0,
            "p50": 8.0, "p90": 10.0, "pct_under_15": 100.0, "pct_under_25": 100.0,
            "had_alert": False, "target_frames": 9000, "patient": False,
        }

        def fake_measure(prod, e, default, mach, **kw):
            if mach == "a1200_060":
                raise CannotPlay("missing 060 ROM")
            return dict(base_res, target_frames=kw["frames"], patient=kw["patient"])

        logs = []
        cap = lambda msg, **_: logs.append(msg)
        with mock.patch.object(replay, "all_entries", return_value={42: entry}), \
             mock.patch.object(framerate, "default_machine", return_value="a500"), \
             mock.patch.object(player.media, "require_mirror"), \
             mock.patch.object(framerate, "measure", side_effect=fake_measure) as m:
            # Duplicate ids should run once, and base result must be saved even if compare fails.
            errs = framerate.run(db, ids=[42, 42], jobs=1, frames=9000, log=cap)
            self.assertEqual(errs, 1)
            self.assertIsNotNone(db.framerate(42, "a1200"))
            self.assertIsNone(db.framerate(42, "a1200_060"))
            self.assertEqual(m.call_count, 2)

            # Report ignores --again and skips stale entry digests.
            rep_logs = []
            framerate.run(db, ids=[42], report_only=True, again=True,
                          log=lambda msg, **_: rep_logs.append(msg))
            self.assertIn("Test", "\n".join(rep_logs))

            # Different --frames invalidates cached base.
            m.reset_mock()
            framerate.run(db, ids=[42], jobs=1, frames=3000, compare=None, log=cap)
            self.assertEqual(m.call_count, 1)


class RunsBestOnTest(unittest.TestCase):
    def test_validate_document_merge_and_gatelog_stability(self):
        entry = {"title": "Lapsuus", "group": "Maturefurk", "source": "script",
                 "machine": "a1200_030"}
        enriched = {**entry, "runs_best_on": "a1200_060"}

        # Adding runs_best_on must not invalidate existing gate/ending digests.
        self.assertEqual(gatelog.name(entry), gatelog.name(enriched))

        # Rendering places runs_best_on right after machine.
        rendered = document.render("demozoo", 25838, enriched)
        self.assertIn('machine = "a1200_030"\nruns_best_on = "a1200_060"', rendered)

        # Validation accepts distinct preset, rejects unknown or duplicate preset.
        presets = {"a500": {}, "a1200_030": {}, "a1200_060": {}}
        self.assertEqual(list(validate._production("demozoo", enriched, presets, "a500")), [])
        self.assertTrue(any("not in" in p for p in validate._production(
            "demozoo", {**entry, "runs_best_on": "a4000"}, presets, "a500")))
        self.assertTrue(any("repeats machine" in p for p in validate._production(
            "demozoo", {**entry, "runs_best_on": "a1200_030"}, presets, "a500")))
        self.assertTrue(any("repeats machine" in p for p in validate._production(
            "demozoo", {"title": "Arte", "source": "script", "runs_best_on": "a500"},
            presets, "a500")))

        # Merge preserves runs_best_on when a fresh sweep replaces same playback.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = pathlib.Path(tmp.name)
        (d / "machines.toml").write_text('default = "a500"\n[a500]\n[a1200_030]\n[a1200_060]\n')
        (d / "l.toml").write_text(rendered + "\n")
        rep = merge.merge(d, [("demozoo", 25838, entry)])
        self.assertEqual(rep.replaced, 0)
        self.assertIn('runs_best_on = "a1200_060"', (d / "l.toml").read_text())

    def test_export_best_preview_and_gated_write(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = pathlib.Path(tmp.name)
        data_dir = root / "data"
        data_dir.mkdir()
        (data_dir / "machines.toml").write_text(
            'default = "a500"\n[a500]\n[a1200_030]\n[a1200_060]\n')
        e1 = {"title": "Alpha", "source": "script", "machine": "a1200_030"}
        e2 = {"title": "Beta", "source": "script", "machine": "a1200_030"}
        e3 = {"title": "Gamma", "source": "verified", "machine": "a1200_030"}
        e4 = {"title": "Delta", "source": "ai", "machine": "a1200_030"}
        (data_dir / "a.toml").write_text(document.render("demozoo", 1, e1) + "\n")
        (data_dir / "b.toml").write_text(document.render("demozoo", 2, e2) + "\n")
        (data_dir / "g.toml").write_text(document.render("demozoo", 3, e3) + "\n")
        (data_dir / "d.toml").write_text(document.render("demozoo", 4, e4) + "\n")

        db_path = root / "scene.db"
        db = store.Store(db_path)
        self.addCleanup(db.close)
        slow = {"frames": 9000, "active_s": 100.0, "p10": 2.0, "p25": 3.0,
                "p50": 4.0, "p90": 6.0, "pct_under_15": 100.0, "pct_under_25": 100.0,
                "had_alert": False}
        fast = {"frames": 9000, "active_s": 120.0, "p10": 35.0, "p25": 40.0,
                "p50": 45.0, "p90": 50.0, "pct_under_15": 0.0, "pct_under_25": 0.0,
                "had_alert": False}
        for pid, e in ((1, e1), (2, e2), (3, e3), (4, e4)):
            db.put_framerate(pid, "a1200_030", e, slow)
            db.put_framerate(pid, "a1200_060", e, fast)

        # Preview mode: writes nothing, skips verified entry, includes ai entry.
        logs = []
        framerate.export_best(data=data_dir, db_path=db_path, write=False,
                              log=lambda m, **_: logs.append(m))
        self.assertIn("3 proposed; 0 written", logs[-1])
        self.assertNotIn("runs_best_on", (data_dir / "a.toml").read_text())
        self.assertNotIn("runs_best_on", (data_dir / "d.toml").read_text())

        # Write mode: entries 1 and 4 pass gate, entry 2 fails gate.
        class _J:
            def __init__(self, passed, reason=""):
                self.passed = passed
                self.reason = reason

        def fake_gate(prod, override, default):
            self.assertEqual(override["machine"], "a1200_060")
            return (_J(True) if prod in (1, 4) else _J(False, "crashed")), "sha"

        with mock.patch.object(gate, "_one", side_effect=fake_gate), \
             mock.patch.object(framerate.player.media, "require_mirror"):
            logs.clear()
            framerate.export_best(data=data_dir, db_path=db_path, jobs=1,
                                  write=True, log=lambda m, **_: logs.append(m))
        self.assertIn("2 passed gate; 1 failed; 2 written", logs[-1])
        self.assertIn('runs_best_on = "a1200_060"', (data_dir / "a.toml").read_text())
        self.assertIn('runs_best_on = "a1200_060"', (data_dir / "d.toml").read_text())
        self.assertIn('source = "ai"', (data_dir / "d.toml").read_text())
        self.assertNotIn("runs_best_on", (data_dir / "b.toml").read_text())
        self.assertNotIn("runs_best_on", (data_dir / "g.toml").read_text())
        self.assertEqual(validate.check_platform(data_dir), [])


if __name__ == "__main__":
    unittest.main()
