"""Turn a production's NAS files into bootable variants.

A variant is either a set of floppy images (booted from DF0, later disks on
the swap list) or a directory booted as a hard drive whose startup-sequence
runs one executable, or is the download's own launcher script. A disk set
whose first disk cannot boot (made to be started from Workbench) gets a
patched copy of disk 1 that boots into the demo. Archives are unpacked under
WORK; NAS files are read only.
"""

import dataclasses
import hashlib
import os
import pathlib
import re
import shutil
import struct
import subprocess
import zlib

from . import config, diskset, workbench
from .archive import (
    ARCHIVE_EXTS,
    CYL_BYTES,
    CYLINDERS,
    HUNK_MAGIC,
    _apply_local_joins,
    _fold_case_dirs,
    _join_split_parts,
    _latin1_names_to_utf8,
    _merge_disk_dirs,
    _rel,
    _release_files,
    _rmtree,
    _seen_before,
    _sha1,
    _tree_fingerprint,
    _walk_files,
    download_sha256,
    image_problem,
    is_ffs,
    require_mirror,
    sniff,
    unpack,
    unpack_into,
)
from .launcher import (
    _BBS_AD_CODE,
    _DOC_EXTS,
    _SYSTEM_DIRS,
    _archive_root,
    _exe_command,
    _inferred_assigns,
    _info_default_tool,
    _is_script,
    _launch_script,
    _named_after,
    _named_script,
    _pick_exe,
    _pick_exe_run,
    _preferred_launcher,
    _q,
    _run_cmd,
    _startup_script,
)

MAX_VARIANTS = 3
MERGED_NOTE = "set merged into one directory"
LAUNCH_NOTE = "patched disk 1 runs"
TREE_NOTE = "files on a floppy"
OFS_BYTES = 1758 * 488   # payload of an OFS floppy, less root and bitmap

_XDFTOOL_LIST_RE = re.compile(
    r"^(.*?)\s+(DIR|\d+)\s+\S+\s+\d{2}\.\d{2}\.\d{4}\s+\d{2}:\d{2}:\d{2}")


@dataclasses.dataclass
class Variant:
    kind: str           # "floppy" | "hd"
    disks: list         # floppy: ordered disk image paths
    root: str = None    # hd: directory mounted as the boot volume
    command: str = None  # hd: startup-sequence text (None: the tree's own)
    note: str = ""
    ffs: bool = False   # floppy: disk 1 is Fast File System (needs KS2+)
    run: str = None     # the file it starts, as an entry names it
    choice: bool = False  # the media left a choice of it: an entry names it
    assign: dict = None  # hd: AmigaDOS assigns (name -> path) to set before run
    sysdirs: tuple = ()  # hd: ancestor system dirs (fonts/libs/devs) to stage at boot

    @property
    def label(self):
        if self.kind == "floppy":
            return " + ".join(os.path.basename(d) for d in self.disks)
        return f"hd:{(self.command or 'own startup-sequence').strip()}"

    @property
    def complete(self):
        return not self.disks or diskset.is_complete(self.disks)


def flag_ffs(v, work):
    """``v`` with ``ffs`` set when its first disk boots only on Kickstart 2+."""
    if v.kind == "floppy" and v.disks:
        adf = _as_adf(v.disks[0], work)
        if adf is not None:
            with open(adf, "rb") as f:
                v.ffs = is_ffs(f.read(4))
    return v


