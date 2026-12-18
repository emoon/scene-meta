"""Screenshots of the productions Demozoo has none of, for uploading there
later. Each entry of the data files is played as written (see player); the
emulator takes a picture every few seconds, those that differ from the last
one kept are new (see core.shots), and every new one taken while the
production was alive is filed under ``<root>/<id>/``:

    <root>/<id>/01.png ...   what the emulator wrote, unscaled
    <root>/<id>/meta.json    where each came from, or why there are none

A production with a ``meta.json`` is done and is not played again. One that
could not be played is an error. When that is the entry's doing (a machine
or a key the player does not have, media the download does not have) the
``meta.json`` says so, and the entry is not tried again as it is; a missing
ROM, no media, or media that did not all unpack files nothing.
"""

import os
import pathlib
import tempfile

from ..core import catalog as demozoo
from ..core import shots as core
from ..core.export import default_machine
from ..core.errors import BadEntry
from . import config, player, replay, verdict
from .machines import FPS

ROM_END = 0x1000000  # the 24-bit address space ends here


def in_rom(sample):
    """Is the CPU in the Kickstart? (Fast RAM sits above it on the A1200s.)"""
    return verdict.ROM_START <= sample.pc < ROM_END


def running(samples):
    """How many of the leading ``samples`` are the production: the trailing
    run with the CPU in the Kickstart and no sound is the CLI after the
    production exited. A run that never left the ROM (a demo that waits in
    exec) has no such tail."""
    n = len(samples)
    while n and in_rom(samples[n - 1]) \
            and not verdict.audio_on(samples[n - 1].dmacon):
        n -= 1
    return n if not all(in_rom(s) for s in samples[:n]) else len(samples)


def chosen(samples, alive, kept):
    """``[(sample index, frame)]`` of the distinct pictures of the samples
    where the production was alive. ``kept`` is the set of sample indexes
    selected as distinct (see ``core.shots.distinct``)."""
    return [(i, s.frame) for i, (s, ok) in
            enumerate(zip(samples[:running(samples)], alive)) if ok and i in kept]


def meta(prod, entry, machine, shots, status, reason=""):
    return core.meta(prod, entry, machine, FPS, shots, status, reason)


def capture(prod, entry, default, out):
    """Play ``entry`` and file the new pictures of it under ``out/<prod>``.
    Returns the production's meta. Raises CannotPlay when something the
    run needs is missing."""
    with tempfile.TemporaryDirectory(prefix=f"shots-{prod}-", dir=out) as t:
        keep = pathlib.Path(t)
        ran = player.play(prod, entry, default, keep=keep)
        name, log, v = ran.machine, ran.log, ran.verdict
        if not v.works:
            return meta(prod, entry, name, [], "none", f"did not run: {v.verdict}")
        pngs = sorted(keep.glob("*.png"))
        kept = {int(pngs[i].stem) for i in core.distinct(pngs)}
        flags = verdict.alive_flags(log.samples, log.system_copper)
        picked = chosen(log.samples, flags, kept)
        if not picked:
            return meta(prod, entry, name, [], "none", "no picture worth keeping")
        filed = core.file_shots(out / str(prod),
                                [keep / f"{i:04d}.png" for i, _ in picked])
        shots = [(f, frame, size)
                 for (f, size), (_, frame) in zip(filed, picked)]
    return meta(prod, entry, name, shots, "shots")


def _one(prod, entry, default, out):
    """The report line of one production, its meta filed. Raises CannotPlay
    when it could not be played: a BadEntry is filed as that error, for
    anything else nothing is."""
    try:
        result = capture(prod, entry, default, out)
    except BadEntry as e:
        core.write_meta(out / str(prod),
                        meta(prod, entry, entry.get("machine", default), [],
                             "error", str(e)))
        raise
    core.write_meta(out / str(prod), result)
    return core.summary(prod, entry["title"], result)


def run(out, ids=None, data=None, jobs=None, log=print):
    """File the screenshots under ``out``. Returns how many productions
    could not be played."""
    out = core.checked(out)
    data = data or config.DATA_DIR
    found = replay.all_entries(data)
    for p in sorted(set(ids or ()) - set(found)):
        log(f"{p}: no entry in the data files")
    default = default_machine(data)
    prods = core.todo(found, ids, demozoo.ids_without_screenshots(), core.done(out))
    jobs = jobs or max(1, (os.cpu_count() or 4) // 2)
    return player.play_each([(p, found[p]) for p in prods],
                            lambda p, e: _one(p, e, default, out), jobs, log)
