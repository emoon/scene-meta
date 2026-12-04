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

import collections
import dataclasses
import hashlib
import json
import multiprocessing
import os
import pathlib
import random
import re
import shutil
import sqlite3
import struct
import tempfile
import threading
import time
import traceback

from ..core import entries as core_entries
from ..core.errors import BadEntry, CannotPlay
from ..core.expected import parse as parse_expected
from ..core.export import default_machine
from . import config, emulator, hdf, machines, media, player, verdict, workbench

DEFAULT_ROM = config.DEMOKICK_ROM
DEFAULT_DB = config.DEMOKICK_DB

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
    # Demokick probes 32-bit fast RAM at FASTBASE ($08000000), not Zorro III.
    def _z3_to_addmem2(m):
        mb = int(m.group(1))
        return f"addmem2=0x08000000,0x{mb * 0x100000:x}"
    text = _Z3_RE.sub(_z3_to_addmem2, text)
    if no_jit:
        text = "".join(
            line for line in text.splitlines(keepends=True)
            if not line.startswith(_JIT_PREFIXES))
        # Without JIT, cpu_speed=max falls back to wall-clock host pacing in
        # Amiberry's custom.cpp; pin deterministic throttled pacing instead.
        text = _CPU_SPEED_MAX_RE.sub("cpu_speed=real\ncpu_throttle=500.0", text)
        text += "cachesize=0\n"
    if is_hd and "chipset_compatible=" not in text:
        # Gayle IDE ($DA0000/$DE1000) requires A600/A1200 chipset personality.
        compat = "A1200" if machine.aga else "A600"
        text += f"chipset_compatible={compat}\n"
    return text


def _bare(machine, kind, rom_path, no_jit=False):
    """``(ExecBase, COP1LC)`` of ``machine`` on a bare Demokick boot."""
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
                    + "".join(f"floppy{i}type=-1\n" for i in range(emulator.MAX_DRIVES))
                )
                out = emulator._invoke(
                    [str(config.AMIBERRY), "-f", str(cfg),
                     "--dbg", "warp on", "--dbg", "run frames=300",
                     "--dbg", "peek 4 4", "--dbg", "status"], tmp, 120)[0]
                said = {r.get("cmd"): r["result"] for r in emulator._records(out)
                        if "result" in r}
                _bare_cache[key] = (
                    emulator._said(said, "peek 4 4", "hex", 8, machine),
                    emulator._said(said, "status", "cop1lc", None, machine),
                )
        return _bare_cache[key]


def _shorten_long_names(root):
    """Rename any host file/dir exceeding the 30-byte Amiga OFS/FFS limit.
    Returns ``[(old_name, new_name), ...]`` so startup-sequence commands
    referencing a renamed executable can be updated."""
    renames = []
    # Bottom-up so renaming a directory doesn't invalidate child paths.
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        d = pathlib.Path(dirpath)
        used = {n.lower() for n in dirnames + filenames}
        for name in sorted(filenames + dirnames):
            raw = name.encode("latin-1", errors="replace")
            if len(raw) <= 30:
                continue
            p = d / name
            stem, dot, ext = name.rpartition(".")
            if not dot or len(ext) > 8:
                stem, ext = name, ""
            suffix = f".{ext}" if ext else ""
            idx = 0
            while True:
                tag = f"~{idx}" if idx else ""
                keep = 30 - len(suffix) - len(tag)
                cand = f"{stem[:max(1, keep)]}{tag}{suffix}"
                if cand.lower() not in used:
                    break
                idx += 1
            used.add(cand.lower())
            p.rename(d / cand)
            renames.append((name, cand))
    return renames