@dataclasses.dataclass
class _Found:
    """What a production's files hold, its archives unpacked under ``work``."""
    work: pathlib.Path
    problems: list = dataclasses.field(default_factory=list)
    disks: dict = dataclasses.field(default_factory=dict)  # name: (sha1, path)
    exes: list = dataclasses.field(default_factory=list)
    trees: list = dataclasses.field(default_factory=list)  # unpacked archives

    def take(self, path, depth=0, parts=()):
        """Sort one file in. An archive is unpacked, together with the other
        ``parts`` of its release, and what it holds is taken in turn."""
        kind = sniff(path)
        if kind == "disk":
            self._disk(path)
        elif kind == "exe":
            self.exes.append(path)
        elif kind == "archive" and depth < 2:
            self._archive(path, depth, parts)

    def _disk(self, path):
        bad = image_problem(path)
        if bad:
            self.problems.append(f"{path.name}: {bad}")
            return
        self.disks.setdefault(path.name, (_sha1(path), path))

    def _take_nested_archives(self, nested_archives, depth):
        by_dir = {}
        for f in nested_archives:
            by_dir.setdefault(f.parent, []).append(f)
        for parent, files in sorted(by_dir.items()):
            parts_map = {}
            for grp in diskset.group([f.name for f in files]):
                parts_map[grp[0]] = [parent / n for n in grp[1:]]
                parts_map.update((n, None) for n in grp[1:])
            for f in files:
                p = parts_map.get(f.name, ())
                if p is not None:
                    self.take(f, depth, p)

    def _archive(self, path, depth, parts):
        out = self.work / "x" / f"{depth}-{path.name}"
        if out.exists():
            _rmtree(out)
        for a in (path, *parts):
            err = unpack_into(a, out)
            if err:
                self.problems.append(f"{a.name}: {err}")
                return
        _merge_disk_dirs(out)
        _apply_local_joins(out)
        self.trees.append(out)
        nested = []
        for f in sorted(_walk_files(out)):
            kind = sniff(f)
            if kind == "archive":
                nested.append(f)
            elif kind != "exe":
                self.take(f, depth + 1)
        if nested and depth + 1 < 2:
            self._take_nested_archives(nested, depth + 1)


def _disk_variants(disks, prod_id, work, run=None, title="", disk_order=()):
    """A floppy variant for each disk set among ``disks``."""
    out, seen = [], set()
    requested = sorted(disk_order)
    for group in diskset.group(list(disks)):
        shas = tuple(disks[n][0] for n in group)
        if _seen_before(shas, seen):
            continue
        seen.add(shas)
        paths = [str(disks[n][1]) for n in group]
        joined = _join_dms_parts(paths, work)
        if joined:
            paths = [joined]
        elif requested == sorted(group):
            paths = [str(disks[n][1]) for n in disk_order]
        out.append(flag_ffs(launch_variant(paths, prod_id, only_unbootable=True,
                                           run=run, title=title)
                            or Variant("floppy", paths), work))
    return out


def _hd_dedup_key(v):
    """Deduplication key for HD variants that ``player._variant_of`` cannot
    tell apart."""
    if v.root and v.run:
        target = pathlib.Path(v.root) / v.run
        if target.is_file():
            return (v.run, v.command, _sha1(target))
    return (v.run, v.command, _tree_fingerprint(v.root))


def _bootblock_variant(trees, work):
    """A floppy ADF padded from a standalone 1024-byte bootable DOS bootblock."""
    for tree in trees:
        for p in sorted(_walk_files(tree)):
            if p.stat().st_size != 1024:
                continue
            data = p.read_bytes()
            if bootable(data):
                out = work / "adf" / f"{p.name}-bootblock.adf"
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(data + b"\0" * (CYLINDERS * CYL_BYTES - 1024))
                return Variant("floppy", [str(out)], note=f"bootblock {p.name}")
    return None


def variants(prod_id, title="", run=None, *, disk_order=()):
    """``(variants, problems)`` for one production."""
    src = config.prod_dir(prod_id)
    if not src.is_dir():
        return [], ["no-files-on-nas"]
    work = config.WORK / "media" / str(prod_id)
    found = _Found(work)
    for f, parts in _release_files(src):
        found.take(f, 0, parts)

    out = _disk_variants(found.disks, prod_id, work, run, title, disk_order)
    seen_hd, companion = set(), None
    for t in found.trees:
        v = _tree_variant(t, title, run)
        if len(found.trees) == 1 and not found.disks:
            companion = pathlib.Path(v.root) if v is not None else t
        if v is None:
            continue
        fp = _hd_dedup_key(v)
        if fp not in seen_hd:
            seen_hd.add(fp)
            out.append(v)
    out += [_exe_variant(exe, work, companion) for exe in found.exes]
    if not out and found.trees:
        bb = _bootblock_variant(found.trees, work)
        if bb is not None:
            out.append(bb)
    if not out and not found.problems:
        found.problems.append("no-bootable-media")
    return out[:MAX_VARIANTS], found.problems


