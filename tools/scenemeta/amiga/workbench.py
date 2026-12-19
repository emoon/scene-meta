"""What a Workbench boot gives a demo that our bare startup-sequence does not.

A hard-drive variant boots straight into the demo with nothing but the ROM.
A user's machine had run SetPatch and Workbench's preferences first, and
had the Workbench disk's libraries in LIBS:. ``prepare`` adds the parts of
that a demo can depend on to a boot directory:

- AGA. KS3.0 boots with graphics.library limited to ECS until SetPatch calls
  SetChipRev(): an OS screen deeper than 6 bitplanes fails to open (Motion
  Blur quits at once).
- Topaz 8. Without devs:system-configuration Kickstart 1.x makes the 60
  column topaz 9 the default font; Workbench's preferences set the 80 column
  topaz 8 everybody had. Count Duckula's trainer renders its scroller with
  Text() into an 8 line bitmap placed right before its own code, and a 9th
  line overwrites the next instruction.
- Disk-based libraries (LIBS_DIR: they come from a Workbench disk, and
  ``require_libs`` stops a run without them): Motion Blur gurus when mathieeedoubbas.library does not open. A
  library goes in only when a file of the tree names it (a floppy fallback
  has no room for them all), apart from the math libraries.
- C:Assign, when the tree has none: a launcher script assigns a name its
  parts load from (J: ``assign dev: ""``). Ours takes ``name: path`` only
  on Kickstart 1.2 and later.

It also puts GO_ON there, for a script to run first.
"""

import os
import pathlib
import re
import shutil
import struct

from ..core.errors import CannotPlay
from . import config

SETUP = "s/scenemeta-setup"
# A script that runs this first goes on past a command that fails with less
# than 21: one the download lacks (the author's own fadeout) fails with 10.
# Kickstart 2 and later.
GO_ON = "s/scenemeta-go-on"
# Fallback location for our Assign binary when the download has a regular file
# named C (e.g. The Prey's data files a..e), blocking creation of C/Assign.
ASSIGN = "s/scenemeta-assign"

# Copied even when no file names them: packed executables hide the names.
ALWAYS_LIBS = {"mathtrans.library", "mathieeedoubbas.library",
               "mathieeedoubtrans.library", "mathieeesingtrans.library"}
# xpkmaster.library opens its packers by a name it builds.
PACKER_PREFIX = "xpk"

