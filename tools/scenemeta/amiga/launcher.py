"""Executable selection, launcher script detection, project icons, and assigns."""

import itertools
import pathlib
import re
import struct

from . import workbench
from .archive import _norm, _rel, _script_text, _walk_files, sniff

_DATA_EXTS = {".dat", ".data", ".bin", ".ovl"}
_CPU_EXTS = {".020", ".030", ".040", ".060", ".881", ".882"}
_SUBPART_EXT = re.compile(r"^\.(?:[a-z]\d{2,3}|dat\d+|data\d+|bak|old)$", re.I)
_ALT_TARGET_EXTS = {".ppc", ".wos", ".elf", ".mos", ".pup", ".cgx", ".rtg", ".p96", ".vga"}
_ALT_TARGET_RE = re.compile(
    r"(?:^|[._-])(?:ppc|wos|warpos|powerup|pup|morphos|cgx|cgxahi|cgfx|rtg|p96)(?:$|[._-])", re.I)
_HELPER_RE = re.compile(
    r"(?:^|[._-])(?:starter|launcher|prefs|setup|config|writer)$", re.I)
_CLI_TOOLS = {"list", "wait", "echo", "copy", "assign", "run", "type", "dir",
              "delete", "makedir", "avail", "version", "cd", "setmap", "endcli"}
_DOC_EXTS = {".readme", ".txt", ".nfo", ".diz", ".doc", ".guide", ".man",
             ".asc", ".ans", ".html", ".htm", ".md"}
_SYSTEM_DIRS = {"c", "l", "libs", "devs", "fonts", "system", "prefs",
                "utilities", "tools", "expansion", "storage", "classes"}
_BBS_AD_CODE = bytes.fromhex("2c78000443f9000000a84eaefe6823c0000000a0")
_LAUNCH_NAME = re.compile(
    r"(?:^|[._! -])(?:runme|start|go|run|execute|demo)(?:$|[._! -])", re.I)

_STD_VOLS = {
    "ram", "sys", "s", "c", "l", "libs", "devs", "fonts", "env", "envarc",
    "t", "clips", "rexx", "locale", "prefs", "printers", "keymaps", "help",
    "nil", "con", "raw", "prt", "ser", "par", "speak", "pipe", "audio", "aux",
    "df0", "df1", "df2", "df3", "dh0", "dh1", "dh2", "dh3", "rad", "pc0",
    "pc1", "progdir", "demo", "workbench", "hd0", "hd1",
    "http", "https", "ftp", "mailto",
}
_BIN_VOL_RE = re.compile(rb"([A-Za-z][A-Za-z0-9_.-]{1,20}):([A-Za-z0-9_./+-]{2,40})")
_TXT_ASSIGN_LINE_RE = re.compile(r"(?im)^\s*(?:c:)?assign\b[^\n]*")
_TXT_VOL_RE = re.compile(r'"?([A-Za-z][A-Za-z0-9_.-]{1,20}):"?')
_TXT_ASSIGN_PROSE_RE = re.compile(
    r'(?i)\bassign(?:ez)?\b[^:\n]{0,40}?"?([A-Za-z][A-Za-z0-9_.-]{1,20}):"?')


def _is_script(path):
    return _script_text(path) is not None


def _named_script(tree, run):
    """The script an entry names in ``tree`` by its name or its path, or None."""
    return next((p for p in sorted(_walk_files(tree))
                 if run in (p.name, _rel(p, tree)) and _is_script(p)), None)


def _startup_script(tree):
    """Find ``s/startup-sequence`` (or DOS 8.3 ``s/startup-``) in ``tree``."""
    return next((p for p in sorted(_walk_files(tree))
                 if p.parent.name.lower() == "s"
                 and p.name.lower() in ("startup-sequence", "startup-")), None)


def _is_amos_file(p, exe):
    if p == exe or not p.is_file():
        return False
    if p.suffix.lower() == ".info":
        return False
    if p.suffix.lower() == ".amos":
        return True
    try:
        return p.read_bytes()[:16].startswith(b"AMOS Basic V1.")
    except OSError:
        return False


def _ramos_script(exe):
    """For a bare RAMOS/AMOS interpreter executable, find the largest ``.amos`` file."""
    low = exe.name.lower()
    if not (low.startswith("ramos") or low in ("amos", "amos.exe")):
        return None
    cands = [p for p in exe.parent.iterdir() if _is_amos_file(p, exe)]
    return max(cands, key=lambda p: p.stat().st_size, default=None)


