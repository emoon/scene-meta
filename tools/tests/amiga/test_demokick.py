"""Unit tests for Demokick HD/floppy staging, bounded loading extensions,
and canary/strict regression gates."""

import json
import pathlib
import signal
import tempfile
import unittest
from unittest import mock

from scenemeta.amiga import (
    demokick, machines, media, player, verdict, workbench,
)
from scenemeta.amiga.emulator import RunLog, Sample
from scenemeta.core.errors import CannotPlay
from .test_alertshot import black, make_rgb
from .test_demokick_telemetry import _ndjson


def _outcome(log, v, **kw):
    return demokick._AttemptOutcome(
        log, v, v.verdict, kw.get("crash"), None, kw.get("sseq_retry", 0),
        None, kw.get("db_res"), kw.get("run_frames", 9000), False)


class BoundedLoadExtensionTest(unittest.TestCase):
    def _log(self, *, last_dma=8900, pc=0xF88D8C, cyls=None):
        samps = []
        for i in range(36):
            c = cyls[i] if cyls else [40]
            samps.append(Sample(
                frame=(i + 1) * 250, pc=pc, dmacon=0x3F0, bplcon0=0x9200,
                resets=0, df0="disk.adf", shot="same", last_dma=last_dma,
                cyls=c))
        return RunLog(samps, [], 0, False, "")

    def test_extends_active_dos_loader_past_launch_milestone(self):
        lg = self._log(last_dma=8950, cyls=[[40]] * 36)
        v = verdict.Verdict("no-activity", 2)
        db_res = {"magic": demokick.DB_MAGIC, "step": demokick.DB_STEP_RUN, "lines": 2}
        self.assertTrue(demokick._should_extend_outcome(
            _outcome(lg, v, db_res=db_res), demokick.EXTENDED_LOAD_FRAMES))

    def test_extends_active_trackloader_beyond_boot_cylinders(self):
        lg = self._log(last_dma=8900, cyls=[[48]] * 36)
        v = verdict.Verdict("no-activity", 0)
        self.assertTrue(demokick._should_extend_outcome(
            _outcome(lg, v), demokick.EXTENDED_LOAD_FRAMES))

    def test_does_not_extend_ofs_boot_retry_loop(self):
        lg = self._log(last_dma=8950, cyls=[[0] if i % 2 == 0 else [40] for i in range(36)])
        v = verdict.Verdict("no-activity", 0)
        # With sseq_retry > 0: rejected even if db_res were somehow present.
        self.assertFalse(demokick._should_extend_outcome(
            _outcome(lg, v, sseq_retry=5), demokick.EXTENDED_LOAD_FRAMES))
        # Without sseq_retry or DOS run, oscillating only on cyls {0, 40}: rejected.
        self.assertFalse(demokick._should_extend_outcome(
            _outcome(lg, v), demokick.EXTENDED_LOAD_FRAMES))

    def test_does_not_extend_stale_dma_parked_crashed_or_already_extended(self):
        v = verdict.Verdict("no-activity", 2)
        db_res = {"magic": demokick.DB_MAGIC, "step": demokick.DB_STEP_RUN, "lines": 2}
        self.assertFalse(demokick._should_extend_outcome(
            _outcome(self._log(last_dma=5000), v, db_res=db_res), demokick.EXTENDED_LOAD_FRAMES))
        self.assertFalse(demokick._should_extend_outcome(
            _outcome(self._log(pc=demokick.PARK_PC), v, db_res=db_res), demokick.EXTENDED_LOAD_FRAMES))
        self.assertFalse(demokick._should_extend_outcome(
            _outcome(self._log(), v, crash="guru:vec4@00010000", db_res=db_res), demokick.EXTENDED_LOAD_FRAMES))
        self.assertFalse(demokick._should_extend_outcome(
            _outcome(self._log(), v, run_frames=demokick.EXTENDED_LOAD_FRAMES, db_res=db_res),
            demokick.EXTENDED_LOAD_FRAMES))

    def test_extends_active_hd_wait_drq_from_sibling_map(self):
        with tempfile.TemporaryDirectory() as td:
            rom = pathlib.Path(td) / "demokick.rom"
            rom.write_bytes(b"")
            (pathlib.Path(td) / "demokick.map").write_text(
                "  0x00f8db58 hd_wait_ready: local reloc, size 0\n"
                "  0x00f8db7a hd_wait_drq: local reloc, size 0\n"
                "  0x00f8dba2 hd_probe_board: local reloc, size 0\n",
                encoding="utf-8",
            )
            v = verdict.Verdict("no-activity", 0)
            # Half-open [lo, hi): lo included, hi excluded.
            self.assertTrue(demokick._should_extend_outcome(
                _outcome(self._log(last_dma=-1, pc=0x00F8DB7A), v),
                demokick.EXTENDED_LOAD_FRAMES,
                rom_path=str(rom),
            ))
            self.assertFalse(demokick._should_extend_outcome(
                _outcome(self._log(last_dma=-1, pc=0x00F8DBA2), v),
                demokick.EXTENDED_LOAD_FRAMES,
                rom_path=str(rom),
            ))
            # Only the last 8 samples are checked.
            old_only = self._log(last_dma=-1, pc=0x00F8DB58)
            old_only.samples[-9] = old_only.samples[-9].__class__(
                **{**old_only.samples[-9].__dict__, "pc": 0x00F8DB84})
            self.assertFalse(demokick._should_extend_outcome(
                _outcome(old_only, v),
                demokick.EXTENDED_LOAD_FRAMES,
                rom_path=str(rom),
            ))
            in_window = self._log(last_dma=-1, pc=0x00F8DB58)
            in_window.samples[-8] = in_window.samples[-8].__class__(
                **{**in_window.samples[-8].__dict__, "pc": 0x00F8DB84})
            self.assertTrue(demokick._should_extend_outcome(
                _outcome(in_window, v),
                demokick.EXTENDED_LOAD_FRAMES,
                rom_path=str(rom),
            ))

    def test_run_with_extensions_forwards_rom_path(self):
        v = verdict.Verdict("no-activity", 0)
        out = _outcome(self._log(last_dma=-1, pc=0x00F8DB84), v)
        ready = player.Ready(
            {"title": "T", "machine": "a1200_060"},
            machines.BY_NAME["a1200_060"],
            media.Variant("hd", []),
        )
        opts = mock.Mock(
            rom_path="/tmp/demokick.rom", no_jit=False,
            early_probe=False, interval=demokick.DEFAULT_INTERVAL,
        )
        with mock.patch.object(demokick, "_run_attempt", return_value=out), \
                mock.patch.object(demokick, "_should_extend_outcome", return_value=False) as ext:
            demokick._run_with_extensions(ready, (), opts, 9000)
        ext.assert_called_once_with(out, demokick.EXTENDED_LOAD_FRAMES, rom_path="/tmp/demokick.rom")