# 68000 code, position independent:
#   gfx = OpenLibrary("graphics.library", 0)
#   if gfx->LibNode.lib_Version >= 39: SetChipRev(SETCHIPREV_BEST)
#   if (f = OpenFont({"topaz.font", 8})): gfx->DefaultFont = f
#   CloseLibrary(gfx)
#   if (dos = OpenLibrary("dos.library", 36)):
#       CreateDir("RAM:ENV"); AssignLock("ENV", Lock("RAM:ENV", SHARED_LOCK))
#       if (out = Output()): Write(out, "\n", 1)  # open lazy KS2+/3.0 CON: (BPLEN=1)
#       CloseLibrary(dos)
#   return 0
_CODE = bytes.fromhex(
    "2c780004"      # 00 movea.l 4.w,a6
    "43fa0046"      # 04 lea     gfxname(pc),a1
    "7000"          # 08 moveq   #0,d0
    "4eaefdd8"      # 0a jsr     OpenLibrary(a6)
    "2a40"          # 0e movea.l d0,a5
    "4a80"          # 10 tst.l   d0
    "6734"          # 12 beq.s   out
    "2c4d"          # 14 movea.l a5,a6
    "0c6d00270014"  # 16 cmpi.w  #39,lib_Version(a5)
    "6d06"          # 1c blt.s   font
    "70ff"          # 1e moveq   #SETCHIPREV_BEST,d0
    "4eaefc88"      # 20 jsr     SetChipRev(a6)
    "4267"          # 24 font: clr.w -(a7)          ta_Style, ta_Flags
    "3f3c0008"      # 26 move.w  #8,-(a7)           ta_YSize
    "487a0031"      # 2a pea     topaz(pc)          ta_Name
    "204f"          # 2e movea.l a7,a0
    "4eaeffb8"      # 30 jsr     OpenFont(a6)
    "508f"          # 34 addq.l  #8,a7
    "4a80"          # 36 tst.l   d0
    "6704"          # 38 beq.s   close
    "2b40009a"      # 3a move.l  d0,gb_DefaultFont(a5)
    "224d"          # 3e close: movea.l a5,a1
    "2c780004"      # 40 movea.l 4.w,a6
    "4eaefe62"      # 44 jsr     CloseLibrary(a6)
    "6000001e"      # 48 out: bra.w env
) + b"graphics.library\0topaz.font\0" + bytes.fromhex(   # 4c, 5d
    "2c780004"      # 68 env: movea.l 4.w,a6
    "43fa0060"      # 6c lea     dosname(pc),a1
    "7024"          # 70 moveq   #36,d0
    "4eaefdd8"      # 72 jsr     OpenLibrary(a6)
    "4a80"          # 76 tst.l   d0
    "6750"          # 78 beq.s   done
    "2a40"          # 7a movea.l d0,a5
    "2c4d"          # 7c movea.l a5,a6
    "41fa005a"      # 7e lea     ramenv(pc),a0
    "2208"          # 82 move.l  a0,d1
    "4eaeff88"      # 84 jsr     CreateDir(a6)
    "4a80"          # 88 tst.l   d0              (0 when it exists)
    "6706"          # 8a beq.s   lock
    "2200"          # 8c move.l  d0,d1
    "4eaeffa6"      # 8e jsr     UnLock(a6)
    "41fa0046"      # 92 lock: lea ramenv(pc),a0
    "2208"          # 96 move.l  a0,d1
    "74fe"          # 98 moveq   #ACCESS_READ,d2
    "4eaeffac"      # 9a jsr     Lock(a6)
    "2400"          # 9e move.l  d0,d2
    "670a"          # a0 beq.s   con
    "41fa003e"      # a2 lea     envname(pc),a0
    "2208"          # a6 move.l  a0,d1
    "4eaefd9c"      # a8 jsr     AssignLock(a6)
    "4eaeffc4"      # ac con: jsr Output(a6)
    "2200"          # b0 move.l  d0,d1
    "670c"          # b2 beq.s   close
    "41fa0030"      # b4 lea     nl(pc),a0
    "2408"          # b8 move.l  a0,d2
    "7601"          # ba moveq   #1,d3
    "4eaeffd0"      # bc jsr     Write(a6)
    "224d"          # c0 close: movea.l a5,a1
    "2c780004"      # c2 movea.l 4.w,a6
    "4eaefe62"      # c6 jsr     CloseLibrary(a6)
    "7000"          # ca done: moveq #0,d0
    "4e75"          # cc rts
) + b"dos.library\0RAM:ENV\0ENV\0\n\0"   # ce, da, e2, e6


# Generated from assign.s: 68000, position independent, KS1.2+.
# V36+ uses AssignLock; KS1.x publishes/updates a DLT_DIRECTORY node.
_ASSIGN_CODE = bytes.fromhex(
    "48e73f3e24482c78000443fa020270004eaefdd82c00670001cc2c400c1a0020"
    "67fa538a78000c12002266047822528a264a7e007000101ab03c003a6724b03c"
    "00206500018c66064a0467000184b03c00226700017c5247be7c00ff63d66000"
    "01704a476700016a422affff4a046706b81a6600015c0c1a002067fa538a0c12"
    "00226616528a220a101ab03c00226712b03c002064f260000138220a0c1a0020"
    "62fa422affff74fe4eaeffac2a00670001200c6e002400146512220b24054eae"
    "fd9c4a806600010e600000fe2c780004702c223c000100014eaeff3a28404a80"
    "670000e670003007548072014eaeff3a2a404a80670000ca204d10c7224b10d9"
    "66fc200de48829400028297c0000000100042945000c2005e58820402968000c"
    "00084eaeff7c20462068002220280018e5882440242a00044a8267502002e588"
    "204020280028e5882240be1966102a4b101d670e121961000094b20067f22410"
    "60d60ca800000001000466322a28000c216c000c000c216c000800084eaeff76"
    "61242c4622054eaeffa6604828aa0004200ce488254000044eaeff7660364eae"
    "ff7661026022202c0028e58822407000300754804eaeff2e224c702c4eeeff2e"
    "224c702c4eaeff2e2c4622054eaeffa67e1460027e0022462c7800044eaefe62"
    "2007600270144cdf7cfc4e75b03c0061650ab03c007a6204903c0020b23c0061"
    "650ab23c007a6204923c00204e75646f732e6c69627261727900"
)

