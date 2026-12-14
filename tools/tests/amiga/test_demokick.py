"""Unit tests for Demokick telemetry decoding, clean-park checks, and bounded
loading extensions."""

import json
import pathlib
import sqlite3
import struct
import tempfile
import unittest
from unittest import mock

from scenemeta.amiga import demokick, machines, media, player, verdict
from scenemeta.amiga.emulator import RunLog, Sample
from scenemeta.core.errors import CannotPlay
from .test_alertshot import black, make_rgb


def _ndjson(cmd, hexstr):
    return json.dumps({"cmd": cmd, "result": {"hex": hexstr}}) + "\n"


def _db_results_hex(*, magic=demokick.DB_MAGIC, lines=1, ran_path=1, ran_c=0,
                    unresolved=0, not_run=0, programs_run=1, stdout_bytes=0,
                    last_rc=0, step=demokick.DB_STEP_RUN):
    words = [0] * 33
    words[0] = magic
    words[16] = lines
    words[17] = ran_path
    words[18] = ran_c
    words[19] = unresolved
    words[20] = not_run
    words[21] = programs_run
    words[23] = stdout_bytes
    words[29] = last_rc
    words[32] = step
    return struct.pack(">33I", *words).hex()


class GuruDecodingTest(unittest.TestCase):
    def test_valid_exception_vector(self):
        raw = struct.pack(">5I", demokick.GURU_MAGIC, 4, 0x14E22, 0x2000, 0).hex()
        g = demokick._parse_guru(_ndjson("peek 6a4 20", raw))
        self.assertEqual(g["kind"], "vec")
        self.assertEqual(demokick._format_guru(g), "guru:vec4@00014e22")

    def test_bad_ssp_sentinel_reports_stack_pointer(self):
        # 217491 First Intro: vec=765269 ($BAD55), addr=$00BFE2F8.
        raw = struct.pack(">5I", demokick.GURU_MAGIC, 0xBAD55, 0, 0, 0xBFE2F8).hex()
        g = demokick._parse_guru(_ndjson("peek 6a4 20", raw))
        self.assertEqual(g["kind"], "bad-ssp")
        self.assertEqual(g["vec_hex"], "000bad55")
        self.assertEqual(demokick._format_guru(g), "guru:bad-ssp@00bfe2f8")

    def test_invalid_guru_vector_decoded_as_invalid(self):
        # 217540 In The Army Now: vec=4143972355 ($F7000003), pc=$00FCFA51.
        raw = struct.pack(">5I", demokick.GURU_MAGIC, 0xF7000003, 0xFCFA51, 0x7B1E, 0).hex()
        g = demokick._parse_guru(_ndjson("peek 6a4 20", raw))
        self.assertEqual(g["kind"], "invalid")
        self.assertEqual(g["vec_hex"], "f7000003")
        self.assertEqual(demokick._format_guru(g), "guru:invalid@00fcfa51")

    def test_non_magic_guru_record_returns_none(self):
        raw = struct.pack(">5I", 0, 4, 0x1000, 0, 0).hex()
        self.assertIsNone(demokick._parse_guru(_ndjson("peek 6a4 20", raw)))


