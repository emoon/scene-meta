"""Demokick ROM low-memory telemetry parsing and active-loader heuristics."""

import functools
import pathlib
import re
import struct

from . import emulator, verdict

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
ACTIVE_DMA_WINDOW = 1000

# Demokick low-memory telemetry peek table: name -> (hex_addr, byte_len).
_PEEKS = {
    "guru": ("6a4", 20),
    "dos_coplist": ("72c", 4),
    "sseq_retry": ("684", 2),
    "dos_lastrc": ("728", 4),
    "db_results": ("740", 132),
}


def _peek_cmd(name):
    addr, nbytes = _PEEKS[name]
    return f"peek {addr} {nbytes}"


GURU_PEEK_CMD = _peek_cmd("guru")
END_PEEK_CMDS = tuple(_peek_cmd(k) for k in _PEEKS)


def _peek_hex(stdout, name):
    """Return the last matching hex payload for peek ``name`` in NDJSON stdout."""
    cmd = _peek_cmd(name)
    min_chars = _PEEKS[name][1] * 2
    found = ""
    for rec in emulator._records(stdout):
        if rec.get("cmd") != cmd or "result" not in rec:
            continue
        hexstr = rec["result"].get("hex", "")
        if len(hexstr) >= min_chars:
            found = hexstr[:min_chars]
    return found


def _peek_int(stdout, name, default=0):
    hexstr = _peek_hex(stdout, name)
    return int(hexstr, 16) if hexstr else default


def parse_dos_coplist(stdout):
    """Parse Demokick's DOS_COPLIST ($72C) from Amiberry NDJSON stdout."""
    return _peek_int(stdout, "dos_coplist", default=0)


def parse_sseq_retry(stdout):
    """Parse Demokick's SSEQ_RETRY ($684, word) bootblock re-entry counter."""
    return _peek_int(stdout, "sseq_retry", default=0)


def parse_dos_lastrc(stdout):
    """Parse Demokick's DOS_LASTRC ($728, long) CLI return code."""
    return _peek_int(stdout, "dos_lastrc", default=None)


def parse_db_results(stdout):
    """Parse Demokick's DB_RESULTS ($740, 33 longwords) boot summary."""
    hexstr = _peek_hex(stdout, "db_results")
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


def _decode_guru_hex(hexstr):
    if len(hexstr) < 40:
        return None
    magic, vec, pc, sr, addr = struct.unpack(">5I", bytes.fromhex(hexstr[:40]))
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


def parse_guru_onset(stdout):
    """Return ``(guru, first_frame)`` from Demokick's ``GURU_REC`` peeks."""
    guru = first_frame = last_frame = None
    for rec in emulator._records(stdout):
        res = rec.get("result")
        if not res:
            continue
        cmd = rec.get("cmd")
        if cmd == "status":
            last_frame = res.get("frame")
            continue
        parsed = _decode_guru_hex(res.get("hex", "")) if cmd == GURU_PEEK_CMD else None
        if parsed is None:
            continue
        guru = parsed
        if first_frame is None:
            first_frame = last_frame
    return guru, first_frame


def format_guru(guru):
    """Format a parsed GURU_REC into a crash reason string."""
    kind = guru.get("kind") or _guru_kind(guru.get("vec", 0))
    if kind == "bad-ssp":
        return f"guru:bad-ssp@{guru['addr']}"
    if kind == "invalid":
        return f"guru:invalid@{guru['pc']}"
    return f"guru:vec{guru['vec']}@{guru['pc']}"


def is_clean_park(db_res, dos_lastrc):
    """True when Demokick's boot log confirms a clean DOS script completion
    with at least one executed program and a non-warning return code (< 5)."""
    if db_res is None or db_res["magic"] not in DB_VALID_MAGICS:
        return False
    if db_res["programs_run"] < 1:
        return False
    if db_res["last_rc"] >= RETURN_WARN:
        return False
    if dos_lastrc is not None and dos_lastrc >= RETURN_WARN:
        return False
    return True


def active_floppy_loader(log, run_frames, db_res):
    last_s = log.samples[-1]
    if last_s.last_dma < run_frames - ACTIVE_DMA_WINDOW:
        return False
    reached_dos_run = (
        db_res is not None
        and db_res["magic"] in DB_VALID_MAGICS
        and db_res["step"] == DB_STEP_RUN
        and db_res["lines"] >= 1
    )
    tail_cyls = {s.cyls[0] for s in log.samples[-8:] if s.cyls and s.cyls[0] >= 0}
    return reached_dos_run or bool(tail_cyls - {0, 40})


def active_cpu_precalc(log):
    """True when CPU PC is actively moving in demo RAM (e.g. mathffp precalc)."""
    tail_pcs = {s.pc for s in log.samples[-8:]}
    if len(tail_pcs) < 2:
        return False
    return any(not verdict.in_rom(pc) and pc != PARK_PC for pc in tail_pcs)


_MAP_SYM_RE = re.compile(r"^\s+0x([0-9a-fA-F]+)\s+(\S+):")


@functools.lru_cache(maxsize=8)
def hd_wait_drq_range(rom_path):
    """Return ``(start, end)`` of ``hd_wait_drq`` from sibling ``demokick.map``, or None."""
    if not rom_path:
        return None
    map_path = pathlib.Path(rom_path).with_suffix(".map")
    if not map_path.is_file():
        return None
    syms = []
    try:
        text = map_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    for line in text.splitlines():
        m = _MAP_SYM_RE.match(line)
        if m:
            syms.append((int(m.group(1), 16), m.group(2)))
    syms.sort()
    for i, (addr, name) in enumerate(syms):
        if name == "hd_wait_drq":
            end = next((a for a, _ in syms[i + 1:] if a > addr), None)
            return (addr, end) if end is not None else None
    return None


def active_hd_loader(log, hd_drq_range):
    """True when recent samples sit inside Demokick's ``hd_wait_drq`` loop."""
    if not hd_drq_range:
        return False
    lo, hi = hd_drq_range
    return any(lo <= s.pc < hi for s in log.samples[-8:])


# Slow-world ExecBase ($C00276) bottoms at $C00000 (-630). Demokick's
# .chk_linef handler (rom/exec_intr.asm) intercepts Line-F (vec 11) at exact
# 6-byte LVO slots in [-6*155, -6*106] ($BFFED4..$BFFFFA) and dispatches them
# to exec_lvo_tail (e.g. CacheControl -648 -> RetZero) without guruing.
_EXECBASE_SLOW = 0xC00276
_EXEC_LVO_TAIL_LO = _EXECBASE_SLOW - 6 * 155
_EXEC_LVO_TAIL_HI = _EXECBASE_SLOW - 6 * 106


def is_handled_slow_exec_linef(event, eb):
    if eb != _EXECBASE_SLOW or event.get("event") != "exception" or event.get("vec") != 11:
        return False
    raw_pc = event.get("pc")
    try:
        pc = int(raw_pc, 16) if isinstance(raw_pc, str) else int(raw_pc)
    except (TypeError, ValueError):
        return False
    return _EXEC_LVO_TAIL_LO <= pc <= _EXEC_LVO_TAIL_HI and (_EXECBASE_SLOW - pc) % 6 == 0