def _is_bbs_ad(path):
    """True for SpeedHunk/Exe-Ad BBS advert stubs bundled in archive roots."""
    try:
        with open(path, "rb") as f:
            head = f.read(160)
    except OSError:
        return False
    return b"HEADDBGV01" in head[24:64] and _BBS_AD_CODE in head[64:160]


def _is_data_or_subpart(path):
    suf = path.suffix.lower()
    return suf in _DATA_EXTS or (suf not in _CPU_EXTS and bool(_SUBPART_EXT.match(suf)))


def _is_alt_target(path):
    return path.suffix.lower() in _ALT_TARGET_EXTS or bool(_ALT_TARGET_RE.search(path.stem))


def _is_helper_exe(path):
    low = path.name.lower()
    return (path.suffix.lower() == ".low"
            or low in _CLI_TOOLS
            or bool(_HELPER_RE.search(path.stem)))


def _is_bitmap_font(path):
    """True for AmigaOS bitmap font files (e.g. ``aed2/8f`` beside ``aed2.font``)."""
    parent = path.parent
    if not parent.parent.is_dir():
        return False
    want = (parent.name + ".font").lower()
    return any(q.name.lower() == want for q in parent.parent.iterdir())


def _in_system_dir(rel, extra=()):
    dirs = _SYSTEM_DIRS | set(extra)
    return any(part.lower() in dirs for part in rel[:-1])


def _is_installer_or_handler(low):
    return (any(tok in low for tok in ("install", "instal."))
            or low.endswith(("instal", "-handler"))
            or low in ("setpatch", "setpatch.exe"))


def _skip_implicit_exe(p, rel):
    if _in_system_dir(rel):
        return True
    if p.suffix.lower() in (".library", ".device", ".info", ".slave"):
        return True
    return _is_installer_or_handler(p.name.lower()) or _is_bitmap_font(p)


def _exe_sort_key(p, tree, title, run):
    return (run not in (p.name, _rel(p, tree)),
            _is_bbs_ad(p),
            _is_data_or_subpart(p),
            _is_alt_target(p),
            _is_helper_exe(p),
            not _named_after(p.stem, title),
            len(p.relative_to(tree).parts),
            not p.with_name(p.name + ".info").exists(),
            p.suffix.lower() != ".exe",
            -p.stat().st_size)


def _is_exe_candidate(p, tree, run, excl):
    rel = p.relative_to(tree).parts
    rel_str = _rel(p, tree)
    if run not in (p.name, rel_str) and _skip_implicit_exe(p, rel):
        return False
    if p.name in excl or rel_str in excl:
        return False
    return sniff(p) == "exe"


def _pick_exe(tree, title="", run=None, exclude=()):
    """The executable a user would start in an unpacked tree, plus a note."""
    excl = set(exclude)
    cands = [p for p in _walk_files(tree)
             if _is_exe_candidate(p, tree, run, excl)]
    if not cands:
        return None, ""
    cands.sort(key=lambda p: _exe_sort_key(p, tree, title, run))
    exe = cands[0]
    note = f"{len(cands)} executables, picked {exe.name}" if len(cands) > 1 else ""
    return exe, note


def _quoted_run_split(run):
    if not run.startswith('"'):
        return None
    end = run.find('"', 1)
    if end <= 1 or not run[end + 1:end + 2].isspace():
        return None
    rest = run[end + 1:].strip()
    return (run[1:end], rest) if rest else None


def _run_splits(run):
    """Candidate ``(target, args)`` pairs when ``run`` may carry CLI args."""
    if not run or any(c in run for c in "\r\n"):
        return []
    quoted = _quoted_run_split(run)
    out = [quoted] if quoted else []
    for m in reversed(list(re.finditer(r"\s+", run))):
        target, args = run[:m.start()], run[m.end():].strip()
        if target and args:
            out.append((target, args))
    return out


def _exe_matches_name(exe, tree, target):
    return exe is not None and target in (exe.name, _rel(exe, tree))


def _matches_exe(tree, target, excl):
    return any(_is_exe_candidate(p, tree, target, excl)
               and target in (p.name, _rel(p, tree))
               for p in _walk_files(tree))


def _q(name):
    """Double-quote an AmigaDOS command/argument, escaping ``*`` and ``"``."""
    return f'"{workbench.amigados_quote(name)}"'


def _run_cmd(target, args=""):
    return f"{_q(target)} {args}" if args else _q(target)


def _exe_command(exe, args=""):
    """Startup-sequence command line for ``exe`` (pairing RAMOS with its ``.amos`` file)."""
    if args:
        return f"{_q(exe.name)} {args}\n"
    amos = _ramos_script(exe)
    if amos is None:
        return f"{_q(exe.name)}\n"
    amos_arg = _q(amos.name) if any(c in amos.name for c in ' *"') else amos.name
    return f"{_q(exe.name)} {amos_arg}\n"