class AdaptUaeAndJitTest(unittest.TestCase):
    def test_no_jit_keeps_fpu_strict_and_pins_deterministic_pacing(self):
        m = machines.BY_NAME["a1200_060"]
        text = demokick._adapt_uae(m, is_hd=False, no_jit=True)
        self.assertIn("cachesize=0\n", text)
        self.assertIn("fpu_strict=true\n", text)
        self.assertIn("cpu_speed=real\n", text)
        self.assertNotIn("cpu_throttle=", text)
        self.assertNotIn("cpu_speed=max\n", text)
        self.assertNotIn("comp_trustbyte=", text)
        self.assertNotIn("compfpu=", text)
        self.assertIn("addmem2=0x08000000,0x4000000\n", text)

    def test_play_one_disables_jit_automatically_for_060_floppy(self):
        m = machines.BY_NAME["a1200_060"]
        ready = player.Ready({"title": "T", "machine": "a1200_060"}, m,
                             media.Variant("floppy", ["a.adf"]))
        log = RunLog([], [], 0, False, "")
        seen = {}

        def fake_run_once(r, rf, acts, opts):
            seen["run_no_jit"] = opts.no_jit
            return log, None, 0, 0, None, None

        with mock.patch.object(demokick, "ready_demokick", return_value=ready), \
                mock.patch.object(demokick, "_run_once", side_effect=fake_run_once):
            demokick.play_one(1, {"title": "T", "machine": "a1200_060"},
                              "a1200", "/rom.rom", no_jit=False)
        self.assertTrue(seen["run_no_jit"])

    def test_should_extend_load_extends_active_cpu_precalc(self):
        samps = [
            Sample(frame=(i + 1) * 250, pc=0x8001000 + i * 4, dmacon=0x200,
                   bplcon0=0, resets=0, df0="", shot="same", last_dma=-1)
            for i in range(36)
        ]
        lg = RunLog(samps, [], 0, False, "")
        v = verdict.Verdict("no-activity", 0)
        self.assertTrue(demokick._should_extend_outcome(
            _outcome(lg, v), demokick.EXTENDED_LOAD_FRAMES))

    def test_causal_reason_precedence_and_guru_verdict_consistency(self):
        m = machines.BY_NAME["a1200"]
        ready = player.Ready(
            {"title": "T", "machine": "a1200", "disks": ["a.adf", "b.adf"],
             "events": [{"at": 10, "disk": 2}]},
            m, media.Variant("floppy", ["a.adf", "b.adf"]))
        samps = [
            Sample(frame=(i + 1) * 250, pc=demokick.PARK_PC, dmacon=0x200,
                   bplcon0=0, resets=0, df0="a.adf", shot="same", cyls=[0])
            for i in range(12)
        ]
        log = RunLog(samps, [], 0, False, "")
        db_no_prog = {"magic": demokick.DB_MAGIC, "programs_run": 0, "last_rc": 0, "step": 11}
        with mock.patch.object(demokick, "ready_demokick", return_value=ready), \
                mock.patch.object(demokick, "_run_once",
                                  return_value=(log, None, 0, 0, db_no_prog, None)):
            res = demokick.play_one(1, ready.entry, "a1200", "/rom.rom")
        self.assertEqual(res.reason, "park:no-program")

        # When guru overrides a clean "works" verdict, verdict becomes works-then-crash.
        works_samps = [
            Sample(frame=(i + 1) * 250, pc=0x2000, dmacon=0x20F,
                   bplcon0=0, resets=0, df0="a.adf", shot="same", cyls=[40])
            for i in range(12)
        ]
        works_log = RunLog(works_samps, [], 0, False, "")
        guru = {"vec": 4, "vec_hex": "00000004", "kind": "vec",
                "pc": "00002000", "sr": "2000", "addr": "00000000"}
        with mock.patch.object(demokick, "ready_demokick", return_value=ready), \
                mock.patch.object(demokick, "_run_once",
                                  return_value=(works_log, guru, 0, 0, None, None)):
            res2 = demokick.play_one(1, ready.entry, "a1200", "/rom.rom")
        self.assertFalse(res2.passed)
        self.assertEqual(res2.verdict, "works-then-crash")
        self.assertEqual(res2.reason, "crash:guru:vec4@00002000")

    def test_explicit_frames_does_not_truncate_late_key_events(self):
        m = machines.BY_NAME["a1200"]
        entry = {"title": "T", "machine": "a1200",
                 "events": [{"at": 200, "key": "lmb"}]}
        ready = player.Ready(entry, m, media.Variant("floppy", ["a.adf"]))
        seen = {}

        def fake_run_once(r, rf, acts, opts):
            seen["run_frames"] = rf
            return RunLog([], [], 0, False, ""), None, 0, 0, None, None

        with mock.patch.object(demokick, "ready_demokick", return_value=ready), \
                mock.patch.object(demokick, "_run_once", side_effect=fake_run_once):
            demokick.play_one(1, entry, "a1200", "/rom.rom", frames=9000)
        self.assertEqual(seen["run_frames"], player.frames_of(entry))

    def test_shorten_long_names_shortens_all_over_30_byte_entries(self):
        with tempfile.TemporaryDirectory() as t:
            root = pathlib.Path(t)
            long_doc = "a" * 32 + ".txt"
            long_asset = "b" * 32 + ".mp3"
            long_exe = "c" * 32 + ".exe"
            long_dir = "d" * 35
            long_nested = "e" * 35 + ".bin"
            (root / long_doc).write_bytes(b"readme")
            (root / long_asset).write_bytes(b"audio")
            (root / long_exe).write_bytes(b"exe")
            (root / long_dir).mkdir()
            (root / long_dir / long_nested).write_bytes(b"nested")
            renames = workbench.shorten_long_names(root)
            renamed = dict(renames)
            self.assertEqual(set(renamed), {long_doc, long_asset, long_exe, long_dir, long_nested})
            for new in renamed.values():
                self.assertLessEqual(len(new.encode("latin-1")), 30)
            self.assertTrue((root / renamed[long_dir] / renamed[long_nested]).is_file())

    def test_shorten_long_names_rewrites_text_refs_and_skips_binaries(self):
        with tempfile.TemporaryDirectory() as t:
            root = pathlib.Path(t)
            long_tex = "circle-texture_alpha_circle-texture.pcx"
            prefix = "a" * 32
            longer = prefix + ".pcx"
            (root / "data").mkdir()
            (root / "data" / long_tex).write_bytes(b"pcx")
            (root / "data" / prefix).write_bytes(b"raw")
            (root / "data" / longer).write_bytes(b"pcx2")
            # JSON with trailing NUL before LF (matches 277287 scene.json).
            scene = (root / "data" / "scene.json")
            scene.write_bytes(
                f'{{"emissive": "data/{long_tex.upper()}", "a": "{longer}", "b": "{prefix}"}}\x00\n'
                .encode("latin-1"))
            (root / "s").mkdir()
            sseq = root / "s" / "startup-sequence"
            sseq.write_text(f"show data/{long_tex}\n", encoding="latin-1")
            # Amiga HUNK exe and NUL-containing binary must not be touched.
            hunk = root / "demo.exe"
            hunk_raw = media.HUNK_MAGIC + b"\x00" * 16 + long_tex.encode("latin-1")
            hunk.write_bytes(hunk_raw)
            blob = root / "data.bin"
            blob_raw = b"\x01\x00" + long_tex.encode("latin-1") + b"\x00\x02"
            blob.write_bytes(blob_raw)

            renames = dict(workbench.shorten_long_names(root))
            short = renames[long_tex]
            self.assertNotEqual(renames[longer], renames[prefix] + ".pcx")
            self.assertEqual(
                scene.read_bytes(),
                f'{{"emissive": "data/{short}", "a": "{renames[longer]}", "b": "{renames[prefix]}"}}\x00\n'
                .encode("latin-1"))
            self.assertEqual(sseq.read_text(encoding="latin-1"), f"show data/{short}\n")
            self.assertEqual(hunk.read_bytes(), hunk_raw)
            self.assertEqual(blob.read_bytes(), blob_raw)

    def test_stage_hd_mirrors_assigned_subdir_refs(self):
        with tempfile.TemporaryDirectory() as t:
            tmp = pathlib.Path(t)
            src = tmp / "src"
            src.mkdir()
            (src / "abuse").write_bytes(
                media.HUNK_MAGIC + b"\0" * 16 + b"DH1:demo/mod.gabbahv5\0")
            (src / "mod.gabbahv5").write_bytes(b"MODDATA")
            v = media.Variant("hd", [], root=str(src), command='"abuse"\n')
            ready = player.Ready({"title": "Abuse"}, machines.BY_NAME["a1200"], v)
            staged = tmp / "staged" / "hd"
            staged.parent.mkdir()
            demokick._stage_hd(staged, ready, assign=(("DH1", "Demo:"),))
            self.assertEqual((staged / "demo" / "mod.gabbahv5").read_bytes(), b"MODDATA")

    def test_run_timeout_scales_for_030_and_060(self):
        self.assertEqual(demokick._run_timeout(machines.BY_NAME["a500"], 9000), 240)
        self.assertEqual(demokick._run_timeout(machines.BY_NAME["a1200_fast"], 9000), 240)
        self.assertEqual(demokick._run_timeout(machines.BY_NAME["a1200_030"], 9000), 480)
        self.assertEqual(demokick._run_timeout(machines.BY_NAME["a1200_060"], 9000), 480)
        self.assertEqual(demokick._run_timeout(machines.BY_NAME["a1200_060_ks31"], 9000), 480)

    def test_stage_hd_command_none_and_longest_prefix_substitution(self):
        with tempfile.TemporaryDirectory() as t:
            tmp = pathlib.Path(t)
            src = tmp / "src"
            src.mkdir()
            prefix = "p" * 32
            longer = prefix + ".exe"
            (src / prefix).write_bytes(b"data")
            (src / longer).write_bytes(b"\x00\x00\x03\xf3" + b"\x00" * 32)
            v = media.Variant("hd", [], root=str(src), command=f'"{longer}"\n')
            ready = player.Ready({"title": "T"}, machines.BY_NAME["a1200"], v)
            staged = tmp / "s1" / "hd"
            staged.parent.mkdir()
            _, renames = demokick._stage_hd(staged, ready, assign=())
            renamed = dict(renames)
            ss = (staged / "s" / "startup-sequence").read_text(encoding="latin-1")
            self.assertIn(f'"{renamed[longer]}"\n', ss)
            # Also exercise command=None path in _stage_hd.
            v_nocmd = media.Variant("hd", [], root=str(src), command=None)
            ready_nc = player.Ready({"title": "T"}, machines.BY_NAME["a1200"], v_nocmd)
            staged2 = tmp / "s2" / "hd"
            staged2.parent.mkdir()
            hdf_path, renames_nc = demokick._stage_hd(staged2, ready_nc, assign=())
            self.assertTrue(hdf_path.is_file())
            self.assertEqual(set(dict(renames_nc)), {prefix, longer})

    def test_stage_datatypes_copies_without_overwriting(self):
        with tempfile.TemporaryDirectory() as t:
            tmp = pathlib.Path(t)
            boot = tmp / "boot"
            (boot / "C").mkdir(parents=True)
            (boot / "Devs" / "DataTypes" / "nested").mkdir(parents=True)
            (boot / "Classes" / "DataTypes").mkdir(parents=True)
            (boot / "C" / "AddDataTypes").write_bytes(b"ADT")
            (boot / "Devs" / "DataTypes" / "ILBM").write_bytes(b"ILBM-BOOT")
            (boot / "Devs" / "DataTypes" / "nested" / "skip").write_bytes(b"SKIP")
            (boot / "Classes" / "DataTypes" / "ilbm.datatype").write_bytes(b"DT-CLS")
            root = tmp / "hd"
            (root / "c").mkdir(parents=True)
            (root / "c" / "adddatatypes").write_bytes(b"DEMO-ADT")
            (root / "devs" / "datatypes").mkdir(parents=True)
            (root / "devs" / "datatypes" / "ilbm").write_bytes(b"DEMO-OWN")
            workbench.stage_datatypes(root, boot_dir=boot)
            self.assertEqual([p.name for p in (root / "c").iterdir()], ["adddatatypes"])
            self.assertEqual((root / "c" / "adddatatypes").read_bytes(), b"DEMO-ADT")
            # Existing lowercase devs/datatypes is reused (no duplicate DataTypes dir) and subdirs skipped.
            self.assertEqual([p.name for p in (root / "devs").iterdir()], ["datatypes"])
            self.assertEqual([p.name for p in (root / "devs" / "datatypes").iterdir()], ["ilbm"])
            self.assertEqual((root / "devs" / "datatypes" / "ilbm").read_bytes(), b"DEMO-OWN")
            self.assertEqual((root / "libs" / "datatypes" / "ilbm.datatype").read_bytes(), b"DT-CLS")
            # Fresh root copies AddDataTypes when absent.
            fresh = tmp / "fresh"
            fresh.mkdir()
            workbench.stage_datatypes(fresh, boot_dir=boot)
            self.assertEqual((fresh / "c" / "AddDataTypes").read_bytes(), b"ADT")

    def test_stage_ahi_copies_without_overwriting(self):
        with tempfile.TemporaryDirectory() as t:
            tmp = pathlib.Path(t)
            boot = tmp / "boot"
            (boot / "Devs" / "AHI").mkdir(parents=True)
            (boot / "Devs" / "AudioModes").mkdir(parents=True)
            (boot / "Devs" / "ahi.device").write_bytes(b"AHI-DEV")
            (boot / "Devs" / "AHI" / "paula.audio").write_bytes(b"PAULA-DRV")
            (boot / "Devs" / "AudioModes" / "PAULA").write_bytes(b"PAULA-MODE")
            root = tmp / "hd"
            (root / "devs" / "audiomodes").mkdir(parents=True)
            (root / "devs" / "ahi.device").write_bytes(b"DEMO-AHI")
            (root / "devs" / "audiomodes" / "paula").write_bytes(b"DEMO-PAULA")
            workbench.stage_ahi(root, boot_dir=boot)
            self.assertEqual((root / "devs" / "ahi.device").read_bytes(), b"DEMO-AHI")
            self.assertEqual((root / "devs" / "AHI" / "paula.audio").read_bytes(), b"PAULA-DRV")
            self.assertEqual((root / "devs" / "audiomodes" / "paula").read_bytes(), b"DEMO-PAULA")
            fresh = tmp / "fresh"
            fresh.mkdir()
            workbench.stage_ahi(fresh, boot_dir=boot)
            self.assertEqual((fresh / "devs" / "ahi.device").read_bytes(), b"AHI-DEV")
            self.assertEqual((fresh / "devs" / "AHI" / "paula.audio").read_bytes(), b"PAULA-DRV")
            self.assertEqual((fresh / "devs" / "AudioModes" / "PAULA").read_bytes(), b"PAULA-MODE")

    def test_stage_fonts_copies_recursively_without_overwriting(self):
        with tempfile.TemporaryDirectory() as t:
            tmp = pathlib.Path(t)
            boot = tmp / "boot"
            (boot / "Fonts" / "topaz").mkdir(parents=True)
            (boot / "Fonts" / "topaz.font").write_bytes(b"BOOT-TOPAZ")
            (boot / "Fonts" / "topaz" / "11").write_bytes(b"BOOT-11")
            (boot / "Fonts" / "ruby").mkdir(parents=True)
            (boot / "Fonts" / "ruby" / "8").write_bytes(b"BOOT-RUBY8")
            root = tmp / "hd"
            (root / "Fonts" / "Topaz").mkdir(parents=True)
            (root / "Fonts" / "topaz.font").write_bytes(b"DEMO-TOPAZ")
            (root / "Fonts" / "Topaz" / "11").write_bytes(b"DEMO-11")
            workbench.stage_fonts(root, boot_dir=boot)
            self.assertEqual((root / "Fonts" / "topaz.font").read_bytes(), b"DEMO-TOPAZ")
            self.assertEqual((root / "Fonts" / "Topaz" / "11").read_bytes(), b"DEMO-11")
            self.assertEqual((root / "Fonts" / "ruby" / "8").read_bytes(), b"BOOT-RUBY8")

    def test_stage_hd_stages_datatypes_and_fonts_for_aga_only(self):
        with tempfile.TemporaryDirectory() as t:
            tmp = pathlib.Path(t)
            src = tmp / "src"
            src.mkdir()
            (src / "demo").write_bytes(b"\x00\x00\x03\xf3" + b"\x00" * 32)
            v = media.Variant("hd", [], root=str(src), command="demo\n")
            with mock.patch.object(demokick.workbench, "stage_datatypes") as m_dt, \
                    mock.patch.object(demokick.workbench, "stage_fonts") as m_fonts, \
                    mock.patch.object(demokick.workbench, "stage_ahi") as m_ahi:
                r_ocs = player.Ready({"title": "T"}, machines.BY_NAME["a500"], v)
                (tmp / "s1").mkdir()
                demokick._stage_hd(tmp / "s1" / "hd", r_ocs, assign=())
                m_dt.assert_not_called()
                m_fonts.assert_not_called()
                m_ahi.assert_not_called()
                r_aga = player.Ready({"title": "T"}, machines.BY_NAME["a1200"], v)
                (tmp / "s2").mkdir()
                demokick._stage_hd(tmp / "s2" / "hd", r_aga, assign=())
                m_dt.assert_called_once_with(tmp / "s2" / "hd")
                m_fonts.assert_called_once_with(tmp / "s2" / "hd")
                m_ahi.assert_called_once_with(tmp / "s2" / "hd")

    def _floppy_ready(self, entry, machine="a500"):
        v = media.Variant("floppy", ["/tmp/q.adf"])
        return player.Ready(entry, machines.BY_NAME[machine], v)

    def test_stage_floppy_libraries_writes_required_libraries_into_the_disk(self):
        ready = self._floppy_ready({"title": "T", "requires": ["diskfont.library"]})
        lib = pathlib.Path("/libs/ks1/diskfont.library")
        with mock.patch.object(demokick.workbench, "find_library", return_value=lib) as find, \
                mock.patch.object(demokick.media, "add_file_to_adf") as add:
            demokick._stage_floppy_libraries(ready, "/tmp/df/0-q.adf")
        find.assert_called_once_with("diskfont.library", ks1=True)
        add.assert_called_once_with("/tmp/df/0-q.adf", lib, "Libs")

    def test_stage_floppy_libraries_uses_the_aga_build_on_aga_machines(self):
        ready = self._floppy_ready({"title": "T", "requires": ["diskfont.library"]}, "a1200")
        with mock.patch.object(demokick.workbench, "find_library",
                               return_value=pathlib.Path("/x/diskfont.library")) as find, \
                mock.patch.object(demokick.media, "add_file_to_adf"):
            demokick._stage_floppy_libraries(ready, "/tmp/q.adf")
        find.assert_called_once_with("diskfont.library", ks1=False)

    def test_stage_floppy_libraries_ignores_other_requirements_and_none(self):
        for entry in ({"title": "T"}, {"title": "T", "requires": ["workbench"]}):
            with mock.patch.object(demokick.media, "add_file_to_adf") as add:
                demokick._stage_floppy_libraries(self._floppy_ready(entry), "/tmp/q.adf")
            add.assert_not_called()

    def test_stage_floppy_libraries_cannot_play_without_the_library_or_disk_room(self):
        ready = self._floppy_ready({"title": "T", "requires": ["diskfont.library"]})
        with mock.patch.object(demokick.workbench, "find_library", return_value=None), \
                self.assertRaises(CannotPlay):
            demokick._stage_floppy_libraries(ready, "/tmp/q.adf")
        with mock.patch.object(demokick.workbench, "find_library",
                               return_value=pathlib.Path("/x/diskfont.library")), \
                mock.patch.object(demokick.media, "add_file_to_adf",
                                  side_effect=OSError("exists")), \
                self.assertRaises(CannotPlay):
            demokick._stage_floppy_libraries(ready, "/tmp/q.adf")

    def test_uae_config_stages_libraries_into_the_copied_floppy_only(self):
        ready = self._floppy_ready({"title": "T", "requires": ["diskfont.library"]})
        with tempfile.TemporaryDirectory() as t:
            src = pathlib.Path(t) / "orig.adf"
            src.write_bytes(b"ADF")
            ready.variant.disks[:] = [str(src)]
            opts = demokick._RunOpts("/rom.rom")
            with mock.patch.object(demokick, "_stage_floppy_libraries") as stage:
                _, copies, _ = demokick._uae_config(ready, pathlib.Path(t), opts)
        stage.assert_called_once_with(ready, copies[0])
        self.assertNotEqual(str(copies[0]), str(src))

    def test_run_once_propagates_shortened_renames_and_scaled_timeout(self):
        with tempfile.TemporaryDirectory() as t:
            src = pathlib.Path(t) / "src"
            src.mkdir()
            long_exe = "VeryLongDemoExecutableNameOver30Bytes.exe"
            (src / long_exe).write_bytes(b"\x00\x00\x03\xf3" + b"\x00" * 32)
            v = media.Variant("hd", [], root=str(src), command=f'"{long_exe}"\n')
            m = machines.BY_NAME["a1200_060"]
            ready = player.Ready({"title": "T", "machine": "a1200_060"}, m, v)
            opts = demokick._RunOpts("/rom.rom", 9000, 1, False, True, False, 250)
            seen = {}

            def fake_invoke(argv, tmpdir, timeout):
                seen["timeout"] = timeout
                return _ndjson("peek 72c 4", "0000a9e8"), "", 0, False

            fake_log = RunLog([], [], 0, False, "")
            with mock.patch.object(demokick, "_bare", return_value=(0x2000, 0x1980, 0x19E0)), \
                    mock.patch.object(demokick.emulator, "_invoke", side_effect=fake_invoke), \
                    mock.patch.object(demokick.emulator, "_parse", return_value=fake_log):
                log, *_ = demokick._run_once(ready, 9000, [], opts)
            self.assertEqual(seen["timeout"], 480)
            self.assertEqual(log.system_copper2, frozenset((0x1980, 0x19E0, 0xA9E8)))
            self.assertEqual(len(log.shortened), 1)
            self.assertEqual(log.shortened[0][0], long_exe)
            # Verify play_one / _build_detail serializes shortened into detail["shortened"].
            with mock.patch.object(demokick, "ready_demokick", return_value=ready), \
                    mock.patch.object(demokick, "_run_once",
                                      return_value=(log, None, 0, 0, None, None)):
                res = demokick.play_one(1, ready.entry, "a1200_060", "/rom.rom")
            self.assertEqual(res.detail["shortened"], [[log.shortened[0][0], log.shortened[0][1]]])
            plain_log = RunLog([], [], 0, False, "")
            with mock.patch.object(demokick, "ready_demokick", return_value=ready), \
                    mock.patch.object(demokick, "_run_once",
                                      return_value=(plain_log, None, 0, 0, None, None)):
                res2 = demokick.play_one(1, ready.entry, "a1200_060", "/rom.rom")
            self.assertEqual(res2.detail["shortened"], [])

    def test_stage_hd_stages_sysdirs_assigns_shortened_exe_and_stack(self):
        with tempfile.TemporaryDirectory() as t:
            tmp = pathlib.Path(t)
            src = tmp / "src"
            src.mkdir()
            long_exe = "VeryLongDemoExecutableNameOver30Bytes.exe"
            (src / long_exe).write_bytes(b"\x00\x00\x03\xf3" + b"\x00" * 32)
            anc_fonts = tmp / "fonts"
            anc_fonts.mkdir()
            (anc_fonts / "demo.font").write_bytes(b"font")
            v = media.Variant("hd", [], root=str(src),
                              command=f'"{long_exe.lower()}"\n',
                              sysdirs=(str(anc_fonts),))
            m = machines.BY_NAME["a1200_fast"]
            ready = player.Ready({"title": "T"}, m, v)
            staged = tmp / "staged" / "hd"
            staged.parent.mkdir()
            hdf_path, renames = demokick._stage_hd(staged, ready, assign=(("DATA", "Demo:"),))
            self.assertEqual(len(renames), 1)
            self.assertEqual(renames[0][0], long_exe)
            self.assertTrue(hdf_path.is_file())
            self.assertEqual(hdf_path.read_bytes()[:4], b"RDSK")
            self.assertTrue((staged / "fonts" / "demo.font").is_file())
            ss = (staged / "s" / "startup-sequence").read_text(encoding="latin-1")
            self.assertIn('Assign >NIL: DATA: "Demo:"\n', ss)
            self.assertIn("Stack 131072\n", ss)
            self.assertIn(f'"{renames[0][1]}"\n', ss)
            self.assertNotIn(long_exe.lower(), ss)

    def test_stage_hd_translates_hdf_value_error_to_cannot_play(self):
        with tempfile.TemporaryDirectory() as t:
            tmp = pathlib.Path(t)
            src = tmp / "src"
            src.mkdir()
            (src / "Demo.dat").write_bytes(b"1")
            (src / "demo.dat").write_bytes(b"2")
            v = media.Variant("hd", [], root=str(src), command='"demo.exe"\n')
            ready = player.Ready({"title": "T"}, machines.BY_NAME["a1200"], v)
            staged = tmp / "staged" / "hd"
            staged.parent.mkdir()
            with self.assertRaisesRegex(CannotPlay, "hdf build failed"):
                demokick._stage_hd(staged, ready, assign=())


