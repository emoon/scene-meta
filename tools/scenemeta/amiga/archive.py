"""Archive unpacking, file sniffing, tree sanitization, and split-file joins."""

import contextlib
import hashlib
import os
import pathlib
import re
import shlex
import shutil
import struct
import subprocess
import zipfile

from ..core.errors import CannotPlay
from . import config, diskset

HUNK_MAGIC = b"\x00\x00\x03\xf3"
ARCHIVE_EXTS = (".zip", ".lha", ".lzh", ".lzx")
CYLINDERS, CYL_BYTES = 80, 11264

_HTML_HEADS = (b"<html", b"<!do", b"<head", b"<?xml")
_DISK_DIR_RE = re.compile(r"^disk[ _-]?([1-9])$", re.I)
_JOIN_LINE = re.compile(r"^join\s+(?:>\s*nil:\s+)?(.+)$", re.I)
_JOIN_NAME = re.compile(r'[^/:\\*#?()\[\]|~%<>"$]+')
_PART = re.compile(r"^(.+?\.(?:[a-z]+)?)(\d{1,3})$", re.I)


def _is_apple_double(path):
    """Resource-fork droppings of a Mac archiver (``__MACOSX/._demo.adf``)."""
    return path.name.startswith("._") or "__MACOSX" in path.parts


def image_problem(path):
    """Why a disk-image file is no Amiga disk, or None."""
    with open(path, "rb") as f:
        head = f.read(1024)
    if head.lstrip()[:5].lower().startswith(_HTML_HEADS):
        return "html-not-a-disk"
    if path.suffix.lower() != ".adf":
        return None
    size = path.stat().st_size
    if head[:1] == b"\x60" and head[11:13] == b"\x00\x02":
        return "atari-st-disk"
    if size < CYL_BYTES:
        return "bad-image-size"
    return None


def is_ffs(boot):
    """True for a DOS bootblock of the Fast File System (flags bit 0)."""
    return boot[:3] == b"DOS" and len(boot) > 3 and boot[3] & 1 == 1


_HUNK_BLOCK_TYPES = frozenset((0x3E8, 0x3E9, 0x3EA, 0x3EB, 0x3F1, 0x3F2))


def _skip_hunk_sizes(head, count):
    """Advance past ``count`` hunk size entries starting at offset 20."""
    off = 20
    for _ in range(count):
        if off + 4 > len(head):
            return None
        word = struct.unpack_from(">I", head, off)[0]
        off += 8 if (word >> 30) == 3 else 4
    return off


def _valid_hunk_header(head):
    """True when ``head`` begins with a structurally valid HUNK_HEADER."""
    if len(head) < 28 or head[:8] != HUNK_MAGIC + b"\0\0\0\0":
        return False
    table_size, first, last = struct.unpack_from(">III", head, 8)
    if not (0 <= first <= last < table_size):
        return False
    off = _skip_hunk_sizes(head, last - first + 1)
    if off is None or off + 4 > len(head):
        return False
    return (struct.unpack_from(">I", head, off)[0] & 0x3FFFFFFF) in _HUNK_BLOCK_TYPES


def _sniff_hunk(path):
    size = path.stat().st_size
    if size < 28:
        return None
    if size % 4 == 0:
        return "exe"
    try:
        with open(path, "rb") as f:
            head = f.read(65536)
    except OSError:
        return None
    if _valid_hunk_header(head) or b"\x00\x00\x03\xf5" in head:
        return "exe"
    return None


def _sniff_header(path, head):
    if head[:4] == HUNK_MAGIC:
        return _sniff_hunk(path)
    if head[:4] == b"DMS!":
        return "disk"
    if head[:2] == b"PK" or head[2:5] in (b"-lh", b"-lz"):
        return "archive"
    if head[:3] == b"DOS" and path.stat().st_size in (901120, 1802240):
        return "disk"
    return None


def sniff(path):
    """'disk' | 'archive' | 'exe' | None for one file."""
    name = path.name.lower()
    if name.endswith(".info") or _is_apple_double(path):
        return None
    if diskset.is_disk_image(name):
        return "disk"
    if name.endswith(ARCHIVE_EXTS):
        return "archive"
    try:
        with open(path, "rb") as f:
            head = f.read(8)
    except OSError:
        return None
    return _sniff_header(path, head)


def _make_owner_rwx(top):
    """Give the owner full access to ``top`` and everything below it."""
    def grant(p):
        with contextlib.suppress(OSError):
            os.chmod(p, os.stat(p).st_mode | 0o700)

    grant(top)
    for root, dirs, files in os.walk(top):
        for n in dirs + files:
            grant(os.path.join(root, n))


def _rmtree(top):
    """``shutil.rmtree`` for a tree an interrupted unpack left unreadable."""
    _make_owner_rwx(top)
    shutil.rmtree(top)


def _strip_symlinks(top):
    """Remove host symlinks extracted from archives."""
    for root, dirs, files in os.walk(top, topdown=False):
        links = [os.path.join(root, n) for n in files + dirs
                 if os.path.islink(os.path.join(root, n))]
        for p in links:
            with contextlib.suppress(OSError):
                os.unlink(p)


