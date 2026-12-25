"""Classify one run from its samples: did the demo work on this machine?

A sample is *alive* when audio DMA is on, or the screen changed since the
previous sample and display DMA is on, or a visible CPU-driven color raster
changes with display DMA off. Kickstart's own screens (insert-disk,
a CLI saying "not enough memory") never count as alive — Kickstart 1.x's are
static, and Kickstart 2.x/3.x's animated insert-disk screen is recognized by
``alertshot.box``. A Guru Meditation box blinks, which changes the screen: it
is never alive. A run *works* when it collects
WORKS_ALIVE alive samples before any crash signal. A run that played
SHORT_ALIVE to WORKS_ALIVE-1, with sound or custom copper in it, and then
ended quiet (or is still actively alive at the tail after a long precalc) is
*works-short*.
"""

import dataclasses
import math
import os

from . import rastershot
from .machines import FPS

DMA_MASTER, DMA_AUDIO = 0x200, 0x00F
DMA_COPPER = 0x280       # DMAEN + COPEN
DMA_BITPLANES = 0x300   # DMAEN + BPLEN
BPLCON0_PLANES = 0x7000
OS_MIN_DIFF_PERMILLE = 2.0  # reject CLI cursor / percentage-counter micro-diffs
WORKS_ALIVE = 8      # alive samples (x 250 frames = 40 s of activity)
SHORT_ALIVE = 3      # alive samples that make a short run more than a flicker
CONSOLE_SHORT_ALIVE = 6    # changing console samples for a paced text-only clean exit
CONSOLE_SHORT_STDOUT = 500  # minimum DOS stdout bytes for a text-only clean exit
ENDED_QUIET = 8      # trailing quiet samples that mean the demo stopped
REBOOTS = 2          # RESETs that may mean a reboot loop

DISPLAY_DMA = 0x300      # DMAEN | BPLEN
ROM_START = 0xE00000     # extended ROM and Kickstart; the CLI idles in here
ROM_END = 0xFFFFFF       # above this is Zorro III Fast RAM (0x40000000+)
READ_CYL = 10            # a drive seen this far in was read, not just ID-checked

_TRIGGERS = {"swap-poll": "poll", "swap-idle": "idle", "swap-reread": "reread"}
CRASH_BOXES = frozenset(("guru", "task-held", "system-request"))
EXIT_CRASH_HD_MARGIN_S = 15.0
EXIT_CRASH_FLOPPY_MARGIN_S = 5.0
EXIT_CRASH_MIN_RATIO = 0.85
INTENTIONAL_CRASH_MIN_RATIO = 0.75
_POST_END_CRASH_ENDINGS = frozenset(("exit", "still"))
_NON_INTENTIONAL_CRASHES = frozenset(("reboot", "system-request"))


@dataclasses.dataclass
class Verdict:
    verdict: str          # works | works-short | works-then-crash | crash | no-activity | error
    alive: int            # alive samples before the crash (all if none)
    crash: str = None     # halt | alert:XXXXXXXX | guru | task-held | system-request | reboot | emulator-exit:N
    crash_frame: int = None
    ended_frame: int = None   # last alive frame when the run ends quiet
    wants_disk: bool = False  # asked for a disk beyond the set

    @property
    def works(self):
        return self.verdict == "works"


def audio_on(dmacon):
    return bool(dmacon & DMA_MASTER) and bool(dmacon & DMA_AUDIO)


def bitplane_dma(dmacon, bpl_active=False):
    """Bitplane DMA is on, either at the frame-boundary snapshot or on an
    active scanline during the frame (copper-gated AMOS Pro / mid-frame
    BPLEN). Not bplcon0: the snapshot is taken before the copper loads it."""
    return bpl_active or (dmacon & DMA_BITPLANES == DMA_BITPLANES)


def in_rom(pc):
    """True when ``pc`` lies in the Kickstart / extended ROM address range."""
    return ROM_START <= pc <= ROM_END


def _at_idle(pc, park_pc=0):
    """True when the CPU is parked at Kickstart's ROM idle loop or Demokick's
    clean DOS script-completion park address."""
    return in_rom(pc) or (bool(park_pc) and pc == park_pc)