def _is_missing_sysdir(p, have):
    low = p.name.lower()
    return p.is_dir() and low in ("fonts", "libs", "devs") and low not in have


def _ancestor_sysdirs(tree, target):
    """Sibling system directories (``fonts``, ``libs``, ``devs``) in ancestor
    directories inside ``tree`` that ``target`` lacks, without mutating ``x/``."""
    if target == tree:
        return ()
    have = {p.name.lower() for p in target.iterdir()} if target.is_dir() else set()
    found = []
    for anc in target.parents:
        for p in sorted(anc.iterdir()):
            if _is_missing_sysdir(p, have):
                found.append(str(p))
                have.add(p.name.lower())
        if anc == tree:
            break
    return tuple(found)


def _script_variant(script, run, note=""):
    """A hard-drive variant that executes ``script`` from its directory."""
    body = script.read_text("latin-1", errors="replace").rstrip("\r\n") + "\n"
    return Variant("hd", [], root=str(script.parent),
                   command=f"{workbench.GO_ON}\n" + body,
                   note=note, run=run, choice=True)


def _resolve_project_icon(info_path, tree, run=None):
    """A hard-drive variant for a Workbench Project ``.info`` icon, or None."""
    if info_path.name.lower() == ".info":
        return None
    proj = info_path.with_name(info_path.name[:-5])
    if not proj.is_file() or proj.suffix.lower() in _DOC_EXTS:
        return None
    tool_raw = _info_default_tool(info_path)
    if not tool_raw:
        return None
    tool_base = tool_raw.replace("\\", "/").rsplit(":", 1)[-1].rsplit("/", 1)[-1]
    rel = _rel(proj, tree)
    if tool_base.lower() == "iconx" and _is_script(proj):
        return _script_variant(proj, run or rel, f"IconX script {rel}")
    matches = [q for q in sorted(_walk_files(tree))
               if q.name.lower() == tool_base.lower() and sniff(q) == "exe"]
    if not matches:
        return None
    matches.sort(key=lambda q: (q.parent != proj.parent, len(q.relative_to(tree).parts)))
    tool = matches[0]
    if tool.parent == proj.parent:
        root, cmd = proj.parent, f"{_q(tool.name)} {_q(proj.name)}\n"
    else:
        root, cmd = tree, f"{_q(_rel(tool, tree))} {_q(rel)}\n"
    return Variant("hd", [], root=str(root), command=cmd,
                   note=f"project icon {rel} -> {tool.name}",
                   run=run or rel, choice=True)


def _named_project(tree, run):
    """The Workbench Project icon variant ``run`` names in ``tree``, or None."""
    for p in sorted(_walk_files(tree)):
        if not p.name.lower().endswith(".info") or p.name.lower() == ".info":
            continue
        proj = p.with_name(p.name[:-5])
        if run in (proj.name, _rel(proj, tree)):
            v = _resolve_project_icon(p, tree, run=run)
            if v is not None:
                return v
    return None


def _project_icon(tree, title=""):
    """A Workbench Project icon variant in ``tree``, preferring ``title``."""
    cands = []
    for p in sorted(_walk_files(tree)):
        rel = p.relative_to(tree).parts
        if any(part.lower() in _SYSTEM_DIRS | {"s"} for part in rel[:-1]):
            continue
        if not p.name.lower().endswith(".info") or "install" in p.name.lower():
            continue
        v = _resolve_project_icon(p, tree)
        if v is not None:
            proj = p.with_name(p.name[:-5])
            cands.append((not _named_after(proj.stem, title),
                          len(rel), proj.name.lower(), v))
    cands.sort(key=lambda x: x[:3])
    return cands[0][3] if cands else None


def _named_tree_variant(tree, run):
    proj = _named_project(tree, run)
    if proj is not None:
        return proj
    script = _named_script(tree, run)
    return _script_variant(script, run) if script is not None else None


def _boot_only_variant(tree, boot_script):
    if boot_script is None:
        return None
    if boot_script.name.lower() != "startup-sequence":
        return _script_variant(boot_script, _rel(boot_script, tree),
                               "own startup-sequence")
    return Variant("hd", [], root=str(boot_script.parent.parent),
                   command=None, note="own startup-sequence")