def _stage_hd(root, machine, variant, assign, ffs=True):
    """Stage ``variant.root`` into ``root`` and return the path to a built
    RDB HDF image in ``root.parent / 'dh0.hdf'``."""
    shutil.copytree(variant.root, root, symlinks=False)
    ks1 = not machine.aga
    workbench.prepare_libraries(root, all_libs=True, ks1=ks1)
    # Copy optional system devices (e.g. narrator.device).
    libs_dir = config.LIBS_DIR
    if libs_dir.is_dir():
        src_devs = workbench._subdir(libs_dir, "devs")
        dst_devs = workbench._subdir(root, "devs")
        if src_devs is not None and src_devs.is_dir() and dst_devs is not None:
            have = ({p.name.lower() for p in dst_devs.iterdir()}
                    if dst_devs.is_dir() else set())
            for dev in sorted(src_devs.iterdir()):
                if dev.is_file() and dev.name.lower() not in have:
                    dst_devs.mkdir(exist_ok=True)
                    shutil.copyfile(dev, dst_devs / dev.name)
                    have.add(dev.name.lower())

    if variant.command is not None:
        s = workbench._subdir(root, "s")
        if s is None:
            raise CannotPlay("no place for startup-sequence: file named S")
        s.mkdir(exist_ok=True)
        cmd = variant.command
        # Strip scenemeta-go-on prefix if media.py prepended it: Demokick's
        # startup-sequence interpreter never aborts on a failed command.
        if cmd.startswith(f"{workbench.GO_ON}\n"):
            cmd = cmd[len(workbench.GO_ON) + 1:]
        renames = _shorten_long_names(root)
        for old, new in renames:
            cmd = cmd.replace(old, new)
        prefix = workbench.assign_lines(assign, cmd="Assign")
        if machine.aga and machine.fast_ram:
            prefix += "Stack 131072\n"
        startup = s / "startup-sequence"
        for entry in s.iterdir():
            if entry.name.lower() == startup.name and entry != startup:
                entry.unlink()
        startup.write_text(prefix + cmd, encoding="latin-1")
    else:
        _shorten_long_names(root)

    hdf_path = root.parent / "dh0.hdf"
    try:
        hdf.write_hdf(root, hdf_path, volname="Demo", ffs=ffs)
    except ValueError as e:
        raise CannotPlay(f"hdf build failed: {e}") from None
    return hdf_path


def _uae_config(machine, variant, tmp, rom_path, drives=1,
                seed=emulator.DEFAULT_SEED, assign=(), ffs=True, no_jit=False):
    lines = [
        _adapt_uae(machine, variant.kind == "hd", no_jit=no_jit),
        f"kickstart_rom_file={rom_path}\n",
        f"rndseed={seed}\n",
    ]
    copies = []
    if variant.kind == "floppy":
        for i, d in enumerate(variant.disks):
            dst = tmp / "df" / f"{i}-{os.path.basename(d)}"
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(d, dst)
            copies.append(dst)
        drives = max(1, min(drives, emulator.MAX_DRIVES, len(copies)))
        lines.append("floppy_write_protect=true\n")
        lines.append(f"nr_floppies={drives}\n")
        for i in range(drives):
            lines.append(f"floppy{i}={copies[i]}\n")
        for i in range(drives, emulator.MAX_DRIVES):
            lines.append(f"floppy{i}type=-1\n")
    else:
        lines.append("nr_floppies=0\n")
        for i in range(emulator.MAX_DRIVES):
            lines.append(f"floppy{i}type=-1\n")
        hdf_path = _stage_hd(tmp / "hd", machine, variant, assign, ffs=ffs)
        lines.append(f'hardfile2=rw,DH0:"{hdf_path}",0,0,0,512,0,,ide0_mainboard\n')
    return "".join(lines), copies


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


GURU_MAGIC = 0x47555255
GURU_VEC_BADSSP = 0xBAD55
GURU_VEC_MIN = 2
GURU_VEC_MAX = 47

PARK_PC = 0x500
RETURN_WARN = 5  # AmigaDOS dos/dos.h: 0..4 are non-error (many intros RTS with D0=1)
DB_MAGIC = 0xD05B0007
PB_MAGIC = 0xD05B0100
HB_MAGIC = 0xD05B0200
DB_ERR = 0xDEAD0000
DB_VALID_MAGICS = frozenset((DB_MAGIC, PB_MAGIC, HB_MAGIC))
DB_STEP_RUN = 11

