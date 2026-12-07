"""Unit tests for Demokick 32-bit fast-RAM config, 060 JIT retry, and extended
no-JIT precalc budgets."""

import unittest
from unittest import mock

from scenemeta.amiga import demokick, machines, media, player
from scenemeta.amiga.emulator import RunLog, Sample


def _works_log(count=12):
    samps = [
        Sample(frame=(i + 1) * 250, pc=0x8002000, dmacon=0x20F,
               bplcon0=0, resets=0, df0="", shot="same")
        for i in range(count)
    ]
    return RunLog(samps, [], 0, False, "")


def _precalc_log():
    samps = [
        Sample(frame=(i + 1) * 250, pc=0x8013000 + i * 4, dmacon=0x3F0,
               bplcon0=0, resets=0, df0="a.adf", shot="same", last_dma=-1)
        for i in range(36)
    ]
    return RunLog(samps, [], 0, False, "")


def _guru(vec, pc, sr):
    return {"vec": vec, "vec_hex": f"{vec:08x}", "kind": "vec",
            "pc": pc, "sr": sr, "addr": "00000000"}


def _play_mocked(mname, kind, fake_run_once, no_jit=False):
    m = machines.BY_NAME[mname]
    entry = {"title": "T", "machine": mname}
    variant = (media.Variant("floppy", ["a.adf"]) if kind == "floppy"
               else media.Variant("hd", [], root="/tmp"))
    ready = player.Ready(entry, m, variant)
    with mock.patch.object(demokick, "ready_demokick", return_value=ready), \
            mock.patch.object(demokick, "_run_once", side_effect=fake_run_once):
        return demokick.play_one(1, entry, "a1200", "/rom.rom", no_jit=no_jit)


class DemokickFastRamAndJitTest(unittest.TestCase):
    def test_a1200_fast_adapt_uae_preserves_32bit_68020_and_addmem2(self):
        for name in ("a1200_fast", "a1200_ks31"):
            m = machines.BY_NAME[name]
            for is_hd in (False, True):
                with self.subTest(machine=name, is_hd=is_hd):
                    text = demokick._adapt_uae(m, is_hd=is_hd)
                    self.assertIn("cpu_type=68020\n", text)
                    self.assertIn("cpu_24bit_addressing=false\n", text)
                    self.assertIn("addmem2=0x08000000,0x800000\n", text)
                    self.assertNotIn("cpu_type=68ec020", text)
                    self.assertNotIn("z3mem_size=", text)

    def test_060_hd_crash_retries_with_no_jit_and_passes(self):
        guru = _guru(4, "0805b8ec", "2304")
        calls = []

        def fake_run_once(r, rf, acts, opts):
            calls.append((rf, opts.no_jit))
            return (_works_log(), None if opts.no_jit else guru, 0, 0, None)

        res = _play_mocked("a1200_060", "hd", fake_run_once)
        self.assertEqual([nj for _, nj in calls], [False, True])
        self.assertTrue(res.passed)
        self.assertEqual(res.verdict, "works")
        self.assertIsNone(res.crash)
        self.assertTrue(res.detail["jit_retried"])

    def test_060_hd_crash_retry_reports_retry_crash_and_guards_timeout(self):
        jit_guru = _guru(6, "08068762", "0001")
        interp_guru = _guru(4, "0805c000", "2000")
        timed_out = RunLog([], [], 0, True, "")

        cases = [
            ("retry-still-crashes", _works_log(), interp_guru, "guru:vec4@0805c000", True),
            ("retry-times-out", timed_out, None, "guru:vec6@08068762", False),
        ]
        for label, retry_log, retry_guru, want_crash, want_retried in cases:
            with self.subTest(case=label):
                def fake_run_once(r, rf, acts, opts, _rl=retry_log, _rg=retry_guru):
                    if opts.no_jit:
                        return _rl, _rg, 0, 0, None
                    return _works_log(), jit_guru, 0, 0, None

                res = _play_mocked("a1200_060", "hd", fake_run_once)
                self.assertFalse(res.passed)
                self.assertEqual(res.crash, want_crash)
                self.assertEqual(res.detail["jit_retried"], want_retried)

    def test_no_jit_retry_skipped_when_clean_explicit_no_jit_floppy_or_non_jit(self):
        guru = _guru(4, "0805b8ec", "2304")
        for mname, kind, explicit_no_jit, g, want_no_jit in (
            ("a1200_060", "hd", False, None, False),
            ("a1200_060", "hd", True, guru, True),
            ("a1200_060", "floppy", False, guru, True),
            ("a1200_fast", "hd", False, guru, False),
        ):
            with self.subTest(machine=mname, kind=kind, no_jit=explicit_no_jit,
                              crash=bool(g)):
                calls = []

                def fake_run_once(r, rf, acts, opts, _g=g):
                    calls.append(opts.no_jit)
                    return _works_log(), _g, 0, 0, None

                res = _play_mocked(mname, kind, fake_run_once, no_jit=explicit_no_jit)
                self.assertEqual(calls, [want_no_jit])
                self.assertFalse(res.detail["jit_retried"])

    def test_060_no_jit_active_precalc_extends_to_no_jit_budget(self):
        precalc_log = _precalc_log()
        for mname, kind, explicit_no_jit, want_frames in (
            ("a1200_060", "floppy", False, demokick.NO_JIT_EXTENDED_LOAD_FRAMES),
            ("a1200_060", "hd", False, demokick.EXTENDED_LOAD_FRAMES),
            ("a1200_fast", "hd", False, demokick.EXTENDED_LOAD_FRAMES),
            ("a1200_fast", "hd", True, demokick.EXTENDED_LOAD_FRAMES),
        ):
            with self.subTest(machine=mname, kind=kind, no_jit=explicit_no_jit):
                seen_frames = []

                def fake_run_once(r, rf, acts, opts):
                    seen_frames.append(rf)
                    log = precalc_log if len(seen_frames) == 1 else _works_log(40)
                    return log, None, 0, 0, None

                res = _play_mocked(mname, kind, fake_run_once, no_jit=explicit_no_jit)
                self.assertEqual(seen_frames, [9000, want_frames])
                self.assertTrue(res.passed)
                self.assertTrue(res.detail["extended"])

    def test_prewarm_bare_warms_hd_no_jit_for_jit_machines(self):
        items = [
            (1, {"machine": "a1200_060"}),
            (2, {"machine": "a1200_fast"}),
        ]
        for no_jit, want in (
            (False, [
                ("a1200_060", "floppy", True),
                ("a1200_060", "hd", False),
                ("a1200_060", "hd", True),
                ("a1200_fast", "floppy", False),
                ("a1200_fast", "hd", False),
            ]),
            (True, [
                ("a1200_060", "floppy", True),
                ("a1200_060", "hd", True),
                ("a1200_fast", "floppy", True),
                ("a1200_fast", "hd", True),
            ]),
        ):
            with self.subTest(no_jit=no_jit):
                with mock.patch.object(demokick, "_bare") as m_bare:
                    demokick._prewarm_bare(items, "a500", "/rom.rom", no_jit=no_jit)
                calls = [(c.args[0].name, c.args[1], c.kwargs["no_jit"])
                         for c in m_bare.call_args_list]
                self.assertEqual(calls, want)


if __name__ == "__main__":
    unittest.main()