# 68000 code, position independent: FailAt 21. A program, as a ``failat``
# line is itself an unknown command on Kickstart 1.x and ends the script
# there; 1.x ends it at the next unknown command all the same.
#   if (cli = BADDR(FindTask(0)->pr_CLI)): cli->cli_FailLevel = 21
#   return 0
_GO_ON_CODE = bytes.fromhex(
    "2c780004"      # 00 movea.l 4.w,a6
    "93c9"          # 04 suba.l  a1,a1
    "4eaefeda"      # 06 jsr     FindTask(a6)
    "2040"          # 0a movea.l d0,a0
    "202800ac"      # 0c move.l  pr_CLI(a0),d0
    "670a"          # 10 beq.s   out
    "e588"          # 12 lsl.l   #2,d0
    "2040"          # 14 movea.l d0,a0
    "7015"          # 16 moveq   #21,d0
    "21400014"      # 18 move.l  d0,cli_FailLevel(a0)
    "7000"          # 1c out: moveq #0,d0
    "4e75"          # 1e rts
)


def setup_exe():
    """The setup program as an AmigaDOS executable."""
    return _exe(_CODE)


def go_on_exe():
    """The program GO_ON names, as an AmigaDOS executable."""
    return _exe(_GO_ON_CODE)


def assign_exe():
    """Our C:Assign as an AmigaDOS executable."""
    return _exe(_ASSIGN_CODE)


def _exe(code):
    """``code`` as an AmigaDOS executable (one code hunk)."""
    code += b"\0" * (-len(code) % 4)
    n = len(code) // 4
    return (struct.pack(">6I", 0x3F3, 0, 1, 0, 0, n)
            + struct.pack(">2I", 0x3E9, n) + code + struct.pack(">I", 0x3F2))


def subdir(root, name):
    """``root``/``name``, matched without case as AmigaDOS would; None
    when a file of the tree has the name, so no directory can."""
    low = name.lower()
    for p in root.iterdir():
        if p.name.lower() == low:
            return p if p.is_dir() else None
    return root / name


def unlink_case_clash(directory, target):
    """Remove any case-clashing sibling of ``target`` in ``directory``."""
    low = target.name.lower()
    for entry in directory.iterdir():
        if entry.name.lower() == low and entry != target:
            entry.unlink()


def stage_sysdirs(root, sysdirs):
    """Copy ancestor system directories (e.g. ``fonts``, ``libs``, ``devs``)
    into staged ``root`` without mutating the source archive cache."""
    if not sysdirs:
        return
    have = {p.name.lower() for p in root.iterdir()} if root.is_dir() else set()
    for src_str in sysdirs:
        src = pathlib.Path(src_str)
        low = src.name.lower()
        if src.is_dir() and low not in have:
            shutil.copytree(src, root / src.name, dirs_exist_ok=True)
            have.add(low)


_ASSIGN_SUBDIR_RE = re.compile(
    rb"([a-z][a-z0-9_.-]{1,20}):([a-z0-9_.-]{1,30})/([a-z0-9_.-]{1,30})")