# Bounded loading extension: when a floppy loader is still actively doing
# disk DMA past a launch/loader milestone at the initial cutoff (e.g. 9000f),
# re-run once up to EXTENDED_LOAD_FRAMES (14,000f load + 3,000f observation).
EXTENDED_LOAD_FRAMES = 17000
ACTIVE_DMA_WINDOW = 1000


def _peek_hex(stdout, cmd, min_chars):
    for rec in emulator._records(stdout):
        if rec.get("cmd") == cmd and "result" in rec:
            hexstr = rec["result"].get("hex", "")
            if len(hexstr) >= min_chars:
                return hexstr[:min_chars]
    return ""


def _parse_dos_coplist(stdout):
    """Parse Demokick's DOS_COPLIST ($72C) from Amiberry NDJSON stdout."""
    hexstr = _peek_hex(stdout, "peek 72c 4", 8)
    return int(hexstr, 16) if hexstr else 0


def _parse_sseq_retry(stdout):
    """Parse Demokick's SSEQ_RETRY ($684, word) bootblock re-entry counter."""
    hexstr = _peek_hex(stdout, "peek 684 2", 4)
    return int(hexstr, 16) if hexstr else 0


def _parse_dos_lastrc(stdout):
    """Parse Demokick's DOS_LASTRC ($728, long) CLI return code."""
    hexstr = _peek_hex(stdout, "peek 728 4", 8)
    return int(hexstr, 16) if hexstr else None


def _parse_db_results(stdout):
    """Parse Demokick's DB_RESULTS ($740, 33 longwords) boot summary."""
    hexstr = _peek_hex(stdout, "peek 740 132", 264)
    if not hexstr:
        return None
    words = struct.unpack(">33I", bytes.fromhex(hexstr))
    magic = words[0]
    if magic not in DB_VALID_MAGICS and magic != DB_ERR:
        return None
    return {
        "magic": magic,
        "lines": words[16],
        "ran_path": words[17],
        "ran_c": words[18],
        "unresolved": words[19],
        "not_run": words[20],
        "programs_run": words[21],
        "stdout_bytes": words[23],
        "last_rc": words[29],
        "step": words[32],
    }


def _guru_kind(vec):
    if vec == GURU_VEC_BADSSP:
        return "bad-ssp"
    if GURU_VEC_MIN <= vec <= GURU_VEC_MAX:
        return "vec"
    return "invalid"


def _parse_guru(stdout):
    """Parse Demokick's GURU_REC ($6A4..$6B7) from Amiberry NDJSON stdout."""
    hexstr = _peek_hex(stdout, "peek 6a4 20", 40)
    if not hexstr:
        return None
    magic, vec, pc, sr, addr = struct.unpack(">5I", bytes.fromhex(hexstr))
    if magic != GURU_MAGIC:
        return None
    return {
        "vec": vec,
        "vec_hex": f"{vec:08x}",
        "kind": _guru_kind(vec),
        "pc": f"{pc:08x}",
        "sr": f"{sr:04x}",
        "addr": f"{addr:08x}",
    }


def _format_guru(guru):
    """Format a parsed GURU_REC into a crash reason string."""
    kind = guru.get("kind") or _guru_kind(guru.get("vec", 0))
    if kind == "bad-ssp":
        return f"guru:bad-ssp@{guru['addr']}"
    if kind == "invalid":
        return f"guru:invalid@{guru['pc']}"
    return f"guru:vec{guru['vec']}@{guru['pc']}"


