"""Effective rendered framerate measurement and a1200_060 promotion advisor.

Uses Amiberry's vsync-only ``vtrace`` command (4x8 video cell grid + solid +
alert) so JIT remains active on ``a1200_060``. Measurements are stored per
``(prod_id, machine)`` in ``scene.db`` so sweeps can be resumed and thresholds
re-evaluated offline without re-running the emulator.
"""

from __future__ import annotations

import csv
import json
import os
import pathlib
import shutil
import sqlite3
import tempfile
import time

import numpy as np

from .. import merge
from ..core import gatelog
from ..core.errors import CannotPlay
from ..core.export import default_machine
from . import config, emulator, gate, machines, player, replay, verdict

FPS = 50.0
DEFAULT_FRAMES = 9000   # 3 minutes at 50 Hz PAL
WIN_FRAMES = 100        # 2.0 s rolling bucket
MIN_CELLS = 4           # active cells required in 4x8 grid
MIN_UPDATES = 2         # min updates per active cell in a window
MAX_SOLID = 0.5         # skip windows with >50% solid/black frames

SLOW_P50 = 20.0         # base p50 FPS below which compare machine is probed
PRECALC_ACTIVE_S = 10.0  # base active_s below which demo may be precalc-stuck
MIN_FAST_ACTIVE_S = 20.0
MIN_ACTIVE_RATIO = 0.5
PROMOTE_GAIN = 1.5
PROMOTE_DELTA_FPS = 8.0
RESCUE_ACTIVE_S = 30.0
RESCUE_MIN_P50 = 15.0


def _is_trace_alert(cell: str) -> bool:
    if cell in ("", "0"):
        return False
    try:
        return verdict.is_alert(int(cell, 16))
    except ValueError:
        return False


def analyze_trace(
    trace_path: str | pathlib.Path,
    *,
    win_frames: int = WIN_FRAMES,
    min_cells: int = MIN_CELLS,
    min_updates: int = MIN_UPDATES,
    max_solid: float = MAX_SOLID,
    sustained: bool = True,
) -> dict:
    """Measure effective rendered FPS from an Amiberry ``trace``/``vtrace`` CSV.

    Uses ``cell_median`` over ``win_frames`` active non-solid windows so 50 Hz
    copper bars or small overlays do not mask a slow main effect. When
    ``sustained`` is True (default), isolated single active windows surrounded
    by static/solid windows are dropped to ignore boot-prompt and transition
    blips.
    """
    cells: list[list[int]] = []
    solid: list[int] = []
    had_alert = False

    with open(trace_path, "r", encoding="utf-8") as f:
        reader = csv.reader(f)
        try:
            head = next(reader)
        except StopIteration:
            return _empty_summary(0)
        vi = head.index("v0")
        si = head.index("solid") if "solid" in head else None
        ai = head.index("alert") if "alert" in head else None
        for row in reader:
            if len(row) < vi + 32:
                continue
            cells.append([int(x, 16) for x in row[vi:vi + 32]])
            solid.append(int(row[si]) if si is not None else 0)
            if ai is not None and _is_trace_alert(row[ai]):
                had_alert = True

    n_frames = len(cells)
    if n_frames <= 1:
        out = _empty_summary(n_frames)
        out["had_alert"] = had_alert
        return out

    arr = np.asarray(cells, dtype=np.uint32)
    diff = arr[1:] != arr[:-1]
    solid_arr = np.asarray(solid[1:], dtype=np.uint8)

    n = len(diff)
    w = max(10, int(win_frames))
    nwin = n // w
    scale = FPS / w

    win_active: list[bool] = []
    win_fps: list[float] = []

    for i in range(nwin):
        s, e = i * w, (i + 1) * w
        if float(np.mean(solid_arr[s:e] != 0)) > max_solid:
            win_active.append(False)
            win_fps.append(-1.0)
            continue
        cc = diff[s:e].sum(axis=0)
        act_cc = cc[cc >= min_updates]
        if len(act_cc) < min_cells:
            win_active.append(False)
            win_fps.append(-1.0)
            continue
        win_active.append(True)
        win_fps.append(float(np.percentile(act_cc, 50)) * scale)

    raw_vals = [f for a, f in zip(win_active, win_fps) if a]
    if sustained:
        vals = [
            win_fps[i]
            for i in range(nwin)
            if win_active[i]
            and ((i > 0 and win_active[i - 1])
                 or (i + 1 < nwin and win_active[i + 1]))
        ]
    else:
        vals = raw_vals

    win_s = w / FPS
    total_s = round(n / FPS, 1)
    raw_active_s = round(len(raw_vals) * win_s, 1)
    active_s = round(len(vals) * win_s, 1)

    if vals:
        fa = np.asarray(vals, dtype=np.float64)
        p10, p25, p50, p90 = [round(float(x), 1) for x in np.percentile(fa, [10, 25, 50, 90])]
        pct15 = round(float(100.0 * np.mean(fa < 15.0)), 1)
        pct25 = round(float(100.0 * np.mean(fa < 25.0)), 1)
    else:
        p10 = p25 = p50 = p90 = 0.0
        pct15 = pct25 = 0.0

    return {
        "frames": n_frames,
        "total_s": total_s,
        "active_s": active_s,
        "raw_active_s": raw_active_s,
        "active_wins": len(vals),
        "p10": p10,
        "p25": p25,
        "p50": p50,
        "p90": p90,
        "pct_under_15": pct15,
        "pct_under_25": pct25,
        "had_alert": had_alert,
    }