_SYS_SUBDIRS = frozenset(("c", "l", "libs", "devs", "fonts", "s"))
_MAX_SCAN_BYTES = 2_000_000


def _demo_assign_vols(assigns):
    if not assigns:
        return set()
    items = assigns.items() if isinstance(assigns, dict) else assigns
    return {name.rstrip(":").lower() for name, path in items
            if path.rstrip("/").lower() == "demo:"}


_HUNK_MAGIC = b"\x00\x00\x03\xf3"
_GOOD_TEXT_BYTES = bytes(
    b for b in range(256)
    if (b >= 32 and b != 127) or b in (9, 10, 12, 13, 27))


def _is_text_payload(raw):
    if not raw or raw.startswith(_HUNK_MAGIC):
        return False
    body = raw.rstrip(b"\x00\r\n")
    return bool(body) and not body.translate(None, _GOOD_TEXT_BYTES)


def _apply_replacements(text, patterns):
    for pat, new in patterns:
        text = pat.sub(lambda _, r=new: r, text)
    return text


def _rewrite_file_refs(path, needles, patterns):
    raw = _safe_read(path)
    low = raw.lower()
    if not any(n in low for n in needles) or not _is_text_payload(raw):
        return
    text = raw.decode("latin-1")
    updated = _apply_replacements(text, patterns)
    if updated != text:
        path.write_bytes(updated.encode("latin-1"))


def _safe_read(path):
    try:
        return path.read_bytes()
    except OSError:
        return b""


def _copy_if_absent(src, dst_dir):
    dst_dir.mkdir(exist_ok=True)
    dst = dst_dir / src.name
    if not dst.exists():
        shutil.copy2(src, dst)


def rewrite_shortened_refs(root, renames):
    """Update shortened filenames inside staged text, JSON, and script files."""
    if not renames:
        return
    pairs = sorted(renames, key=lambda pair: len(pair[0]), reverse=True)
    needles = [old.encode("latin-1", errors="replace").lower() for old, _ in pairs]
    patterns = [(re.compile(re.escape(old), re.I), new) for old, new in pairs]
    for dirpath, _, filenames in os.walk(root):
        d = pathlib.Path(dirpath)
        for fname in filenames:
            _rewrite_file_refs(d / fname, needles, patterns)


def _pick_short_name(name, used):
    """Shorten ``name`` to <= 30 Latin-1 bytes without colliding in ``used``."""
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
            return cand
        idx += 1


def shorten_long_names(root):
    """Rename host files/dirs exceeding the 30-byte Amiga OFS/FFS limit.
    Updates references inside staged text/JSON/script files and returns
    ``[(old_name, new_name), ...]``."""
    renames = []
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        d = pathlib.Path(dirpath)
        used = {n.lower() for n in dirnames + filenames}
        for name in sorted(filenames + dirnames):
            if len(name.encode("latin-1", errors="replace")) <= 30:
                continue
            cand = _pick_short_name(name, used)
            used.add(cand.lower())
            (d / name).rename(d / cand)
            renames.append((name, cand))
    rewrite_shortened_refs(root, renames)
    return renames


def _nested_subdir(root, parent, child):
    base = subdir(root, parent)
    if base is None:
        return None
    return subdir(base, child) if base.is_dir() else base / child


def _copy_missing_item(item, dst, existing, recursive):
    low = item.name.lower()
    target = existing.get(low, dst / item.name)
    if item.is_dir():
        if recursive and not target.is_file():
            copy_missing_tree(item, target, recursive=True)
    elif item.is_file() and low not in existing:
        shutil.copy2(item, target)
        existing[low] = target


def copy_missing_tree(src, dst, recursive=True):
    """Copy files (and subdirs when ``recursive``) from ``src`` into ``dst``
    without overwriting existing names (case-insensitive, matching AmigaDOS)."""
    if not src.is_dir() or dst is None:
        return
    dst.mkdir(parents=True, exist_ok=True)
    existing = {p.name.lower(): p for p in dst.iterdir()}
    for item in src.iterdir():
        _copy_missing_item(item, dst, existing, recursive)