def _is_system_copper(addr, system_copper):
    if not system_copper:
        return False
    if isinstance(system_copper, int):
        return addr == system_copper
    return addr in system_copper


def _is_system_display(s, system_copper, system_copper2=0):
    if not _is_system_copper(s.cop1lc, system_copper):
        return False
    if system_copper2 and s.cop2lc:
        return _is_system_copper(s.cop2lc, system_copper2)
    return True


def _custom_copper(s, system_copper, system_copper2=0):
    """True when the production replaced the system copper list: either
    COP1LC directly ($dff080), or COP2LC ($dff084 / LoadView LOFlist) when
    ``system_copper2`` identifies the idle/console COP2LC targets."""
    if not system_copper or s.box:
        return False
    if s.cop1lc == 0 or _is_system_display(s, system_copper, system_copper2):
        return False
    return (s.dmacon & DMA_COPPER) == DMA_COPPER


def _display_active(s, system_copper, system_copper2=0):
    return (bitplane_dma(s.dmacon, s.bpl_active)
            or _custom_copper(s, system_copper, system_copper2)
            or s.color_raster)


def _is_small_os_change(s, system_copper, system_copper2=0):
    return (s.diff_permille is not None
            and s.diff_permille < OS_MIN_DIFF_PERMILLE
            and not s.color_raster
            and _is_system_display(s, system_copper, system_copper2))


def _sample_alive(s, prev_shot, system_copper, system_copper2=0):
    if s.box:
        return False
    if audio_on(s.dmacon):
        return True
    changed = bool(prev_shot is not None and s.shot and s.shot != prev_shot)
    if not changed or not _display_active(s, system_copper, system_copper2):
        return False
    return not _is_small_os_change(s, system_copper, system_copper2)


def _is_os_silent(s, alive, system_copper, system_copper2=0):
    """Silent screen change on Kickstart's own copper list (CLI echo blips)."""
    if not alive or s.color_raster:
        return False
    if audio_on(s.dmacon):
        return False
    return _is_system_display(s, system_copper, system_copper2)


def _drop_isolated_os_blips(flags, os_silent):
    orig = list(flags)
    last_idx = len(orig) - 1
    for i, is_os in enumerate(os_silent):
        if not is_os:
            continue
        prev_alive = i > 0 and orig[i - 1]
        next_alive = i < last_idx and orig[i + 1]
        if not prev_alive and not next_alive:
            flags[i] = False


def _group_by_boot(samples, indices):
    boots = {}
    for i in indices:
        boots.setdefault(samples[i].resets, []).append(i)
    return boots.values()


def _clear_duplicate_shots(samples, flags, idxs):
    seen = set()
    for i in idxs:
        shot = samples[i].shot
        if shot in seen:
            flags[i] = False
        else:
            seen.add(shot)


def _drop_repeating_os_blinks(samples, flags, os_silent):
    """Deduplicate repeating silent OS shots when a boot never reaches
    WORKS_ALIVE distinct frames (blinking DisplayAlert / requester / cursor)."""
    idxs = [i for i, (s, alive, is_os) in enumerate(zip(samples, flags, os_silent))
            if alive and is_os and s.shot]
    for boot_idxs in _group_by_boot(samples, idxs):
        if len({samples[i].shot for i in boot_idxs}) < WORKS_ALIVE:
            _clear_duplicate_shots(samples, flags, boot_idxs)


def _is_blank_system_audio(s, system_copper, system_copper2=0):
    return (audio_on(s.dmacon)
            and _is_system_display(s, system_copper, system_copper2)
            and not s.bpl_active
            and not s.color_raster
            and (s.bplcon0 & BPLCON0_PLANES) == 0)


def _boot_has_visual_demo(samples, idxs, system_copper, system_copper2):
    return any(
        _custom_copper(samples[i], system_copper, system_copper2)
        or samples[i].color_raster
        for i in idxs)


def _blank_audio_boot_idxs(samples, idxs, system_copper, system_copper2):
    if _boot_has_visual_demo(samples, idxs, system_copper, system_copper2):
        return []
    audio_idxs = [i for i in idxs if audio_on(samples[i].dmacon)]
    if not audio_idxs:
        return []
    if not all(_is_blank_system_audio(samples[i], system_copper, system_copper2)
               for i in audio_idxs):
        return []
    if len({samples[i].shot for i in audio_idxs if samples[i].shot}) > 1:
        return []
    return audio_idxs


