"""Unit tests for Demokick verdict edge cases, early-park probes, and post-end
exit-crash handling."""

import json
import struct
import unittest
from unittest import mock

from scenemeta.amiga import demokick, machines, media, player, verdict
from scenemeta.amiga.emulator import RunLog, Sample


def _ndjson(cmd, hexstr):
    return json.dumps({"cmd": cmd, "result": {"hex": hexstr}}) + "\n"


def _make_sample(i, frame_step=250, **overrides):
    fields = dict(
        frame=(i + 1) * frame_step, pc=0x1000, dmacon=0x3F0, bplcon0=0x5200,
        resets=0, df0="", shot="same", cop1lc=0x1980, cop2lc=0xA9E8,
        color_raster=False,
    )
    fields.update(overrides)
    return Sample(**fields)


def _parked_log(samples, *, park_ok=True, stdout_bytes=0):
    lg = RunLog(samples, [], 0, False, "")
    lg.system_copper = frozenset((0x1980, 0xA9E8))
    lg.system_copper2 = frozenset((0x1980, 0x19E0, 0xA9E8))
    lg.park_pc = demokick.PARK_PC
    lg.park_ok = park_ok
    lg.stdout_bytes = stdout_bytes
    return lg


class CleanExitVerdictTest(unittest.TestCase):
    def test_copper_only_color_raster_prepark_frame_is_works_short(self):
        samps = [_make_sample(0, pc=0x14C62, dmacon=0x280, shot="bars",
                              cop1lc=0x14E82, color_raster=True)]
        samps += [_make_sample(i, pc=demokick.PARK_PC, shot="parked")
                  for i in range(1, 14)]
        lg = _parked_log(samps)
        self.assertEqual(verdict.classify(lg, 14).verdict, "works-short")
        lg.park_ok = False
        self.assertEqual(verdict.classify(lg, 14).verdict, "no-activity")

    def test_paced_console_demo_with_substantial_stdout_is_works_short(self):
        samps = [_make_sample(i, pc=0xF88276, shot=f"t{i}") for i in range(7)]
        samps += [_make_sample(i, pc=demokick.PARK_PC, shot="final")
                  for i in range(7, 16)]
        lg = _parked_log(samps, stdout_bytes=1200)
        self.assertEqual(verdict.classify(lg, 16).verdict, "works-short")
        lg.stdout_bytes = 323
        self.assertEqual(verdict.classify(lg, 16).verdict, "no-activity")
        lg.stdout_bytes = 1200
        lg.park_ok = False
        self.assertEqual(verdict.classify(lg, 16).verdict, "no-activity")

        short = [_make_sample(i, pc=0xF88276, shot=f"t{i}") for i in range(5)]
        short += [_make_sample(i, pc=demokick.PARK_PC, shot="final")
                  for i in range(5, 14)]
        self.assertEqual(verdict.classify(_parked_log(short, stdout_bytes=1200), 14).verdict,
                         "no-activity")

    def test_live_prepark_custom_copper_before_unrestored_park_is_works_short(self):
        samps = [_make_sample(i, pc=0xC215A0, dmacon=0x3D0, shot=f"f{i}",
                              cop1lc=0x18340) for i in range(2)]
        samps += [_make_sample(i, pc=demokick.PARK_PC, shot="parked",
                               cop1lc=0x14CC8) for i in range(2, 14)]
        lg = _parked_log(samps)
        self.assertEqual(verdict.classify(lg, 14).verdict, "works-short")
        lg.park_ok = False
        self.assertEqual(verdict.classify(lg, 14).verdict, "no-activity")

    def test_custom_copper_only_after_parking_stays_no_activity(self):
        samps = [_make_sample(0, pc=0xC07C62, shot="boot")]
        samps += [_make_sample(i, pc=demokick.PARK_PC, shot="parked",
                               cop2lc=0x73F8E) for i in range(1, 12)]
        lg = _parked_log(samps)
        self.assertEqual(verdict.classify(lg, 12).verdict, "no-activity")


