"""What every platform's screenshot run shares: which of a run's pictures are
new, and how a production's pictures and ``meta.json`` are filed under
``<root>/<id>/`` (see the platforms' ``shots`` for what they play and which of
the samples count)."""

import concurrent.futures as cf
import datetime
import hashlib
import json
import os
import pathlib
import shutil
import struct

import numpy
from PIL import Image

SCHEMA = 1
META = "meta.json"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# A picture is new when more than this many of every thousand pixels differ
# from the last one kept.
PERMILLE = 20


def pixels(path):
    with Image.open(path) as im:
        return numpy.asarray(im.convert("RGB"))


def changed(a, b):
    """Per mille of the pixels that differ between two pictures (all of them
    when the shapes differ)."""
    if a.shape != b.shape:
        return 1000
    return int((a != b).any(axis=-1).sum() * 1000 // (a.shape[0] * a.shape[1]))


def distinct(paths, permille=PERMILLE):
    """The indexes of the pictures in ``paths`` that are new: the first, and
    each that differs from the last one kept in more than ``permille``."""
    kept, last = [], None
    for i, path in enumerate(paths):
        now = pixels(path)
        if last is None or changed(last, now) > permille:
            kept.append(i)
            last = now
    return kept


def png_size(path):
    """``(width, height)`` of a PNG, from its header."""
    with open(path, "rb") as f:
        head = f.read(24)
    if head[:8] != PNG_SIGNATURE:
        raise ValueError(f"{path}: not a PNG")
    return struct.unpack(">II", head[16:24])


def entry_digest(entry):
    """A short name for the entry as written, to tell later which entry the
    pictures were made from."""
    return hashlib.sha1(json.dumps(entry, sort_keys=True, default=str)
                        .encode()).hexdigest()[:12]


def meta(prod, entry, machine, fps, shots, status, reason=""):
    """The ``meta.json`` of a production. ``shots`` is ``[(file, frame,
    (width, height))]``, ``fps`` turns a frame into seconds."""
    return {"schema": SCHEMA, "id": prod, "status": status, "reason": reason,
            "source": "entry", "entry": entry_digest(entry), "machine": machine,
            "captured": datetime.date.today().isoformat(),
            "shots": [{"file": f, "frame": frame, "seconds": round(frame / fps, 1),
                       "width": w, "height": h}
                      for f, frame, (w, h) in shots]}


def file_shots(dest, sources):
    """Copy the pictures ``sources`` to ``dest/NN.png`` in order. Returns
    ``[(file name, (width, height))]``."""
    dest.mkdir(exist_ok=True)
    filed = []
    for n, src in enumerate(sources, 1):
        target = dest / f"{n:02d}.png"
        shutil.copyfile(src, target)
        filed.append((target.name, png_size(target)))
    return filed


def write_meta(dest, result):
    dest.mkdir(exist_ok=True)
    (dest / META).write_text(json.dumps(result, indent=1) + "\n")


def done(out):
    """The ids that have a ``meta.json`` under ``out``."""
    return {int(p.parent.name) for p in out.glob(f"*/{META}")}


def todo(found, wanted, without, done):
    """The ids to play: ``wanted`` (or all with an entry) that have no
    screenshot on Demozoo unless named, and no ``meta.json`` yet."""
    ids = set(wanted) if wanted else without & set(found)
    return sorted(p for p in ids if p in found and p not in done)


def summary(prod, title, result):
    """The progress line of a finished production."""
    shots = result["shots"]
    return f"{prod} {title}: {result['status']}" + \
        (f" ({len(shots)})" if shots else f" ({result['reason']})")


def play(prods, one, jobs=None, log=print):
    """Run ``one(prod)``, which returns a progress line, for each of ``prods``
    on ``jobs`` threads."""
    jobs = jobs or max(1, (os.cpu_count() or 4) // 2)
    with cf.ThreadPoolExecutor(jobs) as pool:
        for line in pool.map(one, prods):
            log(line, flush=True)


def checked(out):
    """``out`` as a directory that exists."""
    out = pathlib.Path(out)
    if not out.is_dir():
        raise SystemExit(f"{out}: no such directory (is the share mounted?)")
    return out