def _drop_blank_system_audio(samples, flags, system_copper, system_copper2=0):
    """Drop audio-DMA-only samples on a static 0-bitplane system-copper screen
    (e.g. slow-RAM misload setting audio DMACON without active bitplane DMA)."""
    if not system_copper:
        return
    alive_idxs = [i for i, alive in enumerate(flags) if alive]
    for boot_idxs in _group_by_boot(samples, alive_idxs):
        for i in _blank_audio_boot_idxs(
                samples, boot_idxs, system_copper, system_copper2):
            flags[i] = False


def alive_flags(samples, system_copper=0, system_copper2=0):
    flags, os_silent, prev = [], [], None
    for s in samples:
        alive = _sample_alive(s, prev, system_copper, system_copper2)
        flags.append(alive)
        os_silent.append(_is_os_silent(s, alive, system_copper, system_copper2))
        prev = s.shot or prev
    _drop_blank_system_audio(samples, flags, system_copper, system_copper2)
    _drop_isolated_os_blips(flags, os_silent)
    _drop_repeating_os_blinks(samples, flags, os_silent)
    return flags


def progress(samples):
    """How far a run that never came alive got, as a tuple to rank by: was
    the CPU still running outside the ROM at the end (a program that got
    going and hangs or waits, not a CLI that printed an error and went back
    to its prompt), then was the display on."""
    if not samples:
        return 0, 0
    last = samples[-1]
    return (int(not in_rom(last.pc)),
            int((last.dmacon & DISPLAY_DMA) == DISPLAY_DMA))


def has_os_precalc_progress(samples, min_distinct=WORKS_ALIVE):
    """True when a run had >= min_distinct small OS screen updates
    while executing outside ROM (e.g. a slow CLI loader/precalc)."""
    small = [s for s in samples
             if s.diff_permille is not None
             and 0 < s.diff_permille < OS_MIN_DIFF_PERMILLE]
    if len({s.shot for s in small if s.shot}) < min_distinct:
        return False
    return any(not in_rom(s.pc) for s in small)


def quiet_tail(log):
    """True when the run ends silent and still: finished, or waiting at a
    prompt (which may be its very first screen)."""
    flags = alive_flags(log.samples, log.system_copper, log.system_copper2)
    return len(flags) >= ENDED_QUIET and not any(flags[-ENDED_QUIET:])


def is_alert(code):
    """An alert exec could have raised. LastAlert is read from RAM a demo may
    have reused, so a value only counts if it decodes: a subsystem id exec
    knows (0x00-0x3F) and a non-zero code. Recoverable alerts count too: a
    "Software Failure" (CPU trap, 0000000x) ends the demo just the same."""
    if code is None or code == 0xFFFFFFFF:
        return False
    return (code & 0x7FFFFFFF) != 0 and ((code >> 24) & 0x7F) <= 0x3F


def alive_after(samples, flags, i):
    """Is any later sample of the same boot alive? A Guru Meditation ends the
    boot: whatever plays after the machine restarts (a click on the alert, or
    the dead-end alert's own reboot) is the demo starting over, not the demo
    surviving its crash. Kickstart 2+ shows a dead-end alert after the
    reset, so the sample that first sees it can already be the new boot:
    then nothing after it is the crashed boot's."""
    if i and samples[i].resets != samples[i - 1].resets:
        return False
    return any(f for f, s in zip(flags[i + 1:], samples[i + 1:])
               if s.resets == samples[i].resets)


def _alert_seen_in_boot(samples, i, seen):
    s = samples[i]
    key = (s.alert, s.resets)
    if seen is not None:
        if key in seen:
            return True
        seen.add(key)
        return False
    return any(p.alert == s.alert and p.resets == s.resets for p in samples[:i])