def _is_clean_park(db_res, dos_lastrc):
    """True when Demokick's boot log confirms a clean DOS script completion
    with at least one executed program and a non-warning return code (< 5)."""
    if db_res is None or db_res["magic"] not in DB_VALID_MAGICS:
        return False
    if db_res["programs_run"] < 1 or db_res["not_run"] > 0:
        return False
    if db_res["last_rc"] >= RETURN_WARN:
        return False
    if dos_lastrc is not None and dos_lastrc >= RETURN_WARN:
        return False
    return True


def _should_extend_load(log, v, crash, run_frames, sseq_retry, db_res):
    """True when a floppy run is still actively loading past a launch/loader
    milestone at ``run_frames`` and merits a bounded extension.

    Excludes bootblock retry loops (``sseq_retry > 0`` or head oscillating
    only between tracks 0 and 40 without reaching DOS script execution).
    """
    if v.verdict != "no-activity" or crash is not None:
        return False
    if run_frames >= EXTENDED_LOAD_FRAMES or not log.samples:
        return False
    last_s = log.samples[-1]
    if last_s.pc == PARK_PC:
        return False
    if last_s.last_dma < run_frames - ACTIVE_DMA_WINDOW:
        return False
    if sseq_retry > 0:
        return False
    reached_dos_run = (
        db_res is not None
        and db_res["magic"] in DB_VALID_MAGICS
        and db_res["step"] == DB_STEP_RUN
        and db_res["lines"] >= 1
    )
    tail_cyls = {
        s.cyls[0] for s in log.samples[-8:]
        if s.cyls and s.cyls[0] >= 0
    }
    beyond_boot_tracks = bool(tail_cyls - {0, 40})
    return reached_dos_run or beyond_boot_tracks


@dataclasses.dataclass
class TestResult:
    prod_id: int
    title: str
    machine: str
    kind: str
    passed: bool
    verdict: str
    crash: str
    reason: str
    alive: int
    duration_s: float
    detail: dict


@dataclasses.dataclass(frozen=True)
class _RunOpts:
    rom_path: str
    frames: int = None
    seed: int = emulator.DEFAULT_SEED
    patient: bool = False
    ffs: bool = True
    no_jit: bool = False
    interval: int = 250


def _run_once(ready, run_frames, acts, drives, assign, opts, eb, syscop):
    """Execute one Demokick Amiberry batch run and parse all telemetry."""
    timeout = 60 + run_frames // 50
    alert_peek = f"peek {eb + emulator.LAST_ALERT:x} 4"
    with tempfile.TemporaryDirectory(prefix="demokick-") as t:
        tmp = pathlib.Path(t)
        text, disks = _uae_config(
            ready.machine, ready.variant, tmp, opts.rom_path, drives=drives,
            seed=opts.seed, assign=assign, ffs=opts.ffs, no_jit=opts.no_jit)
        cfg = tmp / "machine.uae"
        cfg.write_text(text)
        shots = tmp / "shots"
        shots.mkdir()
        emu_opts = emulator.Options(
            drives=drives, play=tuple(acts), detect=False,
            seed=opts.seed, assign=assign)
        swaps = disks[min(drives, len(disks)):]
        cmds = ["warp on", emulator._autoswap(emu_opts)]
        cmds += emulator._play(run_frames, opts.interval, alert_peek, shots,
                               disks, emu_opts)
        cmds.append("peek 6a4 20")
        cmds.append("peek 72c 4")
        cmds.append("peek 684 2")
        cmds.append("peek 728 4")
        cmds.append("peek 740 132")
        argv = [str(config.AMIBERRY), "-f", str(cfg)]
        argv += [f"-diskswapper={d}" for d in swaps]
        for c in cmds:
            argv += ["--dbg", c]
        ran = emulator._invoke(argv, tmp, timeout)
        names = {str(d): i + 1 for i, d in enumerate(disks)}
        dos_cop = _parse_dos_coplist(ran[0])
        syscops = frozenset(c for c in (syscop, dos_cop) if c) or syscop
        log = emulator._parse(ran, shots, names, eb, alert_peek, syscops)
        guru = _parse_guru(ran[0])
        sseq_retry = _parse_sseq_retry(ran[0])
        dos_lastrc = _parse_dos_lastrc(ran[0])
        db_res = _parse_db_results(ran[0])
        log.park_pc = PARK_PC
        log.park_ok = _is_clean_park(db_res, dos_lastrc)
        log.fast_boot = (ready.variant.kind == "hd")
        return log, guru, sseq_retry, dos_lastrc, db_res