class EarlyParkVerdictTest(unittest.TestCase):
    def test_accepts_sub_5s_custom_copper_intro(self):
        samps = [_make_sample(i, frame_step=25, pc=0x14D00, shot="boot")
                 for i in range(2)]
        samps += [_make_sample(i, frame_step=25, pc=0x14D00, shot="logo",
                               cop1lc=0x14D3C) for i in range(2, 6)]
        samps += [_make_sample(i, frame_step=25, pc=demokick.PARK_PC, shot="parked")
                  for i in range(6, 12)]
        lg = _parked_log(samps)
        got = verdict.classify_early_park(lg)
        self.assertIsNotNone(got)
        self.assertEqual(got.verdict, "works-short")
        lg.events.append({"event": "halt", "frame": 100})
        self.assertIsNone(verdict.classify_early_park(lg))

    def test_accepts_unrestored_custom_copper_with_live_prepark_animation(self):
        samps = [_make_sample(i, frame_step=25, pc=0x14D18, dmacon=0x3D0,
                              shot=f"f{i}", cop1lc=0x70000) for i in range(6)]
        samps += [_make_sample(i, frame_step=25, pc=demokick.PARK_PC,
                               dmacon=0x3D0, shot="end", cop1lc=0x70000)
                  for i in range(6, 12)]
        got = verdict.classify_early_park(_parked_log(samps))
        self.assertIsNotNone(got)
        self.assertEqual(got.verdict, "works-short")

        one_live = [_make_sample(0, frame_step=25, pc=0x14D18, dmacon=0x3D0,
                                 shot="f0", cop1lc=0x70000),
                    _make_sample(1, frame_step=25, pc=0x14D18, dmacon=0x3D0,
                                 shot="f1", cop1lc=0x70000)]
        one_live += [_make_sample(i, frame_step=25, pc=demokick.PARK_PC,
                                  dmacon=0x3D0, shot="end", cop1lc=0x70000)
                     for i in range(2, 12)]
        self.assertIsNone(verdict.classify_early_park(_parked_log(one_live)))

    def test_accepts_prepark_audio_and_rejects_postpark_audio_or_ineligible(self):
        samps = [_make_sample(0, frame_step=25, pc=0x14D00, dmacon=0x20F, shot="same")]
        samps += [_make_sample(i, frame_step=25, pc=demokick.PARK_PC, dmacon=0x3F0,
                               shot="same") for i in range(1, 12)]
        got = verdict.classify_early_park(_parked_log(samps))
        self.assertIsNotNone(got)
        self.assertEqual(got.verdict, "works-short")
        self.assertIsNone(verdict.classify_early_park(_parked_log(samps, park_ok=False)))

        unparked = list(samps)
        unparked[-1] = _make_sample(11, frame_step=25, pc=0x14D00, dmacon=0x3F0, shot="same")
        self.assertIsNone(verdict.classify_early_park(_parked_log(unparked)))

        post_audio = [_make_sample(0, frame_step=25, pc=0x14D00, dmacon=0x3F0, shot="same")]
        post_audio += [_make_sample(i, frame_step=25, pc=demokick.PARK_PC,
                                    dmacon=0x20F, shot="same") for i in range(1, 12)]
        self.assertIsNone(verdict.classify_early_park(_parked_log(post_audio)))

    def test_rejects_dense_os_only_flashes_and_blank_parks(self):
        samps = [_make_sample(i, frame_step=25, pc=0xC07C00, shot=f"os{i}")
                 for i in range(8)]
        samps += [_make_sample(i, frame_step=25, pc=demokick.PARK_PC,
                               shot="parked", cop1lc=0x65886) for i in range(8, 16)]
        self.assertIsNone(verdict.classify_early_park(_parked_log(samps)))

        blank = [_make_sample(i, frame_step=25, pc=demokick.PARK_PC, shot="blank")
                 for i in range(12)]
        self.assertIsNone(verdict.classify_early_park(_parked_log(blank)))


