"""Boot one variant on one machine headless and collect what happened.

Drives the patched Amiberry's batch ``--dbg`` protocol (amiberry/SNAPSHOT.md):
every ``interval`` frames a ``status`` and a screenshot, with the swap-wait
detector inserting the next disk on its own when the demo asks for it.
"""

import dataclasses
import hashlib
import json
import os
import pathlib
import shutil
import signal
import subprocess
import tempfile
import threading

from ..core import errors
from . import alertshot, config, machines, rastershot, workbench

# Idle trigger for "press mouse button / insert disk" prompts that never touch
# the drive (seconds without disk activity with the head parked).
AUTOSWAP_IDLE_SECONDS = 30
# Frames to keep running once the last disk is in, then stop the batch early:
# enough to see the last part play, without running out the whole budget.
AUTOSWAP_TAIL_FRAMES = 15000
# A run where nothing happens this long (no display change, audio or disk
# DMA) has crashed or frozen: stop it instead of running out the budget.
# Not for scheduled-swap runs, whose inserts can come later than that.
DEAD_FRAMES = 6000
# A scheduled swap is repeated (re-insert + click) this many times, this far
# apart: the demo may only show its prompt, and wait for a disk change, after
# the first insert.
SCHEDULE_PULSES = 6
SCHEDULE_PULSE_FRAMES = 1500
# The keys a run can press, by their names in the data files, as the input
# command takes them: a mouse button is clicked; a key (its rawkey code, in
# decimal) or the fire button of a port (the Amiga's port 1 is port 0) is
# held a few frames so a poll sees it.
KEYS = {"lmb": "mouse click 0", "lmb2": "mouse doubleclick 0",
        "rmb": "mouse click 1",
        "lmb_hold": "mouse 0", "rmb_hold": "mouse 1",
        "return": "key 68", "space": "key 64",
        "p1fire": "joy 0 fire", "p2fire": "joy 1 fire",
        # Standard AmigaOS Intuition positive-gadget shortcut (Left Amiga + V):
        # accepts EasyRequest/AutoRequest dialogs ([AGA], [OK], [Start DEMO!]).
        "lamiga_v": "chord 102 52",
        # Standard AmigaOS ASL ScreenModeRequester / FileRequester OK shortcut.
        "ramiga_o": "chord 103 24",
        "esc": "key 69",
        "down": "key 77",
        # US keyboard positions: Amiga Hardware Reference Manual, ch. 8.
        **{key: f"key {base + i}"
           for row, base in (("1234567890", 0x01), ("qwertyuiop", 0x10),
                             ("asdfghjkl", 0x20), ("zxcvbnm", 0x31))
           for i, key in enumerate(row)},
        **{f"f{i}": f"key {0x4f + i}" for i in range(1, 11)}}
KEY_HOLD_FRAMES = 3
MOUSE_HOLD_FRAMES = 30
# What a key retry presses, one per nudge in turn.
NUDGE_KEYS = ("return", "space", "lamiga_v", "ramiga_o",
              "p2fire", "rmb", "f1", "f2", "esc")


@dataclasses.dataclass
class Sample:
    frame: int
    pc: int
    dmacon: int
    bplcon0: int
    resets: int
    df0: str
    shot: str       # md5 of the screenshot PNG ("" when missing)
    alert: int = None  # exec's LastAlert when exec is still in place
    last_dma: int = -1  # frame of the last disk DMA start so far
    box: str = ""  # alertshot screen: guru | task-held | system-request | insert-floppy | ""
    # Head cylinder of each drive (runs that ask for "disk status" only).
    cyls: list = dataclasses.field(default_factory=list)
    cop1lc: int = 0
    cop2lc: int = 0
    bpl_active: bool = False  # mid-frame active-scanline bitplane DMA
    color_raster: bool = False  # visible multicolor output without bitplanes/sprites
    diff_permille: float = None  # pixel diff vs previous sample (silent OS screens only)