class BootCountersAndCleanParkTest(unittest.TestCase):
    def test_clean_park_requires_valid_magic_executed_program_and_zero_rc(self):
        ok = demokick._parse_db_results(_ndjson("peek 740 132", _db_results_hex()))
        self.assertTrue(demokick._is_clean_park(ok, 0))
        self.assertFalse(demokick._is_clean_park(ok, 20))

        hd_ok = demokick._parse_db_results(
            _ndjson("peek 740 132", _db_results_hex(magic=demokick.HB_MAGIC)))
        self.assertTrue(demokick._is_clean_park(hd_ok, 0))

        # AmigaDOS rc < RETURN_WARN (5) is non-error (e.g. Fade/Hexagone RTS with D0=1).
        rc1 = demokick._parse_db_results(
            _ndjson("peek 740 132", _db_results_hex(last_rc=1)))
        self.assertTrue(demokick._is_clean_park(rc1, 1))

        warn_rc = demokick._parse_db_results(
            _ndjson("peek 740 132", _db_results_hex(last_rc=5)))
        self.assertFalse(demokick._is_clean_park(warn_rc, 5))

        neg_rc = demokick._parse_db_results(
            _ndjson("peek 740 132", _db_results_hex(last_rc=0xFFFFFFFF)))
        self.assertFalse(demokick._is_clean_park(neg_rc, 0xFFFFFFFF))

        # Non-zero not_run is allowed when at least one program ran cleanly.
        not_run = demokick._parse_db_results(
            _ndjson("peek 740 132", _db_results_hex(not_run=1, programs_run=1)))
        self.assertTrue(demokick._is_clean_park(not_run, 0))

        no_prog = demokick._parse_db_results(
            _ndjson("peek 740 132", _db_results_hex(not_run=1, programs_run=0)))
        self.assertFalse(demokick._is_clean_park(no_prog, 0))

        err = demokick._parse_db_results(
            _ndjson("peek 740 132", _db_results_hex(magic=demokick.DB_ERR, step=8)))
        self.assertFalse(demokick._is_clean_park(err, 0))

        self.assertFalse(demokick._is_clean_park(None, 0))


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
        self.assertTrue(demokick._should_extend_load(lg, v, None, 9000, 0, db_res))

    def test_extends_active_trackloader_beyond_boot_cylinders(self):
        lg = self._log(last_dma=8900, cyls=[[48]] * 36)
        v = verdict.Verdict("no-activity", 0)
        self.assertTrue(demokick._should_extend_load(lg, v, None, 9000, 0, None))

    def test_does_not_extend_ofs_boot_retry_loop(self):
        lg = self._log(last_dma=8950, cyls=[[0] if i % 2 == 0 else [40] for i in range(36)])
        v = verdict.Verdict("no-activity", 0)
        # With sseq_retry > 0: rejected even if db_res were somehow present.
        self.assertFalse(demokick._should_extend_load(lg, v, None, 9000, 5, None))
        # Without sseq_retry or DOS run, oscillating only on cyls {0, 40}: rejected.
        self.assertFalse(demokick._should_extend_load(lg, v, None, 9000, 0, None))

    def test_does_not_extend_stale_dma_parked_crashed_or_already_extended(self):
        v = verdict.Verdict("no-activity", 2)
        db_res = {"magic": demokick.DB_MAGIC, "step": demokick.DB_STEP_RUN, "lines": 2}
        self.assertFalse(demokick._should_extend_load(
            self._log(last_dma=5000), v, None, 9000, 0, db_res))
        self.assertFalse(demokick._should_extend_load(
            self._log(pc=demokick.PARK_PC), v, None, 9000, 0, db_res))
        self.assertFalse(demokick._should_extend_load(
            self._log(), v, "guru:vec4@00010000", 9000, 0, db_res))
        self.assertFalse(demokick._should_extend_load(
            self._log(), v, None, demokick.EXTENDED_LOAD_FRAMES, 0, db_res))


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
            return log, None, 0, 0, None

        with mock.patch.object(demokick, "ready_demokick", return_value=ready), \
                mock.patch.object(demokick, "_run_once", side_effect=fake_run_once):
            demokick.play_one(1, {"title": "T", "machine": "a1200_060"},
                              "a1200", "/rom.rom", no_jit=False)
        self.assertTrue(seen["run_no_jit"])

    def test_peek_hex_returns_last_matching_record(self):
        first = struct.pack(">5I", 0, 0, 0, 0, 0).hex()
        second = struct.pack(">5I", demokick.GURU_MAGIC, 4, 0x2000, 0, 0).hex()
        out = _ndjson("peek 6a4 20", first) + _ndjson("peek 6a4 20", second)
        g = demokick._parse_guru(out)
        self.assertIsNotNone(g)
        self.assertEqual(g["vec"], 4)

    def test_should_extend_load_extends_active_cpu_precalc(self):
        samps = [
            Sample(frame=(i + 1) * 250, pc=0x8001000 + i * 4, dmacon=0x200,
                   bplcon0=0, resets=0, df0="", shot="same", last_dma=-1)
            for i in range(36)
        ]
        lg = RunLog(samps, [], 0, False, "")
        v = verdict.Verdict("no-activity", 0)
        self.assertTrue(demokick._should_extend_load(lg, v, None, 9000, 0, None))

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
                                  return_value=(log, None, 0, 0, db_no_prog)):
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
                                  return_value=(works_log, guru, 0, 0, None)):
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
            return RunLog([], [], 0, False, ""), None, 0, 0, None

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
            renames = demokick._shorten_long_names(root)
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

            renames = dict(demokick._shorten_long_names(root))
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
            (boot / "Devs" / "DataTypes").mkdir(parents=True)
            (boot / "Classes" / "DataTypes").mkdir(parents=True)
            (boot / "C" / "AddDataTypes").write_bytes(b"ADT")
            (boot / "Devs" / "DataTypes" / "ILBM").write_bytes(b"ILBM-BOOT")
            (boot / "Classes" / "DataTypes" / "ilbm.datatype").write_bytes(b"DT-CLS")
            root = tmp / "hd"
            (root / "c").mkdir(parents=True)
            (root / "c" / "adddatatypes").write_bytes(b"DEMO-ADT")
            (root / "devs" / "datatypes").mkdir(parents=True)
            (root / "devs" / "datatypes" / "ilbm").write_bytes(b"DEMO-OWN")
            demokick._stage_datatypes(root, boot_dir=boot)
            self.assertEqual([p.name for p in (root / "c").iterdir()], ["adddatatypes"])
            self.assertEqual((root / "c" / "adddatatypes").read_bytes(), b"DEMO-ADT")
            self.assertEqual([p.name for p in (root / "devs" / "datatypes").iterdir()], ["ilbm"])
            self.assertEqual((root / "devs" / "datatypes" / "ilbm").read_bytes(), b"DEMO-OWN")
            self.assertEqual((root / "libs" / "datatypes" / "ilbm.datatype").read_bytes(), b"DT-CLS")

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
            demokick._stage_fonts(root, boot_dir=boot)
            self.assertEqual((root / "Fonts" / "topaz.font").read_bytes(), b"DEMO-TOPAZ")
            self.assertEqual((root / "Fonts" / "Topaz" / "11").read_bytes(), b"DEMO-11")
            self.assertEqual((root / "Fonts" / "ruby" / "8").read_bytes(), b"BOOT-RUBY8")

    def test_stage_hd_gates_datatypes_on_requires_workbench(self):
        with tempfile.TemporaryDirectory() as t:
            tmp = pathlib.Path(t)
            src = tmp / "src"
            src.mkdir()
            (src / "demo").write_bytes(b"\x00\x00\x03\xf3" + b"\x00" * 32)
            v = media.Variant("hd", [], root=str(src), command="demo\n")
            with mock.patch.object(demokick, "_stage_datatypes") as m_dt, \
                    mock.patch.object(demokick, "_stage_fonts") as m_fonts:
                r_plain = player.Ready({"title": "T"}, machines.BY_NAME["a1200"], v)
                (tmp / "s1").mkdir()
                demokick._stage_hd(tmp / "s1" / "hd", r_plain, assign=())
                m_dt.assert_not_called()
                m_fonts.assert_called_once_with(tmp / "s1" / "hd")
                r_wb = player.Ready({"title": "T", "requires": ["workbench"]},
                                    machines.BY_NAME["a1200"], v)
                (tmp / "s2").mkdir()
                demokick._stage_hd(tmp / "s2" / "hd", r_wb, assign=())
                m_dt.assert_called_once_with(tmp / "s2" / "hd")
                self.assertEqual(m_fonts.call_count, 2)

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
                                      return_value=(log, None, 0, 0, None)):
                res = demokick.play_one(1, ready.entry, "a1200_060", "/rom.rom")
            self.assertEqual(res.detail["shortened"], [[log.shortened[0][0], log.shortened[0][1]]])
            plain_log = RunLog([], [], 0, False, "")
            with mock.patch.object(demokick, "ready_demokick", return_value=ready), \
                    mock.patch.object(demokick, "_run_once",
                                      return_value=(plain_log, None, 0, 0, None)):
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