def _empty_summary(frames: int) -> dict:
    return {
        "frames": frames,
        "total_s": 0.0,
        "active_s": 0.0,
        "raw_active_s": 0.0,
        "active_wins": 0,
        "p10": 0.0,
        "p25": 0.0,
        "p50": 0.0,
        "p90": 0.0,
        "pct_under_15": 0.0,
        "pct_under_25": 0.0,
        "had_alert": False,
    }


def needs_compare(
    base: dict,
    *,
    slow_p50: float = SLOW_P50,
    min_active_s: float = PRECALC_ACTIVE_S,
) -> bool:
    """True when ``base`` is slow or precalc-stuck enough to probe a faster CPU."""
    return base["active_s"] < min_active_s or base["p50"] < slow_p50


def classify_comparison(base: dict, fast: dict) -> tuple[str, str]:
    """Compare base-rung vs fast-rung framerate dicts -> ``(outcome, reason)``.

    Outcomes:
        ``promote``  — clear FPS gain or precalc rescue on ``fast``
        ``regress``  — ``fast`` alerted, failed to animate, or stalled early
        ``slight``   — small FPS gain (< promotion threshold)
        ``slower``   — ``fast`` measured slower than ``base``
        ``even``     — effectively the same framerate
    """
    b_act, f_act = float(base["active_s"]), float(fast["active_s"])
    b_p50, f_p50 = float(base["p50"]), float(fast["p50"])

    if fast.get("had_alert"):
        return "regress", "alert on target machine"
    if f_act < MIN_FAST_ACTIVE_S:
        return "regress", f"low active_s ({f_act:.0f}s)"
    if b_act >= MIN_FAST_ACTIVE_S and f_act < MIN_ACTIVE_RATIO * b_act:
        return "regress", f"active_s dropped ({b_act:.0f}s -> {f_act:.0f}s)"

    if b_act < PRECALC_ACTIVE_S and f_act >= RESCUE_ACTIVE_S and f_p50 >= RESCUE_MIN_P50:
        return "promote", f"precalc rescue ({b_act:.0f}s -> {f_act:.0f}s at {f_p50:.1f} fps)"

    gain = f_p50 / max(0.5, b_p50)
    delta = f_p50 - b_p50
    if b_p50 < SLOW_P50 and gain >= PROMOTE_GAIN and delta >= PROMOTE_DELTA_FPS:
        return "promote", f"{b_p50:.1f} -> {f_p50:.1f} fps ({gain:.1f}x)"
    if delta >= 3.0:
        return "slight", f"{b_p50:.1f} -> {f_p50:.1f} fps ({delta:+.1f})"
    if delta <= -3.0:
        return "slower", f"{b_p50:.1f} -> {f_p50:.1f} fps ({delta:+.1f})"
    return "even", f"{b_p50:.1f} -> {f_p50:.1f} fps"


