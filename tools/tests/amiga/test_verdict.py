import pathlib
import unittest

from scenemeta.amiga import alertshot

from scenemeta.amiga.emulator import NO_ALERT, RunLog, Sample
from scenemeta.amiga import verdict
from .test_alertshot import black, make_rgb

AUDIO = 0x20F    # master + all audio channels
SILENT = 0x200
PLANES = 0x5200  # 5 bitplanes


def samples(spec, alert=None):
    """spec: one char per sample: 'a' audio, 'c' screen change, '.' static,
    'g' a blinking Guru box (silent, the screen flips between two images),
    't' the static "task held" requester."""
    out = []
    for i, c in enumerate(spec):
        shot = {"c": f"s{i}", "g": f"guru{i % 2}"}.get(c, "same")
        out.append(Sample(frame=(i + 1) * 250, pc=0x1000,
                          dmacon=AUDIO if c == "a" else SILENT,
                          bplcon0=PLANES, resets=0, df0="d.adf",
                          shot=shot, alert=alert,
                          box={"g": "guru", "t": "task-held"}.get(c, "")))
    return out


def log(spec, events=(), rc=0, alert=None):
    return RunLog(samples(spec, alert), list(events), rc, False, "")


def shown(spec):
    """A log with bitplane DMA on throughout: a changed screen counts."""
    lg = log(spec)
    for s in lg.samples:
        s.dmacon |= 0x100
    return lg


def raised(spec, alert, at):
    """A log whose LastAlert is ``alert`` from sample ``at`` on."""
    lg = log(spec, alert=NO_ALERT)
    for s in lg.samples[at:]:
        s.alert = alert
    return lg


def classify_verdict(lg):
    return verdict.classify(lg, len(lg.samples)).verdict