def alert_onset(samples, flags, i, seen=None):
    """Is sample ``i`` where an alert was raised? Only where LastAlert takes
    its value: a demo that keeps data at ExecBase+$202 leaves a value there
    while it plays (Elysion's BBS-Fax Trackmo, Exile), and judged later
    that stale value is "confirmed" by the run simply ending. Deduplicates
    ``(alert, resets)`` per boot so a stale value reappearing after an
    unrelated sample within the same boot is not misclassified as a second
    onset. On the last sample there is no later one to judge by: playing
    audio there is not a Guru Meditation."""
    s = samples[i]
    if not is_alert(s.alert):
        return False
    if _alert_seen_in_boot(samples, i, seen):
        return False
    if i and samples[i - 1].alert == s.alert:
        return False
    if i == len(samples) - 1:
        return not audio_on(s.dmacon)
    return not alive_after(samples, flags, i)


def box_onset(samples, flags, i):
    """Is sample ``i`` where a Guru Meditation, task-held, or system-request
    box first shows? The box is also evidence when LastAlert's onset was
    followed by activity: without recognizing the box, its blinks look like
    recovery. A demo that goes on playing after its own alert box (a prompt it
    draws with DisplayAlert) did not crash."""
    if samples[i].box not in CRASH_BOXES:
        return False
    if i and samples[i - 1].box == samples[i].box:
        return False
    return not alive_after(samples, flags, i)


def restarted_after_playing(samples, flags, i):
    """Did the boot before sample ``i`` play the demo in full (WORKS_ALIVE
    alive samples), and the boot from ``i`` play it again? Then the reset
    was the demo's own ending, not a crash: a crash shows as an alert, and
    a crashing demo does not play for 40 s every time it is started."""
    before = samples[i - 1].resets if i else None
    played = sum(f for f, s in zip(flags[:i], samples[:i])
                 if s.resets == before)
    return played >= WORKS_ALIVE and any(
        f for f, s in zip(flags[i:], samples[i:]) if s.resets == samples[i].resets)


def _parse_crash_event(e):
    ev = e.get("event")
    if ev == "halt":
        return "halt", e.get("frame")
    if ev == "exception":
        vec, pc = e.get("vec"), e.get("pc")
        sig = f"exc:vec{vec}@{pc}" if pc else f"exc:vec{vec}"
        return sig, e.get("frame")
    return None


def _event_crash(events):
    """Earliest ``(signal, frame)`` from emulator halt/exception events."""
    best = None
    for e in events:
        cand = _parse_crash_event(e)
        if cand is None:
            continue
        if best is None or _earlier(cand[1], best[1]):
            best = cand
    return best


def _earlier(frame_a, frame_b):
    if frame_a is None:
        return False
    if frame_b is None:
        return True
    return frame_a < frame_b


def _is_reboot_crash(samples, flags, i):
    """True when sample ``i`` enters a reboot loop or dies after resetting."""
    s = samples[i]
    if s.resets < REBOOTS:
        return False
    if i > 0 and samples[i - 1].resets == s.resets:
        return False
    if restarted_after_playing(samples, flags, i):
        return False
    return samples[-1].resets > s.resets or not any(flags[i + 1:])


def _sample_crash(samples, flags):
    """First ``(signal, frame)`` from sample alerts, Guru boxes, or reboots."""
    seen_alerts = set()
    for i, s in enumerate(samples):
        if alert_onset(samples, flags, i, seen_alerts):
            return f"alert:{s.alert:08x}", s.frame
        if box_onset(samples, flags, i):
            return s.box, s.frame
        if _is_reboot_crash(samples, flags, i):
            return "reboot", s.frame
    return None


def crash_signal(log):
    """``(signal, frame)`` of the chronologically earliest crash, or ``(None, None)``."""
    ev_hit = _event_crash(log.events)
    flags = alive_flags(log.samples, log.system_copper, log.system_copper2)
    samp_hit = _sample_crash(log.samples, flags)
    if ev_hit and samp_hit:
        return ev_hit if _earlier(ev_hit[1], samp_hit[1]) else samp_hit
    if ev_hit or samp_hit:
        return ev_hit or samp_hit
    if log.returncode not in (0, 2) and not log.timed_out:
        last = log.samples[-1].frame if log.samples else 0
        return f"emulator-exit:{log.returncode}", last
    return None, None


def _ended_frame(samples, flags):
    if len(flags) <= ENDED_QUIET or any(flags[-ENDED_QUIET:]):
        return None
    if not any(flags):
        return None
    last = max(i for i, f in enumerate(flags) if f)
    return samples[last].frame


