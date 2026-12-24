"""Unit tests for Demokick verdict edge cases, early-park probes, and post-end
exit-crash handling."""

import json
import struct
import unittest
from unittest import mock

from scenemeta.amiga import demokick, demokick_telemetry, machines, media, player, verdict
from scenemeta.amiga.emulator import RunLog, Sample
from .test_alertshot import black, make_rgb
from .test_demokick_telemetry import _ndjson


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
        guru, frame = demokick_telemetry.parse_guru_onset(out)
        self.assertEqual(guru["vec"], 6)
        self.assertEqual(frame, 7501)

    def test_post_end_exit_crash_forgiveness_and_guards(self):
        entry = {"title": "Taiteilijan Elamaa", "machine": "a1200",
                 "end": 157.3, "ending": "exit"}

        def check(ent, kind, verdict_str, crash, frame):
            return verdict.is_post_end_crash(
                verdict.Verdict(verdict_str, 0, crash, frame), ent, kind)

        self.assertTrue(check(entry, "hd", "works-then-crash", "guru:vec6@00004012", 7501))
        self.assertFalse(check(entry, "hd", "works-then-crash", "guru:vec6@00004012", 5000))
        self.assertFalse(check(entry, "floppy", "works-then-crash", "guru:vec6@00004012", 7500))
        self.assertTrue(check(entry, "floppy", "works-then-crash", "guru:vec6@00004012", 7650))
        self.assertFalse(check(
            {"end": 157.3, "ending": "loop"}, "hd", "works-then-crash", "guru:vec4@00000008", 7501))
        self.assertFalse(check(
            {"ending": "exit"}, "hd", "works-then-crash", "guru:vec4@00000008", 7501))
        self.assertFalse(check(entry, "hd", "crash", "guru:vec6@00004012", 7501))
        self.assertFalse(check(entry, "hd", "works-then-crash", "timeout", 7501))
        self.assertFalse(check(entry, "hd", "works-then-crash", "emulator-exit:139", 7501))
        # Short end=30s on HD: ratio floor (25.5s = 1275f) beats 15s margin (15s).
        short = {"end": 30.0, "ending": "exit"}
        self.assertFalse(check(short, "hd", "works-then-crash", "guru:vec6@00004012", 1000))
        self.assertTrue(check(short, "hd", "works-then-crash", "guru:vec6@00004012", 1275))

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
            return log, guru, 0, 0, None, None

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
                return fine, fine_guru, 0, 0, None, None
            return coarse, None, 0, 0, None, None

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
        late = [_make_sample(i, 251, pc=0x14D00) for i in range(3)]
        late.append(_make_sample(3, 251, pc=demokick.PARK_PC))
        self.assertEqual(demokick._early_probe_window(outcome(_parked_log(late)), opts, False), 0)
        third = late[:2] + [_make_sample(2, 251, pc=demokick.PARK_PC)]
        self.assertEqual(demokick._early_probe_window(outcome(_parked_log(third)), opts, False),
                         demokick.EARLY_PROBE_LONGER_FRAMES)

    def test_early_probe_recovers_third_sample_park(self):
        # 238080 Anti Nazi Intro: ~13 s of art, then the CLI park at ~750 frames.
        coarse_samps = [_make_sample(i, 251, pc=0x14D00, shot=f"c{i}") for i in range(2)]
        coarse_samps += [_make_sample(i, 251, pc=demokick.PARK_PC,
                                      shot="parked") for i in range(2, 36)]
        fine_samps = [_make_sample(i, 25, pc=0x14D00, dmacon=0x3EF,
                                   shot=f"f{i}", cop1lc=0x2DA54) for i in range(9)]
        fine_samps += [_make_sample(i, 25, pc=demokick.PARK_PC,
                                    shot="parked") for i in range(9, 20)]
        res, seen = self._run_probe_case(238080, _parked_log(coarse_samps),
                                         _parked_log(fine_samps))
        self.assertTrue(res.passed)
        self.assertEqual(res.verdict, "works-short")
        self.assertEqual(seen, [(9000, demokick.DEFAULT_INTERVAL),
                                (demokick.EARLY_PROBE_LONGER_FRAMES, demokick.EARLY_PROBE_INTERVAL)])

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


