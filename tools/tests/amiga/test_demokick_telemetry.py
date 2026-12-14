"""Unit tests for Demokick low-memory telemetry decoding and clean-park checks."""

import json
import struct
import unittest

from scenemeta.amiga import demokick_telemetry


def _ndjson(cmd, hexstr):
    return json.dumps({"cmd": cmd, "result": {"hex": hexstr}}) + "\n"


_DB_FIELDS = {
    "magic": (0, demokick_telemetry.DB_MAGIC),
    "lines": (16, 1),
    "ran_path": (17, 1),
    "ran_c": (18, 0),
    "unresolved": (19, 0),
    "not_run": (20, 0),
    "programs_run": (21, 1),
    "stdout_bytes": (23, 0),
    "last_rc": (29, 0),
    "step": (32, demokick_telemetry.DB_STEP_RUN),
}


def _db_results_hex(**overrides):
    words = [0] * 33
    for name, (idx, default) in _DB_FIELDS.items():
        words[idx] = overrides.get(name, default)
    return struct.pack(">33I", *words).hex()


class GuruDecodingTest(unittest.TestCase):
    def test_valid_exception_vector(self):
        raw = struct.pack(">5I", demokick_telemetry.GURU_MAGIC, 4, 0x14E22, 0x2000, 0).hex()
        g, _ = demokick_telemetry.parse_guru_onset(_ndjson("peek 6a4 20", raw))
        self.assertEqual(g["kind"], "vec")
        self.assertEqual(demokick_telemetry.format_guru(g), "guru:vec4@00014e22")

    def test_bad_ssp_sentinel_reports_stack_pointer(self):
        # 217491 First Intro: vec=765269 ($BAD55), addr=$00BFE2F8.
        raw = struct.pack(">5I", demokick_telemetry.GURU_MAGIC, 0xBAD55, 0, 0, 0xBFE2F8).hex()
        g, _ = demokick_telemetry.parse_guru_onset(_ndjson("peek 6a4 20", raw))
        self.assertEqual(g["kind"], "bad-ssp")
        self.assertEqual(g["vec_hex"], "000bad55")
        self.assertEqual(demokick_telemetry.format_guru(g), "guru:bad-ssp@00bfe2f8")

    def test_invalid_guru_vector_decoded_as_invalid(self):
        # 217540 In The Army Now: vec=4143972355 ($F7000003), pc=$00FCFA51.
        raw = struct.pack(">5I", demokick_telemetry.GURU_MAGIC, 0xF7000003, 0xFCFA51, 0x7B1E, 0).hex()
        g, _ = demokick_telemetry.parse_guru_onset(_ndjson("peek 6a4 20", raw))
        self.assertEqual(g["kind"], "invalid")
        self.assertEqual(g["vec_hex"], "f7000003")
        self.assertEqual(demokick_telemetry.format_guru(g), "guru:invalid@00fcfa51")

    def test_non_magic_guru_record_returns_none(self):
        raw = struct.pack(">5I", 0, 4, 0x1000, 0, 0).hex()
        self.assertIsNone(demokick_telemetry.parse_guru_onset(_ndjson("peek 6a4 20", raw))[0])

    def test_guru_onset_returns_last_matching_record(self):
        first = struct.pack(">5I", 0, 0, 0, 0, 0).hex()
        second = struct.pack(">5I", demokick_telemetry.GURU_MAGIC, 4, 0x2000, 0, 0).hex()
        out = _ndjson("peek 6a4 20", first) + _ndjson("peek 6a4 20", second)
        g, _ = demokick_telemetry.parse_guru_onset(out)
        self.assertIsNotNone(g)
        self.assertEqual(g["vec"], 4)

    def test_peek_hex_and_scalar_int_parsers(self):
        out = (
            _ndjson("peek 72c 4", "00001111")
            + _ndjson("peek 72c 4", "0000a9e8")
            + _ndjson("peek 72c 4", "dead")  # truncated (< 8 hex chars) must be ignored
            + _ndjson("peek 684 2", "0003")
            + _ndjson("peek 728 4", "0000000a")
        )
        self.assertEqual(demokick_telemetry._peek_hex(out, "dos_coplist"), "0000a9e8")
        self.assertEqual(demokick_telemetry.parse_dos_coplist(out), 0xA9E8)
        self.assertEqual(demokick_telemetry.parse_sseq_retry(out), 3)
        self.assertEqual(demokick_telemetry.parse_dos_lastrc(out), 10)
        # Missing-record defaults: 0 for coplist/sseq_retry, None for dos_lastrc.
        self.assertEqual(demokick_telemetry.parse_dos_coplist(""), 0)
        self.assertEqual(demokick_telemetry.parse_sseq_retry(""), 0)
        self.assertIsNone(demokick_telemetry.parse_dos_lastrc(""))


class BootCountersAndCleanParkTest(unittest.TestCase):
    def test_clean_park_requires_valid_magic_executed_program_and_zero_rc(self):
        ok = demokick_telemetry.parse_db_results(_ndjson("peek 740 132", _db_results_hex()))
        self.assertTrue(demokick_telemetry.is_clean_park(ok, 0))
        self.assertFalse(demokick_telemetry.is_clean_park(ok, 20))

        hd_ok = demokick_telemetry.parse_db_results(
            _ndjson("peek 740 132", _db_results_hex(magic=demokick_telemetry.HB_MAGIC)))
        self.assertTrue(demokick_telemetry.is_clean_park(hd_ok, 0))

        # AmigaDOS rc < RETURN_WARN (5) is non-error (e.g. Fade/Hexagone RTS with D0=1).
        rc1 = demokick_telemetry.parse_db_results(
            _ndjson("peek 740 132", _db_results_hex(last_rc=1)))
        self.assertTrue(demokick_telemetry.is_clean_park(rc1, 1))

        warn_rc = demokick_telemetry.parse_db_results(
            _ndjson("peek 740 132", _db_results_hex(last_rc=5)))
        self.assertFalse(demokick_telemetry.is_clean_park(warn_rc, 5))

        neg_rc = demokick_telemetry.parse_db_results(
            _ndjson("peek 740 132", _db_results_hex(last_rc=0xFFFFFFFF)))
        self.assertFalse(demokick_telemetry.is_clean_park(neg_rc, 0xFFFFFFFF))

        # Non-zero not_run is allowed when at least one program ran cleanly.
        not_run = demokick_telemetry.parse_db_results(
            _ndjson("peek 740 132", _db_results_hex(not_run=1, programs_run=1)))
        self.assertTrue(demokick_telemetry.is_clean_park(not_run, 0))

        no_prog = demokick_telemetry.parse_db_results(
            _ndjson("peek 740 132", _db_results_hex(not_run=1, programs_run=0)))
        self.assertFalse(demokick_telemetry.is_clean_park(no_prog, 0))

        err = demokick_telemetry.parse_db_results(
            _ndjson("peek 740 132", _db_results_hex(magic=demokick_telemetry.DB_ERR, step=8)))
        self.assertFalse(demokick_telemetry.is_clean_park(err, 0))

        self.assertFalse(demokick_telemetry.is_clean_park(None, 0))


if __name__ == "__main__":
    unittest.main()