def _pick_exe_run(tree, title="", run=None, exclude=()):
    """Resolve ``run`` to ``(exe, args, note)``, matching literal filenames
    with spaces before splitting trailing CLI arguments."""
    exe, note = _pick_exe(tree, title, run, exclude)
    if not run or _exe_matches_name(exe, tree, run):
        return exe, "", note
    excl = set(exclude)
    for target, args in _run_splits(run):
        if _matches_exe(tree, target, excl):
            matched, m_note = _pick_exe(tree, title, target, exclude)
            return matched, args, m_note
    return exe, "", note


def _named_after(name, title):
    n, t = _norm(name), _norm(title)
    if not (t and n):
        return False
    if len(n) < 2 or n.isdigit():
        return n == t
    return n in t or t in n


def _command_base(token):
    """An Amiga command's filename without its volume or directory."""
    return token.rsplit("/", 1)[-1].rsplit(":", 1)[-1].lower()


def _script_calls_any(path, exes):
    for ln in path.read_text("latin-1", errors="replace").splitlines():
        s = ln.strip()
        if not s or s.startswith(";"):
            continue
        tok = s.split()[0].strip('"')
        if _command_base(tok) in exes:
            return True
    return False


def _is_launcher_candidate(p, rel, exes):
    if _in_system_dir(rel, ("s",)):
        return False
    if "install" in p.name.lower() or p.suffix.lower() in _DOC_EXTS | {".info"}:
        return False
    return _is_script(p) and _script_calls_any(p, exes)


def _launcher_scripts(tree, title=""):
    """Small text files outside system dirs with a line naming an executable."""
    exes = {q.name.lower() for q in _walk_files(tree)
            if not _in_system_dir(q.relative_to(tree).parts)
            and sniff(q) == "exe"}
    if not exes:
        return []
    cands = [p for p in _walk_files(tree)
             if _is_launcher_candidate(p, p.relative_to(tree).parts, exes)]
    cands.sort(key=lambda p: (not _named_after(p.name, title),
                              not p.with_name(p.name + ".info").exists(),
                              len(p.relative_to(tree).parts)))
    return cands


def _launch_script(tree, title=""):
    """The first launcher candidate, for a fallback or merged disk set."""
    return next(iter(_launcher_scripts(tree, title)), None)


def _parse_script_commands(script):
    raw_lines = [ln.strip() for ln in script.read_text("latin-1", errors="replace").splitlines()
                 if ln.strip() and not ln.lstrip().startswith(";")]
    out = []
    for ln in raw_lines:
        tokens = re.findall(r'"[^"]*"|\S+', ln)
        cmd = [tok.strip('"') for tok in itertools.takewhile(
            lambda tok: not tok.startswith(";"), tokens)]
        if cmd:
            out.append(cmd)
    return out


def _is_recognizable_launcher_name(script, title):
    if script.suffix.lower() == ".ascii":
        return False
    return (_named_after(script.stem, title)
            or bool(_LAUNCH_NAME.search(script.stem))
            or script.suffix.lower() == ".bat"
            or script.stem.isdigit())


def _has_call_args(calls):
    return any(any(not tok.startswith((">", "<", ";")) for tok in cmd[1:])
               for cmd in calls)


def _has_setup_cmd(commands):
    return any(_command_base(cmd[0]) in ("assign", "cd") for cmd in commands)


def _called_exes(commands, exes):
    calls = [cmd for cmd in commands if _command_base(cmd[0]) in exes]
    return calls, {_command_base(cmd[0]) for cmd in calls}


def _script_adds_value(commands, exes, exe_low, named_after_title):
    if any(_command_base(cmd[0]) == "requestchoice" for cmd in commands):
        return False
    calls, names = _called_exes(commands, exes)
    if len(names) > 1 or _has_call_args(calls):
        return True
    if _has_setup_cmd(commands):
        return True
    return bool(names) and exe_low not in names and named_after_title


def _non_cli_exes(tree):
    return {p.name.lower() for p in _walk_files(tree)
            if not _in_system_dir(p.relative_to(tree).parts)
            and p.name.lower() not in _CLI_TOOLS | {"cpu", "setpatch"}
            and sniff(p) == "exe"}