def _visible_png():
    return make_rgb(
        320, 200,
        lambda y: (b"\xff\xff\xff" * 160 + b"\x00\x00\x00" * 160)
        if 40 <= y < 120 else b"\x00\x00\x00" * 320)


class EntryContextVerdictTest(unittest.TestCase):
    def test_post_end_still_and_exit_crash_forgiveness(self):
        def check(ent, kind, crash, frame):
            return verdict.is_post_end_crash(
                verdict.Verdict("works-then-crash", 10, crash, frame), ent, kind)

        # 4222: ending="still" at end=106.6s traps vec11 at frame 5328.
        e_4222 = {"end": 106.6, "ending": "still"}
        self.assertTrue(check(e_4222, "floppy", "guru:vec11@00002938", 5328))
        self.assertFalse(check(e_4222, "floppy", "guru:vec11@00002938", 3000))

        # 164759: ending="exit" at end=437.6s traps vec3 at frame 22422.
        e_164759 = {"end": 437.6, "ending": "exit"}
        self.assertTrue(check(e_164759, "floppy", "guru:vec3@000015ac", 22422))
        self.assertFalse(check(e_164759, "floppy", "guru:vec3@000015ac", 18000))

        # Premature loop crash (28929) is never forgiven.
        self.assertFalse(check({"end": 100.0, "ending": "loop"}, "floppy",
                               "guru:vec3@00c22f28", 5000))

    def test_intentional_crash_art_passes_on_ks_and_demokick(self):
        # 250551: custom copper + audio for 5-6 samples, then deliberate vec4@8.
        entry = {"title": "Guru Meditation With Premeditation",
                 "end": 63.9, "ending": "crash"}
        for n_boot, cf, n_alive in ((7, 3193, 5), (4, 2626, 6)):
            samps = [_make_sample(i, frame_step=250, pc=0xFE5830, dmacon=0x3F0,
                                  cop1lc=0x2E40, shot="boot") for i in range(n_boot)]
            samps += [_make_sample(n_boot + i, frame_step=250, pc=0x1CC30, dmacon=0x3CF,
                                   cop1lc=0x1CD70, shot=f"f{i}") for i in range(n_alive)]
            samps += [_make_sample(n_boot + n_alive + i, frame_step=250, pc=0xFC0F86,
                                   dmacon=0x3CF, cop1lc=0x1CD70, shot="end")
                      for i in range(8)]
            lg = RunLog(samps, [{"event": "exception", "vec": 4, "pc": "8", "frame": cf}],
                        0, False, "")
            lg.system_copper = 0x2E40
            raw = verdict.classify(lg, len(samps))
            self.assertEqual(raw.verdict, "crash")
            got = verdict.apply_entry(raw, lg, entry, kind="hd")
            self.assertEqual((got.verdict, got.crash, got.crash_frame),
                             ("works-short", None, None))
            # Unannotated entry stays crash.
            self.assertEqual(verdict.apply_entry(raw, lg, {"title": "x"}, kind="hd").verdict,
                             "crash")

    def test_intentional_crash_art_guards(self):
        entry = {"title": "Guru Meditation With Premeditation",
                 "end": 63.9, "ending": "crash"}
        # Premature boot crash, < SHORT_ALIVE activity, OS-only activity, reboot,
        # and infra crashes stay crash.
        early_lg = RunLog(
            [_make_sample(i, 250, pc=0x1CC30, dmacon=0x3CF, cop1lc=0x1CD70, shot=f"f{i}")
             for i in range(10)],
            [{"event": "exception", "vec": 4, "pc": "8", "frame": 1000}], 0, False, "")
        early_lg.system_copper = 0x2E40
        raw_early = verdict.classify(early_lg, 10)
        self.assertEqual(verdict.apply_entry(raw_early, early_lg, entry, kind="hd").verdict,
                         "crash")

        short_samps = [_make_sample(i, 250, pc=0xFE5830, dmacon=0x3F0, cop1lc=0x2E40,
                                    shot="boot") for i in range(9)]
        short_samps += [_make_sample(9 + i, 250, pc=0x1CC30, dmacon=0x3CF,
                                     cop1lc=0x1CD70, shot=f"f{i}") for i in range(2)]
        short_samps += [_make_sample(11 + i, 250, pc=0xFC0F86, dmacon=0x3F0,
                                     cop1lc=0x2E40, shot="end") for i in range(4)]
        too_few = RunLog(
            short_samps, [{"event": "exception", "vec": 4, "pc": "8", "frame": 2800}],
            0, False, "", system_copper=0x2E40)
        raw_few = verdict.classify(too_few, len(short_samps))
        self.assertEqual((raw_few.verdict, raw_few.alive), ("crash", 2))
        self.assertEqual(verdict.apply_entry(raw_few, too_few, entry, kind="hd").verdict,
                         "crash")

        os_only_samps = [
            _make_sample(i, 250, pc=0xFE5830, dmacon=0x3F0, cop1lc=0x2E40,
                         bpl_active=True, shot=f"cli{i}" if i < 5 else "cli4")
            for i in range(12)]
        os_only = RunLog(
            os_only_samps,
            [{"event": "exception", "vec": 4, "pc": "8", "frame": 2800}], 0, False, "")
        os_only.system_copper = 0x2E40
        raw_os = verdict.classify(os_only, 12)
        self.assertEqual(raw_os.verdict, "crash")
        self.assertEqual(verdict.apply_entry(raw_os, os_only, entry, kind="hd").verdict,
                         "crash")

        for bad_crash in ("reboot", "system-request", "timeout", "emulator-exit:139"):
            v_bad = verdict.Verdict("works-then-crash", 10, bad_crash, 3000)
            self.assertEqual(verdict.apply_entry(v_bad, early_lg, entry, kind="hd").crash,
                             bad_crash)

    def test_still_kind_handles_kickstart_displayalert_and_static_os(self):
        vis = _visible_png()
        still_entry = {"title": "StillProd", "kind": "still"}

        # 40861 on Kickstart: blinking DisplayAlert deduplicated to alive=2.
        ks_40861 = [_make_sample(0, 250, pc=0xFE5854, dmacon=0x2D0, cop1lc=0x420, shot="boot")]
        ks_40861 += [_make_sample(i, 250, pc=0xFE582C, dmacon=0x3D0, cop1lc=0x420,
                                  bpl_active=True, shot=f"alert{i % 2}",
                                  diff_permille=20.6) for i in range(1, 14)]
        lg_ks = RunLog(ks_40861, [], 0, False, "", last_shot=vis, system_copper=0x420)
        raw_ks = verdict.classify(lg_ks, len(ks_40861))
        self.assertEqual(raw_ks.verdict, "no-activity")
        self.assertEqual(verdict.apply_entry(raw_ks, lg_ks, still_entry, kind="hd").verdict,
                         "works-short")
        # Unannotated blinking DisplayAlert (62461) stays no-activity.
        self.assertEqual(verdict.apply_entry(raw_ks, lg_ks, {"title": "62461"}, kind="hd").verdict,
                         "no-activity")

        # Kickstart single-transition static OS picture: isolated blip dropped (alive=0),
        # accepted via diff_permille >= OS_MIN_DIFF_PERMILLE.
        ks_single = [_make_sample(0, 250, pc=0xFE5854, dmacon=0x3F0, cop1lc=0x420,
                                  bpl_active=True, shot="boot")]
        ks_single += [_make_sample(i, 250, pc=0xFE5854, dmacon=0x3F0, cop1lc=0x420,
                                   bpl_active=True, shot="pic",
                                   diff_permille=50.0 if i == 1 else None)
                      for i in range(1, 14)]
        lg_ks_single = RunLog(ks_single, [], 0, False, "", last_shot=vis, system_copper=0x420)
        raw_single = verdict.classify(lg_ks_single, len(ks_single))
        self.assertEqual((raw_single.verdict, raw_single.alive), ("no-activity", 0))
        self.assertEqual(verdict.apply_entry(raw_single, lg_ks_single, still_entry).verdict,
                         "works-short")

    def test_still_kind_handles_demokick_alert_text_picshow_and_os_maze(self):
        vis = _visible_png()
        still_entry = {"title": "StillProd", "kind": "still"}

        # 40861 on Demokick: fast HD boot settled before sample 0, clean park.
        dk_40861 = _parked_log(
            [_make_sample(i, 251, pc=demokick.PARK_PC, bpl_active=True, shot="alert")
             for i in range(14)],
            park_ok=True, stdout_bytes=118)
        dk_40861.fast_boot = True
        dk_40861.last_shot = vis
        raw_dk = verdict.classify(dk_40861, 14)
        self.assertEqual(raw_dk.verdict, "no-activity")
        self.assertEqual(verdict.apply_entry(raw_dk, dk_40861, still_entry, kind="hd").verdict,
                         "works-short")

        # 137485 / 206188 / 236339 on Demokick: text-only clean park with >= 2 shots.
        for stdout_b in (16325, 54, 894):
            samps = [_make_sample(0, 251, pc=0xF8A928, bpl_active=True, shot="boot")]
            samps += [_make_sample(i, 251, pc=demokick.PARK_PC, bpl_active=True, shot="text")
                      for i in range(1, 14)]
            lg_txt = _parked_log(samps, park_ok=True, stdout_bytes=stdout_b)
            lg_txt.last_shot = vis
            raw_txt = verdict.classify(lg_txt, 14)
            self.assertEqual(raw_txt.verdict, "no-activity")
            self.assertEqual(verdict.apply_entry(raw_txt, lg_txt, still_entry).verdict,
                             "works-short")
            # Unannotated broken CLI-error entry with same stdout stays no-activity.
            self.assertEqual(verdict.apply_entry(raw_txt, lg_txt, {"ending": "still"}).verdict,
                             "no-activity")

        # 234245 on Demokick: static custom-copper picshow parked cleanly.
        pic_samps = [_make_sample(0, 251, pc=0xF8A91C, bpl_active=True, shot="boot")]
        pic_samps += [_make_sample(i, 251, pc=demokick.PARK_PC, bpl_active=True,
                                   cop1lc=0x21618, cop2lc=0x19E0, shot="pic")
                      for i in range(1, 14)]
        lg_pic = _parked_log(pic_samps, park_ok=True, stdout_bytes=16)
        lg_pic.last_shot = vis
        raw_pic = verdict.classify(lg_pic, 14)
        self.assertEqual(raw_pic.verdict, "no-activity")
        self.assertEqual(verdict.apply_entry(raw_pic, lg_pic, {"title": "unannotated"}).verdict,
                         "no-activity")
        self.assertEqual(verdict.apply_entry(raw_pic, lg_pic, still_entry).verdict,
                         "works-short")

        # 393528 on Demokick: static OS-screen maze running in RAM (not parked).
        maze_samps = [_make_sample(0, 251, pc=0x80060FA, bpl_active=True, shot="boot")]
        maze_samps += [_make_sample(i, 251, pc=0x80060FA, bpl_active=True, shot="maze",
                                    diff_permille=60.8 if i == 1 else None)
                       for i in range(1, 14)]
        lg_maze = _parked_log(maze_samps, park_ok=False)
        lg_maze.fast_boot = True
        lg_maze.last_shot = vis
        raw_maze = verdict.classify(lg_maze, 14)
        self.assertEqual(raw_maze.verdict, "no-activity")
        self.assertEqual(verdict.apply_entry(raw_maze, lg_maze, {"title": "unannotated"}, kind="hd").verdict,
                         "no-activity")
        self.assertEqual(verdict.apply_entry(raw_maze, lg_maze, still_entry, kind="hd").verdict,
                         "works-short")

    def test_still_kind_rejects_broken_blank_boxed_or_unrun_entries(self):
        vis = _visible_png()
        still_entry = {"title": "StillProd", "kind": "still"}

        # Failed park (park_ok=False, e.g. rc=20 or programs_run=0) -> rejected.
        samps = [_make_sample(0, 251, pc=0xF8A928, bpl_active=True, shot="boot")]
        samps += [_make_sample(i, 251, pc=demokick.PARK_PC, bpl_active=True, shot="err")
                  for i in range(1, 14)]
        lg_bad_park = _parked_log(samps, park_ok=False)
        lg_bad_park.last_shot = vis
        self.assertEqual(
            verdict.apply_entry(verdict.classify(lg_bad_park, 14), lg_bad_park, still_entry).verdict,
            "no-activity")

        # Crashed run is never masked by kind="still".
        lg_crashed = _parked_log(samps, park_ok=True)
        lg_crashed.last_shot = vis
        lg_crashed.events.append({"event": "exception", "vec": 4, "pc": "8", "frame": 500})
        raw_cr = verdict.classify(lg_crashed, 14)
        self.assertEqual(raw_cr.verdict, "crash")
        self.assertEqual(verdict.apply_entry(raw_cr, lg_crashed, still_entry).verdict, "crash")

        # Display DMA off in tail -> rejected.
        no_dma = [_make_sample(0, 251, pc=0xF8A928, bpl_active=True, shot="boot")]
        no_dma += [_make_sample(i, 251, pc=demokick.PARK_PC, dmacon=0x200,
                                bpl_active=False, shot="off") for i in range(1, 14)]
        lg_no_dma = _parked_log(no_dma, park_ok=True)
        lg_no_dma.last_shot = vis
        self.assertEqual(
            verdict.apply_entry(verdict.classify(lg_no_dma, 14), lg_no_dma, still_entry).verdict,
            "no-activity")

        # Non-fast-boot run with only 1 distinct shot -> rejected.
        one_shot = [_make_sample(i, 251, pc=demokick.PARK_PC, bpl_active=True, shot="same")
                    for i in range(14)]
        lg_one_shot = _parked_log(one_shot, park_ok=True)
        lg_one_shot.fast_boot = False
        lg_one_shot.last_shot = vis
        self.assertEqual(
            verdict.apply_entry(verdict.classify(lg_one_shot, 14), lg_one_shot, still_entry).verdict,
            "no-activity")

        # Blank black last_shot -> rejected even with park_ok=True.
        lg_blank = _parked_log(samps, park_ok=True)
        lg_blank.last_shot = black(320, 200)
        self.assertEqual(
            verdict.apply_entry(verdict.classify(lg_blank, 14), lg_blank, still_entry).verdict,
            "no-activity")

        # Insert-floppy or system-request box -> rejected.
        boxed = [_make_sample(0, 251, pc=0xF8A928, bpl_active=True, shot="boot")]
        boxed += [_make_sample(i, 251, pc=demokick.PARK_PC, bpl_active=True,
                               shot="req", box="insert-floppy") for i in range(1, 14)]
        lg_box = _parked_log(boxed, park_ok=True)
        lg_box.last_shot = vis
        self.assertEqual(
            verdict.apply_entry(verdict.classify(lg_box, 14), lg_box, still_entry).verdict,
            "no-activity")

        # Demokick stuck in ROM without parking -> rejected.
        stuck = [_make_sample(0, 251, pc=0xF84900, bpl_active=True, shot="boot")]
        stuck += [_make_sample(i, 251, pc=0xF84900, bpl_active=True, shot="idle")
                  for i in range(1, 14)]
        lg_stuck = _parked_log(stuck, park_ok=False)
        lg_stuck.last_shot = vis
        self.assertEqual(
            verdict.apply_entry(verdict.classify(lg_stuck, 14), lg_stuck, still_entry).verdict,
            "no-activity")

        # Kickstart empty CLI with only cursor micro-diffs (< 2 permille) -> rejected.
        cli = [_make_sample(i, 250, pc=0xFE5854, cop1lc=0x420, bpl_active=True,
                            shot=f"cur{i % 2}", diff_permille=0.5 if i else None)
               for i in range(14)]
        lg_cli = RunLog(cli, [], 0, False, "", last_shot=vis, system_copper=0x420)
        self.assertEqual(
            verdict.apply_entry(verdict.classify(lg_cli, 14), lg_cli, still_entry).verdict,
            "no-activity")

    def test_play_one_handles_still_and_intentional_crash_without_extra_retries(self):
        m = machines.BY_NAME["a500"]
        vis = _visible_png()

        # 40861 still entry passes on first attempt without early-park probe.
        still_entry = {"title": "Zimny Kaloryfer", "kind": "still"}
        ready_still = player.Ready(
            still_entry, m, media.Variant("hd", [], root="/tmp", command="demo\n"))
        lg_still = _parked_log(
            [_make_sample(i, 251, pc=demokick.PARK_PC, bpl_active=True, shot="alert")
             for i in range(14)],
            park_ok=True, stdout_bytes=118)
        lg_still.fast_boot = True
        lg_still.last_shot = vis
        calls = []

        def fake_still(r, rf, acts, opts):
            calls.append((rf, opts.interval))
            return lg_still, None, 0, 0, {"programs_run": 1, "last_rc": 0, "stdout_bytes": 118}, None

        with mock.patch.object(demokick, "ready_demokick", return_value=ready_still), \
                mock.patch.object(demokick, "_run_once", side_effect=fake_still):
            res = demokick.play_one(40861, still_entry, "a500", "/rom.rom")
        self.assertTrue(res.passed)
        self.assertEqual(res.verdict, "works-short")
        self.assertEqual(calls, [(9000, demokick.DEFAULT_INTERVAL)])

        # 250551 intentional crash entry passes on Demokick with guru:vec4@00000008.
        crash_entry = {"title": "Guru Meditation With Premeditation",
                       "end": 63.9, "ending": "crash"}
        ready_crash = player.Ready(
            crash_entry, machines.BY_NAME["a500_1mb_chip"],
            media.Variant("hd", [], root="/tmp", command="demo\n"))
        samps = [_make_sample(i, 251, pc=0x73900, dmacon=0x3F0, shot="boot") for i in range(4)]
        samps += [_make_sample(4 + i, 251, pc=0x2A4D8, dmacon=0x3CF,
                               cop1lc=0x2A618, shot=f"f{i}") for i in range(6)]
        samps += [_make_sample(10 + i, 251, pc=0xF877FA, dmacon=0x3CF,
                               cop1lc=0x2A618, shot="end") for i in range(6)]
        lg_crash = RunLog(samps, [{"event": "exception", "vec": 4, "pc": "8", "frame": 2626}],
                          0, False, "", system_copper=frozenset((0x1980, 0xE9E0)))
        guru = {"vec": 4, "vec_hex": "00000004", "kind": "vec",
                "pc": "00000008", "sr": "2004", "addr": "00000000", "frame": 2762}
        with mock.patch.object(demokick, "ready_demokick", return_value=ready_crash), \
                mock.patch.object(demokick, "_run_once", return_value=(lg_crash, guru, 0, 0, None, None)):
            res_crash = demokick.play_one(250551, crash_entry, "a500", "/rom.rom")
        self.assertTrue(res_crash.passed)
        self.assertEqual(res_crash.verdict, "works-short")
        self.assertIsNone(res_crash.crash)