def stage_fonts(root, boot_dir=None):
    """Stage standard Workbench Fonts/ for AGA HD boots (matches SYS:Fonts)."""
    boot = config.A1200_BOOT if boot_dir is None else pathlib.Path(boot_dir)
    if not boot.is_dir():
        return
    copy_missing_tree(boot / "Fonts", subdir(root, "fonts"), recursive=True)


def stage_datatypes(root, boot_dir=None):
    """Stage V39+ AddDataTypes, Devs/DataTypes, and Classes/DataTypes for AGA HD boots."""
    boot = config.A1200_BOOT if boot_dir is None else pathlib.Path(boot_dir)
    if not boot.is_dir():
        return
    adt = boot / "C" / "AddDataTypes"
    c_dir = subdir(root, "c")
    if adt.is_file() and c_dir is not None:
        have = {p.name.lower() for p in c_dir.iterdir()} if c_dir.is_dir() else set()
        _copy_if_missing(adt, c_dir, have)
    copy_missing_tree(boot / "Devs" / "DataTypes",
                      _nested_subdir(root, "devs", "DataTypes"), recursive=False)
    copy_missing_tree(boot / "Classes" / "DataTypes",
                      _nested_subdir(root, "libs", "datatypes"), recursive=False)


def stage_ahi(root, boot_dir=None):
    """Stage AHI device, drivers, and audio modes for AGA HD boots."""
    boot = config.A1200_BOOT if boot_dir is None else pathlib.Path(boot_dir)
    if not boot.is_dir():
        return
    ahi = boot / "Devs" / "ahi.device"
    devs = subdir(root, "devs")
    if ahi.is_file() and devs is not None:
        have = {p.name.lower() for p in devs.iterdir()} if devs.is_dir() else set()
        _copy_if_missing(ahi, devs, have)
    copy_missing_tree(boot / "Devs" / "AHI",
                      _nested_subdir(root, "devs", "AHI"), recursive=False)
    copy_missing_tree(boot / "Devs" / "AudioModes",
                      _nested_subdir(root, "devs", "AudioModes"), recursive=False)


def _is_scannable_file(path):
    if path.name.lower().endswith(".info"):
        return False
    try:
        return 0 < path.stat().st_size <= _MAX_SCAN_BYTES
    except OSError:
        return False


def _iter_scannable_files(root):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d.lower() not in _SYS_SUBDIRS]
        base = pathlib.Path(dirpath)
        for fname in filenames:
            p = base / fname
            if _is_scannable_file(p):
                yield p


def _iter_subdir_refs(data, vols, blocked):
    for m in _ASSIGN_SUBDIR_RE.finditer(data):
        vol = m.group(1).decode("latin-1")
        sub = m.group(2).decode("latin-1")
        if vol in vols and sub not in blocked:
            yield sub, m.group(3).decode("latin-1")


def _scan_assigned_subdir_refs(root, vols, root_files, blocked):
    needed = {}
    for p in _iter_scannable_files(root):
        for sub, leaf in _iter_subdir_refs(_safe_read_lower(p), vols, blocked):
            if leaf in root_files:
                needed.setdefault((sub, leaf), root_files[leaf])
    return needed


def stage_assigned_subdirs(root, assigns):
    """Mirror root files into missing ``<subdir>/<file>`` paths referenced under
    an assigned ``Demo:`` volume (e.g. ``DH1:demo/mod.gabbahv5``)."""
    vols = _demo_assign_vols(assigns)
    if not vols or not root.is_dir():
        return
    entries = list(root.iterdir())
    blocked = {p.name.lower() for p in entries} | _SYS_SUBDIRS | {".", ".."}
    root_files = {p.name.lower(): p for p in entries if p.is_file()}
    needed = _scan_assigned_subdir_refs(root, vols, root_files, blocked)
    for (sub, _), src in sorted(needed.items()):
        _copy_if_absent(src, root / sub)