def build_vtrace_commands(acts, end: int, trace: pathlib.Path) -> list[str]:
    """Build ``--dbg`` commands for a JIT-safe ``vtrace`` recording."""
    cmds, at = ["warp on", "disk autoswap off", f"vtrace {trace}"], 0
    for f, kind, arg in sorted(acts, key=lambda x: x[0]):
        if f <= 0 or f >= end:
            continue
        if f > at:
            cmds.append(f"run frames={f - at}")
            at = f
        if kind == "cmd":
            cmds.append(arg)
        elif kind == "click":
            key, pos = arg
            press, held = emulator._press(key, pos=pos)
            cmds += press
            at += held
        elif kind == "press":
            press, held = emulator._press(arg)
            cmds += press
            at += held
    if end > at:
        cmds.append(f"run frames={end - at}")
    return cmds


def measure(
    prod: int,
    entry: dict,
    default: str,
    machine_name: str,
    out_dir: str | pathlib.Path | None = None,
    *,
    frames: int = DEFAULT_FRAMES,
    patient: bool = False,
    seed: int = emulator.DEFAULT_SEED,
    timeout: int = 600,
) -> dict:
    """Record a ``vtrace`` of ``entry`` on ``machine_name`` and return FPS metrics."""
    override = dict(entry, machine=machine_name)
    ready = player.ready(prod, override, default)
    machine, v = ready.machine, ready.variant

    def _run_in(out: pathlib.Path) -> dict:
        t0 = time.monotonic()
        out = out.resolve()
        shutil.rmtree(out / "hd", ignore_errors=True)
        shutil.rmtree(out / "sys", ignore_errors=True)
        trace = out / "trace.csv"
        trace.unlink(missing_ok=True)
        assign = tuple((override.get("assign") or {}).items())
        text, disks = emulator._uae_config(
            machine, v, out, override.get("drives", 1), seed, assign=assign)
        # Keep JIT intact (vtrace does not enable dbgproto_instr_gate).
        text = text.replace("sound_output=none", "sound_output=interrupts")
        (out / "machine.uae").write_text(text)

        acts = []
        for f, what, arg in player.actions(override, patient=patient):
            if what == "insert":
                k, unit = arg
                acts.append((f, "cmd", f"disk insert {unit} {disks[k]}"))
            elif what == "click":
                acts.append((f, "click", arg))
            else:
                acts.append((f, "press", arg))
        run_frames = max(frames, player.frames_of(override, patient=patient))
        cmds = build_vtrace_commands(acts, run_frames, trace)
        argv = [str(config.AMIBERRY), "-f", str(out / "machine.uae")]
        for c in cmds:
            argv += ["--dbg", c]
        _, _, rc, timed_out = emulator._invoke(argv, out, timeout)
        wall_s = round(time.monotonic() - t0, 1)
        if timed_out or rc != 0 or not trace.exists():
            raise CannotPlay(
                f"{machine_name}: vtrace failed (rc={rc}, timeout={timed_out})")
        res = analyze_trace(trace)
        res.update({
            "machine": machine_name,
            "target_frames": frames,
            "patient": patient,
            "rc": rc,
            "timed_out": timed_out,
            "wall_s": wall_s,
        })
        return res

    if out_dir is not None:
        out = pathlib.Path(out_dir).resolve() / f"{prod}_{machine_name}"
        out.mkdir(parents=True, exist_ok=True)
        return _run_in(out)
    with tempfile.TemporaryDirectory(prefix=f"fps-{prod}-{machine_name}-") as tmp:
        return _run_in(pathlib.Path(tmp))


