"""Regression tests for silent system-copper and blank-screen verdict guards."""

import dataclasses
import unittest

from scenemeta.amiga import verdict
from .test_verdict import classify_verdict, log, shown


class SystemCopperFalsePositiveTest(unittest.TestCase):
    def test_small_silent_os_diffs_do_not_pass_as_works(self):
        # 202829 (Loading XX.X % on CLI) and 351529 (moving CLI cursor on KS 3.0).
        for pc in (0x4003492C, 0xF84900):
            lg = shown("c" * 30)
            lg.system_copper = 0x468
            for i, s in enumerate(lg.samples):
                s.cop1lc = 0x468
                s.pc = pc
                s.bpl_active = True
                s.diff_permille = 0.5 if i >= 3 else 15.0
            got = verdict.classify(lg, len(lg.samples))
            self.assertEqual(got.verdict, "no-activity")

        # Direct color-raster animation on system copper is exempt from small-diff filtering.
        lg_cr = log("c" * 14)
        lg_cr.system_copper = 0x420
        for s in lg_cr.samples:
            s.cop1lc = 0x420
            s.pc = 0xFE5854
            s.dmacon = 0x250
            s.color_raster = True
            s.diff_permille = 0.3
        self.assertEqual(classify_verdict(lg_cr), "works")

    def test_blinking_display_alert_on_system_copper_is_no_activity(self):
        # 62461: blinking DisplayAlert oscillating between 2 shots on KS 1.3 CLI.
        lg = shown("." * 2 + "c" * 34)
        lg.system_copper = 0x420
        for i, s in enumerate(lg.samples):
            s.cop1lc = 0x420
            s.pc = 0xFE582C
            s.bpl_active = True
            if i >= 2:
                s.shot = f"alert{i % 2}"
                s.diff_permille = 18.5
        got = verdict.classify(lg, len(lg.samples))
        self.assertEqual(got.verdict, "no-activity")
        self.assertLess(got.alive, verdict.WORKS_ALIVE)

    def test_clean_os_exit_and_sustained_os_text_in_apply_entry(self):
        # 140227: short OS demo that exits cleanly (park_ok=True) with ending="exit".
        lg_exit = shown("." + "c" * 5 + "." * 10)
        lg_exit.system_copper = 0x1980
        lg_exit.park_pc = 0x500
        lg_exit.park_ok = True
        for s in lg_exit.samples:
            s.cop1lc = 0x1980
            s.bpl_active = True
            s.diff_permille = 20.0
        v_exit = verdict.classify(lg_exit, len(lg_exit.samples))
        self.assertEqual(v_exit.verdict, "no-activity")
        got_exit = verdict.apply_entry(v_exit, lg_exit, {"ending": "exit"})
        self.assertEqual(got_exit.verdict, "works-short")

        # 362465 / 380591: sustained small-diff OS text demo across extended run.
        lg_txt = shown("c" * 50)
        lg_txt.system_copper = 0x1980
        for s in lg_txt.samples:
            s.cop1lc = 0x1980
            s.pc = 0xC07F58
            s.bpl_active = True
            s.diff_permille = 0.4
        v_txt = verdict.classify(lg_txt, len(lg_txt.samples))
        self.assertEqual(v_txt.verdict, "no-activity")
        got_txt = verdict.apply_entry(v_txt, lg_txt, {"ending": "loop"})
        self.assertEqual(got_txt.verdict, "works")

        # 238080 / 238320: short exit intro (end <= 30s) finishes in 2 alive transitions
        # across 3 distinct frames before parking cleanly (park_ok=True).
        lg_short = shown("cc" + "." * 14)
        lg_short.system_copper = 0x1980
        lg_short.park_pc = 0x500
        lg_short.park_ok = True
        for i, s in enumerate(lg_short.samples):
            s.cop1lc = 0x1980
            s.bpl_active = True
            s.shot = ("f1", "f2", "park")[min(i, 2)]
            s.diff_permille = 20.0
        v_short = verdict.classify(lg_short, len(lg_short.samples))
        self.assertEqual((v_short.verdict, v_short.alive), ("no-activity", 2))
        self.assertEqual(
            verdict.apply_entry(v_short, lg_short, {"ending": "exit", "end": 26.4}).verdict,
            "works-short")
        self.assertEqual(
            verdict.apply_entry(v_short, lg_short, {"ending": "exit", "end": 30.0}).verdict,
            "works-short")
        self.assertEqual(
            verdict.apply_entry(v_short, lg_short, {"ending": "exit", "end": 60.0}).verdict,
            "no-activity")
        # park_ok=False stays no-activity even with end <= 30.0 and alive == 2.
        lg_unparked = shown("cc" + "." * 14)
        lg_unparked.system_copper = 0x1980
        lg_unparked.park_pc = 0x500
        lg_unparked.park_ok = False
        for i, s in enumerate(lg_unparked.samples):
            s.cop1lc = 0x1980
            s.bpl_active = True
            s.shot = ("f1", "f2", "park")[min(i, 2)]
            s.diff_permille = 20.0
        v_unparked = verdict.classify(lg_unparked, len(lg_unparked.samples))
        self.assertEqual((v_unparked.verdict, v_unparked.alive), ("no-activity", 2))
        self.assertEqual(
            verdict.apply_entry(v_unparked, lg_unparked, {"ending": "exit", "end": 26.4}).verdict,
            "no-activity")
        # Missing or invalid end stays no-activity when alive < SHORT_ALIVE.
        for bad_entry in (
            {"ending": "exit"},
            {"ending": "exit", "end": True},
            {"ending": "exit", "end": -1.0},
            {"ending": "exit", "end": "26.4"},
        ):
            self.assertEqual(
                verdict.apply_entry(v_short, lg_short, bad_entry).verdict,
                "no-activity", bad_entry)
        # Fewer than 3 distinct shots stays no-activity (even with alive == 2).
        lg_two = shown("c" * 16)
        lg_two.system_copper = 0x1980
        lg_two.park_pc = 0x500
        lg_two.park_ok = True
        for i, s in enumerate(lg_two.samples):
            s.cop1lc = 0x1980
            s.bpl_active = True
            s.shot = ("f1", "f2")[i % 2]
            s.diff_permille = 20.0
        v_two = verdict.classify(lg_two, len(lg_two.samples))
        self.assertEqual((v_two.verdict, v_two.alive), ("no-activity", 2))
        self.assertEqual(
            verdict.apply_entry(v_two, lg_two, {"ending": "exit", "end": 26.4}).verdict,
            "no-activity")
        # alive < SHORT_OS_EXIT_MIN (2) stays no-activity even with end <= 30s.
        v_one = dataclasses.replace(v_short, alive=1)
        self.assertEqual(
            verdict.apply_entry(v_one, lg_short, {"ending": "exit", "end": 26.4}).verdict,
            "no-activity")

    def test_audio_kind_passes_when_audio_dma_active_outside_rom(self):
        def make_audio(pattern="a" * 16, pc=0xC08C2C, dmacon=0x20F):
            lg = log(pattern)
            lg.system_copper = 0x420
            for s in lg.samples:
                s.cop1lc = 0x420
                s.pc = pc
                s.dmacon = dmacon
                s.bplcon0 = 0x200
                s.bpl_active = False
                s.shot = "blue"
            return lg

        lg = make_audio()
        raw = verdict.classify(lg, len(lg.samples))
        self.assertEqual(raw.verdict, "no-activity")
        self.assertEqual(verdict.apply_entry(raw, lg, {"kind": "audio"}).verdict, "works-short")
        self.assertEqual(verdict.apply_entry(raw, lg, {}).verdict, "no-activity")

        # Reject if v.crash is set.
        raw_crash = dataclasses.replace(raw, crash="guru:vec4")
        self.assertEqual(verdict.apply_entry(raw_crash, lg, {"kind": "audio"}).verdict, "no-activity")

        # Respect park_pc / park_ok when the last sample stopped at park_pc.
        # Exact length == WORKS_ALIVE leaves only WORKS_ALIVE - 1 pre-park samples
        # so classify() stays "no-activity" (avoiding _sustained_prepark_audio).
        lg_park_ok = make_audio(pattern="a" * verdict.WORKS_ALIVE)
        lg_park_ok.park_pc, lg_park_ok.park_ok = 0x500, True
        lg_park_ok.samples[-1].pc = 0x500
        raw_park_ok = verdict.classify(lg_park_ok, len(lg_park_ok.samples))
        self.assertEqual(raw_park_ok.verdict, "no-activity")
        self.assertEqual(
            verdict.apply_entry(raw_park_ok, lg_park_ok, {"kind": "audio"}).verdict,
            "works-short")

        lg_park_bad = make_audio(pattern="a" * verdict.WORKS_ALIVE)
        lg_park_bad.park_pc, lg_park_bad.park_ok = 0x500, False
        lg_park_bad.samples[-1].pc = 0x500
        raw_park_bad = verdict.classify(lg_park_bad, len(lg_park_bad.samples))
        self.assertEqual(raw_park_bad.verdict, "no-activity")
        self.assertEqual(
            verdict.apply_entry(raw_park_bad, lg_park_bad, {"kind": "audio"}).verdict,
            "no-activity")

        # When park_pc is set but last.pc != park_pc, fall through to not in_rom(last.pc).
        lg_other_rom = make_audio(pattern="a" * verdict.WORKS_ALIVE)
        lg_other_rom.park_pc, lg_other_rom.park_ok = 0x500, True
        lg_other_rom.samples[-1].pc = 0xF85FB8
        raw_other_rom = verdict.classify(lg_other_rom, len(lg_other_rom.samples))
        self.assertEqual(raw_other_rom.verdict, "no-activity")
        self.assertEqual(
            verdict.apply_entry(raw_other_rom, lg_other_rom, {"kind": "audio"}).verdict,
            "no-activity")

        lg_other_ram = make_audio(pattern="a" * verdict.WORKS_ALIVE)
        lg_other_ram.park_pc, lg_other_ram.park_ok = 0x500, False
        lg_other_ram.samples[-1].pc = 0xC08C2C
        raw_other_ram = verdict.classify(lg_other_ram, len(lg_other_ram.samples))
        self.assertEqual(raw_other_ram.verdict, "no-activity")
        self.assertEqual(
            verdict.apply_entry(raw_other_ram, lg_other_ram, {"kind": "audio"}).verdict,
            "works-short")

        # Reject if PC stays in ROM, audio stops, run is shorter than WORKS_ALIVE,
        # or tail contains a box / silence / reset.
        lg_rom = make_audio(pc=0xF85FB8)
        raw_rom = verdict.classify(lg_rom, len(lg_rom.samples))
        self.assertEqual(raw_rom.verdict, "no-activity")
        self.assertEqual(verdict.apply_entry(raw_rom, lg_rom, {"kind": "audio"}).verdict, "no-activity")

        lg_silent = make_audio(pattern="." * 16, dmacon=0x200)
        raw_silent = verdict.classify(lg_silent, len(lg_silent.samples))
        self.assertEqual(raw_silent.verdict, "no-activity")
        self.assertEqual(verdict.apply_entry(raw_silent, lg_silent, {"kind": "audio"}).verdict, "no-activity")

        lg_short = make_audio(pattern="a" * (verdict.WORKS_ALIVE - 1))
        raw_short = verdict.classify(lg_short, len(lg_short.samples))
        self.assertEqual(raw_short.verdict, "no-activity")
        self.assertEqual(verdict.apply_entry(raw_short, lg_short, {"kind": "audio"}).verdict, "no-activity")

        lg_box = make_audio()
        lg_box.samples[-2].box = "guru"
        raw_box = verdict.classify(lg_box, len(lg_box.samples))
        self.assertEqual(raw_box.verdict, "crash")
        self.assertEqual(verdict.apply_entry(raw_box, lg_box, {"kind": "audio"}).verdict, "crash")
        self.assertEqual(verdict.apply_entry(raw, lg_box, {"kind": "audio"}).verdict, "no-activity")

        lg_tail_silent = make_audio()
        lg_tail_silent.samples[-2].dmacon = 0x200
        raw_tail_silent = verdict.classify(lg_tail_silent, len(lg_tail_silent.samples))
        self.assertEqual(raw_tail_silent.verdict, "no-activity")
        self.assertEqual(
            verdict.apply_entry(raw_tail_silent, lg_tail_silent, {"kind": "audio"}).verdict,
            "no-activity")

        lg_tail_reset = make_audio()
        lg_tail_reset.samples[-1].resets = 1
        raw_tail_reset = verdict.classify(lg_tail_reset, len(lg_tail_reset.samples))
        self.assertEqual(raw_tail_reset.verdict, "no-activity")
        self.assertEqual(
            verdict.apply_entry(raw_tail_reset, lg_tail_reset, {"kind": "audio"}).verdict,
            "no-activity")

    def test_looping_real_silent_os_animation_still_works(self):
        # >= WORKS_ALIVE distinct silent OS frames looping still counts as works.
        lg = shown("c" * 24)
        lg.system_copper = 0x420
        for i, s in enumerate(lg.samples):
            s.cop1lc = 0x420
            s.pc = 0xFE582C
            s.bpl_active = True
            s.shot = f"frame{i % 10}"
            s.diff_permille = 25.0
        got = verdict.classify(lg, len(lg.samples))
        self.assertEqual((got.verdict, got.ended_frame), ("works", None))

    def test_blank_custom_copper_frame_before_cli_exit_is_not_works_short(self):
        # 2507 (a500_2mb_chip): 1 blank custom-copper frame (BPLEN=0, bpl_active=False)
        # before returning to KS 1.3 CLI with returncode 20.
        lg = shown("." * 14)
        lg.system_copper = 0x2E40
        for s in lg.samples:
            s.cop1lc = 0x2E40
            s.pc = 0xFE5854
        lg.samples[2].pc = 0x1EBE0
        lg.samples[2].cop1lc = 0x37C88
        lg.samples[2].dmacon = 0x2F1
        lg.samples[2].bpl_active = False
        lg.samples[2].shot = "blank"
        for s in lg.samples[3:]:
            s.shot = "cli_err"
        self.assertEqual(classify_verdict(lg), "no-activity")

    def test_blank_rom_audio_on_system_copper_is_no_activity(self):
        # 262502 (a500_ks12): dmacon=0x3ff, bplcon0=0x200, bpl_active=False,
        # static blue screen on system copper (even when IRQ PC hits slow RAM).
        lg = log("." + "a" * 35)
        lg.system_copper = 0x420
        for i, s in enumerate(lg.samples):
            s.cop1lc = 0x420
            s.pc = 0xC0B6B2 if i % 3 == 1 else 0xFE5F02
            s.bpl_active = False
            s.bplcon0 = 0x200
            if i >= 1:
                s.dmacon = 0x3FF
                s.shot = "blue"
        got = verdict.classify(lg, len(lg.samples))
        self.assertEqual((got.verdict, got.alive), ("no-activity", 0))

        # With active bitplanes (262502 on a500_ks12_512k), still works.
        for i, s in enumerate(lg.samples[1:], 1):
            s.bpl_active = True
            s.bplcon0 = 0x1000
            s.shot = f"f{i}"
        self.assertEqual(classify_verdict(lg), "works")

        # Custom copper audio-only with blank screen still works.
        lg_cc = log("." + "a" * 12)
        lg_cc.system_copper = 0x420
        for s in lg_cc.samples[1:]:
            s.cop1lc = 0x30000
            s.pc = 0xFE5F02
            s.dmacon = 0x3FF
            s.bplcon0 = 0x200
            s.bpl_active = False
            s.shot = "black"
        self.assertEqual(classify_verdict(lg_cc), "works")

    def test_dropped_blank_system_audio_does_not_promote_short_os_run(self):
        # Silent OS transitions plus dropped blank system audio must stay no-activity.
        lg = shown(".ccc" + "a" * 3 + "." * 10)
        lg.system_copper = 0x420
        for s in lg.samples:
            s.cop1lc, s.pc = 0x420, 0xFE5F02
        for s in lg.samples[4:7]:
            s.dmacon, s.bplcon0, s.bpl_active, s.shot = 0x3FF, 0x200, False, "blue"
        self.assertEqual(classify_verdict(lg), "no-activity")

        # Clean Demokick park with only dropped blank system audio stays no-activity.
        lg_park = shown(".cc" + "a" * 2 + "." * 10)
        lg_park.system_copper = frozenset((0xF00, 0xA9E8))
        lg_park.park_pc, lg_park.park_ok = 0x500, True
        for s in lg_park.samples:
            s.cop1lc = 0xA9E8
        for s in lg_park.samples[3:5]:
            s.dmacon, s.bplcon0, s.bpl_active, s.shot = 0x3FF, 0x200, False, "blue"
        for s in lg_park.samples[5:]:
            s.pc = 0x500
        self.assertEqual(classify_verdict(lg_park), "no-activity")

        # Sustained blank system-copper audio (>= WORKS_ALIVE) before a clean park
        # is an intentional audio-only executable music demo (136068 Do It - You Do It!).
        lg_mus = shown("." + "a" * 10 + "." * 3)
        lg_mus.system_copper = frozenset((0xF00, 0xA9E8))
        lg_mus.park_pc, lg_mus.park_ok = 0x500, True
        for s in lg_mus.samples:
            s.cop1lc = 0xA9E8
        for s in lg_mus.samples[1:11]:
            s.dmacon, s.bplcon0, s.bpl_active, s.shot = 0x3CF, 0x200, False, "blue"
        for s in lg_mus.samples[11:]:
            s.pc = 0x500
        self.assertEqual(classify_verdict(lg_mus), "works-short")

    def test_has_os_precalc_progress_distinguishes_ram_loader_from_rom_cursor(self):
        ram_loader = shown("c" * 12).samples
        for s in ram_loader:
            s.pc = 0x400352AA
            s.diff_permille = 0.4
        self.assertTrue(verdict.has_os_precalc_progress(ram_loader))

        rom_cursor = shown("c" * 12).samples
        for s in rom_cursor:
            s.pc = 0xF84900
            s.diff_permille = 0.2
        self.assertFalse(verdict.has_os_precalc_progress(rom_cursor))

        ram_blinking_cursor = shown("c" * 12).samples
        for i, s in enumerate(ram_blinking_cursor):
            s.pc = 0x400352AA
            s.shot = f"blink{i % 2}"
            s.diff_permille = 0.2
        self.assertFalse(verdict.has_os_precalc_progress(ram_blinking_cursor))


if __name__ == "__main__":
    unittest.main()