def require_libs(libs_dir=None):
    """Raise unless the libraries no run does without are there: without
    them a demo that opens one ends at the prompt, and the run reads as a
    production doing nothing."""
    libs_dir = config.LIBS_DIR if libs_dir is None else libs_dir
    have = ({p.name.lower() for p in libs_dir.iterdir()}
            if libs_dir.is_dir() else set())
    if missing := sorted(ALWAYS_LIBS - have):
        raise CannotPlay(f"no {', '.join(missing)} in {libs_dir}")


def _is_packer_lib(name):
    """True for an XPK sub-library (lives in ``LIBS:compressors/``)."""
    low = name.lower()
    return low.startswith(PACKER_PREFIX) and low != "xpkmaster.library"


def assign_cmd(root):
    """Command name to invoke Assign under ``root``: ``ASSIGN`` when a file
    named ``c`` blocks creating ``c/Assign``, else ``Assign``."""
    return ASSIGN if subdir(root, "c") is None else "Assign"


def amigados_quote(value):
    """Escape AmigaDOS double-quote metacharacters (``*`` and ``"``)."""
    return value.replace("*", "**").replace('"', '*"')


def assign_lines(assigns, cmd="Assign"):
    """AmigaDOS ``Assign`` lines for a mapping or sequence of ``(name, path)``
    pairs."""
    if not assigns:
        return ""
    items = assigns.items() if isinstance(assigns, dict) else assigns
    out = []
    for name, path in items:
        vol = name.rstrip(":")
        qvol = amigados_quote(vol)
        target = f'"{qvol}:"' if any(c in vol for c in ' *"') else f"{vol}:"
        out.append(f'{cmd} >NIL: {target} "{amigados_quote(path)}"\n')
    return "".join(out)


def _collect_dir_files(directory, by_name, override=False):
    if directory is None or not directory.is_dir():
        return
    for p in sorted(directory.iterdir()):
        if not p.is_file():
            continue
        key = p.name.lower()
        if override or key not in by_name:
            by_name[key] = p


def _iter_libs(libs_dir, ks1=False):
    """All library files under ``libs_dir`` and its ``compressors/`` subdir.
    When ``ks1`` is True, files in ``libs_dir/ks1/`` override same-named
    libraries (e.g. KS 1.3-compatible diskfont.library v34 and xpkmaster v2.4)."""
    by_name = {}
    if ks1:
        _collect_dir_files(subdir(libs_dir, "ks1"), by_name, override=True)
    _collect_dir_files(libs_dir, by_name)
    _collect_dir_files(subdir(libs_dir, "compressors"), by_name)
    yield from sorted(by_name.values(), key=lambda p: p.name.lower())


def find_library(name, libs_dir=None, ks1=False):
    """The staged copy of library ``name`` (any case), or None."""
    libs_dir = config.LIBS_DIR if libs_dir is None else libs_dir
    return next((p for p in _iter_libs(libs_dir, ks1=ks1)
                 if p.name.lower() == name.lower()), None)


def _stage_assign_bin(root, s):
    c = subdir(root, "c")
    if c is None:
        (s / ASSIGN.split("/")[1]).write_bytes(assign_exe())
        return
    have_assign = c.is_dir() and "assign" in {p.name.lower() for p in c.iterdir()}
    if not have_assign:
        c.mkdir(exist_ok=True)
        (c / "Assign").write_bytes(assign_exe())


def stage_devs(root, libs_dir=None, all_libs=False):
    """Copy optional system devices (e.g. narrator.device) into ``root/devs``."""
    libs_dir = config.LIBS_DIR if libs_dir is None else libs_dir
    if not libs_dir.is_dir():
        return
    src_devs = subdir(libs_dir, "devs")
    dst_devs = subdir(root, "devs")
    if src_devs is None or dst_devs is None or not src_devs.is_dir():
        return
    have_devs = ({p.name.lower() for p in dst_devs.iterdir()}
                 if dst_devs.is_dir() else set())
    avail_devs = [p for p in sorted(src_devs.iterdir()) if p.is_file()]
    if not all_libs:
        avail_devs = _wanted_files(root, avail_devs)
    for dev in avail_devs:
        if dev.name.lower() not in have_devs:
            dst_devs.mkdir(exist_ok=True)
            shutil.copyfile(dev, dst_devs / dev.name)
            have_devs.add(dev.name.lower())