@dataclasses.dataclass
class RunLog:
    samples: list
    events: list            # emulator events: halt, autoswap, swap-poll, ...
    returncode: int
    timed_out: bool
    stderr_tail: str
    last_shot: bytes = b""  # PNG of the final screenshot
    # Highest cylinder each drive was seen at with its motor on, sampled at
    # the status points (multi-drive runs only): shows a disk was read.
    max_cyl: list = dataclasses.field(default_factory=list)
    # Of a run with ``area``: the last ``display status``, and the box each
    # sample's picture shows drawn (None: nothing).
    display: dict = None
    boxes: list = dataclasses.field(default_factory=list)
    system_copper: object = 0  # Kickstart's COP1LC (int or frozenset of ROM/console lists)
    system_copper2: object = 0  # Demokick's idle/console COP2LC set (0 = ignore cop2lc)
    park_pc: int = 0           # Demokick DOS script-exit park address ($500), or 0
    park_ok: bool = False      # True when boot counters confirm a clean park (rc < 5)
    fast_boot: bool = False    # True on fast HD boots that can settle before sample 0
    stdout_bytes: int = 0      # DOS stdout byte count (Demokick DB_RESULTS)


MAX_DRIVES = 4

# Amiberry seeds its RNG from the wall clock (the second the run started):
# the CPU's start delay and the floppy rotation phase then differ run to run,
# and a loader that races (5316) works or stalls by luck. Runs pin the seed;
# a retry with another seed is a different, reproducible roll of the dice.
DEFAULT_SEED = 1

# A tool the startup-sequence runs first on a machine whose FPU is off: in
# Supervisor() it clears the 68060 PCR's disable-FPU bit, the part of
# 68060.library a demo cannot do without (else every FPU instruction is a
# line-F Guru, 8000000B).
FPU_ON = "r2-fpu-on"
FPU_ON_EXE = bytes.fromhex(
    "000003f3 00000000 00000001 00000000 00000000 00000008"
    "000003e9 00000008"
    "2c780004 4bfa000a 4eaeffe2 7000 4e75"  # move.l 4.w,a6; lea 16(pc),a5;
                                            # jsr Supervisor(a6); moveq #0,d0; rts
    "4e7a0808 08800001 4e7b0808 4e73 4e71"  # movec pcr,d0; bclr #1,d0;
                                            # movec d0,pcr; rte; nop
    "000003f2")


def _use_wb_boot(machine):
    """True when ``machine`` boots hard drives from the standard Workbench
    boot partition (``config.A1200_BOOT``)."""
    return machine.wb_boot and config.A1200_BOOT.is_dir()


def _prepend_fpu_on(root):
    """Write ``FPU_ON_EXE`` into ``root`` and prepend it to an existing
    ``s/startup-sequence`` when ``variant.command`` is None."""
    (root / FPU_ON).write_bytes(FPU_ON_EXE)
    s_dir = workbench.subdir(root, "s")
    if s_dir is None or not s_dir.is_dir():
        return
    ss = next((p for p in s_dir.iterdir()
               if p.is_file() and p.name.lower() == "startup-sequence"), None)
    if ss is not None:
        body = ss.read_text(encoding="latin-1", errors="replace")
        ss.write_text(f"{FPU_ON}\n{body}", encoding="latin-1")


def _stage_plain_hd(root, machine, variant, assign):
    ks1 = not machine.aga
    if variant.command is None:
        workbench.prepare_libraries(root, all_libs=True, ks1=ks1)
        if machine.fpu_off:
            _prepend_fpu_on(root)
        return f"filesystem2=rw,DH0:Demo:{root},0\n"
    volume, assign = _root_volume(assign, ks1)
    command = (workbench.assign_lines(assign, workbench.assign_cmd(root))
               + variant.command)
    if machine.fpu_off:
        (root / FPU_ON).write_bytes(FPU_ON_EXE)
        command = f"{FPU_ON}\n{command}"
    workbench.prepare(
        root, command, all_libs=True, ks1=ks1,
        stack=131072 if (machine.aga and machine.fast_ram) else 0)
    return f"filesystem2=rw,DH0:{volume}:{root},0\n"