class HandledSlowExecLineFTest(unittest.TestCase):
    def test_matches_only_aligned_slow_world_tail_linef(self):
        ev = {"event": "exception", "vec": 11, "pc": "bfffee", "frame": 1104}
        self.assertTrue(demokick_telemetry.is_handled_slow_exec_linef(ev, 0xC00276))
        self.assertFalse(demokick_telemetry.is_handled_slow_exec_linef(ev, 0x1FC000))
        self.assertFalse(demokick_telemetry.is_handled_slow_exec_linef(
            {"event": "exception", "vec": 4, "pc": "bfffee"}, 0xC00276))
        self.assertFalse(demokick_telemetry.is_handled_slow_exec_linef(
            {"event": "exception", "vec": 11, "pc": "bfffef"}, 0xC00276))
        self.assertFalse(demokick_telemetry.is_handled_slow_exec_linef(
            {"event": "exception", "vec": 11, "pc": "bffece"}, 0xC00276))
        self.assertFalse(demokick_telemetry.is_handled_slow_exec_linef(
            {"event": "exception", "vec": 11, "pc": "c00000"}, 0xC00276))
        self.assertFalse(demokick_telemetry.is_handled_slow_exec_linef(
            {"event": "exception", "vec": 11, "pc": None}, 0xC00276))
        self.assertTrue(demokick_telemetry.is_handled_slow_exec_linef(
            {"event": "exception", "vec": 11, "pc": "bffed4"}, 0xC00276))
        self.assertTrue(demokick_telemetry.is_handled_slow_exec_linef(
            {"event": "exception", "vec": 11, "pc": "bffffa"}, 0xC00276))


if __name__ == "__main__":
    unittest.main()