def _tree_variant(tree, title="", run=None):
    """A hard-drive variant for an unpacked archive, or None."""
    if run:
        named_v = _named_tree_variant(tree, run)
        if named_v is not None:
            return named_v
    exe, args, note = _pick_exe_run(tree, title, run)
    if exe is None:
        return _boot_only_variant(tree, _startup_script(tree))
    if not run:
        lp = _preferred_launcher(tree, title, exe)
        if lp is not None:
            return _script_variant(lp, _rel(lp, tree), f"runs script {_rel(lp, tree)}")
    return Variant("hd", [], root=str(exe.parent), command=_exe_command(exe, args),
                   note=note, run=run if args else exe.name, choice=bool(note or args),
                   sysdirs=_ancestor_sysdirs(tree, exe.parent))


def _exe_variant(exe, work, companion=None):
    """Place a standalone launcher beside an unambiguous companion archive."""
    root = work / "exe" / exe.name
    if root.exists():
        _rmtree(root)
    if companion is not None and not any(
            p.name.casefold() == exe.name.casefold() for p in companion.iterdir()):
        shutil.copytree(companion, root)
    else:
        root.mkdir(parents=True)
    shutil.copyfile(exe, root / exe.name)
    return Variant("hd", [], root=str(root), command=f"{_q(exe.name)}\n",
                   run=exe.name)


def dms_cylinders(path):
    """``(lowest, highest)`` cylinder a DMS archive holds, or None."""
    with open(path, "rb") as f:
        head = f.read(20)
    if head[:4] != b"DMS!" or len(head) < 20:
        return None
    return struct.unpack(">HH", head[16:20])


def _join_dms_parts(paths, work):
    """One ADF from DMS archives that each hold part of the same disk."""
    ranges = [dms_cylinders(p) for p in paths]
    if len(paths) < 2 or None in ranges \
            or any(r == (0, CYLINDERS - 1) for r in ranges):
        return None
    data = bytearray(CYLINDERS * CYL_BYTES)
    for p, (low, high) in zip(paths, ranges):
        adf = _as_adf(p, work)
        if adf is None:
            return None
        part = adf.read_bytes()[:(high - low + 1) * CYL_BYTES]
        data[low * CYL_BYTES:low * CYL_BYTES + len(part)] = part
    out = work / "adf" / f"{pathlib.Path(paths[0]).stem}-joined.adf"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    return str(out)


def _decode_to_adf(disk, suffix, tmp):
    if suffix == ".adz":
        import gzip
        tmp.write_bytes(gzip.decompress(disk.read_bytes()))
        return
    subprocess.run(["xdms", "-q", "u", str(disk), "+" + str(tmp)],
                   capture_output=True, timeout=60, check=True)
    if tmp.exists() and tmp.stat().st_size == (CYLINDERS + 1) * CYL_BYTES:
        raw = tmp.read_bytes()
        if (raw[880 * 512:880 * 512 + 4] != b"\0\0\0\x02"
                and raw[902 * 512:902 * 512 + 4] == b"\0\0\0\x02"):
            tmp.write_bytes(raw[CYL_BYTES:])


def _as_adf(disk, work):
    """A plain ADF for ``disk`` (DMS/ADZ are decoded into WORK), or None."""
    disk = pathlib.Path(disk)
    suffix = disk.suffix.lower()
    if suffix == ".adf":
        return disk
    key = hashlib.sha1(str(disk).encode("utf-8", errors="replace")).hexdigest()[:8]
    out = work / "adf" / f"{disk.stem}-{key}.adf"
    if not out.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".adf.tmp")
        try:
            _decode_to_adf(disk, suffix, tmp)
            if tmp.exists():
                os.replace(tmp, out)
        except (OSError, subprocess.SubprocessError, EOFError, zlib.error):
            tmp.unlink(missing_ok=True)
            return None
    return out if out.exists() else None