class DemokickHarnessHandlingTest(unittest.TestCase):
    def test_default_interval_is_odd_to_avoid_strobe_aliasing(self):
        self.assertEqual(demokick.DEFAULT_INTERVAL % 2, 1)
        self.assertEqual(demokick._RunOpts("/rom.rom").interval,
                         demokick.DEFAULT_INTERVAL)

    def test_parse_guru_onset_records_first_matching_status_frame(self):
        zero = struct.pack(">5I", 0, 0, 0, 0, 0).hex()
        hit = struct.pack(">5I", demokick.GURU_MAGIC, 6, 0x4012, 0x0019, 0).hex()
        out = (
            json.dumps({"cmd": "status", "result": {"frame": 7250}}) + "\n"
            + _ndjson("peek 6a4 20", zero)
            + json.dumps({"cmd": "status", "result": {"frame": 7501}}) + "\n"
            + _ndjson("peek 6a4 20", hit)
            + json.dumps({"cmd": "status", "result": {"frame": 7752}}) + "\n"
            + _ndjson("peek 6a4 20", hit)
        )
        guru, frame = demokick._parse_guru_onset(out)
        self.assertEqual(guru["vec"], 6)
        self.assertEqual(frame, 7501)

    def test_post_end_exit_crash_forgiveness_and_guards(self):
        m = machines.BY_NAME["a1200"]
        hd = media.Variant("hd", [], root="/tmp", command="demo\n")
        flp = media.Variant("floppy", ["a.adf"])
        entry = {"title": "Taiteilijan Elamaa", "machine": "a1200",
                 "end": 157.3, "ending": "exit"}
        r_hd = player.Ready(entry, m, hd)
        r_flp = player.Ready(entry, m, flp)
        self.assertTrue(demokick._is_post_end_exit_crash(
            r_hd, "works-then-crash", "guru:vec6@00004012", 7501))
        self.assertFalse(demokick._is_post_end_exit_crash(
            r_hd, "works-then-crash", "guru:vec6@00004012", 5000))
        self.assertFalse(demokick._is_post_end_exit_crash(
            r_flp, "works-then-crash", "guru:vec6@00004012", 7500))
        self.assertTrue(demokick._is_post_end_exit_crash(
            r_flp, "works-then-crash", "guru:vec6@00004012", 7650))
        self.assertFalse(demokick._is_post_end_exit_crash(
            player.Ready({"end": 157.3, "ending": "loop"}, m, hd),
            "works-then-crash", "guru:vec4@00000008", 7501))
        self.assertFalse(demokick._is_post_end_exit_crash(
            player.Ready({"ending": "exit"}, m, hd),
            "works-then-crash", "guru:vec4@00000008", 7501))
        self.assertFalse(demokick._is_post_end_exit_crash(
            r_hd, "crash", "guru:vec6@00004012", 7501))
        self.assertFalse(demokick._is_post_end_exit_crash(
            r_hd, "works-then-crash", "timeout", 7501))
        self.assertFalse(demokick._is_post_end_exit_crash(
            r_hd, "works-then-crash", "emulator-exit:139", 7501))
        # Short end=30s on HD: ratio floor (25.5s = 1275f) beats 15s margin (15s).
        r_short = player.Ready({"end": 30.0, "ending": "exit"}, m, hd)
        self.assertFalse(demokick._is_post_end_exit_crash(
            r_short, "works-then-crash", "guru:vec6@00004012", 1000))
        self.assertTrue(demokick._is_post_end_exit_crash(
            r_short, "works-then-crash", "guru:vec6@00004012", 1275))

    def test_play_one_forgives_post_end_exit_guru_without_jit_retry(self):
        m = machines.BY_NAME["a1200_060"]
        entry = {"title": "ExitDemo", "machine": "a1200_060",
                 "end": 157.3, "ending": "exit"}
        ready = player.Ready(entry, m, media.Variant("hd", [], root="/tmp", command="demo\n"))
        samps = [_make_sample(i, frame_step=251, pc=0x2000, dmacon=0x20F)
                 for i in range(36)]
        log = RunLog(samps, [], 0, False, "")
        guru = {"vec": 6, "vec_hex": "00000006", "kind": "vec",
                "pc": "00004012", "sr": "0019", "addr": "00000000", "frame": 7530}
        calls = []

        def fake_run_once(r, rf, acts, opts):
            calls.append(opts.no_jit)
            return log, guru, 0, 0, None

        with mock.patch.object(demokick, "ready_demokick", return_value=ready), \
                mock.patch.object(demokick, "_run_once", side_effect=fake_run_once):
            res = demokick.play_one(29097, entry, "a1200", "/rom.rom")
        self.assertTrue(res.passed)
        self.assertEqual(res.verdict, "works")
        self.assertIsNone(res.crash)
        self.assertEqual(calls, [False])

    def _run_probe_case(self, prod_id, coarse, fine, fine_guru=None):
        m = machines.BY_NAME["a1200"]
        entry = {"title": "ShortBoot", "machine": "a1200"}
        ready = player.Ready(entry, m, media.Variant("hd", [], root="/tmp", command="demo\n"))
        seen = []

        def fake_run_once(r, rf, acts, opts):
            seen.append((rf, opts.interval))
            if opts.interval == demokick.EARLY_PROBE_INTERVAL:
                return fine, fine_guru, 0, 0, None
            return coarse, None, 0, 0, None

        with mock.patch.object(demokick, "ready_demokick", return_value=ready), \
                mock.patch.object(demokick, "_run_once", side_effect=fake_run_once):
            return demokick.play_one(prod_id, entry, "a1200", "/rom.rom"), seen

    def test_early_probe_recovers_sub_5s_clean_park(self):
        coarse = _parked_log([_make_sample(i, 251, pc=demokick.PARK_PC,
                                           shot="parked") for i in range(36)])
        fine_samps = [_make_sample(i, 25, pc=0x2D828, dmacon=0x3EF,
                                   shot=f"f{i}", cop1lc=0x2DA54) for i in range(6)]
        fine_samps += [_make_sample(i, 25, pc=demokick.PARK_PC,
                                    shot="parked") for i in range(6, 12)]
        fine = _parked_log(fine_samps)
        res, seen = self._run_probe_case(31459, coarse, fine)
        self.assertTrue(res.passed)
        self.assertEqual(res.verdict, "works-short")
        self.assertEqual(seen, [(9000, demokick.DEFAULT_INTERVAL),
                                (demokick.EARLY_PROBE_FRAMES, demokick.EARLY_PROBE_INTERVAL)])

        guru = {"vec": 4, "vec_hex": "00000004", "kind": "vec",
                "pc": "0002d828", "sr": "0000", "addr": "00000000"}
        res_guru, _ = self._run_probe_case(31459, coarse, fine, fine_guru=guru)
        self.assertFalse(res_guru.passed)
        self.assertEqual(res_guru.verdict, "no-activity")

    def test_early_probe_window_skip_guards(self):
        opts = demokick._RunOpts("/rom.rom")
        samps = [_make_sample(i, 251, pc=demokick.PARK_PC, shot="parked") for i in range(4)]

        def outcome(lg):
            v = verdict.Verdict("no-activity", 0)
            return demokick._AttemptOutcome(lg, v, "no-activity", None, None, 0, 0, None, 9000, False)

        self.assertEqual(demokick._early_probe_window(outcome(_parked_log(samps, park_ok=False)), opts, False), 0)
        self.assertEqual(demokick._early_probe_window(outcome(_parked_log(samps)), opts, True), 0)
        self.assertEqual(demokick._early_probe_window(
            outcome(_parked_log(samps)), demokick._RunOpts("/rom.rom", interval=25), False), 0)
        late = [_make_sample(0, 251, pc=0x14D00), _make_sample(1, 251, pc=0x14D00),
                _make_sample(2, 251, pc=demokick.PARK_PC)]
        self.assertEqual(demokick._early_probe_window(outcome(_parked_log(late)), opts, False), 0)

    def test_early_probe_falls_back_on_blank_or_second_sample_park(self):
        coarse_samps = [_make_sample(0, 251, pc=0x14D00, shot="boot")]
        coarse_samps += [_make_sample(i, 251, pc=demokick.PARK_PC,
                                      shot="parked") for i in range(1, 36)]
        blank = _parked_log([_make_sample(i, 25, pc=demokick.PARK_PC,
                                          shot="parked") for i in range(22)])
        res, seen = self._run_probe_case(34783, _parked_log(coarse_samps), blank)
        self.assertFalse(res.passed)
        self.assertEqual(res.verdict, "no-activity")
        self.assertEqual(res.detail["frames"], 9000)
        self.assertEqual(seen, [(9000, demokick.DEFAULT_INTERVAL),
                                (demokick.EARLY_PROBE_LONG_FRAMES, demokick.EARLY_PROBE_INTERVAL)])


if __name__ == "__main__":
    unittest.main()