def _is_lha(path):
    if path.suffix.lower() in (".lha", ".lzh"):
        return True
    try:
        with open(path, "rb") as f:
            return f.read(5)[2:5] in (b"-lh", b"-lz")
    except OSError:
        return False


def _extract_archive(archive, dest):
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive, metadata_encoding="latin-1") as z:
            z.extractall(dest)
        return
    try:
        subprocess.run(["unar", "-q", "-f", "-D", "-e", "latin1",
                        "-o", str(dest), str(archive)],
                       check=True, capture_output=True, timeout=120)
    except subprocess.CalledProcessError:
        if not _is_lha(archive):
            raise
        _rmtree(dest)
        dest.mkdir(parents=True)
        subprocess.run(["lha", f"xqfw={dest}", str(archive)],
                       check=True, capture_output=True, timeout=120)


def unpack(archive, dest):
    """Extract an archive into ``dest``. Returns an error string or None."""
    dest.mkdir(parents=True, exist_ok=True)
    try:
        _extract_archive(archive, dest)
    except Exception as e:  # noqa: BLE001 - reported per archive
        return f"unpack-error:{type(e).__name__}"
    _strip_symlinks(dest)
    _make_owner_rwx(dest)
    _latin1_names_to_utf8(dest)
    _fold_case_dirs(dest)
    return None


def _fold_case_dirs(top):
    """Merge sibling directories whose names differ only by case."""
    for root, dirs, _ in os.walk(top, topdown=True):
        root_p = pathlib.Path(root)
        by_low, merged = {}, set()
        for d in sorted(dirs):
            low = d.casefold()
            if low in by_low:
                src = root_p / d
                _overlay_tree(src, root_p / by_low[low])
                _rmtree(src)
                merged.add(d)
            else:
                by_low[low] = d
        if merged:
            dirs[:] = [d for d in dirs if d not in merged]


def _overlay_tree(src, dest):
    """Copy another part into an Amiga tree using the first spelling
    of each path and the latest part's content."""
    by_name = {}
    for path in sorted(dest.iterdir()):
        by_name.setdefault(path.name.casefold(), path)
    for path in sorted(src.iterdir()):
        dest_path = by_name.setdefault(path.name.casefold(), dest / path.name)
        if path.is_dir():
            dest_path.mkdir(exist_ok=True)
            _overlay_tree(path, dest_path)
        elif dest_path.is_dir():
            raise IsADirectoryError(dest_path)
        else:
            shutil.copy2(path, dest_path)


def _merge_disk_dirs(top):
    """Merge sibling ``DISK1/``, ``DISK2/``, ... directories into ``DISK1/``."""
    for root, dirs, _ in os.walk(top, topdown=True):
        matched = sorted(
            ((int(m.group(1)), d) for d in dirs if (m := _DISK_DIR_RE.match(d))),
            key=lambda x: x[0])
        if len(matched) < 2:
            continue
        root_p = pathlib.Path(root)
        primary = root_p / matched[0][1]
        for _, d in matched[1:]:
            shutil.copytree(root_p / d, primary, dirs_exist_ok=True)


def unpack_into(archive, dest):
    """``unpack`` that adds to what ``dest`` already holds."""
    if not dest.exists():
        return unpack(archive, dest)
    part = dest.with_name(dest.name + ".part")
    if part.exists():
        _rmtree(part)
    err = unpack(archive, part)
    try:
        if err is None:
            _overlay_tree(part, dest)
    finally:
        _rmtree(part)
    return err


def _latin1_names_to_utf8(top):
    """Rename raw Latin-1 (Amiga) names to UTF-8, as Amiberry expects."""
    for root, dirs, files in os.walk(bytes(top), topdown=False):
        for n in dirs + files:
            try:
                n.decode("utf-8")
            except UnicodeDecodeError:
                os.rename(os.path.join(root, n),
                          os.path.join(root, n.decode("latin-1").encode()))


def _walk_files(top):
    for root, _, files in os.walk(top):
        for n in files:
            yield pathlib.Path(root) / n


def _rel(path, tree):
    """``path`` as an Amiga path within ``tree``."""
    return "/".join(path.relative_to(tree).parts)


def _norm(name):
    return "".join(c for c in name.lower() if c.isalnum())


def _digest(path, algorithm):
    h = hashlib.new(algorithm)
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _sha1(path):
    return _digest(path, "sha1")


def _download(src):
    """The files of a production's download, by name."""
    return [f for f in sorted(src.iterdir())
            if f.is_file() and not f.name.endswith(".part")]


def download_sha256(prod_id):
    """The SHA-256 of the production's download."""
    src = config.prod_dir(prod_id)
    files = _download(src) if src.is_dir() else []
    if len(files) == 1:
        return _digest(files[0], "sha256")
    if not files:
        return None
    return hashlib.sha256("".join(
        f"{_digest(f, 'sha256')}  {f.name}\n" for f in files).encode()).hexdigest()