class SummaryAndWorkerTest(unittest.TestCase):
    def test_worker_isolates_unexpected_exceptions(self):
        opts = demokick._RunOpts("/rom.rom")
        with mock.patch.object(demokick, "play_one", side_effect=RuntimeError("kaboom")):
            res = demokick._worker((42, {"title": "Bad"}, "a1200", opts))
        self.assertFalse(res.passed)
        self.assertEqual(res.verdict, "error")
        self.assertIn("RuntimeError: kaboom", res.reason)

    def test_log_summary_tallies_pass_fail_error_and_reasons(self):
        results = [
            demokick.TestResult(1, "A", "a500", "adf", True, "works", None, "pass", 10, 1.0, {}),
            demokick.TestResult(2, "B", "a1200", "hd", False, "crash", "guru:vec4", "crash:guru:vec4@00010000", 0, 1.0, {}),
            demokick.TestResult(3, "C", "a1200", "hd", False, "error", None, "worker-error:boom", 0, 1.0, {}),
        ]
        lines = []
        demokick.demokick_report.log_summary(results, 2.5, lines.append)
        out = "\n".join(lines)
        self.assertIn("1/3 pass (33.3%), 1 fail, 1 error", out)
        self.assertIn("crash:guru:vec4", out)
        self.assertNotIn("@00010000", out)
        self.assertIn("error:worker-error:boom", out)
        self.assertRegex(out, r"adf\s+1/1")
        self.assertRegex(out, r"hd\s+0/2")
        self.assertRegex(out, r"a500\s+1/1")
        self.assertRegex(out, r"a1200\s+0/2")

    def test_install_sigterm_handler_raises_system_exit(self):
        prev = signal.getsignal(signal.SIGTERM)
        try:
            demokick.demokick_report._install_sigterm_handler()
            handler = signal.getsignal(signal.SIGTERM)
            with self.assertRaises(SystemExit) as cm:
                handler(signal.SIGTERM, None)
            self.assertEqual(cm.exception.code, 128 + signal.SIGTERM)
        finally:
            signal.signal(signal.SIGTERM, prev)


