"""SQLite persistence and summary reporting for Demokick runs."""

import collections
import dataclasses
import json
import pathlib
import sqlite3
import time

from . import config

DEFAULT_DB = config.DEMOKICK_DB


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

    def done_machines(self, rom_md5):
        rows = self.con.execute(
            "select prod_id, machine from result where rom_md5 = ?", (rom_md5,))
        return {r[0]: r[1] for r in rows}

    def prune_stale(self, active_entries, default_machine):
        """Delete rows not playable in ``active_entries`` or whose machine changed."""
        stale = [
            prod_id for prod_id, machine in self.con.execute(
                "select prod_id, machine from result")
            if prod_id not in active_entries
            or machine != active_entries[prod_id].get("machine", default_machine)
        ]
        if stale:
            self.con.executemany(
                "delete from result where prod_id = ?",
                ((pid,) for pid in stale))
            self.con.commit()
        return len(stale)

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

    def passed_ids(self, rom_md5):
        rows = self.con.execute(
            "select prod_id from result where rom_md5 = ? and passed = 1",
            (rom_md5,))
        return {r[0] for r in rows}


def _reason_bucket(verdict_str, reason):
    if verdict_str == "error":
        return f"error:{reason[:40]}"
    if reason.startswith("crash:guru:"):
        return reason.split("@")[0]
    if reason.startswith(("disk-not-loaded", "hdf")):
        return reason.split(":")[0]
    return reason


def _tally_rows(rows):
    by_machine = collections.defaultdict(lambda: [0, 0, 0])
    by_kind = collections.defaultdict(lambda: [0, 0, 0])
    by_reason = collections.Counter()
    for _, _, m, k, ok, v, _, reason, _, _, _, _ in rows:
        idx = 0 if ok else (2 if v == "error" else 1)
        by_machine[m][idx] += 1
        by_kind[k][idx] += 1
        if not ok:
            by_reason[_reason_bucket(v, reason)] += 1
    return by_machine, by_kind, by_reason


def _log_group_table(log, title, groups, width):
    log(title)
    for name, (p, f, e) in groups:
        t = p + f + e
        log(f"  {name:{width}s}  {p:5d}/{t:<5d} ({100.0 * p / t:5.1f}%)  fail={f}  err={e}")
    log("")


def report(db_path=DEFAULT_DB, log=print, *, active_entries=None,
           default_machine=None):
    with DB(db_path) as db:
        rows = db.all_rows()
    if not rows:
        log("No results recorded yet.")
        return
    stale = 0
    if active_entries is not None:
        fresh = [
            r for r in rows
            if r[0] in active_entries
            and (default_machine is None
                 or r[2] == active_entries[r[0]].get("machine", default_machine))
        ]
        stale = len(rows) - len(fresh)
        rows = fresh
        if not rows:
            log(f"No current results recorded ({stale} stale row(s) skipped).")
            return
    total = len(rows)
    passed = sum(r[4] for r in rows)
    errors = sum(1 for r in rows if r[5] == "error")
    failed = total - passed - errors
    log(f"Demokick results ({db_path}): {passed}/{total} pass"
        f" ({100.0 * passed / total:.1f}%), {failed} fail, {errors} error")
    if stale:
        log(f"({stale} stale row(s) skipped: quarantined, removed, or machine changed in data/amiga)")
    log("")

    by_machine, by_kind, by_reason = _tally_rows(rows)
    _log_group_table(log, "By kind:", sorted(by_kind.items()), 8)
    _log_group_table(log, "By machine:",
                     sorted(by_machine.items(), key=lambda x: -sum(x[1])), 16)
    if by_reason:
        log("Top failure reasons:")
        for reason, cnt in by_reason.most_common(20):
            log(f"  {cnt:5d}  {reason}")