def bootable(adf_bytes):
    """True when Kickstart would boot the disk: a DOS bootblock with a valid
    checksum."""
    block = adf_bytes[:1024]
    if len(block) < 1024 or block[:3] != b"DOS":
        return False
    total = 0
    for (word,) in struct.iter_unpack(">I", block):
        total += word
        if total > 0xFFFFFFFF:
            total = (total + 1) & 0xFFFFFFFF
    return total == 0xFFFFFFFF


def volume_name(adf_bytes):
    """The DOS volume name from the root block, or None (not a DOS disk)."""
    root_sector = 1760 if len(adf_bytes) >= 1802240 else 880
    root = adf_bytes[root_sector * 512:(root_sector + 1) * 512]
    if len(root) < 512 or root[:4] != b"\0\0\0\x02":
        return None
    n = root[432]
    return root[433:433 + n].decode("latin-1") or None


def _parse_xdftool_line(line):
    """Return ``(indent, name, is_dir)`` from an ``xdftool list`` line, or None."""
    m = _XDFTOOL_LIST_RE.match(line)
    if not m:
        return None
    raw = m.group(1)
    name = raw.strip().strip("/")
    if not name or name in (".", ".."):
        return None
    return len(raw) - len(raw.lstrip(" ")), name, m.group(2) == "DIR"


def _xdftool_file_paths(stdout):
    """Yield relative file paths from ``xdftool list`` output."""
    indents, dirs = [], []
    for line in stdout.splitlines():
        parsed = _parse_xdftool_line(line)
        if not parsed:
            continue
        indent, name, is_dir = parsed
        while indents and indents[-1] >= indent:
            indents.pop()
            dirs.pop()
        if is_dir:
            indents.append(indent)
            dirs.append(name)
            continue
        rel = "/".join((*dirs, name))
        if not rel.startswith("__BadBlocks"):
            yield rel


def _unpack_disk_per_file(adf, tree):
    try:
        ls = subprocess.run(["xdftool", str(adf), "list"],
                            capture_output=True, text=True, timeout=60, check=True)
    except (OSError, subprocess.SubprocessError):
        return None
    if tree.exists():
        shutil.rmtree(tree)
    tree.mkdir(parents=True)
    extracted = 0
    for rel in _xdftool_file_paths(ls.stdout):
        dst = tree / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            subprocess.run(["xdftool", str(adf), "read", rel, str(dst)],
                           capture_output=True, timeout=30, check=True)
            extracted += 1
        except (OSError, subprocess.SubprocessError):
            dst.unlink(missing_ok=True)
    return tree if extracted else None


def _unpack_disk(adf, box):
    """The files of a DOS disk image, unpacked into ``box``/files, or None."""
    if box.exists():
        shutil.rmtree(box)
    box.mkdir(parents=True)
    tree = box / "files"
    try:
        subprocess.run(["xdftool", str(adf), "unpack", str(tree)],
                       capture_output=True, timeout=60, check=True)
        return tree
    except (OSError, subprocess.SubprocessError):
        return _unpack_disk_per_file(adf, tree)


def _disk_names(v):
    return [os.path.basename(d) for d in v.disks]


def fits(v, said, first_kind):
    """Is ``v`` the variant an entry describes that says ``said`` of it?"""
    return (said.get("boot", first_kind) == v.kind
            and (said["disks"] == _disk_names(v) if "disks" in said
                 else len(v.disks) < 2)
            and (said["run"] == v.run if "run" in said else not v.choice))


def named(v, variants):
    """What an entry says of variant ``v``, of all the download offers."""
    first = variants[0].kind
    out = {}
    if v.kind != first:
        out["boot"] = v.kind
    if len(v.disks) > 1:
        out["disks"] = _disk_names(v)
    if v.choice:
        out["run"] = v.run
    if sum(fits(o, out, first) for o in variants) > 1:
        if v.run:
            out["run"] = v.run
        elif v.disks:
            out["disks"] = _disk_names(v)
    return out