class Copper2VerdictTest(unittest.TestCase):
    def _log(self, count, *, cop2lc=0x70000, shots=None):
        samps = [
            Sample(
                frame=(i + 1) * 250, pc=0x14D00, dmacon=0x3F0, bplcon0=0x5200,
                resets=0, df0="d.adf", shot=(shots[i] if shots else "same"),
                cop1lc=0x1980, cop2lc=cop2lc,
            )
            for i in range(count)
        ]
        lg = RunLog(samps, [], 0, False, "")
        lg.system_copper = frozenset((0x1980, 0xA9E8))
        lg.system_copper2 = frozenset((0x1980, 0x19E0, 0xA9E8))
        return lg

    def test_custom_cop2lc_static_and_blank_guard(self):
        vis_png = make_rgb(
            320, 200,
            lambda y: (b"\xff\xff\xff" * 160 + b"\x00\x00\x00" * 160)
            if 40 <= y < 120 else b"\x00\x00\x00" * 320,
        )
        lg = self._log(12)
        lg.fast_boot = True
        lg.last_shot = vis_png
        self.assertEqual(verdict.classify(lg, 12).verdict, "works-short")

        idle = self._log(12, cop2lc=0x19E0)
        idle.fast_boot = True
        idle.last_shot = vis_png
        self.assertEqual(verdict.classify(idle, 12).verdict, "no-activity")

        ks = self._log(12)
        ks.system_copper2 = 0
        ks.fast_boot = True
        ks.last_shot = vis_png
        self.assertEqual(verdict.classify(ks, 12).verdict, "no-activity")

        blank = self._log(12, shots=["console"] + ["blank"] * 11)
        blank.last_shot = black(320, 200)
        self.assertEqual(verdict.classify(blank, 12).verdict, "no-activity")

    def test_custom_cop2lc_animated_and_unrestored_park(self):
        anim = self._log(20, cop2lc=0x14C20, shots=[f"f{i // 2}" for i in range(20)])
        self.assertEqual(verdict.classify(anim, 20).verdict, "works")

        parked = self._log(12, shots=["intro0"] + ["parked"] * 11)
        parked.park_pc = demokick.PARK_PC
        parked.park_ok = True
        for s in parked.samples[1:]:
            s.pc = demokick.PARK_PC
        self.assertEqual(verdict.classify(parked, 12).verdict, "no-activity")