def _effective_opts(opts, machine, kind):
    if opts.no_jit:
        return opts
    if kind == "floppy" and _has_jit(machine):
        return dataclasses.replace(opts, no_jit=True)
    return opts


def play_one(prod_id, entry, default, rom_path, *, frames=None,
             seed=emulator.DEFAULT_SEED, patient=False, ffs=True,
             no_jit=False, interval=250):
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
        has_inserts = any(what == "insert" for _, what, _ in acts)
        if has_inserts:
            run_frames = player.frames_of(ready.entry, patient=opts.patient)
        else:
            run_frames = opts.frames or player.frames_of(ready.entry, patient=opts.patient)
        assign = tuple((ready.entry.get("assign") or {}).items())
        drives = ready.entry.get("drives", 1)
        opts = _effective_opts(opts, ready.machine, kind)
        eb, syscop = _bare(ready.machine, kind, opts.rom_path, no_jit=opts.no_jit)
        extended = False
        for attempt in range(2):
            log, guru, sseq_retry, dos_lastrc, db_res = _run_once(
                ready, run_frames, acts, drives, assign, opts, eb, syscop)
            v = verdict.classify(log, run_frames // opts.interval)
            crash = v.crash
            if guru is not None and (crash is None or crash.startswith("exc:")):
                crash = _format_guru(guru)
            if (attempt == 0 and kind == "floppy" and not has_inserts
                    and _should_extend_load(log, v, crash, run_frames, sseq_retry, db_res)):
                extended = True
                run_frames = EXTENDED_LOAD_FRAMES
                continue
            break
    except (CannotPlay, BadEntry) as e:
        return TestResult(
            prod_id, title, machine_name, kind, False, "error",
            None, str(e), 0, time.monotonic() - t0, {"error": str(e)})

    inserts = [(f, *arg) for f, what, arg in acts if what == "insert"]
    took = player.loaded(log.samples, [(f, unit) for f, _, unit in inserts])
    passed = (v.verdict in player.RAN and crash is None and all(took))
    last_s = log.samples[-1] if log.samples else None
    halt_ev = next((e for e in log.events if e.get("event") == "halt"), None)
    if passed:
        reason = "pass"
    elif crash:
        reason = f"crash:{crash}"
    elif not all(took):
        missed = [k + 1 for (_, k, _), ok in zip(inserts, took) if not ok]
        reason = f"disk-not-loaded:{missed}"
    elif last_s and last_s.pc == PARK_PC:
        if db_res and db_res["magic"] == DB_ERR:
            reason = f"park:boot-err:step{db_res['step']}"
        elif dos_lastrc:
            reason = f"park:rc={dos_lastrc}"
        else:
            reason = "park:script-complete"
    else:
        reason = v.verdict

    detail = {
        "frames": run_frames,
        "extended": extended,
        "samples": len(log.samples),
        "alive": v.alive,
        "verdict": v.verdict,
        "crash": crash,
        "crash_frame": v.crash_frame,
        "guru": guru,
        "dos_lastrc": dos_lastrc,
        "sseq_retry": sseq_retry,
        "db_results": db_res,
        "loaded": took,
        "returncode": log.returncode,
        "timed_out": log.timed_out,
        "last_pc": f"{last_s.pc:08x}" if last_s else None,
        "halt_pc": halt_ev.get("pc") if halt_ev else None,
        "last_dmacon": f"{last_s.dmacon:04x}" if last_s else None,
        "bpl_active": bool(last_s.bpl_active) if last_s else False,
        "bpl_active_frames": sum(1 for s in log.samples if s.bpl_active),
        "resets": last_s.resets if last_s else 0,
        "events": log.events,
        "has_assign": bool(assign),
        "has_events": bool(acts),
        "run": ready.entry.get("run"),
    }
    return TestResult(
        prod_id, title, machine_name, kind, passed, v.verdict,
        crash, reason, v.alive, time.monotonic() - t0, detail)


class DB:
    SCHEMA = """
    create table if not exists result (
        prod_id integer primary key,
        title text not null,
        machine text not null,
        kind text not null,
        passed integer not null,
        verdict text not null,
        crash text,
        reason text not null,
        alive integer not null,
        rom_md5 text not null,
        duration_s real not null,
        detail text not null,
        at text not null
    );
    """

    def __init__(self, path=DEFAULT_DB):
        self.path = pathlib.Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(self.path, timeout=60)
        self.con.execute("pragma journal_mode=wal")
        self.con.executescript(self.SCHEMA)
        self.con.commit()

    def close(self):
        self.con.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def done_ids(self, rom_md5=None):
        if rom_md5:
            rows = self.con.execute(
                "select prod_id from result where rom_md5 = ?", (rom_md5,))
        else:
            rows = self.con.execute("select prod_id from result")
        return {r[0] for r in rows}

    def put(self, res, rom_md5):
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        self.con.execute(
            "insert or replace into result values (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (res.prod_id, res.title, res.machine, res.kind,
             int(res.passed), res.verdict, res.crash, res.reason,
             res.alive, rom_md5, round(res.duration_s, 2),
             json.dumps(res.detail, sort_keys=True), now))
        self.con.commit()

    def all_rows(self):
        return self.con.execute(
            "select prod_id, title, machine, kind, passed, verdict, crash,"
            " reason, alive, rom_md5, duration_s, detail from result"
            " order by prod_id").fetchall()