def _select_entries(found: dict[int, dict], default: str, *, ids=None,
                    machines_filter=None, aga: bool = False) -> list[tuple[int, dict]]:
    wanted_machines = set(machines_filter or ())
    selected = sorted(set(ids) & set(found)) if ids is not None else sorted(found)
    out: list[tuple[int, dict]] = []
    for p in selected:
        e = found[p]
        if ids is None and e.get("result"):
            continue
        m = e.get("machine", default)
        if wanted_machines and m not in wanted_machines:
            continue
        if aga and not machines.BY_NAME[m].aga:
            continue
        out.append((p, e))
    return out


def format_report(rows: list[tuple[int, dict, str, dict, dict | None]],
                  compare: str | None) -> str:
    """Render a summary table of stored/measured framerate comparisons."""
    lines: list[str] = []
    counts: dict[str, int] = {}
    header = (
        f"{'ID':>7} {'Base':<10} {'BaseP50':>7} {'ActS':>5} | "
        f"{'FastP50':>7} {'FastP90':>7} {'ActS':>5} | {'Outcome':<9} Title"
    )
    lines.append(header)
    for prod, entry, base_m, b, f in rows:
        if f is not None:
            outcome, _ = classify_comparison(b, f)
            counts[outcome] = counts.get(outcome, 0) + 1
            lines.append(
                f"{prod:7d} {base_m:<10} {b['p50']:7.1f} {b['active_s']:4.0f}s | "
                f"{f['p50']:7.1f} {f['p90']:7.1f} {f['active_s']:4.0f}s | "
                f"{outcome:<9} {entry.get('title', '?')[:34]}"
            )
        else:
            status = "smooth" if not needs_compare(b) else "uncomp"
            counts[status] = counts.get(status, 0) + 1
            lines.append(
                f"{prod:7d} {base_m:<10} {b['p50']:7.1f} {b['active_s']:4.0f}s | "
                f"{'-':>7} {'-':>7} {'-':>5} | "
                f"{status:<9} {entry.get('title', '?')[:34]}"
            )
    if compare:
        lines.insert(0, f"Framerate comparison vs {compare} ({len(rows)} entries): {counts}")
    else:
        lines.insert(0, f"Framerate summary ({len(rows)} entries): {counts}")
    return "\n".join(lines)


def _cache_matches(row, entry_name: str, frames: int, patient: bool) -> bool:
    if not row or row[0] != entry_name:
        return False
    res = row[1]
    return (res.get("target_frames") == frames
            and bool(res.get("patient", False)) == bool(patient))