def _release_files(src):
    """``(file, parts)`` for each of a production's files to take."""
    files = _download(src)
    parts = {}
    for group in diskset.group([f.name for f in files if sniff(f) == "archive"]):
        parts[group[0]] = [src / n for n in group[1:]]
        parts.update((n, None) for n in group[1:])
    return [(f, parts.get(f.name, ())) for f in files
            if parts.get(f.name, ()) is not None]


def _seen_before(shas, seen):
    return shas in seen or (len(shas) == 1 and any(shas[0] in s for s in seen))


def require_mirror():
    """Raise unless the Demozoo mirror is there."""
    if not config.DEMOZOO_DIR.is_dir():
        raise CannotPlay(f"no Demozoo mirror at {config.DEMOZOO_DIR}"
                         " (is the share mounted?)")


def _tree_fingerprint(root):
    """Content digest of an HD root directory, to drop duplicate trees."""
    h = hashlib.sha1()
    r = pathlib.Path(root)
    if not r.is_dir():
        return ""
    for p in sorted(_walk_files(r), key=lambda q: _rel(q, r).lower()):
        h.update(_rel(p, r).lower().encode("utf-8", "replace"))
        h.update(b"\0")
        h.update(_sha1(p).encode())
        h.update(b"\n")
    return h.hexdigest()


def _script_text(path):
    """Text of a small script or document, or None for other files."""
    try:
        if path.stat().st_size > 16384:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    if data and b"\0" not in data:
        return data.decode("latin-1")


def _lex_join(body):
    lexer = shlex.shlex(body, posix=True)
    lexer.whitespace_split = True
    lexer.quotes = '"'
    lexer.escape = ""
    lexer.commenters = ";"
    try:
        return list(lexer)
    except ValueError:
        return []


def _valid_join_names(names):
    return not any(n in (".", "..") or not _JOIN_NAME.fullmatch(n) for n in names)


def _join_arguments(line):
    """Literal local operands of an AmigaDOS Join line, destination last."""
    line = line.strip()
    if line.startswith('"') and line.endswith('"'):
        line = line[1:-1]
    match = _JOIN_LINE.fullmatch(line)
    if not match:
        return ()
    args = _lex_join(match[1])
    if len(args) < 4 or args[-2].lower() not in ("to", "as"):
        return ()
    names = args[:-2] + args[-1:]
    return names if _valid_join_names(names) else ()


def _file_join_commands(script):
    if script.is_symlink() or not script.is_file():
        return
    for line in (_script_text(script) or "").splitlines():
        if args := _join_arguments(line):
            yield args


def _join_commands(root, files):
    for name in sorted(files):
        yield from _file_join_commands(root / name)


def _write_joined_file(target, sources):
    stream = target.open("xb")
    try:
        with stream:
            for source in sources:
                with source.open("rb") as part:
                    shutil.copyfileobj(part, stream)
    except OSError:
        target.unlink(missing_ok=True)
        raise


def _valid_join_source(p):
    return p is not None and not p.is_symlink() and p.is_file()


def _index_dir_entries(root, names):
    by_name = {}
    for name in names:
        key = name.casefold()
        by_name[key] = None if key in by_name else root / name
    return by_name


def _apply_dir_joins(root, dirs, files):
    by_name = _index_dir_entries(root, dirs + files)
    for *names, output in _join_commands(root, files):
        key = output.casefold()
        if key in by_name:
            continue
        sources = [by_name.get(n.casefold()) for n in names]
        if not all(_valid_join_source(p) for p in sources):
            continue
        target = root / output
        _write_joined_file(target, sources)
        by_name[key] = target


def _apply_local_joins(tree):
    """Recreate literal Join operations described by archive installers."""
    for directory, dirs, files in os.walk(tree):
        if len(files) >= 2:
            _apply_dir_joins(pathlib.Path(directory), dirs, files)


def _split_body(data):
    """The payload of one split part (IFF FORM SPLT BODY or raw cut)."""
    if data[:4] != b"FORM" or data[8:12] != b"SPLT":
        return data
    i = 12
    while i + 8 <= len(data):
        size = int.from_bytes(data[i + 4:i + 8], "big")
        if data[i:i + 4] == b"BODY":
            return data[i + 8:i + 8 + size]
        i += 8 + size + (size & 1)
    return data


def _merge_split_group(parent, parts):
    parts.sort()
    if len(parts) < 2 or any(sniff(p) == "exe" for _, p in parts[1:]):
        return
    dest = parent / _PART.match(parts[0][1].name).group(1).rstrip(".")
    if dest.exists():
        dest = dest.with_name(dest.name + ".exe")
    with open(dest, "wb") as out:
        for _, p in parts:
            out.write(_split_body(p.read_bytes()))
            p.unlink()


def _join_split_parts(tree):
    """Join files split across disks (``x.lzx.001`` + ``x.lzx.002``) back into one."""
    groups = {}
    for p in _walk_files(tree):
        m = _PART.match(p.name)
        if m:
            groups.setdefault((p.parent, m.group(1).lower()), []).append(
                (int(m.group(2)), p))
    for (parent, _), parts in groups.items():
        _merge_split_group(parent, parts)