def _has_demo_activity(log, flags):
    if any(audio_on(s.dmacon) for f, s in zip(flags, log.samples) if f):
        return True
    return any(_custom_copper(s, log.system_copper, log.system_copper2)
               for f, s in zip(flags, log.samples) if f)


def _is_short_works(log, flags, alive_before, ended):
    if alive_before < SHORT_ALIVE:
        return False
    if not _has_demo_activity(log, flags):
        return False
    return ended is not None or all(flags[-SHORT_ALIVE:])


def _had_custom_prepark_frame(log, idle_pc=0):
    last_shot = log.samples[-1].shot
    return any(
        not _at_idle(s.pc, idle_pc)
        and _custom_copper(s, log.system_copper, log.system_copper2)
        and (bitplane_dma(s.dmacon, s.bpl_active) or s.color_raster)
        and bool(s.shot) and s.shot != last_shot
        for s in log.samples[:-1])


def _had_alive_custom_copper(log, flags):
    return any(
        f and _custom_copper(s, log.system_copper, log.system_copper2)
        and (bitplane_dma(s.dmacon, s.bpl_active) or s.color_raster)
        for f, s in zip(flags, log.samples))


def _had_prepark_audio(log, idle_pc):
    return any(not _at_idle(s.pc, idle_pc) and audio_on(s.dmacon)
               for s in log.samples[:-1])


def _sustained_prepark_audio(log, idle_pc):
    return sum(
        not s.box and not _at_idle(s.pc, idle_pc) and audio_on(s.dmacon)
        for s in log.samples[:-1]) >= WORKS_ALIVE


def _clean_park_activity(log, flags, alive_before, clean_park):
    if _had_custom_prepark_frame(log, clean_park):
        return True
    if alive_before >= 2 and any(audio_on(s.dmacon)
                                 for f, s in zip(flags, log.samples) if f):
        return True
    if _sustained_prepark_audio(log, clean_park):
        return True
    return alive_before >= CONSOLE_SHORT_ALIVE and log.stdout_bytes >= CONSOLE_SHORT_STDOUT


def _parked_demo_activity(log, flags, alive_before, clean_park):
    if alive_before >= 1 and _had_alive_custom_copper(log, flags):
        return True
    return bool(clean_park) and _clean_park_activity(log, flags, alive_before, clean_park)


def _live_prepark_custom_count(log, flags, idle_pc):
    return sum(
        1 for f, s in zip(flags, log.samples)
        if f and not _at_idle(s.pc, idle_pc)
        and _custom_copper(s, log.system_copper, log.system_copper2))


def _clean_exit_target(last, clean_park):
    return not last.box and _at_idle(last.pc, clean_park)


def _is_clean_exit_short(log, flags, alive_before):
    """Ultra-short custom-copper, audio, or paced-console intro that exited
    cleanly back to ROM/CLI (or Demokick's clean script-exit park PC)."""
    clean_park = log.park_pc if log.park_ok else 0
    last = log.samples[-1]
    if not _clean_exit_target(last, clean_park):
        return False
    if _is_system_display(last, log.system_copper, log.system_copper2):
        return _parked_demo_activity(log, flags, alive_before, clean_park)
    # Clean Demokick exit leaving a custom/AMOS copper list (238080, 238320):
    # require live custom-copper animation while running before parking.
    return (bool(clean_park) and last.pc == clean_park
            and _live_prepark_custom_count(log, flags, clean_park) >= 1)


def _early_park_eligible(log):
    if not log.samples or not log.system_copper:
        return False
    if not log.park_pc or not log.park_ok:
        return False
    return log.samples[-1].pc == log.park_pc and crash_signal(log)[0] is None


def _early_park_active(log, flags):
    if _is_system_display(log.samples[-1], log.system_copper, log.system_copper2):
        return (_had_prepark_audio(log, log.park_pc)
                or _had_custom_prepark_frame(log, log.park_pc))
    return _live_prepark_custom_count(log, flags, log.park_pc) >= 2