def _valid_volume_name(name):
    return bool(name.strip()) and not any(c in name for c in ':/,\\"\n\r\0')


def _root_volume(assign, ks1):
    """The boot volume and startup assigns. Kickstart 1.x lacks AssignLock,
    but a single name for the boot root can be supplied as its volume name."""
    if not ks1 or len(assign) != 1:
        return "Demo", assign
    (name, path), = assign.items() if isinstance(assign, dict) else assign
    name = name.rstrip(":")
    if path.lower() == "demo:" and _valid_volume_name(name):
        return name, ()
    return "Demo", assign


def floppy_uae_lines(variant, tmp, drives):
    """Copy ``variant.disks`` into ``tmp/df`` and return ``(uae_lines, copies)``."""
    copies = []
    for i, d in enumerate(variant.disks):
        dst = tmp / "df" / f"{i}-{os.path.basename(d)}"
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(d, dst)
        copies.append(dst)
    drives = max(1, min(drives, MAX_DRIVES, len(copies)))
    lines = ["floppy_write_protect=true\n", f"nr_floppies={drives}\n"]
    lines += [f"floppy{i}={copies[i]}\n" for i in range(drives)]
    lines += [f"floppy{i}type=-1\n" for i in range(drives, MAX_DRIVES)]
    return lines, copies


def _hd_uae_lines(machine, variant, tmp, assign):
    root = tmp / "hd"
    shutil.copytree(variant.root, root, symlinks=False)
    workbench.stage_sysdirs(root, variant.sysdirs)
    workbench.stage_assigned_subdirs(root, assign)
    if _use_wb_boot(machine):
        sys_root = tmp / "sys"
        workbench.prepare_libraries(root)
        workbench.prepare_wb_boot(sys_root, variant.command, assigns=assign)
        return [f"filesystem2=ro,DH0:System:{sys_root},0\n",
                f"filesystem2=rw,DH1:Demo:{root},-1\n"]
    return [_stage_plain_hd(root, machine, variant, assign)]


def _uae_config(machine, variant, tmp, drives=1, seed=DEFAULT_SEED,
                assign=()):
    """The .uae text and every copied disk in production order. With
    ``drives`` > 1 the first disks sit in DF0..DF<drives-1> from boot."""
    lines = [machines.uae_text(machine),
             f"kickstart_rom_file={machines.rom_path(machine)}\n",
             f"rndseed={seed}\n"]
    copies = []
    if variant.kind == "floppy":
        floppy_lines, copies = floppy_uae_lines(variant, tmp, drives)
        lines += floppy_lines
    else:
        lines.append("nr_floppies=0\n")
        lines += [f"floppy{i}type=-1\n" for i in range(MAX_DRIVES)]
    if variant.kind == "hd":
        lines += _hd_uae_lines(machine, variant, tmp, assign)
    return "".join(lines), copies


LAST_ALERT = 0x202   # ExecBase->LastAlert
NO_ALERT = 0xFFFFFFFF
_bare_cache = {}
_bare_lock = threading.Lock()


def execbase(machine, kind="floppy"):
    """Where this machine's Kickstart puts ExecBase (see ``_bare``)."""
    return _bare(machine, kind)[0]


def system_copper(machine, kind="floppy"):
    """The COP1LC this machine's Kickstart shows its own screens with (see
    ``_bare``): a production's own copper list is another."""
    return _bare(machine, kind)[1]


def _bare_media(kind, wb, tmp):
    if kind != "hd":
        unused = "".join(f"floppy{i}type=-1\n" for i in range(1, MAX_DRIVES))
        return f"nr_floppies=1\n{unused}"
    (tmp / "hd").mkdir()
    unused = "".join(f"floppy{i}type=-1\n" for i in range(MAX_DRIVES))
    if wb:
        (tmp / "sys").mkdir()
        return (f"nr_floppies=0\n{unused}"
                f"filesystem2=ro,DH0:System:{tmp / 'sys'},0\n"
                f"filesystem2=rw,DH1:Demo:{tmp / 'hd'},-1\n")
    return f"nr_floppies=0\n{unused}filesystem2=rw,DH0:Demo:{tmp / 'hd'},0\n"


