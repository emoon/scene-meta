"""Pool execution, JSONL logging, and summary reporting for Demokick runs."""

import collections
import contextlib
import json
import multiprocessing
import pathlib
import signal
import time


def _install_sigterm_handler():
    """Turn SIGTERM into SystemExit so emulator._invoke kills child amiberry groups."""
    def _on_sigterm(signum, _frame):
        raise SystemExit(128 + signum)
    signal.signal(signal.SIGTERM, _on_sigterm)


def _reason_bucket(verdict_str, reason):
    if verdict_str == "error":
        return f"error:{reason[:40]}"
    if reason.startswith("crash:guru:"):
        return reason.split("@")[0]
    if reason.startswith(("disk-not-loaded", "hdf")):
        return reason.split(":")[0]
    return reason


def _tally_results(results):
    by_machine = collections.defaultdict(lambda: [0, 0, 0])
    by_kind = collections.defaultdict(lambda: [0, 0, 0])
    by_reason = collections.Counter()
    for res in results:
        idx = 0 if res.passed else (2 if res.verdict == "error" else 1)
        by_machine[res.machine][idx] += 1
        by_kind[res.kind][idx] += 1
        if not res.passed:
            by_reason[_reason_bucket(res.verdict, res.reason)] += 1
    return by_machine, by_kind, by_reason


def _log_group_table(log, title, groups, width):
    log(title)
    for name, (p, f, e) in groups:
        t = p + f + e
        log(f"  {name:{width}s}  {p:5d}/{t:<5d} ({100.0 * p / t:5.1f}%)  fail={f}  err={e}")
    log("")


def log_summary(results, elapsed, log, *, stopped=False):
    total = len(results)
    if not total:
        return
    passed = sum(1 for r in results if r.passed)
    errors = sum(1 for r in results if not r.passed and r.verdict == "error")
    failed = total - passed - errors
    suffix = " (stopped early: --fail-fast)" if stopped else ""
    log(f"Done in {elapsed:.1f}s: {passed}/{total} pass"
        f" ({100.0 * passed / total:.1f}%), {failed} fail, {errors} error{suffix}")
    by_machine, by_kind, by_reason = _tally_results(results)
    _log_group_table(log, "By kind:", sorted(by_kind.items()), 8)
    _log_group_table(log, "By machine:",
                     sorted(by_machine.items(), key=lambda x: -sum(x[1])), 16)
    if by_reason:
        log("Top failure reasons:")
        for reason, cnt in by_reason.most_common(20):
            log(f"  {cnt:5d}  {reason}")


def _write_jsonl(fh, res, rom_md5):
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    row = {
        **vars(res),
        "rom_md5": rom_md5,
        "duration_s": round(res.duration_s, 2),
        "at": now,
    }
    row.pop("romcov_z", None)
    fh.write(json.dumps(row, sort_keys=True) + "\n")
    fh.flush()


def _write_romcov_jsonl(fh, res, rom_md5):
    if res.romcov_z is None:
        return
    row = {
        "prod_id": res.prod_id,
        "machine": res.machine,
        "kind": res.kind,
        "passed": res.passed,
        "pcs": res.detail.get("romcov_pcs", 0),
        "rom_md5": rom_md5,
        "romcov_z": res.romcov_z,
    }
    fh.write(json.dumps(row, sort_keys=True) + "\n")
    fh.flush()


def _should_log_progress(done_n, total, res):
    return done_n <= 50 or not res.passed or done_n % 50 == 0 or done_n == total


def _log_progress(log, res, done_n, pass_n, total, t0):
    tag = "PASS" if res.passed else ("ERR " if res.verdict == "error" else "FAIL")
    pct = 100.0 * pass_n / done_n
    rate = done_n / max(1e-3, time.monotonic() - t0)
    eta_m = (total - done_n) / max(1e-3, rate) / 60.0
    log(f"[{done_n}/{total} {pct:4.1f}% eta {eta_m:4.1f}m]"
        f" {tag} {res.prod_id} {res.title}"
        f" ({res.machine}/{res.kind}): {res.reason}"
        f" [alive={res.alive}, {res.duration_s:.1f}s]", flush=True)


def run_pool(worker, work, jobs, rom_md5, log, *, out_path=None,
             romcov_path=None, fail_fast=False):
    t0 = time.monotonic()
    done_n = pass_n = 0
    total = len(work)
    results = []
    stopped = False
    with contextlib.ExitStack() as stack:
        fh = None
        if out_path:
            dest = pathlib.Path(out_path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            fh = stack.enter_context(dest.open("w", encoding="utf-8"))
        romcov_fh = None
        if romcov_path:
            cdest = pathlib.Path(romcov_path)
            cdest.parent.mkdir(parents=True, exist_ok=True)
            romcov_fh = stack.enter_context(cdest.open("w", encoding="utf-8"))
        pool = stack.enter_context(
            multiprocessing.Pool(processes=jobs, initializer=_install_sigterm_handler))
        for res in pool.imap_unordered(worker, work, chunksize=1):
            results.append(res)
            if fh is not None:
                _write_jsonl(fh, res, rom_md5)
            if romcov_fh is not None:
                _write_romcov_jsonl(romcov_fh, res, rom_md5)
            done_n += 1
            if res.passed:
                pass_n += 1
            if _should_log_progress(done_n, total, res):
                _log_progress(log, res, done_n, pass_n, total, t0)
            if fail_fast and not res.passed:
                stopped = True
                pool.terminate()
                break
    log_summary(results, time.monotonic() - t0, log, stopped=stopped)
    return results