def classify_early_park(log):
    """Classify a fine-interval early-frame probe for a sub-10s clean exit.

    Ignores WORKS_ALIVE and console-only output because dense sampling would
    otherwise count brief OS boot/decrunch flashes as sustained activity.
    """
    if not _early_park_eligible(log):
        return None
    flags = alive_flags(log.samples, log.system_copper, log.system_copper2)
    return Verdict("works-short", sum(flags)) if _early_park_active(log, flags) else None


def _static_sample_ok(s, log, last_resets):
    if not _custom_copper(s, log.system_copper, log.system_copper2):
        return False
    if s.resets != last_resets:
        return False
    return bitplane_dma(s.dmacon, s.bpl_active) or s.color_raster


def _has_visible_static_frame(log):
    if log.last_shot and not rastershot.visible(log.last_shot):
        return False
    if len({s.shot for s in log.samples if s.shot}) >= 2:
        return True
    return bool(log.fast_boot and log.last_shot)


def _is_static_custom_copper(log):
    """Sustained silent static custom-copper display through the end of boot.

    Static OS-screen productions (system copper list, e.g. 322143 Bad Influence,
    393528 ParacetaMAZE) are intentionally excluded: RunLog telemetry alone
    cannot distinguish them without false positives from demos hung in RAM on
    an OS loading screen or requester (e.g. 178628, 229193).
    """
    if len(log.samples) < WORKS_ALIVE:
        return False
    last = log.samples[-1]
    if log.park_pc and last.pc == log.park_pc:
        return False
    tail = log.samples[-WORKS_ALIVE:]
    if not all(_static_sample_ok(s, log, last.resets) for s in tail):
        return False
    return _has_visible_static_frame(log)


def _resolve_no_activity(log, flags, alive_before, ended):
    if _is_short_works(log, flags, alive_before, ended):
        return "works-short"
    if not log.system_copper:
        return "no-activity"
    if _is_clean_exit_short(log, flags, alive_before):
        return "works-short"
    if _is_static_custom_copper(log):
        return "works-short"
    return "no-activity"


def _classify_empty(log):
    crash, crash_frame = crash_signal(log)
    if crash is not None:
        return Verdict("crash", 0, crash=crash, crash_frame=crash_frame)
    why = "timeout" if log.timed_out else f"exit {log.returncode}"
    return Verdict("error", 0, crash=f"no-samples ({why})")


def _is_short_timeout(log, expected_samples, crash):
    return crash is None and log.timed_out and len(log.samples) < expected_samples


def _pick_verdict(log, flags, crash, alive_before):
    ended = _ended_frame(log.samples, flags)
    if alive_before >= WORKS_ALIVE:
        return ("works" if crash is None else "works-then-crash"), ended
    if crash is not None:
        return "crash", ended
    return _resolve_no_activity(log, flags, alive_before, ended), ended


def classify(log, expected_samples):
    if not log.samples:
        return _classify_empty(log)
    flags = alive_flags(log.samples, log.system_copper, log.system_copper2)
    crash, crash_frame = crash_signal(log)
    if _is_short_timeout(log, expected_samples, crash):
        crash, crash_frame = "timeout", log.samples[-1].frame
    alive_before = sum(f for f, s in zip(flags, log.samples)
                       if crash_frame is None or s.frame <= crash_frame)
    v, ended = _pick_verdict(log, flags, crash, alive_before)
    wants = any(e.get("event") == "autoswap-exhausted" for e in log.events)
    return Verdict(v, alive_before, crash, crash_frame, ended, wants)


def _valid_end(entry):
    end = entry.get("end")
    if isinstance(end, bool) or not isinstance(end, (int, float)):
        return None
    return end if math.isfinite(end) and end > 0 else None


def _is_infra_crash(crash):
    return crash == "timeout" or crash.startswith("emulator-exit:")


def _crash_min_frame(end, kind, ratio):
    margin = EXIT_CRASH_HD_MARGIN_S if kind == "hd" else EXIT_CRASH_FLOPPY_MARGIN_S
    return max(end - margin, end * ratio) * FPS


def _reached_end(v, entry, kind, ratio):
    end = _valid_end(entry)
    if end is None or v.crash_frame is None:
        return False
    return v.crash_frame >= _crash_min_frame(end, kind, ratio)