def _preferred_launcher(tree, title, exe):
    """A recognizable launcher that adds parts, arguments or setup."""
    exes = _non_cli_exes(tree)
    exe_low = exe.name.lower()
    cands = [s for s in _launcher_scripts(tree, title)
             if _is_recognizable_launcher_name(s, title)
             and _script_adds_value(_parse_script_commands(s), exes, exe_low,
                                    _named_after(s.stem, title))]
    cands.sort(key=lambda p: (len(p.relative_to(tree).parts),
                              not _named_after(p.stem, title)))
    return cands[0] if cands else None


def _skip_icon_image(data, off):
    if off + 20 > len(data):
        return None
    _, _, w, h, depth = struct.unpack(">hhhhh", data[off:off + 10])
    if w <= 0 or h <= 0:
        return None
    if not 1 <= depth <= 8:
        return None
    return off + 20 + ((w + 15) // 16) * 2 * h * depth


def _skip_icon_images(data, off):
    for ptr_off in (22, 26):
        if not struct.unpack(">I", data[ptr_off:ptr_off + 4])[0]:
            continue
        off = _skip_icon_image(data, off)
        if off is None:
            return None
    return off


def _is_wb_project_icon(data):
    if len(data) < 78 or data[:2] != b"\xe3\x10":
        return False
    return data[48] == 4 and struct.unpack(">I", data[50:54])[0] != 0


def _read_icon_tool(data, off):
    if off is None or off + 4 > len(data):
        return None
    slen = struct.unpack(">I", data[off:off + 4])[0]
    if slen == 0 or off + 4 + slen > len(data):
        return None
    return data[off + 4:off + 4 + slen].rstrip(b"\0").decode("latin-1", "replace").strip() or None


def _info_default_tool(info_path):
    """Default Tool string of an Amiga Workbench Project icon, or None."""
    try:
        data = info_path.read_bytes()
    except OSError:
        return None
    if not _is_wb_project_icon(data):
        return None
    off = 78 + (56 if struct.unpack(">I", data[66:70])[0] else 0)
    return _read_icon_tool(data, _skip_icon_images(data, off))


def _collect_regex_vols(pattern, text, vols):
    for m in pattern.finditer(text):
        vol = m.group(1)
        if vol.lower() not in _STD_VOLS:
            vols.setdefault(vol.lower(), vol)


def _scan_text_assigns(path, data, vols):
    text = data.decode("latin-1", "replace")
    for m in _TXT_ASSIGN_LINE_RE.finditer(text):
        _collect_regex_vols(_TXT_VOL_RE, m.group(0), vols)
    if path.suffix.lower() in _DOC_EXTS or "install" in path.name.lower():
        _collect_regex_vols(_TXT_ASSIGN_PROSE_RE, text, vols)


def _scan_bin_assigns(data, entries, vols):
    for m in _BIN_VOL_RE.finditer(data):
        vol = m.group(1).decode("latin-1")
        vlow = vol.lower()
        if vlow in _STD_VOLS or vlow.endswith("progdir"):
            continue
        target_first = m.group(2).decode("latin-1").split("/", 1)[0].lower()
        if target_first in entries:
            vols.setdefault(vlow, vol)


def _read_assign_candidate(p, root):
    if _in_system_dir(p.relative_to(root).parts, ("s",)) or p.suffix.lower() == ".info":
        return None
    try:
        size = p.stat().st_size
        return p.read_bytes() if 0 < size <= 2_000_000 else None
    except OSError:
        return None


def _singular_font_dir(root, entries):
    if not root.is_dir() or "fonts" in entries:
        return None
    return next((p.name for p in root.iterdir()
                 if p.is_dir() and p.name.lower() == "font"), None)


def _collect_assign_vols(root, entries):
    vols = {}
    for p in sorted(_walk_files(root)):
        data = _read_assign_candidate(p, root)
        if data is None:
            continue
        if b"\0" not in data and len(data) <= 32768:
            _scan_text_assigns(p, data, vols)
        else:
            _scan_bin_assigns(data, entries, vols)
    return vols


def _inferred_assigns(root):
    """Infer non-standard AmigaDOS volume assigns a demo in ``root`` expects."""
    entries = {p.name.lower() for p in root.iterdir()} if root.is_dir() else set()
    vols = _collect_assign_vols(root, entries)
    out = {v: "Demo:" for _, v in sorted(vols.items())} if len(vols) <= 8 else {}
    font_name = _singular_font_dir(root, entries)
    if font_name is not None:
        out["FONTS"] = f"Demo:{font_name}"
    return out


def _archive_root(root):
    """The top-level unpacked archive directory containing ``root``."""
    cur = pathlib.Path(root)
    for parent in (cur, *cur.parents):
        if parent.parent.name == "x":
            return parent
    return cur
