"""Test Amiga demos from ``data/amiga`` under the Demokick ROM.

Reuses ``demoscene-metadata``'s resolved entries (machine preset, boot kind,
executable/script ``run``, ``assign``, disk order, and timed swap/key
``events``), adapting only what Demokick needs:

- Single ROM: ``demokick.rom`` for every preset (1.2 / 1.3 / 3.0 / 3.1).
- Fast RAM: ``z3mem_size=N`` -> ``addmem2=0x08000000,0x...`` (Demokick probes
  the 32-bit fast RAM bank directly without Zorro autoconfig).
- Hard-drive variants: staged with libraries + ``s/startup-sequence``
  (using Demokick's built-in ``Assign`` and ``Stack``), packed into a
  conforming RDB FFS/OFS ``.hdf``, and mounted on Gayle IDE
  (``ide0_mainboard`` + ``chipset_compatible=A600``/``A1200``).
"""

import dataclasses
import hashlib
import multiprocessing
import os
import pathlib
import random
import re
import shutil
import tempfile
import threading
import time
import traceback

from ..core import entries as core_entries
from ..core.errors import BadEntry, CannotPlay
from ..core.expected import parse as parse_expected
from ..core.export import default_machine
from . import (config, demokick_telemetry, emulator, hdf,
               machines, media, player, verdict, workbench)
from . import demokick_store
from .demokick_store import DB, DEFAULT_DB, TestResult  # noqa: F401
from .demokick_telemetry import (  # noqa: F401
    DB_ERR, DB_MAGIC, DB_STEP_RUN, GURU_MAGIC, PARK_PC,
)

DEFAULT_ROM = config.DEMOKICK_ROM

_Z3_RE = re.compile(r"^z3mem_size=(\d+)[ \t]*$", re.MULTILINE)
_CPU_SPEED_MAX_RE = re.compile(r"^cpu_speed=max[ \t]*$", re.MULTILINE)
_JIT_PREFIXES = ("cachesize=", "comp_", "compfpu=")

_bare_cache = {}
_bare_lock = threading.Lock()


def _has_jit(machine):
    """True when ``machine`` enables UAE JIT compilation."""
    return "cachesize=" in machine.uae