def _select_entries(data, *, ids=None, machine_filter=None, expected_only=False,
                    assign_only=False, limit=None, sample=None, seed=1):
    all_e = core_entries.all_entries(data)
    default = default_machine(data)
    # Only playable entries (no result=unknown/broken/unsupported/crashes-later).
    playable = {p: e for p, e in all_e.items() if "result" not in e}
    if ids:
        todo = {p: playable[p] for p in ids if p in playable}
    elif expected_only:
        exp = parse_expected(config.EXPECTED.read_text(), set(all_e))
        todo = {p: playable[p] for p in exp
                if p in playable and exp[p].expect == "plays"}
    else:
        todo = playable
    if machine_filter:
        want = set(machine_filter)
        todo = {p: e for p, e in todo.items()
                if e.get("machine", default) in want}
    if assign_only:
        todo = {p: e for p, e in todo.items() if e.get("assign")}
    items = sorted(todo.items())
    if sample and sample < len(items):
        rng = random.Random(seed)
        items = sorted(rng.sample(items, sample))
    if limit:
        items = items[:limit]
    return items, default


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


def report(db_path=DEFAULT_DB, log=print):
    with DB(db_path) as db:
        rows = db.all_rows()
    if not rows:
        log("No results recorded yet.")
        return
    total = len(rows)
    passed = sum(r[4] for r in rows)
    errors = sum(1 for r in rows if r[5] == "error")
    failed = total - passed - errors
    log(f"Demokick results ({db_path}): {passed}/{total} pass"
        f" ({100.0 * passed / total:.1f}%), {failed} fail, {errors} error")
    log("")

    by_machine = collections.defaultdict(lambda: [0, 0, 0])
    by_kind = collections.defaultdict(lambda: [0, 0, 0])
    by_reason = collections.Counter()
    for _, _, m, k, ok, v, _, reason, _, _, _, _ in rows:
        idx = 0 if ok else (2 if v == "error" else 1)
        by_machine[m][idx] += 1
        by_kind[k][idx] += 1
        if not ok:
            if reason.startswith("crash:guru:"):
                key = reason.split("@")[0]
            elif reason.startswith(("disk-not-loaded", "hdf")):
                key = reason.split(":")[0]
            else:
                key = reason
            if v == "error":
                key = f"error:{reason[:40]}"
            by_reason[key] += 1

    log("By kind:")
    for k, (p, f, e) in sorted(by_kind.items()):
        t = p + f + e
        log(f"  {k:8s}  {p:5d}/{t:<5d} ({100.0 * p / t:5.1f}%)  fail={f}  err={e}")
    log("")

    log("By machine:")
    for m, (p, f, e) in sorted(by_machine.items(), key=lambda x: -sum(x[1])):
        t = p + f + e
        log(f"  {m:16s}  {p:5d}/{t:<5d} ({100.0 * p / t:5.1f}%)  fail={f}  err={e}")
    log("")

    if by_reason:
        log("Top failure reasons:")
        for reason, cnt in by_reason.most_common(20):
            log(f"  {cnt:5d}  {reason}")