class ClassifyTest(unittest.TestCase):
    def test_resets_at_boot_then_running_works(self):
        # Cubic Dream resets the machine twice while it boots, then plays.
        lg = log("..aaaaaaaaaaaa")
        for s in lg.samples[1:]:
            s.resets = 2
        self.assertEqual(classify_verdict(lg), "works")

    def test_reboot_loop_is_crash(self):
        lg = log("cccccccccccccc")
        for i, s in enumerate(lg.samples):
            s.resets = i
        v = verdict.classify(lg, 14)
        self.assertEqual((v.verdict, v.crash), ("crash", "reboot"))

    def test_demo_that_restarts_itself_after_playing_works(self):
        # Podtekst resets the machine at its end and plays again.
        lg = log("a" * 30)
        for i, s in enumerate(lg.samples):
            s.resets = 2 * (i // 12)
        v = verdict.classify(lg, 30)
        self.assertEqual((v.verdict, v.crash), ("works", None))

    def test_short_lived_boots_that_keep_resetting_are_a_reboot(self):
        lg = log("a" * 30)
        for i, s in enumerate(lg.samples):
            s.resets = 2 * (i // 5)
        v = verdict.classify(lg, 30)
        self.assertEqual(v.crash, "reboot")

    def test_guru_then_restart_is_the_alert_not_a_reboot(self):
        # Two Stages: a Guru Meditation, then a click on it (or the dead-end
        # alert's own reboot) restarts the machine and the intro plays again.
        # The crash is the Guru; the replay after it must not hide it.
        lg = log("..aaaaaaaa")
        for s in lg.samples[:2]:
            s.alert = 0x4
        for s in lg.samples[2:]:
            s.resets = 2
        v = verdict.classify(lg, 10)
        self.assertEqual((v.verdict, v.crash, v.crash_frame),
                         ("crash", "alert:00000004", 250))

    def test_alert_shown_after_the_reset_is_the_crash(self):
        # KS3.0: the dead-end alert resets first; the first sample to see
        # LastAlert is already the new boot, which plays the intro again
        # (RAF Party Intro on the A1200).
        lg = raised("aaaaaaaaaa.aaaaaaaa", 0x80000003, 10)
        for s in lg.samples[10:]:
            s.resets = 2
        v = verdict.classify(lg, 19)
        self.assertEqual((v.crash, v.crash_frame), ("alert:80000003", 2750))

    def test_guru_shown_after_the_restart_then_replay(self):
        # Walec on KS3.0: the alert only shows once the machine restarted,
        # then the hard drive's startup-sequence runs the intro again.
        lg = log("aaaaaaaaa" + "." + "aaaa")
        lg.samples[9].alert = 0x81000005
        for s in lg.samples[9:]:
            s.resets = 2
        v = verdict.classify(lg, 14)
        self.assertEqual((v.verdict, v.crash, v.crash_frame),
                         ("works-then-crash", "alert:81000005", 2500))

    def test_alive_counts_before_the_crash_only(self):
        # The replay after a restart must not make a crashed run look lively
        # (the sweep ranks crashed machines by it).
        lg = log("..aaaaaaaa")
        for s in lg.samples[:2]:
            s.alert = 0x4
        for s in lg.samples[2:]:
            s.resets = 2
        self.assertEqual(verdict.classify(lg, 10).alive, 0)

    def test_audio_demo_works(self):
        v = verdict.classify(log("..aaaaaaaaaaaa"), 14)
        self.assertEqual(v.verdict, "works")

    def test_static_cli_is_no_activity(self):
        v = verdict.classify(log("cc............"), 14)
        self.assertEqual(v.verdict, "no-activity")

    def test_halt_before_alive_is_crash(self):
        ev = [{"event": "halt", "frame": 600}]
        v = verdict.classify(log("aa", ev, rc=2), 14)
        self.assertEqual((v.verdict, v.crash), ("crash", "halt"))

    def test_late_crash_after_running(self):
        ev = [{"event": "halt", "frame": 3000}]
        v = verdict.classify(log("aaaaaaaaaaaa", ev, rc=2), 20)
        self.assertEqual(v.verdict, "works-then-crash")

    def test_software_failure_is_crash(self):
        v = verdict.classify(raised("cccc..", 0x00000004, 4), 6)
        self.assertEqual(v.crash, "alert:00000004")

    def test_deadend_alert_is_crash(self):
        v = verdict.classify(raised("cccc..", 0x8100000C, 4), 6)
        self.assertEqual(v.crash, "alert:8100000c")

    def test_alert_raised_on_the_last_sample_is_crash(self):
        v = verdict.classify(raised("cccc.", 0x00000004, 4), 5)
        self.assertEqual((v.crash, v.crash_frame), ("alert:00000004", 1250))

    def test_blinking_guru_without_last_alert_is_crash(self):
        # Incal Breakdown on KS1.3: the "Software Failure" box blinks, which
        # looks like a changing screen, and LastAlert stays -1.
        v = verdict.classify(log("a" * 10 + "gggggggg", alert=NO_ALERT), 18)
        self.assertEqual((v.verdict, v.crash, v.crash_frame),
                         ("works-then-crash", "guru", 2750))
        self.assertEqual(v.alive, 10)

    def test_blinking_guru_never_counts_as_alive(self):
        v = verdict.classify(log("aaa" + "g" * 20, alert=NO_ALERT), 23)
        self.assertEqual((v.verdict, v.alive), ("crash", 3))

    def test_alert_box_the_demo_plays_on_after_is_not_a_crash(self):
        # A demo's own "press left button for 1MB" prompt.
        v = verdict.classify(log("gggaaaaaaaaaa", alert=NO_ALERT), 13)
        self.assertEqual((v.verdict, v.crash), ("works", None))

    def test_task_held_requester_is_a_crash(self):
        # KS1.x: Intuition's requester for a crashed task; LastAlert stays -1.
        v = verdict.classify(log("aaaaaaaa" + "t" * 6, alert=NO_ALERT), 14)
        self.assertEqual((v.verdict, v.crash, v.crash_frame),
                         ("works-then-crash", "task-held", 2250))
        v = verdict.classify(log("t" * 8, alert=NO_ALERT), 8)
        self.assertEqual((v.verdict, v.crash), ("crash", "task-held"))

    def test_task_held_requester_never_counts_as_alive(self):
        v = verdict.classify(log("aaa" + "t" * 8, alert=NO_ALERT), 11)
        self.assertEqual(v.alive, 3)

    def test_stale_alert_while_playing_is_ignored(self):
        # Exile: a value that decodes sits in LastAlert from early on while
        # the demo plays to the end of the run. The run ending does not
        # make it a crash.
        v = verdict.classify(raised("..aaaaaaaaaa", 0x0C400002, 2), 12)
        self.assertEqual((v.verdict, v.crash), ("works", None))

    def test_data_in_last_alert_on_the_last_sample_is_ignored(self):
        # BBS-Fax Trackmo keeps changing data at ExecBase+$202; one value
        # lands on the last sample while the music plays.
        v = verdict.classify(raised("aaaaaaaaaa", 0x22841368, 9), 10)
        self.assertEqual((v.verdict, v.crash), ("works", None))

    def test_garbage_alert_on_running_demo_is_ignored(self):
        v = verdict.classify(log("a" * 12, alert=0xE6001300), 12)
        self.assertEqual((v.verdict, v.crash), ("works", None))

    def test_ended_demo(self):
        v = verdict.classify(log("aaaaaaaaaa" + "." * 10), 20)
        self.assertEqual((v.verdict, v.ended_frame), ("works", 2500))

    def test_copper_driven_demo_with_bplcon0_zero_at_the_snapshot_works(self):
        # The snapshot is taken before the copper loads bplcon0: a demo
        # that sets it from the copper list reads 0 there for its whole run.
        lg = log("c" * 14)
        for s in lg.samples:
            s.bplcon0, s.dmacon = 0, 0x3F0
        self.assertEqual(classify_verdict(lg), "works")

    def test_changing_screen_without_bitplane_dma_is_no_activity(self):
        lg = log("c" * 14)
        for s in lg.samples:
            s.dmacon = 0x200
        self.assertEqual(classify_verdict(lg), "no-activity")

    def test_static_screen_with_bitplane_dma_is_no_activity(self):
        lg = log("." * 14)
        for s in lg.samples:
            s.dmacon = 0x3F0
        self.assertEqual(classify_verdict(lg), "no-activity")

    def test_short_tune_that_ends_at_a_prompt_is_works_short(self):
        v = verdict.classify(log("aaaa" + "." * 10), 14)
        self.assertEqual((v.verdict, v.alive, v.ended_frame),
                         ("works-short", 4, 1000))
        self.assertFalse(v.works)

    def test_a_tune_among_screen_changes_is_works_short(self):
        # Bash 2 Party Intro: one sample with sound, text scrolling in the
        # others.
        v = verdict.classify(shown(".cacccc" + "." * 10), 17)
        self.assertEqual((v.verdict, v.alive), ("works-short", 7))

    def test_a_silent_screen_that_changed_and_stopped_is_not_works_short(self):
        # Kickstart's own screen changes too: the Workbench opening
        # (Harlequin Demo), a program printing why it cannot run (Neon
        # Memories), a requester for a volume (Impact).
        v = verdict.classify(shown(".ccc" + "." * 10), 14)
        self.assertEqual((v.verdict, v.alive), ("no-activity", 4))

    def test_a_flicker_before_a_prompt_is_not_works_short(self):
        v = verdict.classify(log("c" + "." * 13), 14)
        self.assertEqual(v.verdict, "no-activity")

    def test_late_starting_run_still_alive_at_tail_is_works_short(self):
        v = verdict.classify(log("." * 8 + "aaaa"), 12)
        self.assertEqual(v.verdict, "works-short")

    def test_silent_os_screen_still_going_at_tail_is_no_activity(self):
        lg = shown("." * 8 + "cccc")
        lg.system_copper = 0x420
        for s in lg.samples:
            s.cop1lc = 0x420
        self.assertEqual(classify_verdict(lg), "no-activity")

    def test_empty_samples_with_halt_or_exception_event_is_crash(self):
        lg = RunLog([], [{"event": "halt", "frame": 120}], 2, False, "")
        v = verdict.classify(lg, 10)
        self.assertEqual((v.verdict, v.crash, v.crash_frame), ("crash", "halt", 120))
        lg2 = RunLog([], [{"event": "exception", "vec": 4, "pc": "1000", "frame": 50}], 2, False, "")
        v2 = verdict.classify(lg2, 10)
        self.assertEqual((v2.verdict, v2.crash, v2.crash_frame), ("crash", "exc:vec4@1000", 50))
        lg3 = RunLog([], [], 2, False, "")
        self.assertEqual(verdict.classify(lg3, 10).verdict, "error")

    def test_crash_signal_picks_chronologically_earliest_crash(self):
        # Sample alert at frame 750 precedes halt event at frame 3000.
        lg = raised("aaa..", 0x80000004, 2)
        lg.events.append({"event": "halt", "frame": 3000})
        self.assertEqual(verdict.crash_signal(lg), ("alert:80000004", 750))

    def test_reboot_loop_after_valid_restart_is_still_detected(self):
        # First boot plays 10 samples and validly restarts at i=10 (resets=2),
        # then crashes into a reboot loop at i=13 (resets=3 -> 4).
        lg = log("a" * 10 + "aaa" + "." * 5)
        for i, s in enumerate(lg.samples):
            if i >= 15:
                s.resets = 4
            elif i >= 13:
                s.resets = 3
            elif i >= 10:
                s.resets = 2
        v = verdict.classify(lg, len(lg.samples))
        self.assertEqual((v.verdict, v.crash), ("works-then-crash", "reboot"))

    def test_short_run_that_crashed_is_crash(self):
        v = verdict.classify(raised("aaaa" + "." * 10, 0x8000000B, 5), 14)
        self.assertEqual(v.verdict, "crash")

    def test_midframe_bpl_active_counts_even_with_vblank_bplen_off(self):
        # AMOS Pro / copper-gated BPLEN turns BPLEN off during VBLANK (dmacon=0x280),
        # but bpl_active latches active-scanline bitplane DMA.
        lg = log("c" * 14)
        for s in lg.samples:
            s.dmacon = 0x280
            s.bpl_active = True
        self.assertEqual(classify_verdict(lg), "works")

    def test_copper_only_changing_screen_with_custom_copper_works(self):
        # Copper-only COLOR00 raster intro (BPLEN=0, COPEN=1, custom cop1lc, RAM PC).
        lg = log("c" * 14)
        lg.system_copper = 0x420
        for s in lg.samples:
            s.dmacon = 0x280
            s.cop1lc = 0x30000
        self.assertEqual(classify_verdict(lg), "works")

    def test_silent_short_custom_copper_intro_is_works_short(self):
        lg = shown(".cccc" + "." * 10)
        lg.system_copper = 0x420
        for s in lg.samples[1:5]:
            s.cop1lc = 0x30000
            s.dmacon = 0x3F0
        self.assertEqual(classify_verdict(lg), "works-short")

    def test_silent_short_cli_screen_stays_no_activity(self):
        # Kickstart's own copper list (or PC idling in ROM) is never works-short.
        lg = shown(".cccc" + "." * 10)
        lg.system_copper = 0x420
        for s in lg.samples:
            s.cop1lc = 0x420
            s.pc = 0xF80100
        self.assertEqual(classify_verdict(lg), "no-activity")

    def test_ultrashort_custom_copper_that_exits_to_rom_is_works_short(self):
        lg = shown(".cc" + "." * 10)
        lg.system_copper = 0x420
        for s in lg.samples[:3]:
            s.cop1lc = 0x30000
            s.dmacon = 0x3F0
        for s in lg.samples[3:]:
            s.cop1lc = 0x420
            s.pc = 0xF80100
        self.assertEqual(classify_verdict(lg), "works-short")

    def test_sustained_static_custom_copper_is_works_short(self):
        lg = shown("c" + "." * 12)
        lg.system_copper = 0x420
        lg.samples[0].cop1lc = 0x420
        for s in lg.samples[1:]:
            s.cop1lc = 0x30000
            s.dmacon = 0x3F0
            s.pc = 0xFE5918  # WaitTOF() in ROM while custom copperlist is active
        self.assertEqual(classify_verdict(lg), "works-short")
        # OS requester / CLI keeps cop1lc == system_copper -> NOT works-short.
        for s in lg.samples[1:]:
            s.cop1lc = 0x420
        self.assertEqual(classify_verdict(lg), "no-activity")

    def test_presample_static_custom_copper_requires_nonblank_last_shot(self):
        # Fast HD boot (Demokick): static custom-copper intro settles before
        # frame 250, so every sample shares one shot hash.
        lg = shown("." * 12)
        lg.system_copper = frozenset((0xF00, 0xA9E8))
        lg.fast_boot = True
        for s in lg.samples:
            s.cop1lc = 0x14D80
            s.dmacon = 0x3D0
            s.pc = 0x14D8E
        # Blank black or blank white static screen must stay no-activity.
        lg.last_shot = black(320, 200)
        self.assertEqual(classify_verdict(lg), "no-activity")
        lg.last_shot = make_rgb(320, 200, lambda y: b"\xff\xff\xff" * 320)
        self.assertEqual(classify_verdict(lg), "no-activity")
        # Non-blank static custom-copper display on fast HD boot is works-short.
        lg.last_shot = make_rgb(
            320, 200,
            lambda y: (b"\xff\xff\xff" * 160 + b"\x00\x00\x00" * 160) if 40 <= y < 120 else b"\x00\x00\x00" * 320)
        self.assertEqual(classify_verdict(lg), "works-short")
        # Floppy / non-fast-boot single-hash screen (e.g. 5327 copyright card,
        # 378144 Fizzleboot) stays no-activity.
        lg.fast_boot = False
        self.assertEqual(classify_verdict(lg), "no-activity")
        # OS copper with non-blank screen is still rejected even on fast_boot.
        lg.fast_boot = True
        for s in lg.samples:
            s.cop1lc = 0xA9E8
        self.assertEqual(classify_verdict(lg), "no-activity")

    def test_clean_parked_short_intros_and_negative_counterexamples(self):
        # Completed custom-copper intro that parked cleanly at Demokick $500
        # after showing its screen on sample 0 (before frame 250).
        lg = shown("." * 14)
        lg.system_copper = frozenset((0xF00, 0xA9E8))
        lg.park_pc = 0x500
        lg.park_ok = True
        lg.samples[0].cop1lc = 0x14DA8
        lg.samples[0].dmacon = 0x3D0
        lg.samples[0].shot = "intro0"
        for s in lg.samples[1:]:
            s.cop1lc = 0xF00
            s.pc = 0x500
            s.shot = "parked"
        self.assertEqual(classify_verdict(lg), "works-short")

        # Non-zero exit / failed park (park_ok=False) is rejected.
        lg.park_ok = False
        self.assertEqual(classify_verdict(lg), "no-activity")

        # Parked without restoring system copper (248093 LCS / 250792
        # AutoRequest) is rejected even if last_shot is non-blank — both for
        # clean parks (park_ok=True) and failed parks (park_ok=False).
        lg.last_shot = make_rgb(
            320, 200,
            lambda y: (b"\xff\xff\xff" * 160 + b"\x00\x00\x00" * 160) if 40 <= y < 120 else b"\x00\x00\x00" * 320)
        for s in lg.samples[1:]:
            s.cop1lc = 0x65886
        for ok in (True, False):
            lg.park_ok = ok
            self.assertEqual(classify_verdict(lg), "no-activity")

        # Completed short audio intro (246821 Hexagone) that played 2 audio
        # samples and parked cleanly at $500 with system copper restored.
        lg_aud = log("aa" + "." * 12)
        lg_aud.system_copper = frozenset((0xF00, 0xA9E8))
        lg_aud.park_pc = 0x500
        lg_aud.park_ok = True
        for s in lg_aud.samples:
            s.cop1lc = 0xA9E8
        for s in lg_aud.samples[2:]:
            s.pc = 0x500
        self.assertEqual(classify_verdict(lg_aud), "works-short")

        # Silent OS-only console park (336656 BYO40K / 151544) stays no-activity
        # even with 6-7 changing console samples and clean park_ok.
        lg_os = shown(".cccccc" + "." * 10)
        lg_os.system_copper = frozenset((0xF00, 0xA9E8))
        lg_os.park_pc = 0x500
        lg_os.park_ok = True
        for s in lg_os.samples:
            s.cop1lc = 0xA9E8
        for s in lg_os.samples[7:]:
            s.pc = 0x500
        self.assertEqual(classify_verdict(lg_os), "no-activity")

    def test_isolated_cli_echo_blips_under_key_nudge_are_ignored(self):
        # Under key_every=500, each echoed key at the 1> CLI prompt changes
        # every other sample while cop1lc == system_copper (even when SetPatch
        # relocates Exec's idle loop into Z3 Fast RAM at 0x400352aa).
        for idle_pc in (0xF848E0, 0x400352AA):
            lg = shown("." * 24)
            lg.system_copper = 0x420
            for i, s in enumerate(lg.samples):
                s.shot = f"cli{i // 2}"
                s.cop1lc = 0x420
                s.pc = idle_pc
            v = verdict.classify(lg, len(lg.samples))
            self.assertEqual((v.verdict, v.alive), ("no-activity", 0))
        # Consecutive OS animation (not isolated echoes) still counts as alive.
        lg2 = shown("c" * 12)
        lg2.system_copper = 0x420
        for s in lg2.samples:
            s.cop1lc = 0x420
            s.pc = 0xF848E0
        self.assertEqual(classify_verdict(lg2), "works")

    def test_swaps(self):
        ev = [{"event": "swap-poll", "frame": 4727},
              {"event": "autoswap", "frame": 4727, "disk": 2},
              {"event": "autoswap-click", "frame": 4987},
              {"event": "swap-idle", "frame": 9000},
              {"event": "autoswap", "frame": 9000, "disk": 3}]
        self.assertEqual(verdict.swaps(RunLog([], ev, 0, False, "")),
                         [(4727, 2, "poll+click"), (9000, 3, "idle")])


class SwapsTest(unittest.TestCase):
    def test_the_right_click_that_follows_the_left_one(self):
        ev = [{"event": "swap-poll", "frame": 4000},
              {"event": "autoswap", "frame": 4000, "disk": 2},
              {"event": "autoswap-click", "frame": 4260},
              {"event": "autoswap-click-right", "frame": 4510}]
        self.assertEqual(verdict.swaps(RunLog([], ev, 0, False, "")),
                         [(4000, 2, "poll+click+rclick")])

    def test_rolled_back_insert_is_dropped(self):
        ev = [{"event": "swap-reread", "frame": 100},
              {"event": "autoswap", "frame": 100, "disk": 2},
              {"event": "autoswap-rollback", "frame": 1200},
              {"event": "swap-reread", "frame": 5000},
              {"event": "autoswap", "frame": 5000, "disk": 2}]
        self.assertEqual(verdict.swaps(RunLog([], ev, 0, False, "")),
                         [(5000, 2, "reread")])

    def test_swap_the_demo_crashed_on_is_not_played(self):
        # Predators' Megademo loops on disk 1; disk 2 forced in at a poll
        # halts it two samples later.
        lg = log("a" * 20, [{"event": "halt", "frame": 4000}], rc=2)
        sw = [(3500, 2, "poll+click")]
        v = verdict.classify(lg, 20)
        self.assertEqual(verdict.played_swaps(lg, sw, v), [])

    def test_swap_played_before_the_end_crash_counts(self):
        # RAF's Megademo plays disk 2, then reboots at its end.
        lg = log("a" * 20, [{"event": "halt", "frame": 4750}], rc=2)
        for sm in lg.samples:
            sm.last_dma = 1200 if sm.frame > 1200 else -1
        sw = [(1000, 2, "poll")]
        v = verdict.classify(lg, 20)
        self.assertEqual(verdict.played_swaps(lg, sw, v), sw)

    def test_swap_nobody_read_is_not_played(self):
        # Guignols Dance 2: disk 1 loads everything by frame 5261, the
        # detector then inserts disk 3 into a demo that never reads it.
        lg = log("a" * 20)
        for sm in lg.samples:
            sm.last_dma = 5261
        sw = [(6768, 3, "idle")]
        v = verdict.classify(lg, 20)
        self.assertEqual(verdict.played_swaps(lg, sw, v), [])
        self.assertEqual(verdict.disks_reached(lg, [], 1, 3), 1)

    def test_swap_read_after_the_insert_is_played(self):
        lg = log("a" * 40)
        for sm in lg.samples:
            sm.last_dma = 7000 if sm.frame > 7000 else 5261
        sw = [(6768, 3, "idle")]
        v = verdict.classify(lg, 40)
        self.assertEqual(verdict.played_swaps(lg, sw, v), sw)

    def test_disks_reached_counts_read_drives(self):
        lg = RunLog([], [], 0, False, "", max_cyl=[40, 30, 2, -1])
        self.assertEqual(verdict.disks_reached(lg, [], 3, 3), 2)



class ScheduledSwapAcceptedTest(unittest.TestCase):
    def swapped(self, last_dma_at, df0="2-b.adf"):
        lg = log("." * 60, [{"event": "scheduled-swap", "frame": 3001,
                             "inserted": "/tmp/x/df/2-b.adf", "disk": 2}])
        for s in lg.samples:
            s.df0 = "d.adf" if s.frame <= 3001 else df0
            s.last_dma = 2700 if s.frame < last_dma_at else last_dma_at
        return verdict.swaps(lg)

    def test_read_long_after_the_insert(self):
        # The demo plays 9000 frames before it reads the disk it asked for.
        self.assertEqual(self.swapped(12236), [(3001, 2, "scheduled")])

    def test_no_read_with_the_disk_in(self):
        self.assertEqual(self.swapped(2700), [])

    def test_disk_taken_out_again(self):
        self.assertEqual(self.swapped(4500, df0="d.adf"), [])


if __name__ == "__main__":
    unittest.main()


class GuruScreenshotRegressionTest(unittest.TestCase):
    def test_copy_party_post_reset_guru_cannot_pass_as_a_short_intro(self):
        image = (pathlib.Path(__file__).parent / "data" / "guru_wide_grey.png").read_bytes()
        guru = alertshot.box(image)
        lg = log("..aaa" + "." * 13)
        # Copy Party's captured KS1.3 trace: LastAlert is already present
        # before the reset, then its blinking Guru was counted as activity.
        for i, s in enumerate(lg.samples):
            s.alert = 0xB if i >= 3 else NO_ALERT
            if i >= 5:
                s.resets = 1
                s.dmacon = 0x3D0 if i % 3 else 0x23D0
                s.shot = f"guru{i % 2}"
                s.box = guru
        got = verdict.classify(lg, len(lg.samples))
        self.assertEqual((got.verdict, got.crash, got.crash_frame),
                         ("crash", "guru", 1500))

    def test_guru_over_shell_with_no_last_alert_never_passes(self):
        image = (pathlib.Path(__file__).parent / "data" / "guru_over_cli.png").read_bytes()
        guru = alertshot.box(image)
        lg = shown("c" * 24)
        for s in lg.samples:
            s.alert = NO_ALERT
            s.box = guru
        got = verdict.classify(lg, len(lg.samples))
        self.assertEqual((got.verdict, got.alive, got.crash), ("crash", 0, "guru"))


    def test_recognized_blink_cannot_make_last_alert_look_survived(self):
        image = (pathlib.Path(__file__).parent / "data" / "guru_over_cli.png").read_bytes()
        guru = alertshot.box(image)
        lg = shown("." * 2 + "c" * 22)
        for i, s in enumerate(lg.samples):
            s.alert = NO_ALERT if i < 2 else 0x0B03800C
            if i >= 2:
                s.box = guru
        got = verdict.classify(lg, len(lg.samples))
        self.assertEqual((got.verdict, got.crash, got.crash_frame, got.alive),
                         ("crash", "alert:0b03800c", 750, 0))

    def test_rom_vectored_cpu_exception_flags_crash_despite_audio_irq(self):
        # User-mode vec3/vec4 on KS 1.3 suspends the task behind a custom
        # copper list (no LastAlert, no visible requester) while Level-3/CIA
        # music IRQ keeps audio DMA on. The dbgproto exception event must still
        # classify the run as crash / works-then-crash.
        lg = log("a" * 34)
        lg.events.append({
            "event": "exception", "vec": 4, "pc": "c07898",
            "vecpc": "fc0f50", "sv": 0, "frame": 669,
        })
        got = verdict.classify(lg, len(lg.samples))
        self.assertEqual((got.verdict, got.crash, got.crash_frame, got.alive),
                         ("crash", "exc:vec4@c07898", 669, 2))

        # Late exception after >= WORKS_ALIVE samples is works-then-crash.
        lg_late = log("a" * 34)
        lg_late.events.append({
            "event": "exception", "vec": 3, "pc": "c3b05c",
            "vecpc": "fc0f40", "sv": 0, "frame": 3000,
        })
        got_late = verdict.classify(lg_late, len(lg_late.samples))
        self.assertEqual((got_late.verdict, got_late.crash, got_late.crash_frame),
                         ("works-then-crash", "exc:vec3@c3b05c", 3000))

    def test_stale_alert_reappearing_in_same_boot_is_deduplicated(self):
        # Stale LastAlert at sample 0 (survived), cleared/unreadable at sample 1,
        # reappearing at quiet tail within the same boot must not trigger crash.
        lg = log("aaaaaaaa..")
        lg.samples[0].alert = 0x0100000F
        lg.samples[1].alert = None
        lg.samples[-1].alert = 0x0100000F
        got = verdict.classify(lg, len(lg.samples))
        self.assertEqual((got.verdict, got.crash), ("works", None))

        # The same alert value reappearing in a later boot (resets incremented)
        # after being cleared IS a fresh onset.
        lg2 = log("aaaaaaaa..")
        lg2.samples[0].alert = 0x0100000F
        lg2.samples[1].alert = NO_ALERT
        lg2.samples[-2].resets = 1
        lg2.samples[-2].alert = NO_ALERT
        lg2.samples[-1].resets = 1
        lg2.samples[-1].alert = 0x0100000F
        got2 = verdict.classify(lg2, len(lg2.samples))
        self.assertEqual((got2.verdict, got2.crash), ("works-then-crash", "alert:0100000f"))

    def test_timeout_vs_emulator_exit_classification(self):
        # Short timed-out run -> crash="timeout"
        lg_to = log("aa", rc=-9)
        lg_to.timed_out = True
        got_to = verdict.classify(lg_to, 10)
        self.assertEqual((got_to.verdict, got_to.crash, got_to.crash_frame),
                         ("crash", "timeout", lg_to.samples[-1].frame))

        # Non-zero exit without timeout -> crash="emulator-exit:N"
        lg_ex = log("aa", rc=139)
        got_ex = verdict.classify(lg_ex, 10)
        self.assertEqual((got_ex.verdict, got_ex.crash, got_ex.crash_frame),
                         ("crash", "emulator-exit:139", lg_ex.samples[-1].frame))

        # Timed out AFTER collecting all expected samples -> not a timeout crash
        lg_full = log("a" * 10, rc=-9)
        lg_full.timed_out = True
        got_full = verdict.classify(lg_full, 10)
        self.assertEqual((got_full.verdict, got_full.crash), ("works", None))