def _rom_md5(rom_path):
    h = hashlib.md5()
    with open(rom_path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _adapt_uae(machine, is_hd, no_jit=False):
    """Adapt ``machines.uae_text(machine)`` for Demokick."""
    text = machines.uae_text(machine)

    def _z3_to_addmem2(m):
        mb = int(m.group(1))
        return f"addmem2=0x08000000,0x{mb * 0x100000:x}"

    text = _Z3_RE.sub(_z3_to_addmem2, text)
    if no_jit:
        text = "".join(
            line for line in text.splitlines(keepends=True)
            if not line.startswith(_JIT_PREFIXES))
        # Empirical: keep cpu_speed=real without cpu_throttle=500.0; adding
        # cpu_throttle=500.0 re-triggers 68060 floppy vec4@00000008 zero-slides.
        text = _CPU_SPEED_MAX_RE.sub("cpu_speed=real", text)
        text += "cachesize=0\n"
    if is_hd and "chipset_compatible=" not in text:
        compat = "A1200" if machine.aga else "A600"
        text += f"chipset_compatible={compat}\n"
    return text


def _bare(machine, kind, rom_path, no_jit=False):
    """``(ExecBase, COP1LC, COP2LC)`` of ``machine`` on a bare Demokick boot."""
    key = (str(rom_path), machine.name, kind == "hd", no_jit)
    with _bare_lock:
        if key not in _bare_cache:
            with tempfile.TemporaryDirectory(prefix="demokick-eb-") as t:
                tmp = pathlib.Path(t)
                cfg = tmp / "machine.uae"
                cfg.write_text(
                    _adapt_uae(machine, kind == "hd", no_jit=no_jit)
                    + f"kickstart_rom_file={rom_path}\n"
                    + f"rndseed={emulator.DEFAULT_SEED}\n"
                    + "nr_floppies=0\n"
                    + "".join(f"floppy{i}type=-1\n"
                              for i in range(emulator.MAX_DRIVES))
                )
                out = emulator._invoke(
                    [str(config.AMIBERRY), "-f", str(cfg),
                     "--dbg", "warp on", "--dbg", "run frames=300",
                     "--dbg", "peek 4 4", "--dbg", "status"], tmp, 120)[0]
                said = {r.get("cmd"): r["result"]
                        for r in emulator._records(out) if "result" in r}
                _bare_cache[key] = (
                    emulator._said(said, "peek 4 4", "hex", 8, machine),
                    emulator._said(said, "status", "cop1lc", None, machine),
                    emulator._said(said, "status", "cop2lc", None, machine),
                )
        return _bare_cache[key]


def _write_startup_sequence(root, machine, command, assign):
    s = workbench.subdir(root, "s")
    if s is None:
        raise CannotPlay("no place for startup-sequence: file named S")
    s.mkdir(exist_ok=True)
    cmd = command.removeprefix(f"{workbench.GO_ON}\n")
    renames = workbench.shorten_long_names(root)
    for old, new in sorted(renames, key=lambda pair: len(pair[0]), reverse=True):
        cmd = re.sub(re.escape(old), lambda _: new, cmd, flags=re.I)
    prefix = workbench.assign_lines(assign, cmd="Assign")
    if machine.aga and machine.fast_ram:
        prefix += "Stack 131072\n"
    startup = s / "startup-sequence"
    workbench.unlink_case_clash(s, startup)
    startup.write_text(prefix + cmd, encoding="latin-1", errors="replace")
    return renames


def _stage_hd(root, ready, assign, ffs=True):
    """Stage ``ready.variant.root`` into ``root`` and return ``(hdf_path, renames)``."""
    shutil.copytree(ready.variant.root, root, symlinks=False)
    workbench.stage_sysdirs(root, ready.variant.sysdirs)
    workbench.stage_assigned_subdirs(root, assign)
    workbench.prepare_libraries(root, all_libs=True, ks1=not ready.machine.aga)
    workbench.stage_devs(root, all_libs=True)
    if ready.machine.aga:
        workbench.stage_fonts(root)
        workbench.stage_datatypes(root)
        workbench.stage_ahi(root)
    if ready.variant.command is not None:
        renames = _write_startup_sequence(root, ready.machine, ready.variant.command, assign)
    else:
        renames = workbench.shorten_long_names(root)
    hdf_path = root.parent / "dh0.hdf"
    try:
        hdf.write_hdf(root, hdf_path, volname="Demo", ffs=ffs)
    except ValueError as e:
        raise CannotPlay(f"hdf build failed: {e}") from None
    return hdf_path, renames


def _hd_lines(ready, tmp, assign, ffs):
    lines = ["nr_floppies=0\n"]
    lines += [f"floppy{i}type=-1\n" for i in range(emulator.MAX_DRIVES)]
    hdf_path, renames = _stage_hd(tmp / "hd", ready, assign, ffs=ffs)
    lines.append(f'hardfile2=rw,DH0:"{hdf_path}",0,0,0,512,0,,ide0_mainboard\n')
    return lines, renames


def _stage_floppy_libraries(ready, adf):
    """Put the libraries the entry ``requires`` into ``Libs`` of disk ``adf``:
    a floppy has no Workbench to supply them, and a packed program does not
    name them in its files for the staging scan to find."""
    for req in ready.entry.get("requires", ()):
        if not req.endswith(".library"):
            continue
        lib = workbench.find_library(req, ks1=not ready.machine.aga)
        if lib is None:
            raise CannotPlay(f"{req} is not in the libraries to stage")
        try:
            media.add_file_to_adf(adf, lib, "Libs")
        except OSError as e:
            raise CannotPlay(str(e)) from None


def _uae_config(ready, tmp, opts, assign=()):
    drives = ready.entry.get("drives", 1)
    lines = [
        _adapt_uae(ready.machine, ready.variant.kind == "hd", no_jit=opts.no_jit),
        f"kickstart_rom_file={opts.rom_path}\n",
        f"rndseed={opts.seed}\n",
    ]
    if ready.variant.kind == "floppy":
        media_lines, copies = emulator.floppy_uae_lines(ready.variant, tmp, drives)
        _stage_floppy_libraries(ready, copies[0])
        renames = []
    else:
        media_lines, renames = _hd_lines(ready, tmp, assign, opts.ffs)
        copies = []
    return "".join(lines + media_lines), copies, renames


def ready_demokick(prod, entry, default):
    """Resolve ``entry`` for Demokick without checking Kickstart ROM files."""
    name = entry.get("machine", default)
    if name not in machines.BY_NAME:
        raise BadEntry(f"no machine {name!r}")
    machine = machines.BY_NAME[name]
    if not 1 <= entry.get("drives", 1) <= emulator.MAX_DRIVES:
        raise BadEntry(f"no machine with {entry['drives']} drives")
    workbench.require_libs()
    player.actions(entry)
    return player.Ready(entry, machine, player._variant_of(prod, entry))


EXTENDED_LOAD_FRAMES = 22000
NO_JIT_EXTENDED_LOAD_FRAMES = 25000
DEFAULT_INTERVAL = 251  # odd/prime avoids 25 Hz (period-2) strobe aliasing
EARLY_PROBE_FRAMES = 300
EARLY_PROBE_LONG_FRAMES = 550
EARLY_PROBE_LONGER_FRAMES = 900
EARLY_PROBE_INTERVAL = 25
FLOPPY_RETRY_SEED = 2


def _extended_load_limit(machine, opts):
    if opts.no_jit and _has_jit(machine):
        return NO_JIT_EXTENDED_LOAD_FRAMES
    return EXTENDED_LOAD_FRAMES


def _should_extend_outcome(out, max_frames, rom_path=None):
    if out.verdict_obj.verdict != "no-activity" or out.crash is not None:
        return False
    if out.run_frames >= max_frames or not out.log.samples:
        return False
    if out.log.samples[-1].pc == PARK_PC or out.sseq_retry > 0:
        return False
    return (demokick_telemetry.active_floppy_loader(out.log, out.run_frames, out.db_res)
            or demokick_telemetry.active_hd_loader(
                out.log,
                demokick_telemetry.hd_wait_drq_range(rom_path) if rom_path else None)
            or demokick_telemetry.active_cpu_precalc(out.log))


@dataclasses.dataclass(frozen=True)
class _RunOpts:
    rom_path: str
    frames: int = None
    seed: int = emulator.DEFAULT_SEED
    patient: bool = False
    ffs: bool = True
    no_jit: bool = False
    interval: int = DEFAULT_INTERVAL


@dataclasses.dataclass(frozen=True)
class _AttemptOutcome:
    log: object
    verdict_obj: object
    verdict_str: str
    crash: object
    guru: object
    sseq_retry: int
    dos_lastrc: object
    db_res: object
    run_frames: int
    extended: bool
    jit_retried: bool = False
    seed_retried: bool = False
    crash_frame: object = None

    def is_clean(self):
        return self.crash is None and self.verdict_str in player.RAN


def _with_guru_peeks(cmds):
    """Insert Demokick's GURU_REC peek after each ``status`` so mid-run halts
    still yield the latest GURU_REC."""
    out = []
    for c in cmds:
        out.append(c)
        if c == "status":
            out.append(demokick_telemetry.GURU_PEEK_CMD)
    return out


_SLOW_TIMEOUT_MACHINES = frozenset(("a1200_030", "a1200_030_fast", "a1200_060", "a1200_060_ks31"))

# Slow-world ExecBase ($C00276) bottoms at $C00000 (-630). Demokick's
# .chk_linef handler (rom/exec_intr.asm) intercepts Line-F (vec 11) at exact
# 6-byte LVO slots in [-6*155, -6*106] ($BFFED4..$BFFFFA) and dispatches them
# to exec_lvo_tail (e.g. CacheControl -648 -> RetZero) without guruing.
_EXECBASE_SLOW = 0xC00276
_EXEC_LVO_TAIL_LO = _EXECBASE_SLOW - 6 * 155
_EXEC_LVO_TAIL_HI = _EXECBASE_SLOW - 6 * 106


def _is_handled_slow_exec_linef(event, eb):
    if eb != _EXECBASE_SLOW or event.get("event") != "exception" or event.get("vec") != 11:
        return False
    raw_pc = event.get("pc")
    try:
        pc = int(raw_pc, 16) if isinstance(raw_pc, str) else int(raw_pc)
    except (TypeError, ValueError):
        return False
    return _EXEC_LVO_TAIL_LO <= pc <= _EXEC_LVO_TAIL_HI and (_EXECBASE_SLOW - pc) % 6 == 0


def _run_timeout(machine, run_frames):
    """Wall-clock timeout (seconds), doubled for heavier 68030/68060 presets."""
    base = 60 + run_frames // 50
    return base * 2 if machine.name in _SLOW_TIMEOUT_MACHINES else base


def _system_coppers(syscop, syscop2, dos_cop):
    syscops = frozenset(c for c in (syscop, dos_cop) if c) or syscop
    syscops2 = frozenset(c for c in (syscop, syscop2, dos_cop) if c) or 0
    return syscops, syscops2


def _run_once(ready, run_frames, acts, opts):
    """Execute one Demokick Amiberry batch run and parse all telemetry."""
    assign = tuple((ready.entry.get("assign") or {}).items())
    drives = ready.entry.get("drives", 1)
    eb, syscop, syscop2 = _bare(ready.machine, ready.variant.kind, opts.rom_path,
                                no_jit=opts.no_jit)
    timeout = _run_timeout(ready.machine, run_frames)
    alert_peek = f"peek {eb + emulator.LAST_ALERT:x} 4"
    with tempfile.TemporaryDirectory(prefix="demokick-") as t:
        tmp = pathlib.Path(t)
        text, disks, renames = _uae_config(ready, tmp, opts, assign=assign)
        cfg = tmp / "machine.uae"
        cfg.write_text(text)
        shots = tmp / "shots"
        shots.mkdir()
        emu_opts = emulator.Options(
            drives=drives, play=tuple(acts), detect=False,
            seed=opts.seed, assign=assign)
        swaps = disks[min(drives, len(disks)):]
        play_cmds = emulator._play(
            run_frames, opts.interval, alert_peek, shots, disks, emu_opts)
        cmds = ["warp on", emulator._autoswap(emu_opts)] + _with_guru_peeks(play_cmds)
        cmds += list(demokick_telemetry.END_PEEK_CMDS)
        argv = [str(config.AMIBERRY), "-f", str(cfg)]
        argv += [f"-diskswapper={d}" for d in swaps]
        for c in cmds:
            argv += ["--dbg", c]
        ran = emulator._invoke(argv, tmp, timeout)
        names = {str(d): i + 1 for i, d in enumerate(disks)}
        dos_cop = demokick_telemetry.parse_dos_coplist(ran[0])
        syscops, syscops2 = _system_coppers(syscop, syscop2, dos_cop)
        log = emulator._parse(ran, shots, names, eb, alert_peek, syscops)
        log.system_copper2 = syscops2
        guru, guru_frame = demokick_telemetry.parse_guru_onset(ran[0])
        if guru is not None and guru_frame is not None:
            guru["frame"] = guru_frame
        if guru is None and log.events:
            log.events = [e for e in log.events
                          if not _is_handled_slow_exec_linef(e, eb)]
        sseq_retry = demokick_telemetry.parse_sseq_retry(ran[0])
        dos_lastrc = demokick_telemetry.parse_dos_lastrc(ran[0])
        db_res = demokick_telemetry.parse_db_results(ran[0])
        log.park_pc = PARK_PC
        log.park_ok = demokick_telemetry.is_clean_park(db_res, dos_lastrc)
        log.fast_boot = (ready.variant.kind == "hd")
        log.stdout_bytes = db_res["stdout_bytes"] if db_res else 0
        log.shortened = renames
        return log, guru, sseq_retry, dos_lastrc, db_res


def _effective_opts(opts, machine, kind):
    if opts.no_jit:
        return opts
    if kind == "floppy" and _has_jit(machine):
        return dataclasses.replace(opts, no_jit=True)
    return opts


def _resolve_guru(v, guru):
    crash = v.crash
    verdict_str = v.verdict
    if guru is None:
        return verdict_str, crash
    if crash is None or crash.startswith("exc:"):
        crash = demokick_telemetry.format_guru(guru)
    if v.crash is None:
        verdict_str = "works-then-crash" if v.alive >= verdict.WORKS_ALIVE else "crash"
    return verdict_str, crash


_EARLY_PROBE_WINDOWS = (EARLY_PROBE_FRAMES, EARLY_PROBE_LONG_FRAMES,
                        EARLY_PROBE_LONGER_FRAMES)


def _early_probe_window(out, opts, has_inserts):
    if has_inserts or opts.interval <= EARLY_PROBE_INTERVAL:
        return 0
    if out.verdict_obj.verdict != "no-activity" or out.crash is not None:
        return 0
    if not out.log.park_ok:
        return 0
    return next((w for s, w in zip(out.log.samples, _EARLY_PROBE_WINDOWS)
                 if s.pc == PARK_PC), 0)


def _probe_early_park(ready, acts, opts, fallback):
    probe_frames = _early_probe_window(fallback, opts, False)
    probe_opts = dataclasses.replace(opts, interval=EARLY_PROBE_INTERVAL)
    log, guru, sseq_retry, dos_lastrc, db_res = _run_once(
        ready, probe_frames, acts, probe_opts)
    v = verdict.classify_early_park(log)
    if v is None or guru is not None:
        return fallback
    return _AttemptOutcome(
        log, v, v.verdict, None, None, sseq_retry,
        dos_lastrc, db_res, probe_frames, False)


def _can_retry_no_jit(machine, opts):
    return not opts.no_jit and _has_jit(machine)


def _run_attempt(ready, run_frames, acts, opts):
    log, guru, sseq_retry, dos_lastrc, db_res = _run_once(
        ready, run_frames, acts, opts)
    expected = max(1, (run_frames + opts.interval - 1) // opts.interval)
    v = verdict.classify(log, expected)
    verdict_str, crash = _resolve_guru(v, guru)
    crash_frame = v.crash_frame if v.crash_frame is not None else (guru.get("frame") if guru else None)
    resolved = dataclasses.replace(
        v, verdict=verdict_str, crash=crash, crash_frame=crash_frame)
    adjusted = verdict.apply_entry(
        resolved, log, ready.entry, kind=ready.variant.kind)
    return _AttemptOutcome(
        log, adjusted, adjusted.verdict, adjusted.crash, guru, sseq_retry,
        dos_lastrc, db_res, run_frames, False, crash_frame=adjusted.crash_frame)


def _run_with_extensions(ready, acts, opts, base_frames):
    has_inserts = any(what == "insert" for _, what, _ in acts)
    out = _run_attempt(ready, base_frames, acts, opts)
    if _early_probe_window(out, opts, has_inserts):
        return _probe_early_park(ready, acts, opts, out)
    max_frames = _extended_load_limit(ready.machine, opts)
    if not has_inserts and _should_extend_outcome(out, max_frames, rom_path=opts.rom_path):
        return dataclasses.replace(
            _run_attempt(ready, max_frames, acts, opts), extended=True)
    return out


def _maybe_retry_seed(ready, acts, opts, out):
    if ready.variant.kind != "floppy" or opts.seed != emulator.DEFAULT_SEED:
        return out
    if out.log.timed_out or out.is_clean():
        return out
    retry_opts = dataclasses.replace(opts, seed=FLOPPY_RETRY_SEED)
    retry = _run_with_extensions(ready, acts, retry_opts, out.run_frames)
    if retry.log.timed_out or not retry.is_clean():
        return out
    return dataclasses.replace(retry, seed_retried=True)


def _execute_attempts(ready, acts, opts):
    base_frames = player.frames_of(ready.entry, patient=opts.patient)
    run_frames = max(opts.frames, base_frames) if opts.frames else base_frames
    opts = _effective_opts(opts, ready.machine, ready.variant.kind)
    out = _run_with_extensions(ready, acts, opts, run_frames)
    if out.crash is not None and _can_retry_no_jit(ready.machine, opts):
        retry_opts = dataclasses.replace(opts, no_jit=True)
        retry = _run_with_extensions(ready, acts, retry_opts, run_frames)
        if not retry.log.timed_out:
            return dataclasses.replace(retry, jit_retried=True)
    return _maybe_retry_seed(ready, acts, opts, out)


def _park_reason(db_res, dos_lastrc):
    if db_res and db_res["magic"] == DB_ERR:
        return f"park:boot-err:step{db_res['step']}"
    if db_res and db_res["programs_run"] == 0:
        return "park:no-program"
    rc = dos_lastrc if dos_lastrc else (db_res["last_rc"] if db_res else 0)
    if rc:
        return f"park:rc={rc}"
    return "park:script-complete"


def _failure_reason(out, passed, inserts, took):
    """Causal failure reason: pass -> crash -> park -> verdict -> disk-not-loaded."""
    if passed:
        return "pass"
    if out.crash:
        return f"crash:{out.crash}"
    last_s = out.log.samples[-1] if out.log.samples else None
    if last_s and last_s.pc == PARK_PC:
        return _park_reason(out.db_res, out.dos_lastrc)
    if out.verdict_str not in player.RAN:
        return out.verdict_str
    if not all(took):
        missed = [k + 1 for (_, k, _), ok in zip(inserts, took) if not ok]
        return f"disk-not-loaded:{missed}"
    return out.verdict_str


def _build_detail(out, ready, acts, took):
    last_s = out.log.samples[-1] if out.log.samples else None
    halt_ev = next((e for e in out.log.events if e.get("event") == "halt"), None)
    return {
        "frames": out.run_frames,
        "extended": out.extended,
        "jit_retried": out.jit_retried,
        "seed_retried": out.seed_retried,
        "samples": len(out.log.samples),
        "alive": out.verdict_obj.alive,
        "verdict": out.verdict_str,
        "crash": out.crash,
        "crash_frame": out.crash_frame,
        "guru": out.guru,
        "dos_lastrc": out.dos_lastrc,
        "sseq_retry": out.sseq_retry,
        "db_results": out.db_res,
        "loaded": took,
        "returncode": out.log.returncode,
        "timed_out": out.log.timed_out,
        "last_pc": f"{last_s.pc:08x}" if last_s else None,
        "halt_pc": halt_ev.get("pc") if halt_ev else None,
        "last_dmacon": f"{last_s.dmacon:04x}" if last_s else None,
        "bpl_active": bool(last_s.bpl_active) if last_s else False,
        "bpl_active_frames": sum(1 for s in out.log.samples if s.bpl_active),
        "resets": last_s.resets if last_s else 0,
        "events": out.log.events,
        "has_assign": bool(ready.entry.get("assign")),
        "has_events": bool(acts),
        "run": ready.entry.get("run"),
        "shortened": [[o, n] for o, n in getattr(out.log, "shortened", ())],
    }


def play_one(prod_id, entry, default, rom_path, *, frames=None,
             seed=emulator.DEFAULT_SEED, patient=False, ffs=True,
             no_jit=False, interval=DEFAULT_INTERVAL):
    """Run one production entry under Demokick and return a ``TestResult``."""
    t0 = time.monotonic()
    title = entry.get("title", "")
    machine_name = entry.get("machine", default)
    kind = "unknown"
    opts = _RunOpts(str(rom_path), frames, seed, patient, ffs, no_jit, interval)
    try:
        ready = ready_demokick(prod_id, entry, default)
        machine_name, kind = ready.machine.name, ready.variant.kind
        acts = player.actions(ready.entry, keys=True, patient=opts.patient)
        out = _execute_attempts(ready, acts, opts)
    except (CannotPlay, BadEntry) as e:
        return TestResult(
            prod_id, title, machine_name, kind, False, "error",
            None, str(e), 0, time.monotonic() - t0, {"error": str(e)})

    inserts = [(f, *arg) for f, what, arg in acts if what == "insert"]
    took = player.loaded(out.log.samples, [(f, unit) for f, _, unit in inserts])
    passed = out.verdict_str in player.RAN and out.crash is None and all(took)
    reason = _failure_reason(out, passed, inserts, took)
    detail = _build_detail(out, ready, acts, took)
    return TestResult(
        prod_id, title, machine_name, kind, passed, out.verdict_str,
        out.crash, reason, out.verdict_obj.alive, time.monotonic() - t0, detail)


def _expected_todo(all_e, playable, canary_only):
    exp = parse_expected(config.EXPECTED.read_text(), set(all_e))
    return {p: playable[p] for p, case in exp.items()
            if p in playable and case.expect == "plays"
            and (not canary_only or case.canary)}


def _filter_entries(todo, default, machine_filter, assign_only):
    if machine_filter:
        want = set(machine_filter)
        todo = {p: e for p, e in todo.items()
                if e.get("machine", default) in want}
    if assign_only:
        todo = {p: e for p, e in todo.items() if e.get("assign")}
    return sorted(todo.items())


def _slice_entries(items, limit, sample, seed):
    if sample and sample < len(items):
        items = sorted(random.Random(seed).sample(items, sample))
    return items[:limit] if limit else items


def _playable_entries(data):
    all_e = core_entries.all_entries(data)
    default = default_machine(data)
    playable = {p: e for p, e in all_e.items()
                if "result" not in e and e.get("works_on_demokick") is not False}
    return all_e, playable, default


def report(db_path=DEFAULT_DB, log=print, *, data_dir=None):
    data_dir = config.DATA_DIR if data_dir is None else data_dir
    _, playable, default = _playable_entries(data_dir)
    return demokick_store.report(
        db_path, log=log, active_entries=playable, default_machine=default)


def _select_entries(data, *, ids=None, machine_filter=None, expected_only=False,
                    canary_only=False, assign_only=False, limit=None,
                    sample=None, seed=1):
    all_e, playable, default = _playable_entries(data)
    if ids:
        todo = {p: playable[p] for p in ids if p in playable}
    elif expected_only or canary_only:
        todo = _expected_todo(all_e, playable, canary_only)
    else:
        todo = playable
    items = _filter_entries(todo, default, machine_filter, assign_only)
    return _slice_entries(items, limit, sample, seed), default


def _worker(args):
    prod_id, entry, default, opts = args
    try:
        return play_one(prod_id, entry, default, opts.rom_path, frames=opts.frames,
                        seed=opts.seed, patient=opts.patient, ffs=opts.ffs,
                        no_jit=opts.no_jit, interval=opts.interval)
    except Exception as e:  # noqa: BLE001 - isolate single bad entry in pool
        return TestResult(
            prod_id, entry.get("title", ""), entry.get("machine", default),
            "unknown", False, "error", None,
            f"worker-error:{type(e).__name__}: {e}", 0, 0.0,
            {"error": traceback.format_exc()})


def _prewarm_bare(items, default, rom_path, no_jit):
    """Pre-populate ``_bare_cache`` before forking workers."""
    seen = set()
    for _, entry in items:
        name = entry.get("machine", default)
        if name in seen or name not in machines.BY_NAME:
            continue
        seen.add(name)
        m = machines.BY_NAME[name]
        floppy_no_jit = no_jit or _has_jit(m)
        _bare(m, "floppy", str(rom_path), no_jit=floppy_no_jit)
        _bare(m, "hd", str(rom_path), no_jit=no_jit)
        if not no_jit and _has_jit(m):
            _bare(m, "hd", str(rom_path), no_jit=True)


@dataclasses.dataclass(frozen=True)
class _PoolStats:
    done: int
    passed: int
    total: int


@dataclasses.dataclass(frozen=True)
class _DbTarget:
    path: object
    rom_md5: str


def _should_log_progress(done_n, total, res):
    return done_n <= 50 or not res.passed or done_n % 50 == 0 or done_n == total


def _log_progress(log, res, stats, t0):
    tag = "PASS" if res.passed else ("ERR " if res.verdict == "error" else "FAIL")
    pct = 100.0 * stats.passed / stats.done
    rate = stats.done / max(1e-3, time.monotonic() - t0)
    eta_m = (stats.total - stats.done) / max(1e-3, rate) / 60.0
    log(f"[{stats.done}/{stats.total} {pct:4.1f}% eta {eta_m:4.1f}m]"
        f" {tag} {res.prod_id} {res.title}"
        f" ({res.machine}/{res.kind}): {res.reason}"
        f" [alive={res.alive}, {res.duration_s:.1f}s]", flush=True)


def _run_pool(work, jobs, db_target, log):
    t0 = time.monotonic()
    done_n = pass_n = fail_n = err_n = 0
    total = len(work)
    with multiprocessing.Pool(processes=jobs) as pool, DB(db_target.path) as db:
        for res in pool.imap_unordered(_worker, work, chunksize=1):
            db.put(res, db_target.rom_md5)
            done_n += 1
            if res.passed:
                pass_n += 1
            elif res.verdict == "error":
                err_n += 1
            else:
                fail_n += 1
            if _should_log_progress(done_n, total, res):
                _log_progress(log, res, _PoolStats(done_n, pass_n, total), t0)
    elapsed = time.monotonic() - t0
    log(f"Done in {elapsed:.1f}s: {pass_n}/{done_n} pass"
        f" ({100.0 * pass_n / done_n:.1f}%), {fail_n} fail, {err_n} error")


def _drop_done(items, db_path, md5, again, default=None):
    if again:
        return items
    with DB(db_path) as db:
        if default is None:
            done = db.done_ids(md5)
            return [(p, e) for p, e in items if p not in done]
        done = db.done_machines(md5)
    return [(p, e) for p, e in items
            if done.get(p) != e.get("machine", default)]


def _resolve_rom(rom):
    rom_path = pathlib.Path(rom or DEFAULT_ROM).resolve()
    if not rom_path.is_file():
        raise CannotPlay(f"no Demokick ROM at {rom_path}")
    return rom_path


def _strict_exit(selected_ids, db_path, md5, log):
    if not selected_ids:
        log("FAIL (--strict): no entries matched selection")
        return 1
    with DB(db_path) as db:
        passed = db.passed_ids(md5)
    bad = sorted(set(selected_ids) - passed)
    if bad:
        log(f"FAIL (--strict): {len(bad)} selected entry(s) did not pass for ROM"
            f" {md5[:8]}: {', '.join(str(p) for p in bad)}")
        return 1
    return 0


def run(*, rom=None, db_path=DEFAULT_DB, ids=None, machines_filter=None,
        expected_only=False, canary_only=False, assign_only=False, limit=None,
        sample=None, jobs=None, frames=None, again=False, patient=False,
        ffs=True, no_jit=False, strict=False, log=print):
    rom_path = _resolve_rom(rom)
    media.require_mirror()
    workbench.require_libs()
    md5 = _rom_md5(rom_path)

    selected, default = _select_entries(
        config.DATA_DIR, ids=ids, machine_filter=machines_filter,
        expected_only=expected_only, canary_only=canary_only,
        assign_only=assign_only, limit=limit, sample=sample)
    selected_ids = [p for p, _ in selected]
    items = _drop_done(selected, db_path, md5, again, default=default)
    if not items:
        log("Nothing to run (all selected entries already recorded for this ROM).")
        return _strict_exit(selected_ids, db_path, md5, log) if strict else 0

    jobs = jobs or max(1, (os.cpu_count() or 4) // 2)
    log(f"Testing {len(items)} demos with {rom_path.name} (md5={md5[:8]})"
        f" using {jobs} jobs (ffs={ffs}, jit={not no_jit})...", flush=True)

    _prewarm_bare(items, default, rom_path, no_jit)
    run_opts = _RunOpts(str(rom_path), frames, emulator.DEFAULT_SEED,
                        patient, ffs, no_jit)
    work = [(p, e, default, run_opts) for p, e in items]
    _run_pool(work, jobs, _DbTarget(db_path, md5), log)
    return _strict_exit(selected_ids, db_path, md5, log) if strict else 0