def _bare(machine, kind):
    """``(ExecBase, COP1LC)`` of this machine with no demo. Fixed for a given
    ROM and memory layout, so measured once by booting it. The boot media
    matter: with Z3 fast RAM, KS3.0 puts ExecBase $20 higher when the hard
    drive is mounted."""
    wb = kind == "hd" and _use_wb_boot(machine)
    key = (machine.name, kind == "hd", wb)
    with _bare_lock:
        if key not in _bare_cache:
            with tempfile.TemporaryDirectory(prefix="scenemeta-eb-") as t:
                tmp = pathlib.Path(t)
                cfg = tmp / "machine.uae"
                cfg.write_text(machines.uae_text(machine)
                               + f"kickstart_rom_file={machines.rom_path(machine)}\n"
                               + f"rndseed={DEFAULT_SEED}\n"
                               + _bare_media(kind, wb, tmp))
                out = _invoke([str(config.AMIBERRY), "-f", str(cfg),
                               "--dbg", "warp on", "--dbg", "run frames=300",
                               "--dbg", "peek 4 4", "--dbg", "status"], tmp, 120)[0]
                said = {r.get("cmd"): r["result"] for r in _records(out)
                        if "result" in r}
                _bare_cache[key] = (_said(said, "peek 4 4", "hex", 8, machine),
                                    _said(said, "status", "cop1lc", None, machine))
        return _bare_cache[key]


def _said(said, cmd, field, digits, machine):
    """The hex ``field`` of the answer to ``cmd`` of a bare boot of
    ``machine``, as a number. Raises errors.CannotPlay when it is not there:
    an emulator built before it was said."""
    try:
        return int(said[cmd][field][:digits], 16)
    except (KeyError, ValueError):
        raise errors.CannotPlay(
            f"the emulator's `{cmd}` gave no {field} on a bare boot of"
            f" {machine.name}: rebuild it (tools/amiga/README.md)") from None


@dataclasses.dataclass(frozen=True)
class Options:
    """How a run is driven: what is mounted, pressed and swapped, and when.

    ``triggers`` arms riskier swap triggers on top of the default ones:
    "reread" (Iso re-reads one track while it waits) and "anycyl" (the idle
    trigger wherever the head is parked; Soul Kitchen's prompt leaves it
    mid-disk). Both can fire in a quiet or looping stretch mid-demo, so they
    are retries, not the default. "rampolls" ignores disk-change polls made
    from Kickstart ROM: the OS's own trackdisk polling, which looks like a
    wait while a DOS-loaded demo plays from RAM.

    ``drives`` mounts that many disks of the set at boot (DF0..), for demos
    that want disk 2 in an external drive. ``unit`` is the drive the rest
    of the set is swapped into (Soho: disks 2 and 3 both go in DF1); the
    inserts of ``play`` name their own.

    ``click_every`` presses the left mouse button every that many frames,
    for "click to continue" screens (right clicks too would leave some
    demos' parts early: RAF's Megademo). ``max_clicks`` stops them after
    that many: an intro that waits for a click to start may quit on the
    next one (Nice).

    ``key_every`` presses Return, Space and fire in turn that often, for
    screens that wait for a key (Megademo 2's credits take Return only).

    ``schedule`` swaps disks at fixed frames instead of on detection: at
    each frame the next disk goes in, then is re-inserted SCHEDULE_PULSES
    times SCHEDULE_PULSE_FRAMES apart, each insert followed by a click one
    sample later (left and right in turn). The detector is off for such a
    run, and with ``detect=False``: a run that only shows where the demo
    stops reading.

    ``play`` does fixed things at exact frames and nothing else, the
    detector off: ``(frame, "insert", (k, unit))`` puts disk ``k`` of the
    swap list in drive ``unit``, ``(frame, "press", key)`` presses a key of
    KEYS.

    ``keep`` is a directory that gets a ``NNNN.png`` of each sample (``NNNN``
    its index) whose picture differs from the last one kept in more than
    ``keep_permille`` of every thousand pixels: the emulator does the
    comparing, so the run's samples still say which of them were kept.

    ``area`` has the emulator measure where the run shows bitplanes (see
    area.py); the run is the same with it and without.
    """
    triggers: str = ""
    drives: int = 1
    click_every: int = 0
    schedule: tuple = ()
    unit: int = 0
    detect: bool = True
    max_clicks: int = 0
    key_every: int = 0
    nudge_keys: tuple = ()
    seed: int = DEFAULT_SEED
    play: tuple = ()
    keep: pathlib.Path = None
    keep_permille: int = 20
    area: bool = False
    assign: tuple = ()

    @property
    def detects(self):
        """Is the swap-wait detector on for this run?"""
        return bool(self.detect and not self.schedule and not self.play)


