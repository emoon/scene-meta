"""Screenshots of the C64 productions Demozoo has none of, for uploading there
later: filed as ``<root>/<id>/NN.png`` and ``meta.json`` (see core.shots).

The production is played the way the sweep plays it (up the machine ladder,
flipping disks when it asks); the run keeps a picture every few seconds, and
the new ones taken while the production was alive are the shots.
"""

import pathlib
import tempfile

from ..core import catalog as demozoo
from ..core import shots as core
from . import machines, media, sweep, verdict

SHOT_EVERY = 5 * machines.PAL_HZ    # cycles between pictures


def chosen(log, v):
    """``[(picture index, cycles)]`` of the pictures taken while the run was
    alive and not after the production ended."""
    flags = verdict.alive_flags(log.samples, log.basic)
    return [(k, log.samples[i].cycles) for k, (i, _) in enumerate(log.pictures)
            if flags[i] and (v.ended_cycles is None
                             or log.samples[i].cycles <= v.ended_cycles)]


def capture(prod, out):
    """Play ``prod`` and file the new pictures of it under ``out/<prod.id>``.
    Returns the production's meta."""
    variants, problems = media.variants(prod)
    entry = {"title": prod.title, "links": [list(map(str, l)) for l in prod.links]}
    if not variants:
        return core.meta(prod.id, entry, "", 1, [], "none", ", ".join(problems))
    _, best = sweep.climb(variants[0], SHOT_EVERY)
    m = machines.BY_NAME[best.machine]
    fps = m.hz / m.cycles_per_frame

    def meta(shots, status, reason=""):
        return core.meta(prod.id, entry, m.name, fps, shots, status, reason)
    v, log = best.verdict, best.log
    if v.verdict != "works":
        return meta([], "none", f"did not run: {v.verdict}")
    with tempfile.TemporaryDirectory(prefix=f"shots-{prod.id}-", dir=out) as t:
        pngs = []
        for k, (_, data) in enumerate(log.pictures):
            pngs.append(pathlib.Path(t) / f"{k:04d}.png")
            pngs[-1].write_bytes(data)
        new = set(core.distinct(pngs))
        picked = [(k, c) for k, c in chosen(log, v) if k in new]
        if not picked:
            return meta([], "none", "no picture worth keeping")
        filed = core.file_shots(out / str(prod.id), [pngs[k] for k, _ in picked])
    return meta([(f, int(c // m.cycles_per_frame), size)
                 for (f, size), (_, c) in zip(filed, picked)], "shots")


def _one(prod, out):
    result = capture(prod, out)
    core.write_meta(out / str(prod.id), result)
    return core.summary(prod.id, prod.title, result)


def run(prods, out, jobs=None, named=False, log=print):
    """Shoot ``prods`` (catalog.Production): those without a Demozoo
    screenshot, or all of them when ``named``, minus those already done."""
    out = core.checked(out)
    by_id = {p.id: p for p in prods}
    ids = core.todo(by_id, by_id if named else None,
                    demozoo.ids_without_screenshots(), core.done(out))
    core.play([by_id[i] for i in ids], lambda p: _one(p, out), jobs, log)
