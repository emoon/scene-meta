"""Unit tests for Demokick telemetry decoding, clean-park checks, and bounded
loading extensions."""

import json
import struct
import unittest

from scenemeta.amiga import demokick, verdict
from scenemeta.amiga.emulator import RunLog, Sample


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

        not_run = demokick._parse_db_results(
            _ndjson("peek 740 132", _db_results_hex(not_run=1)))
        self.assertFalse(demokick._is_clean_park(not_run, 0))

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


if __name__ == "__main__":
    unittest.main()