def run(machine, variant, frames, opts=Options(), interval=250, timeout=None):
    """Run ``variant`` on ``machine`` for ``frames`` frames, sampling every
    ``interval``. Returns a RunLog. Raises errors.CannotPlay, before
    anything is started, when the machine's ROM is missing."""
    machines.require_rom(machine)
    # Warp runs well ahead of real time; slower than that means stuck, but
    # leave room for a loaded box (retries run several emulators at once).
    timeout = timeout or 60 + frames // 50
    eb = execbase(machine, variant.kind)
    alert_peek = f"peek {eb + LAST_ALERT:x} 4"
    with tempfile.TemporaryDirectory(prefix="scenemeta-") as t:
        tmp = pathlib.Path(t)
        text, disks = _uae_config(machine, variant, tmp, opts.drives,
                                  opts.seed, opts.assign)
        cfg = tmp / "machine.uae"
        cfg.write_text(text)
        shots = tmp / "shots"
        shots.mkdir()

        # Detection/schedules consume only disks not mounted at boot.
        # Explicit actions address the full set, including boot disks.
        swaps = disks[min(opts.drives, len(disks)):]
        script = _play if opts.play else _script
        media = disks if opts.play else swaps
        cmds = ["warp on", _autoswap(opts)]
        if opts.area:
            cmds.append("display measure on"
                        f" os={system_copper(machine, variant.kind):x}")
        cmds += script(frames, interval, alert_peek, shots, media, opts)
        argv = [str(config.AMIBERRY), "-f", str(cfg)]
        argv += [f"-diskswapper={d}" for d in swaps]
        for c in cmds:
            argv += ["--dbg", c]
        ran = _invoke(argv, tmp, timeout)
        # Copied path -> the production's 1-based disk number.
        names = {str(d): i + 1 for i, d in enumerate(disks)}
        return _parse(ran, shots, names, eb, alert_peek,
                      system_copper(machine, variant.kind))


def _autoswap(opts):
    """The command that sets the swap-wait detector up for a run. It is
    armed even with one disk: its "exhausted" event is how a demo that asks
    for a disk we do not have shows up."""
    if not opts.detects:
        return "disk autoswap off"
    cmd = (f"disk autoswap click idle={AUTOSWAP_IDLE_SECONDS}"
           f" tail={AUTOSWAP_TAIL_FRAMES} dead={DEAD_FRAMES}")
    if opts.unit:
        cmd += f" unit={opts.unit}"
    return f"{cmd} {opts.triggers}".strip()


def _script(frames, interval, alert_peek, shots, swaps, opts):
    """The batch commands of a run: per sample interval a status and a
    screenshot, plus the scheduled inserts and the input nudges."""
    cmds, held = [], 0
    for i, (key, _, inserts) in enumerate(_inputs(frames, interval, opts)):
        cmds += [f"run frames={interval - held}"] + _sample(
            i, alert_peek, shots, opts.drives > 1, opts)
        press, held = _press(key) if key else ([], 0)
        cmds += press + [f"disk insert {opts.unit} {swaps[k]}"
                         for k in inserts if k < len(swaps)]
    return cmds