def prepare(root, command, libs_dir=None, all_libs=False, ks1=False, stack=0):
    """Make ``root`` boot like a Workbench disk into ``command`` (the
    startup-sequence text)."""
    s = subdir(root, "s")
    if s is None:
        raise CannotPlay("no place for the startup-sequence: the download"
                         " has a file named S")
    s.mkdir(exist_ok=True)
    (s / SETUP.split("/")[1]).write_bytes(setup_exe())
    (s / GO_ON.split("/")[1]).write_bytes(go_on_exe())
    stack_line = f"Stack {stack}\n" if stack else ""
    startup = s / "startup-sequence"
    unlink_case_clash(s, startup)
    startup.write_text(
        f"{SETUP}\n{stack_line}{command}",
        encoding="latin-1", errors="replace")
    _stage_assign_bin(root, s)
    prepare_libraries(root, libs_dir, all_libs=all_libs, ks1=ks1)
    stage_devs(root, libs_dir, all_libs=all_libs)


def _copy_if_missing(src, dst_dir, have):
    key = src.name.lower()
    if dst_dir is None or key in have:
        return
    dst_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst_dir / src.name)
    have.add(key)


def prepare_libraries(root, libs_dir=None, all_libs=False, ks1=False):
    """Stage libraries without changing the boot script or system assigns."""
    libs_dir = config.LIBS_DIR if libs_dir is None else libs_dir
    libs = subdir(root, "libs")
    if libs is None:
        return
    have = {p.name.lower() for p in libs.iterdir()} if libs.is_dir() else set()
    comp = subdir(libs, "compressors") if libs.is_dir() else libs / "compressors"
    have_comp = ({p.name.lower() for p in comp.iterdir()}
                 if comp is not None and comp.is_dir() else set())
    wanted = [p for p in sorted(root.iterdir())
              if p.is_file() and p.suffix.lower() == ".library"]
    if libs_dir.is_dir():
        wanted += (list(_iter_libs(libs_dir, ks1=ks1)) if all_libs
                   else _wanted_libs(root, libs_dir, ks1=ks1))
    for lib in wanted:
        if _is_packer_lib(lib.name):
            _copy_if_missing(lib, comp, have_comp)
        else:
            _copy_if_missing(lib, libs, have)