class DbAndWorkerTest(unittest.TestCase):
    def test_db_uses_wal_and_context_manager(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = pathlib.Path(tmp) / "dk.db"
            with demokick.DB(p) as db:
                mode = db.con.execute("pragma journal_mode").fetchone()[0]
                self.assertEqual(mode.lower(), "wal")
            with self.assertRaises(sqlite3.ProgrammingError):
                db.con.execute("select 1")

    def test_worker_isolates_unexpected_exceptions(self):
        opts = demokick._RunOpts("/rom.rom")
        with mock.patch.object(demokick, "play_one", side_effect=RuntimeError("kaboom")):
            res = demokick._worker((42, {"title": "Bad"}, "a1200", opts))
        self.assertFalse(res.passed)
        self.assertEqual(res.verdict, "error")
        self.assertIn("RuntimeError: kaboom", res.reason)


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
    def test_base_todo_canary_filters_only_canary_plays(self):
        all_e = {1: {}, 2: {}, 3: {}}
        playable = {1: {"title": "A"}, 2: {"title": "B"}, 3: {"title": "C"}}
        toml = (
            '[demozoo.1]\nexpect = "plays"\ncanary = true\n'
            '[demozoo.2]\nexpect = "plays"\n'
            '[demozoo.3]\nexpect = "broken"\nwhy = "x"\ncanary = true\n'
        )
        with tempfile.TemporaryDirectory() as td:
            exp_path = pathlib.Path(td) / "expected.toml"
            exp_path.write_text(toml)
            with mock.patch.object(demokick.config, "EXPECTED", exp_path):
                got_canary = demokick._base_todo(
                    all_e, playable, None, demokick._SelectionMode.CANARY)
                got_expected = demokick._base_todo(
                    all_e, playable, None, demokick._SelectionMode.EXPECTED)
        self.assertEqual(set(got_canary), {1})
        self.assertEqual(set(got_expected), {1, 2})

    def test_strict_exit_requires_recorded_pass_for_every_selected_id(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = pathlib.Path(td) / "dk.db"
            with demokick.DB(db_path) as db:
                db.put(demokick.TestResult(1, "A", "a500", "adf", True, "works", None, "ok", 10, 1.0, {}), "aaa")
                db.put(demokick.TestResult(2, "B", "a500", "adf", False, "no-activity", None, "bad", 0, 1.0, {}), "aaa")
                db.put(demokick.TestResult(3, "C", "a500", "adf", True, "works", None, "ok", 10, 1.0, {}), "bbb")
            logs = []
            self.assertEqual(demokick._strict_exit([1], db_path, "aaa", logs.append), 0)
            self.assertEqual(demokick._strict_exit([1, 2], db_path, "aaa", logs.append), 1)
            # ID 3 has a pass only for a different ROM md5 -> must fail strict for "aaa".
            self.assertEqual(demokick._strict_exit([1, 3], db_path, "aaa", logs.append), 1)
            # Missing/unrecorded ID 99 and empty selection must also fail strict.
            self.assertEqual(demokick._strict_exit([1, 99], db_path, "aaa", logs.append), 1)
            self.assertEqual(demokick._strict_exit([], db_path, "aaa", logs.append), 1)
            self.assertTrue(any("2" in m for m in logs))


if __name__ == "__main__":
    unittest.main()