def is_post_end_crash(v, entry, kind="floppy"):
    """True when an ``exit``/``still`` demo played to its recorded end and only
    trapped in its teardown or end-screen sequence."""
    if v.verdict != "works-then-crash" or not v.crash:
        return False
    if _is_infra_crash(v.crash):
        return False
    if entry.get("ending") not in _POST_END_CRASH_ENDINGS:
        return False
    return _reached_end(v, entry, kind, EXIT_CRASH_MIN_RATIO)


def _has_demo_activity_before(log, flags, crash_frame):
    return any(
        f and s.frame <= crash_frame
        and (audio_on(s.dmacon)
             or _custom_copper(s, log.system_copper, log.system_copper2))
        for f, s in zip(flags, log.samples))


def _intentional_crash_signal_ok(v):
    if v.verdict not in ("crash", "works-then-crash") or not v.crash:
        return False
    return v.crash not in _NON_INTENTIONAL_CRASHES and not _is_infra_crash(v.crash)


def _intentional_crash_active(v, log):
    if v.alive >= WORKS_ALIVE:
        return True
    if v.alive < SHORT_ALIVE:
        return False
    flags = alive_flags(log.samples, log.system_copper, log.system_copper2)
    return _has_demo_activity_before(log, flags, v.crash_frame)


def _is_intentional_crash(v, log, entry, kind):
    if entry.get("ending") != "crash":
        return False
    if not _intentional_crash_signal_ok(v):
        return False
    if not _reached_end(v, entry, kind, INTENTIONAL_CRASH_MIN_RATIO):
        return False
    return _intentional_crash_active(v, log)


def _still_sample_ok(s, log, resets):
    if s.box or s.resets != resets:
        return False
    return _display_active(s, log.system_copper, log.system_copper2)


def _still_tail_ok(log):
    if len(log.samples) < WORKS_ALIVE:
        return False
    last = log.samples[-1]
    return all(
        _still_sample_ok(s, log, last.resets) for s in log.samples[-WORKS_ALIVE:])


def _still_ks_active(v, log, last):
    if v.alive >= 1 or _custom_copper(last, log.system_copper, log.system_copper2):
        return True
    return any(
        s.diff_permille is not None and s.diff_permille >= OS_MIN_DIFF_PERMILLE
        for s in log.samples)


def _still_execution_ok(v, log):
    last = log.samples[-1]
    if not log.park_pc:
        return _still_ks_active(v, log, last)
    if last.pc == log.park_pc:
        return bool(log.park_ok)
    return (not in_rom(last.pc)
            or _custom_copper(last, log.system_copper, log.system_copper2))


def _is_still_works(v, log, entry):
    if entry.get("kind") != "still":
        return False
    if v.verdict != "no-activity" or v.crash is not None:
        return False
    return (_still_tail_ok(log) and _has_visible_static_frame(log)
            and _still_execution_ok(v, log))


def _audio_tail_ok(log):
    if len(log.samples) < WORKS_ALIVE:
        return False
    last = log.samples[-1]
    return all(
        not s.box and s.resets == last.resets and audio_on(s.dmacon)
        for s in log.samples[-WORKS_ALIVE:])


def _audio_execution_ok(log):
    last = log.samples[-1]
    if log.park_pc and last.pc == log.park_pc:
        return bool(log.park_ok)
    return not in_rom(last.pc)


def _is_audio_works(v, log, entry):
    if entry.get("kind") != "audio":
        return False
    if v.verdict != "no-activity" or v.crash is not None:
        return False
    return _audio_tail_ok(log) and _audio_execution_ok(log)


SUSTAINED_OS_TEXT_MIN = 40  # distinct small-diff OS frames across an extended run
SHORT_OS_EXIT_MIN = 2      # alive samples for measured short exit intros (end <= 30s)
SHORT_OS_EXIT_MAX_END = 30.0
SHORT_OS_EXIT_MIN_SHOTS = 3


def _is_clean_os_exit(v, log, entry):
    if (entry.get("ending") != "exit" or v.verdict != "no-activity"
            or v.crash is not None or not log.park_ok):
        return False
    if v.alive >= SHORT_ALIVE:
        return True
    end = _valid_end(entry)
    return (end is not None and end <= SHORT_OS_EXIT_MAX_END
            and v.alive >= SHORT_OS_EXIT_MIN
            and len({s.shot for s in log.samples if s.shot}) >= SHORT_OS_EXIT_MIN_SHOTS)