def merged_variant(disks, prod_id, title, run=None):
    """A hard-drive variant holding the files of every disk of a set in one
    directory, with split archives joined and archives unpacked."""
    work = config.WORK / "media" / str(prod_id)
    root = work / "merged" / pathlib.Path(disks[0]).stem
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    for i, d in enumerate(disks):
        adf = _as_adf(d, work)
        tree = adf and _unpack_disk(adf, work / "merged-disk" / str(i))
        if tree:
            shutil.copytree(tree, root, dirs_exist_ok=True)
    for _ in range(2):
        _join_split_parts(root)
        for p in list(_walk_files(root)):
            if sniff(p) == "archive" and unpack_into(p, p.parent) is None:
                p.unlink()
    script = _launch_script(root, title) if run is None else _named_script(root, run)
    if script:
        rel = _rel(script, root)
        return _script_variant(script, run or rel,
                               f"{MERGED_NOTE}; runs script {rel}")
    exe, args, note = _pick_exe_run(root, title, run)
    if exe is None:
        return None
    rel = _rel(exe, root)
    return Variant("hd", [], root=str(exe.parent), command=_run_cmd(exe.name, args) + "\n",
                   note=f"{MERGED_NOTE}; runs {rel}" + (f" ({note})" if note else ""),
                   run=run if args else rel, choice=True)


def _patch_launch_adf(adf, patched, box, cmd_line):
    shutil.copyfile(adf, patched)
    setup_bin = box / "scenemeta-setup"
    setup_bin.write_bytes(workbench.setup_exe())
    script = box / "startup-sequence"

    def xdf(*args, check=True):
        subprocess.run(["xdftool", str(patched), *args], capture_output=True,
                       timeout=60, check=check)

    try:
        xdf("makedir", "s", check=False)
        try:
            xdf("delete", workbench.SETUP, check=False)
            xdf("write", str(setup_bin), workbench.SETUP)
            script.write_text(f"{workbench.SETUP}\n{cmd_line}\n", encoding="latin-1")
        except (OSError, subprocess.SubprocessError):
            script.write_text(f"{cmd_line}\n", encoding="latin-1")
        xdf("delete", "s/startup-sequence", check=False)
        xdf("write", str(script), "s/startup-sequence")
        xdf("boot", "install")
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def launch_variant(disks, prod_id, only_unbootable=False, run=None, title=""):
    """A floppy variant whose disk 1 is a patched copy that boots straight
    into the demo."""
    work = config.WORK / "media" / str(prod_id)
    adf = _as_adf(disks[0], work)
    if adf is None:
        return None
    data = adf.read_bytes()
    vol = volume_name(data)
    if vol is None or (only_unbootable and bootable(data)):
        return None
    box = work / "disk" / adf.stem
    tree = _unpack_disk(adf, box)
    if tree is None:
        return None
    exe, args, note = _pick_exe_run(tree, title=title, run=run)
    if exe is None:
        return None
    rel = _rel(exe, tree)
    patched = work / "launch" / f"{adf.stem}-launch.adf"
    patched.parent.mkdir(parents=True, exist_ok=True)
    if not _patch_launch_adf(adf, patched, box, _run_cmd(rel, args)):
        return None
    why = "disk 1 not bootable" if not bootable(data) else "launched"
    return Variant("floppy", [str(patched)] + list(disks[1:]),
                   note=f"{why}; {LAUNCH_NOTE} {vol}:{rel}"
                        + (f" ({note})" if note else ""),
                   run=run if args else rel, choice=True)


def add_file_to_adf(adf, src, folder):
    """Write file ``src`` into directory ``folder`` of disk image ``adf``,
    making the directory when the disk has none. Raises OSError when the
    disk will not take it (a file of that name is there already)."""
    def xdf(*args):
        return subprocess.run(["xdftool", str(adf), *args],
                              capture_output=True, timeout=120)

    xdf("makedir", folder)  # fails harmlessly when the directory exists
    name = pathlib.Path(src).name
    done = xdf("write", str(src), f"{folder}/{name}")
    if done.returncode:
        raise OSError(f"cannot write {name} into {folder}: "
                      f"{done.stdout.decode(errors='replace').strip()}")