def run(*, rom=None, db_path=DEFAULT_DB, ids=None, machines_filter=None,
        expected_only=False, assign_only=False, limit=None, sample=None,
        jobs=None, frames=None, again=False, patient=False, ffs=True,
        no_jit=False, log=print):
    rom_path = pathlib.Path(rom or DEFAULT_ROM).resolve()
    if not rom_path.is_file():
        raise CannotPlay(f"no Demokick ROM at {rom_path}")
    media.require_mirror()
    workbench.require_libs()
    md5 = _rom_md5(rom_path)

    items, default = _select_entries(
        config.DATA_DIR, ids=ids, machine_filter=machines_filter,
        expected_only=expected_only, assign_only=assign_only,
        limit=limit, sample=sample)
    if not again:
        with DB(db_path) as db:
            done = db.done_ids(md5)
        items = [(p, e) for p, e in items if p not in done]
    if not items:
        log("Nothing to run (all selected entries already recorded for this ROM).")
        return 0

    jobs = jobs or max(1, (os.cpu_count() or 4) // 2)
    log(f"Testing {len(items)} demos with {rom_path.name} (md5={md5[:8]})"
        f" using {jobs} jobs (ffs={ffs}, jit={not no_jit})...", flush=True)

    _prewarm_bare(items, default, rom_path, no_jit)

    run_opts = _RunOpts(str(rom_path), frames, emulator.DEFAULT_SEED,
                        patient, ffs, no_jit)
    work = [(p, e, default, run_opts) for p, e in items]
    t0 = time.monotonic()
    done_n = pass_n = fail_n = err_n = 0
    with multiprocessing.Pool(processes=jobs) as pool, DB(db_path) as db:
        for res in pool.imap_unordered(_worker, work, chunksize=1):
            db.put(res, md5)
            done_n += 1
            if res.passed:
                pass_n += 1
            elif res.verdict == "error":
                err_n += 1
            else:
                fail_n += 1
            tag = "PASS" if res.passed else ("ERR " if res.verdict == "error" else "FAIL")
            if done_n <= 50 or not res.passed or done_n % 50 == 0 or done_n == len(items):
                pct = 100.0 * pass_n / done_n
                rate = done_n / max(1e-3, time.monotonic() - t0)
                eta_m = (len(items) - done_n) / max(1e-3, rate) / 60.0
                log(f"[{done_n}/{len(items)} {pct:4.1f}% eta {eta_m:4.1f}m]"
                    f" {tag} {res.prod_id} {res.title}"
                    f" ({res.machine}/{res.kind}): {res.reason}"
                    f" [alive={res.alive}, {res.duration_s:.1f}s]", flush=True)

    elapsed = time.monotonic() - t0
    log(f"Done in {elapsed:.1f}s: {pass_n}/{done_n} pass"
        f" ({100.0 * pass_n / done_n:.1f}%), {fail_n} fail, {err_n} error")
    return 0