def _is_sustained_os_text(v, log):
    if v.verdict != "no-activity" or v.crash is not None:
        return False
    return (not log.park_ok
            and has_os_precalc_progress(log.samples, SUSTAINED_OS_TEXT_MIN))


def apply_entry(v, log, entry, kind="floppy"):
    """Apply curated catalog metadata (post-end teardown crashes, intentional
    crash-art endings, and static/audio/text/DisplayAlert productions) to ``v``."""
    if not entry:
        return v
    if is_post_end_crash(v, entry, kind):
        return dataclasses.replace(v, verdict="works", crash=None, crash_frame=None)
    if _is_intentional_crash(v, log, entry, kind):
        verdict_str = "works" if v.alive >= WORKS_ALIVE else "works-short"
        return dataclasses.replace(v, verdict=verdict_str, crash=None, crash_frame=None)
    if (_is_still_works(v, log, entry) or _is_audio_works(v, log, entry)
            or _is_clean_os_exit(v, log, entry)):
        return dataclasses.replace(v, verdict="works-short")
    if _is_sustained_os_text(v, log):
        return dataclasses.replace(v, verdict="works")
    return v


def _accepted(log, frame, disk):
    """A scheduled insert counts when the demo read the drive with that disk
    in it, at any time after (Absolute Inebriation plays 9000 frames before
    it reads disk 2). An insert the demo was not ready for is followed by
    nothing, or by a disk change that takes the disk out again."""
    name = os.path.basename(disk or "")
    return any(frame < sm.last_dma and sm.df0 == name for sm in log.samples)


def played_swaps(log, swaps, v):
    """The swaps the demo went on to play after: in a run that crashed, a
    disk only counts when WORKS_ALIVE alive samples follow its insert before
    the crash."""
    swaps = [sw for sw in swaps
             if any(s.last_dma > sw[0] for s in log.samples)]
    if v.crash is None:
        return swaps
    flags = alive_flags(log.samples, log.system_copper, log.system_copper2)
    return [sw for sw in swaps
            if sum(f for f, s in zip(flags, log.samples)
                   if sw[0] < s.frame <= v.crash_frame) >= WORKS_ALIVE]


def disks_reached(log, swaps, drives, n):
    """How many disks of an n-disk set the demo got to: disk 1, plus each
    extra drive it read from, plus each disk swapped in."""
    if n <= 1:
        return n
    read = sum(1 for c in log.max_cyl[1:drives] if c >= READ_CYL)
    return min(n, 1 + read + len(swaps))


def _record_scheduled(e, log, out):
    if not _accepted(log, e.get("frame"), e.get("inserted")):
        return
    if not any(x[1] == e.get("disk") for x in out):
        out.append([e.get("frame"), e.get("disk"), "scheduled"])


_SWAP_SUFFIX = {
    "autoswap-click": "+click",
    "autoswap-click-right": "+rclick",
}


def _apply_swap_event(e, log, out, trigger):
    ev = e.get("event")
    if ev in _TRIGGERS:
        return _TRIGGERS[ev]
    if ev == "autoswap":
        out.append([e.get("frame"), e.get("disk"), trigger])
    elif ev == "scheduled-swap":
        _record_scheduled(e, log, out)
    elif ev in _SWAP_SUFFIX and out:
        out[-1][2] += _SWAP_SUFFIX[ev]
    elif ev == "autoswap-rollback" and out:
        out.pop()
    return trigger


def swaps(log):
    """The disk changes the run performed, in order: ``[(frame, disk, how)]``
    where ``how`` is the detector trigger (poll | idle | reread), or
    "scheduled" for an insert at a fixed frame that the demo then read, plus
    ``+click`` when the detector clicked the left mouse button for the demo
    to take the disk, and ``+rclick`` when it then clicked the right one.
    Inserts the demo refused (rolled back) are dropped."""
    out, trigger = [], "poll"
    for e in log.events:
        trigger = _apply_swap_event(e, log, out, trigger)
    return [tuple(x) for x in out]