class VerifiedEntryFixesTest(unittest.TestCase):
    """Entries whose data was fixed after a Demokick/Kickstart comparison."""

    def entry(self, prod_id, letter):
        import tomllib
        path = pathlib.Path(__file__).resolve().parents[3] / "data" / "amiga" / f"{letter}.toml"
        return tomllib.loads(path.read_text())["demozoo"][str(prod_id)]

    def test_final_bobs_has_only_a_hd_variant_so_it_does_not_pin_floppy(self):
        self.assertNotIn("boot", self.entry(248246, "t"))

    def test_cubic_meditation_runs_on_a1200_fast_not_the_060_that_halts(self):
        self.assertEqual(self.entry(277033, "c")["machine"], "a1200_fast")

    def test_quick_stages_diskfont_library_on_its_floppy(self):
        e = self.entry(380097, "q")
        self.assertEqual((e["boot"], e["requires"]), ("floppy", ["diskfont.library"]))


class CanaryAndStrictGateTest(unittest.TestCase):
    def test_select_entries_wires_canary_expected_and_ids(self):
        all_e = {
            1: {"title": "A"},
            2: {"title": "B"},
            3: {"title": "C"},
        }
        toml = (
            '[demozoo.1]\nexpect = "plays"\ncanary = true\n'
            '[demozoo.2]\nexpect = "plays"\n'
            '[demozoo.3]\nexpect = "broken"\nwhy = "x"\ncanary = true\n'
        )
        with tempfile.TemporaryDirectory() as td:
            exp_path = pathlib.Path(td) / "expected.toml"
            exp_path.write_text(toml)
            with mock.patch.object(demokick.core_entries, "all_entries", return_value=all_e), \
                    mock.patch.object(demokick, "default_machine", return_value="a500"), \
                    mock.patch.object(demokick.config, "EXPECTED", exp_path):
                canary_items, _ = demokick._select_entries(td, canary_only=True)
                expected_items, _ = demokick._select_entries(td, expected_only=True)
                id_items, _ = demokick._select_entries(td, ids=[2, 3], canary_only=True)
        self.assertEqual([p for p, _ in canary_items], [1])
        self.assertEqual([p for p, _ in expected_items], [1, 2])
        self.assertEqual([p for p, _ in id_items], [2, 3])

    def test_playable_entries_skips_works_on_demokick_false(self):
        all_e = {
            1: {"title": "Omitted"},
            2: {"title": "True", "works_on_demokick": True},
            3: {"title": "False", "works_on_demokick": False},
            4: {"title": "Broken", "result": "broken"},
        }
        with mock.patch.object(demokick.core_entries, "all_entries", return_value=all_e), \
                mock.patch.object(demokick, "default_machine", return_value="a500"):
            _, playable, _ = demokick._playable_entries(".")
        self.assertEqual(sorted(playable), [1, 2])

    def test_run_strict_out_jsonl_and_fail_fast(self):
        res_pass = lambda pid: demokick.TestResult(
            pid, f"T{pid}", "a500", "adf", True, "works", None, "pass", 10, 1.0, {})
        res_fail = lambda pid: demokick.TestResult(
            pid, f"T{pid}", "a500", "adf", False, "no-activity", None, "bad", 0, 1.0, {})

        class FakePool:
            def __init__(self, results):
                self._results = results
                self.terminated = False

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def imap_unordered(self, fn, work, chunksize=1):
                for item in work:
                    yield self._results[item[0]]

            def terminate(self):
                self.terminated = True

        with tempfile.TemporaryDirectory() as td:
            rom = pathlib.Path(td) / "demokick.rom"
            rom.write_bytes(b"ROM")
            md5 = demokick._rom_md5(rom)
            selected = [(1, {"title": "A"}), (2, {"title": "B"}), (3, {"title": "C"})]

            with mock.patch.object(demokick.media, "require_mirror"), \
                    mock.patch.object(demokick.workbench, "require_libs"), \
                    mock.patch.object(demokick, "_prewarm_bare"):
                # Empty selection fails strict=True, passes strict=False.
                with mock.patch.object(demokick, "_select_entries", return_value=([], "a500")):
                    self.assertEqual(demokick.run(rom=rom, strict=True, log=lambda *a, **k: None), 1)
                    self.assertEqual(demokick.run(rom=rom, strict=False, log=lambda *a, **k: None), 0)

                with mock.patch.object(demokick, "_select_entries", return_value=(selected, "a500")):
                    # All pass + JSONL output in a nested directory that does not exist yet.
                    out_file = pathlib.Path(td) / "sub" / "out.jsonl"
                    with mock.patch.object(
                        demokick.demokick_report.multiprocessing, "Pool",
                        return_value=FakePool({1: res_pass(1), 2: res_pass(2), 3: res_pass(3)}),
                    ) as pool_cls:
                        rc = demokick.run(rom=rom, out_path=out_file, strict=True,
                                          log=lambda *a, **k: None)
                    self.assertEqual(rc, 0)
                    self.assertIs(pool_cls.call_args.kwargs["initializer"],
                                  demokick.demokick_report._install_sigterm_handler)
                    rows = [json.loads(line) for line in out_file.read_text().splitlines()]
                    self.assertEqual([r["prod_id"] for r in rows], [1, 2, 3])
                    want_keys = {
                        "prod_id", "title", "machine", "kind", "passed",
                        "verdict", "crash", "reason", "alive", "rom_md5",
                        "duration_s", "detail", "at",
                    }
                    self.assertTrue(all(
                        set(r) == want_keys and r["rom_md5"] == md5 and r["passed"]
                        for r in rows))

                    # Failure returns 1 under strict=True (naming ID 2), 0 without strict or fail_fast.
                    strict_logs = []
                    strict_pool = FakePool({1: res_pass(1), 2: res_fail(2), 3: res_pass(3)})
                    with mock.patch.object(
                        demokick.demokick_report.multiprocessing, "Pool",
                        return_value=strict_pool,
                    ):
                        self.assertEqual(
                            demokick.run(rom=rom, strict=True,
                                         log=lambda *a, **k: strict_logs.append(a[0])), 1)
                    self.assertFalse(strict_pool.terminated)
                    self.assertTrue(any("FAIL (--strict)" in m and "2" in m for m in strict_logs))

                    with mock.patch.object(
                        demokick.demokick_report.multiprocessing, "Pool",
                        return_value=FakePool({1: res_pass(1), 2: res_fail(2), 3: res_pass(3)}),
                    ):
                        self.assertEqual(
                            demokick.run(rom=rom, strict=False, log=lambda *a, **k: None), 0)

                    # Empty --out string is treated as omitted (no IsADirectoryError).
                    with mock.patch.object(
                        demokick.demokick_report.multiprocessing, "Pool",
                        return_value=FakePool({1: res_pass(1), 2: res_pass(2), 3: res_pass(3)}),
                    ):
                        self.assertEqual(
                            demokick.run(rom=rom, out_path="", strict=True,
                                         log=lambda *a, **k: None), 0)

                    # fail_fast stops on first failure, terminates pool, writes failing row.
                    ff_out = pathlib.Path(td) / "ff.jsonl"
                    ff_logs = []
                    ff_pool = FakePool({1: res_pass(1), 2: res_fail(2), 3: res_pass(3)})
                    with mock.patch.object(
                        demokick.demokick_report.multiprocessing, "Pool", return_value=ff_pool
                    ):
                        rc = demokick.run(rom=rom, out_path=ff_out, fail_fast=True,
                                          log=lambda *a, **k: ff_logs.append(a[0]))
                    self.assertEqual(rc, 1)
                    self.assertTrue(ff_pool.terminated)
                    self.assertTrue(any("(stopped early: --fail-fast)" in m for m in ff_logs))
                    self.assertTrue(any("FAIL (--fail-fast): stopped on 2" in m for m in ff_logs))
                    ff_rows = [json.loads(line) for line in ff_out.read_text().splitlines()]
                    self.assertEqual([r["prod_id"] for r in ff_rows], [1, 2])

    def test_romcov_pipeline_run_once_play_one_and_report(self):
        import base64
        import zlib

        m = machines.BY_NAME["a1200"]
        ready = player.Ready({"title": "Cov", "machine": "a1200"}, m,
                             media.Variant("floppy", ["a.adf"]))
        raw = bytearray(demokick.ROMCOV_BYTES)
        raw[0] = 0b00000101  # $F80000 and $F80004
        raw[-1] = 0b10000000  # $FFFFFE
        raw_bytes = bytes(raw)

        for label, enabled, payload, want in (
            ("disabled", False, raw_bytes, None),
            ("missing", True, None, None),
            ("wrong-len", True, b"\x01" * 16, None),
            ("valid", True, raw_bytes, raw_bytes),
        ):
            with self.subTest(case=label):
                seen = {}

                def fake_invoke(argv, cwd, timeout, _p=payload):
                    seen["argv"] = argv
                    for i, tok in enumerate(argv):
                        if tok == "--dbg" and argv[i + 1].startswith("romcov on "):
                            seen["cov_cmd"] = argv[i + 1]
                            if _p is not None:
                                pathlib.Path(argv[i + 1].removeprefix("romcov on ")).write_bytes(_p)
                    return ("", "", 0, False)

                opts = demokick._RunOpts("/rom.rom", romcov=enabled)
                with mock.patch.object(demokick, "_bare", return_value=(0xC00000, 0, 0)), \
                        mock.patch.object(demokick, "_uae_config",
                                          return_value=("", [pathlib.Path("/tmp/a.adf")], [])), \
                        mock.patch.object(demokick.emulator, "_invoke", side_effect=fake_invoke):
                    *_, got = demokick._run_once(ready, 500, [], opts)
                self.assertEqual("cov_cmd" in seen, enabled)
                self.assertEqual(got, want)

        log = RunLog([], [], 0, False, "")
        with mock.patch.object(demokick, "ready_demokick", return_value=ready), \
                mock.patch.object(demokick, "_run_once",
                                  return_value=(log, None, 0, 0, None, raw_bytes)):
            res_cov = demokick.play_one(7, ready.entry, "a1200", "/rom.rom", romcov=True)
        self.assertEqual(res_cov.detail["romcov_pcs"], 3)
        self.assertEqual(zlib.decompress(base64.b64decode(res_cov.romcov_z)), raw_bytes)

        with mock.patch.object(demokick, "ready_demokick", return_value=ready), \
                mock.patch.object(demokick, "_run_once",
                                  return_value=(log, None, 0, 0, None, None)):
            res_nocov = demokick.play_one(8, ready.entry, "a1200", "/rom.rom", romcov=False)
        self.assertNotIn("romcov_pcs", res_nocov.detail)
        self.assertIsNone(res_nocov.romcov_z)

        class FakePool:
            def __init__(self, rows):
                self._rows = rows

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def imap_unordered(self, fn, work, chunksize=1):
                return iter(self._rows)

            def terminate(self):
                pass

        with tempfile.TemporaryDirectory() as td:
            out_file = pathlib.Path(td) / "out.jsonl"
            cov_file = pathlib.Path(td) / "nested" / "cov.jsonl"
            with mock.patch.object(
                demokick.demokick_report.multiprocessing, "Pool",
                return_value=FakePool([res_cov, res_nocov]),
            ):
                demokick.demokick_report.run_pool(
                    None, [7, 8], 1, "deadbeef", lambda *a, **k: None,
                    out_path=out_file, romcov_path=cov_file)
            out_rows = [json.loads(line) for line in out_file.read_text().splitlines()]
            self.assertTrue(all("romcov_z" not in r for r in out_rows))
            cov_rows = [json.loads(line) for line in cov_file.read_text().splitlines()]
            self.assertEqual(len(cov_rows), 1)
            self.assertEqual(set(cov_rows[0]), {
                "prod_id", "machine", "kind", "passed", "pcs", "rom_md5", "romcov_z",
            })
            self.assertEqual(cov_rows[0]["prod_id"], 7)
            self.assertEqual(cov_rows[0]["pcs"], 3)
            self.assertEqual(cov_rows[0]["rom_md5"], "deadbeef")
            self.assertEqual(cov_rows[0]["romcov_z"], res_cov.romcov_z)


if __name__ == "__main__":
    unittest.main()