_WB_BOOT_HEADER = (
    "FailAt 21\n"
    "C:SetPatch QUIET\n"
    "C:MakeDir RAM:T RAM:Clipboards RAM:ENV RAM:ENV/Sys\n"
    "C:Assign >NIL: ENVARC: SYS:Prefs/Env-Archive\n"
    "If EXISTS ENVARC:\n"
    "  C:Copy >NIL: ENVARC: RAM:ENV ALL NOREQ\n"
    "EndIf\n"
    "C:Assign >NIL: ENV: RAM:ENV\n"
    "C:Assign >NIL: T: RAM:T\n"
    "C:Assign >NIL: CLIPS: RAM:Clipboards\n"
    "C:Assign >NIL: REXX: S:\n"
    "C:Assign >NIL: PRINTERS: DEVS:Printers\n"
    "C:Assign >NIL: KEYMAPS: DEVS:Keymaps\n"
    "C:Assign >NIL: LOCALE: SYS:Locale\n"
    "C:Assign >NIL: PREFS: SYS:Prefs\n"
    "C:Assign >NIL: LIBS: SYS:Classes ADD\n"
    "C:AddDataTypes REFRESH QUIET\n"
    "If EXISTS C:AddAudioModes\n"
    "  C:AddAudioModes >NIL: REFRESH\n"
    "EndIf\n"
    "If EXISTS DEVS:Monitors/PAL\n"
    "  DEVS:Monitors/PAL >NIL:\n"
    "EndIf\n"
    "If EXISTS DEVS:Monitors/NTSC\n"
    "  DEVS:Monitors/NTSC >NIL:\n"
    "EndIf\n"
    "If EXISTS Demo:Libs\n"
    "  C:Assign >NIL: LIBS: Demo:Libs\n"
    "  C:Assign >NIL: LIBS: SYS:Libs ADD\n"
    "  C:Assign >NIL: LIBS: SYS:Classes ADD\n"
    "EndIf\n"
    "If EXISTS Demo:Fonts\n"
    "  C:Assign >NIL: FONTS: Demo:Fonts ADD\n"
    "EndIf\n"
    "If EXISTS Demo:Devs\n"
    "  C:Assign >NIL: DEVS: Demo:Devs ADD\n"
    "EndIf\n"
    "If EXISTS Demo:C\n"
    "  Path Demo:C ADD\n"
    "EndIf\n"
    "Stack 131072\n"
    "Echo \"\"\n"
    "CD Demo:\n"
)


def _symlink_wb_tree(boot_dir, sys_root):
    sys_root.mkdir(parents=True, exist_ok=True)
    for entry in boot_dir.iterdir():
        if entry.name.lower() != "s":
            os.symlink(entry.resolve(), sys_root / entry.name)
    s_dst = sys_root / "S"
    s_dst.mkdir(exist_ok=True)
    s_src = subdir(boot_dir, "s")
    if s_src is not None and s_src.is_dir():
        for entry in s_src.iterdir():
            if entry.name.lower() != "startup-sequence":
                os.symlink(entry.resolve(), s_dst / entry.name)
    return s_dst


def _wb_launch_body(command):
    if command is None:
        return "If EXISTS Demo:S/Startup-Sequence\n  Execute Demo:S/Startup-Sequence\nEndIf\n"
    body = command.removeprefix(f"{GO_ON}\n")
    return body if body.endswith("\n") else body + "\n"


def prepare_wb_boot(sys_root, command, boot_dir=None, assigns=()):
    """Build a Workbench boot volume at ``sys_root`` backed by ``boot_dir``
    (default ``config.A1200_BOOT``)."""
    boot_dir = config.A1200_BOOT if boot_dir is None else boot_dir
    s_dst = _symlink_wb_tree(boot_dir, sys_root)
    startup = _WB_BOOT_HEADER + assign_lines(assigns) + _wb_launch_body(command)
    (s_dst / "Startup-Sequence").write_text(
        startup, encoding="latin-1", errors="replace")


def _safe_read_lower(path):
    return _safe_read(path).lower()


def _wanted_files(root, avail):
    """The files in ``avail`` whose names appear anywhere under ``root``."""
    wanted = {p.name.lower() for p in avail}
    named = set()
    for d, _, files in os.walk(root):
        for f in files:
            data = _safe_read_lower(pathlib.Path(d) / f)
            named |= {n for n in wanted if n.encode() in data}
            wanted -= named
    return [p for p in avail if p.name.lower() in named]


def _wanted_libs(root, libs_dir, ks1=False):
    """The files of ``libs_dir`` the tree under ``root`` asks for."""
    avail = list(_iter_libs(libs_dir, ks1=ks1))
    wanted = {p.name.lower() for p in avail} - ALWAYS_LIBS
    named = set()
    for d, _, files in os.walk(root):
        for f in files:
            data = _safe_read_lower(pathlib.Path(d) / f)
            named |= {n for n in wanted if n.encode() in data}
            wanted -= named
    if "xpkmaster.library" in named:
        named |= {n for n in wanted if n.startswith(PACKER_PREFIX)}
    return [p for p in avail if p.name.lower() in named | ALWAYS_LIBS]