def floppy_variant(v, prod_id):
    """A floppy holding hard-drive variant ``v``'s files, booting into its
    command."""
    root = pathlib.Path(v.root)
    if sum(p.stat().st_size for p in _walk_files(root)) > OFS_BYTES:
        return None
    box = config.WORK / "media" / str(prod_id) / "fd" / \
        f"{root.name}-{hashlib.sha1(str(root).encode()).hexdigest()[:8]}"
    if box.exists():
        _rmtree(box)
    tree = box / "files"
    shutil.copytree(root, tree)
    workbench.stage_sysdirs(tree, v.sysdirs)
    workbench.prepare(tree, v.command)
    adf = box / "disk.adf"
    args = ["create", "+", "format", "Demo", "ofs"]
    for d, dirs, files in os.walk(tree):
        rel = pathlib.Path(d).relative_to(tree)
        args += [x for n in dirs for x in ("+", "makedir", str(rel / n))]
        args += [x for n in files
                 for x in ("+", "write", os.path.join(d, n), str(rel / n))]
    try:
        subprocess.run(["xdftool", str(adf), *args, "+", "boot", "install"],
                       capture_output=True, timeout=120, check=True)
    except (OSError, subprocess.SubprocessError):
        return None
    return Variant("floppy", [str(adf)], note=f"{TREE_NOTE}; {v.label}",
                   run=v.run)


def _with_assign(v):
    """``v`` with inferred assigns applied, or None if none are inferred."""
    if v.assign or not v.root:
        return None
    inferred = _inferred_assigns(pathlib.Path(v.root))
    if not inferred:
        return None
    tag = "assign " + ", ".join(f"{k}:" for k in inferred)
    return dataclasses.replace(
        v, assign=inferred, note=f"{v.note}; {tag}" if v.note else tag)


def _sibling_exe_fallback(v, root, tree, title):
    if not v.run:
        return None
    cur_exe = root / v.run
    cur_size = cur_exe.stat().st_size if cur_exe.is_file() else 0
    if not (0 < cur_size < 32768):
        return None
    alt_exe, alt_note = _pick_exe(tree, title, exclude=(v.run,))
    if alt_exe is None or alt_exe.stat().st_size <= cur_size:
        return None
    alt_rel = _rel(alt_exe, tree)
    return ("hd", lambda e=alt_exe, r=alt_rel, n=alt_note: Variant(
        "hd", [], root=str(e.parent), command=f"{_q(e.name)}\n",
        note=n or f"sibling exe {r}", run=r, choice=True))


def _hd_fallbacks(v, prod_id, title, run):
    if v.command is None:
        return []
    out = []
    if v.root:
        root = pathlib.Path(v.root)
        tree = _archive_root(root)
        proj = _named_project(tree, run) if run else _project_icon(tree, title)
        if proj is not None:
            p_best = _with_assign(proj) or proj
            out.append(("hd", lambda p=p_best: p))
        script = _named_script(tree, run) if run else _launch_script(tree, title)
        if script is not None and (proj is None or _rel(script, tree) != proj.run):
            rel = _rel(script, tree)
            sv = _script_variant(script, run or rel, f"runs script {rel}")
            s_best = _with_assign(sv) or sv
            out.append(("hd", lambda s=s_best: s))
        va = _with_assign(v)
        if va is not None:
            out.append(("hd", lambda x=va: x))
        ss = _startup_script(tree)
        if ss is not None:
            ss_rel = _rel(ss, tree)
            out.append(("hd", lambda s=ss, r=ss_rel: (
                _script_variant(s, run or r, "own startup-sequence")
                if s.name.lower() != "startup-sequence"
                else Variant("hd", [], root=str(s.parent.parent),
                             command=None, note="own startup-sequence"))))
        if not run:
            sib = _sibling_exe_fallback(v, root, tree, title)
            if sib is not None:
                out.append(sib)
    out.append(("floppy", lambda: floppy_variant(v, prod_id)))
    return out


def fallbacks(v, prod_id, title="", run=None):
    """Other ways to run variant ``v``, in the order a sweep tries them."""
    if v.kind == "hd":
        return _hd_fallbacks(v, prod_id, title, run)
    work = config.WORK / "media" / str(prod_id)
    out = [] if LAUNCH_NOTE in v.note else [
        ("floppy", lambda: (
            (m := launch_variant(v.disks, prod_id, run=run, title=title))
            and flag_ffs(m, work)))]
    out.append(("hd", lambda: merged_variant(v.disks, prod_id, title, run)))
    return out