def _scheduled_pending(schedule):
    pending = []
    for k, f in enumerate(sorted(schedule)):
        pending += [(f + p * SCHEDULE_PULSE_FRAMES, k)
                    for p in range(SCHEDULE_PULSES + 1)]
    return sorted(pending, key=lambda x: x[0])


def _can_periodic_click(frame, periodic, opts):
    if not opts.click_every or frame % opts.click_every != 0:
        return False
    return not (opts.max_clicks and periodic >= opts.max_clicks)


def _inputs(frames, interval, opts):
    """What such a run does after each of its samples: ``(key, k, inserts)``,
    the key it presses or None, the disk of the swap list a scheduled
    insert's click follows (None of a nudge), and the disks it puts in."""
    pending = _scheduled_pending(opts.schedule)
    put_in, clicks, periodic, keys = None, 0, 0, 0
    for i in range(max(1, frames // interval)):
        frame = (i + 1) * interval
        key, k = None, None
        if put_in is not None:
            key, k = ("lmb", "rmb")[clicks % 2], put_in
            clicks += 1
        elif _can_periodic_click(frame, periodic, opts):
            key = "lmb"
            periodic += 1
        elif opts.key_every and frame % opts.key_every == 0:
            cycle = opts.nudge_keys or NUDGE_KEYS
            key = cycle[keys % len(cycle)]
            keys += 1
        inserts = []
        while pending and frame >= pending[0][0]:
            inserts.append(pending.pop(0)[1])
        put_in = inserts[-1] if inserts else None
        yield key, k, inserts


def pressed(frames, opts, interval=250):
    """``(frame, key, k)`` of each press a run with no ``play`` makes of
    itself (not the detector's click): ``k`` as in ``_inputs``."""
    return [((i + 1) * interval, key, k) for i, (key, k, _) in enumerate(
        _inputs(frames, interval, opts)) if key]


def action_sort_key(action):
    """Order timed playback actions by frame, with disk inserts before presses."""
    return (action[0], 0 if action[1] == "insert" else 1)


def _play(frames, interval, alert_peek, shots, disks, opts):
    """The batch commands of a run that does ``opts.play`` at its frames: a
    sample every ``interval`` as in any run, the frames between split
    where an action falls."""
    pending = sorted(opts.play, key=action_sort_key)
    cmds, at = [], 0
    n_samples = max(1, (frames + interval - 1) // interval)
    for i in range(n_samples):
        end = min(frames, (i + 1) * interval)
        while pending and pending[0][0] <= end:
            frame, what, arg = pending.pop(0)
            if frame > at:
                cmds.append(f"run frames={frame - at}")
                at = frame
            if what == "insert":
                k, unit = arg
                cmds.append(f"disk insert {unit} {disks[k]}")
            elif what == "click":
                key, pos = arg
                press, held = _press(key, pos=pos)
                cmds += press
                at += held
            else:
                press, held = _press(arg)
                cmds += press
                at += held
        if end > at:
            cmds.append(f"run frames={end - at}")
            at = end
        cmds += _sample(i, alert_peek, shots, True, opts)
    return cmds


def _sample(i, alert_peek, shots, disk_status, opts):
    """The commands that record sample ``i`` of a run."""
    cmds = ["status", "peek 4 4", alert_peek,
            f"screenshot {shots / f'{i:04d}.png'}", "disk autoswap status"]
    if opts.keep:
        cmds.append(f"shot-new {opts.keep_permille} {opts.keep / f'{i:04d}.png'}")
    if opts.area:
        cmds.append("display status")
    return cmds + ["disk status"] if disk_status else cmds


def _move_frames(x, y):
    """Frames Amiberry's ``input mouse move X Y`` needs to home (-2048) and
    walk to ``(x, y)`` at 100 units/frame plus settle margin."""
    walk = max(1, (max(x, y) + 99) // 100) if max(x, y) > 0 else 1
    return 25 + walk


def _press(key, pos=None):
    """``(commands, frames)``: what presses ``key`` of KEYS (optionally moving
    the pointer to ``pos = (x, y)`` first for mouse buttons), and the frames
    the run goes on while it executes."""
    what = KEYS[key]
    if what.startswith("mouse"):
        prefix, wait = [], 0
        if pos is not None:
            x, y = pos
            wait = _move_frames(x, y)
            prefix = [f"input mouse move {x} {y}", f"run frames={wait}"]
        if what.startswith(("mouse click", "mouse doubleclick")):
            return prefix + [f"input {what}"], wait
        return (prefix + [f"input {what} down",
                          f"run frames={MOUSE_HOLD_FRAMES}",
                          f"input {what} up"],
                wait + MOUSE_HOLD_FRAMES)
    if what.startswith("chord "):
        codes = what.split()[1:]
        downs = [f"input key {c} down" for c in codes]
        ups = [f"input key {c} up" for c in reversed(codes)]
        return downs + [f"run frames={KEY_HOLD_FRAMES}"] + ups, KEY_HOLD_FRAMES
    return [f"input {what} down", f"run frames={KEY_HOLD_FRAMES}",
            f"input {what} up"], KEY_HOLD_FRAMES


def _kill_pg(pid):
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        pass


def _invoke(argv, tmp, timeout):
    env = dict(os.environ)
    for k in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
        env[k] = str(tmp / "xdg")
    run_dir = tmp / "run"
    run_dir.mkdir(mode=0o700, exist_ok=True)
    env["XDG_RUNTIME_DIR"] = str(run_dir)
    # The real SDL video driver aborts when many instances start at once;
    # dummy video still renders screenshots. Audio stays real: a dummy audio
    # driver changes emulation timing.
    env.setdefault("SDL_VIDEODRIVER", "dummy")
    proc = subprocess.Popen(
        argv, env=env, cwd=tmp, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, start_new_session=True)
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
        return stdout, stderr, proc.returncode, False
    except subprocess.TimeoutExpired:
        _kill_pg(proc.pid)
        stdout, stderr = proc.communicate()
        return _text(stdout), _text(stderr), -9, True
    except BaseException:
        _kill_pg(proc.pid)
        proc.wait()
        raise


def _records(stdout):
    for line in stdout.splitlines():
        if line.startswith("{"):
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def _text(b):
    if b is None:
        return ""
    return b.decode(errors="replace") if isinstance(b, bytes) else b


class _Reader:
    """Builds a run's samples and events from the emulator's records."""

    def __init__(self, shots, names, eb, alert_peek):
        self.samples, self.events = [], []
        self.max_cyl = [-1] * MAX_DRIVES
        self.display, self.boxes = None, []
        self._shots, self._names, self._eb = shots, names, eb
        self.sys_copper = 0
        self._prev_shot, self._prev_png = "", b""
        self._eb_ok = False
        self._box_cache = {}
        self._commands = {"status": self._status,
                          "disk autoswap status": self._last_dma,
                          "disk status": self._disk_status,
                          "display status": self._display,
                          "peek 4 4": self._execbase,
                          alert_peek: self._alert}

    def read(self, rec):
        if "event" in rec:
            if "inserted" in rec:
                rec["disk"] = self._names.get(rec["inserted"])
            self.events.append(rec)
            return
        cmd, res = rec.get("cmd") or "", rec.get("result") or {}
        if cmd.startswith("disk insert"):
            self._inserted(res)
        elif cmd in self._commands:
            self._commands[cmd](res)

    def _status(self, res):
        if not res:
            return
        png = self._shots / f"{len(self.samples):04d}.png"
        data = png.read_bytes() if png.exists() else b""
        shot = hashlib.md5(data).hexdigest() if data else ""
        box = _box(data, shot, self._box_cache)
        cop1lc = int(res["cop1lc"], 16) if "cop1lc" in res else 0
        diff_pm = (None if box
                   else self._os_diff_permille(data, shot, cop1lc, res["dmacon"]))
        if data:
            self._prev_shot, self._prev_png = shot, data
        self.samples.append(Sample(res["frame"], int(res["pc"], 16),
                                   res["dmacon"], res["bplcon0"],
                                   res.get("resets", 0),
                                   os.path.basename(res.get("df0", "")), shot,
                                   box=box,
                                   cop1lc=cop1lc,
                                   cop2lc=int(res["cop2lc"], 16) if "cop2lc" in res else 0,
                                   bpl_active=bool(res.get("bpl_active")),
                                   color_raster=_color_raster_bytes(data, res),
                                   diff_permille=diff_pm))

    def _os_diff_permille(self, data, shot, cop1lc, dmacon):
        if not self._prev_png or not data:
            return None
        if shot == self._prev_shot or not _is_sys_copper(cop1lc, self.sys_copper):
            return None
        if (dmacon & 0x200) and (dmacon & 0x00F):
            return None
        return rastershot.diff_permille(self._prev_png, data)

    def _last_dma(self, res):
        if self.samples:
            self.samples[-1].last_dma = res.get("last_dma", -1)

    def _inserted(self, res):
        if res.get("ok"):
            self.events.append({
                "event": "scheduled-swap",
                "frame": self.samples[-1].frame if self.samples else 0,
                "inserted": res.get("inserted"),
                "disk": self._names.get(res.get("inserted"))})

    def _disk_status(self, res):
        units = res.get("units", [])
        if self.samples:
            self.samples[-1].cyls = [d.get("cyl", -1) for d in units]
        for u, d in enumerate(units[:MAX_DRIVES]):
            if d.get("motor"):
                self.max_cyl[u] = max(self.max_cyl[u], d.get("cyl", -1))

    def _display(self, res):
        if "modes" in res:
            self.display = res
            self.boxes.append(res.get("screen", {}).get("box"))

    def _execbase(self, res):
        self._eb_ok = _peek_long(res) == self._eb

    def _alert(self, res):
        # Only trusted while $4 still points at the ExecBase the ROM
        # built; a demo that took the machine over owns that memory.
        if self.samples and self._eb_ok:
            self.samples[-1].alert = _peek_long(res)


def _parse(ran, shots, names, eb, alert_peek, sys_copper=0):
    """The RunLog of a finished run. ``ran`` is what _invoke returned,
    ``names`` the disk number of each swap-list path."""
    stdout, stderr, rc, timed_out = ran
    reader = _Reader(shots, names, eb, alert_peek)
    reader.sys_copper = sys_copper
    for rec in _records(stdout):
        reader.read(rec)
    pngs = sorted(shots.glob("*.png"))
    last = pngs[-1].read_bytes() if pngs else b""
    return RunLog(reader.samples, reader.events, rc, timed_out, stderr[-600:],
                  last, reader.max_cyl, reader.display, reader.boxes,
                  sys_copper)


# Alert boxes sit in the top 140 scanlines (decoded bounded by alertshot.box),
# so even a Guru pushed over a busy demo screen (>20 KB PNG) can be inspected.
BOX_MAX_PNG = 250000


def _box(data, shot, cache):
    """Is the screenshot a Guru Meditation, task-held requester, or Kickstart
    Insert-Floppy screen? Decoded once per distinct screen."""
    if shot not in cache:
        cache[shot] = (alertshot.box(data)
                       if 0 < len(data) <= BOX_MAX_PNG else "")
    return cache[shot]


def _is_sys_copper(cop1lc, sys_copper):
    if not sys_copper:
        return False
    return cop1lc == sys_copper if isinstance(sys_copper, int) else cop1lc in sys_copper


def _color_raster_bytes(data, status):
    dmacon = status.get("dmacon", 0)
    display_dma = bool(dmacon & 0x200) and bool(dmacon & (0x100 | 0x20))
    return (not status.get("bpl_active")
            and not display_dma
            and bool(data) and rastershot.visible(data))


def _color_raster(png, status):
    """Color-register and direct-BPLxDAT graphics need no sprite or bitplane DMA.

    Mid-frame bitplanes disqualify the snapshot too. Measure pixels only
    for this unusual DMA state; ordinary OS screens use bitplane DMA.
    """
    return _color_raster_bytes(png.read_bytes() if png.exists() else b"", status)


def _peek_long(res):
    h = res.get("hex") or ""
    return int(h[:8], 16) if len(h) >= 8 else None