def run(
    db,
    *,
    ids=None,
    data=None,
    machines_filter=None,
    aga: bool = False,
    jobs: int | None = None,
    frames: int = DEFAULT_FRAMES,
    compare: str | None = "a1200_060",
    compare_all: bool = False,
    again: bool = False,
    report_only: bool = False,
    out: str | None = None,
    patient: bool = False,
    log=print,
) -> int:
    """Measure effective FPS for entries in ``data/amiga`` and store in ``db``."""
    data = data or config.DATA_DIR
    default = default_machine(data)
    found = replay.all_entries(data)
    for p in sorted(set(ids or ()) - set(found)):
        log(f"{p}: no entry in the data files", flush=True)

    selected = _select_entries(
        found, default, ids=ids, machines_filter=machines_filter, aga=aga)

    if report_only:
        stored = db.framerates()
        rows = []
        for p, e in selected:
            base_m = e.get("machine", default)
            name = gatelog.name(e)
            b_row = stored.get((p, base_m))
            if not b_row or b_row[0] != name:
                continue
            f_row = stored.get((p, compare)) if (compare and compare != base_m) else None
            if f_row and f_row[0] != name:
                f_row = None
            rows.append((p, e, base_m, b_row[1], f_row[1] if f_row else None))
        log(format_report(rows, compare))
        return 0

    existing = {} if again else db.framerates()
    todo: list[tuple[int, dict]] = []
    cached_base: dict[int, dict] = {}
    for p, e in selected:
        base_m = e.get("machine", default)
        name = gatelog.name(e)
        b_row = existing.get((p, base_m))
        has_base = _cache_matches(b_row, name, frames, patient)
        need_fast = bool(compare and compare != base_m)
        f_row = existing.get((p, compare)) if need_fast else None
        has_fast = _cache_matches(f_row, name, frames, patient)

        if has_base:
            cached_base[p] = b_row[1]
            if not need_fast or has_fast or (not compare_all and not needs_compare(b_row[1])):
                continue
        todo.append((p, e))

    if not todo:
        log("Nothing to measure (all selected entries already in scene.db).")
        return 0

    jobs = jobs or max(1, (os.cpu_count() or 4) // 2)
    entries = dict(todo)

    def _one(prod, entry):
        base_m = entry.get("machine", default)
        out_pairs: list[tuple[str, dict]] = []
        cmp_err = None
        try:
            if prod in cached_base:
                base_res = cached_base[prod]
            else:
                base_res = measure(prod, entry, default, base_m, out_dir=out,
                                   frames=frames, patient=patient)
                out_pairs.append((base_m, base_res))
        except CannotPlay:
            raise
        except Exception as exc:
            raise CannotPlay(f"{type(exc).__name__}: {exc}") from exc

        if compare and compare != base_m and (compare_all or needs_compare(base_res)):
            try:
                fast_res = measure(prod, entry, default, compare, out_dir=out,
                                   frames=frames, patient=patient)
                out_pairs.append((compare, fast_res))
            except Exception as exc:
                cmp_err = f"{prod} {entry.get('title', '?')}: {compare} error: {exc}"
        return out_pairs, base_res, cmp_err

    errors = 0
    for prod, ok, got in player.each_played(todo, _one, jobs):
        if not ok:
            errors += 1
            log(got, flush=True)
            continue
        pairs, base_res, cmp_err = got
        entry = entries[prod]
        base_m = entry.get("machine", default)
        fast_res = None
        for mach, res in pairs:
            db.put_framerate(prod, mach, entry, res)
            if compare and mach == compare:
                fast_res = res
        title = entry.get("title", "?")
        if cmp_err:
            errors += 1
            log(cmp_err, flush=True)
        elif fast_res is not None:
            outcome, reason = classify_comparison(base_res, fast_res)
            log(f"{prod:7d} {title[:32]:<32} {base_m:<10} "
                f"{base_res['p50']:4.1f} -> {fast_res['p50']:4.1f} fps "
                f"({base_res['active_s']:.0f}s -> {fast_res['active_s']:.0f}s) "
                f"[{outcome}: {reason}]", flush=True)
        else:
            log(f"{prod:7d} {title[:32]:<32} {base_m:<10} "
                f"{base_res['p50']:4.1f} fps (act={base_res['active_s']:.0f}s)", flush=True)
    return errors


def read_framerates(path: str | pathlib.Path) -> dict[tuple[int, str], tuple[str, dict]]:
    """Read stored framerate rows via a read-only SQLite connection (WAL-safe)."""
    uri = pathlib.Path(path).resolve().as_uri() + "?mode=ro"
    db = sqlite3.connect(uri, uri=True, timeout=30)
    try:
        exists = db.execute(
            "select 1 from sqlite_master where type='table' and name='framerate'"
        ).fetchone()
        if not exists:
            return {}
        return {
            (prod, mach): (entry, json.loads(detail))
            for prod, mach, entry, detail in db.execute(
                "select prod_id, machine, entry, detail from framerate")
        }
    finally:
        db.close()


def _comparable_runs(base: dict, fast: dict) -> bool:
    """True when base and fast measurements used the same capture settings."""
    return (base.get("target_frames") == fast.get("target_frames")
            and bool(base.get("patient", False)) == bool(fast.get("patient", False)))


def export_proposals(
    entries: dict[int, dict],
    held: dict[tuple[int, str], tuple[str, dict]],
    default: str,
    *,
    ids=None,
    machines_filter=None,
    aga: bool = False,
    compare: str = "a1200_060",
    log=print,
) -> list[tuple[int, dict, str]]:
    """Return ``[(prod, entry, reason)]`` for script entries eligible for ``runs_best_on``."""
    selected = _select_entries(
        entries, default, ids=ids, machines_filter=machines_filter, aga=aga)
    out: list[tuple[int, dict, str]] = []
    for prod, entry in selected:
        base_m = entry.get("machine", default)
        if entry.get("result") or entry.get("runs_best_on") or base_m == compare:
            continue
        name = gatelog.name(entry)
        b_row = held.get((prod, base_m))
        f_row = held.get((prod, compare))
        if not b_row or not f_row or b_row[0] != name or f_row[0] != name:
            continue
        if not _comparable_runs(b_row[1], f_row[1]):
            continue
        outcome, reason = classify_comparison(b_row[1], f_row[1])
        if outcome != "promote":
            continue
        title = entry.get("title", "?")
        if entry.get("source") == "verified":
            log(f"{prod:7d} {title[:32]:<32} verified entry kept; "
                f"proposes runs_best_on={compare} ({reason})")
            continue
        out.append((prod, entry, reason))
        log(f"{prod:7d} {title[:32]:<32} {base_m:<10} -> runs_best_on={compare} ({reason})")
    return out


def export_best(
    *,
    ids=None,
    data=None,
    db_path=None,
    machines_filter=None,
    aga: bool = False,
    compare: str = "a1200_060",
    jobs: int | None = None,
    write: bool = False,
    log=print,
) -> int:
    """Preview or write gated ``runs_best_on`` annotations into ``data/amiga``."""
    data = data or config.DATA_DIR
    default = default_machine(data)
    held = read_framerates(db_path or config.RESULTS_DB)
    candidates = export_proposals(
        replay.all_entries(data), held, default,
        ids=ids, machines_filter=machines_filter, aga=aga, compare=compare, log=log)
    if not write or not candidates:
        log(f"{len(candidates)} proposed; 0 written")
        return 0

    jobs = jobs or max(1, (os.cpu_count() or 4) // 2)
    todo = [(prod, entry) for prod, entry, _ in candidates]
    by_id = dict(todo)

    def _gate_one(prod, entry):
        override = {**entry, "machine": compare}
        judgement, _ = gate._one(prod, override, default)
        return judgement

    passed_ids: list[int] = []
    failed = 0
    for prod, ok, got in player.each_played(todo, _gate_one, jobs):
        entry = by_id[prod]
        title = entry.get("title", "?")
        if not ok:
            failed += 1
            log(f"{prod:7d} {title[:32]:<32} gate error on {compare}: {got}", flush=True)
            continue
        if not got.passed:
            failed += 1
            log(f"{prod:7d} {title[:32]:<32} gate failed on {compare}: {got.reason}", flush=True)
            continue
        passed_ids.append(prod)
        log(f"{prod:7d} {title[:32]:<32} gate pass on {compare}", flush=True)

    # Re-read live entries before writing so concurrent edits during gating are
    # preserved and deleted or changed entries are skipped safely.
    live = replay.all_entries(data)
    approved_script = []
    approved_ai = {}
    for prod in passed_ids:
        cur = live.get(prod)
        if (cur is None or cur.get("source") == "verified"
                or cur.get("runs_best_on") or cur.get("result")
                or gatelog.name(cur) != gatelog.name(by_id[prod])):
            continue
        updated = {**cur, "runs_best_on": compare}
        if cur.get("source") == "script":
            approved_script.append(("demozoo", prod, updated))
        else:
            approved_ai[prod] = updated

    report = merge.merge(data, approved_script) if approved_script else None
    written = report.replaced if report else 0
    if approved_ai:
        from .. import document
        for path in sorted(data.glob("*.toml")):
            if path.name == "machines.toml":
                continue
            text = path.read_text(encoding="utf-8")
            preamble, blocks = document.split(text)
            changed = False
            for prod, updated in approved_ai.items():
                key = ("demozoo", prod)
                if key in blocks:
                    blocks[key] = document.render("demozoo", prod, updated)
                    changed = True
                    written += 1
            if changed:
                path.write_text(document.join(preamble, blocks.values()),
                                encoding="utf-8")
    log(f"{len(candidates)} proposed; {len(passed_ids)} passed gate; {failed} failed; {written} written")
    return 0
