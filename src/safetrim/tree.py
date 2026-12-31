"""What is in the target folder: files grouped into units, and what each unit is.

A *unit* is the smallest thing that is removed or kept as a whole: a module with its cached bytecode, or a
file with the symbolic links that point to it. Removing only half of a unit would break it for sure.
"""

from __future__ import annotations

import ast
import csv
import fnmatch
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set

from .errors import Note, TargetError
from .natives import needed

LEVELS = ("safe", "balanced", "max")
STDLIB = "(Python)"  # "package" of the standard library's modules and Tcl/Tk files in a frozen app
_TCL = {"_tcl_data", "_tk_data", "tcl8", "tcl", "tk"}

_JUNK_DIRS = {"tests", "test", "docs", "doc", "examples", "example", "benchmarks", "include"}
_JUNK_SUFFIXES = (
    ".pyi", ".pxd", ".pyx", ".pxi", ".c", ".cc", ".cpp", ".h", ".hh", ".hpp", ".lib", ".a", ".pdb", ".pc",
    ".cmake", ".rst", ".md",
)
_LICENSE = re.compile(r"(^|[-_.])(licen[cs]es?|copying|copyright|notice|authors)([-_.]|$)", re.I)
_META_DIR = re.compile(r"\.(dist-info|egg-info)$", re.I)
# Needed to start on a PC that is not this one, even when this PC never reads them from the folder.
_RUNTIME_DLL = re.compile(
    r"^(python3\w*\.dll|libpython.*|vcruntime\w*\.dll|msvcp\w*\.dll|concrt\w*\.dll|vcomp\w*\.dll|"
    r"ucrtbase\.dll|api-ms-win-.*\.dll)$", re.I)

# Loaded by name when needed, so nothing is linked to them: HTTPS in Qt and others.
_LOADED_BY_NAME = re.compile(r"^(lib)?(ssl|crypto|ssleay|libeay|eay32)[-_.\d]", re.I)
# What Qt falls back to on a PC without a working graphics driver, which this one is probably not.
_GRAPHICS_FALLBACK = {"opengl32sw.dll", "d3dcompiler_47.dll", "libegl.dll", "libglesv2.dll"}


def is_native(rel: str) -> bool:
    name = rel.rsplit("/", 1)[-1].lower()
    return name.endswith((".dll", ".pyd", ".so", ".dylib")) or ".so." in name


def is_extension(rel: str) -> bool:
    """A Python module in the form of a library (``x.pyd``, ``x.cpython-313-x86_64-linux-gnu.so``)."""
    name = rel.rsplit("/", 1)[-1].lower()
    return name.endswith((".pyd", ".abi3.so")) or bool(re.search(r"\.(cpython|pypy)[^/]*\.so$", name))


def is_junk(rel: str) -> bool:
    """Files a running program normally has no use for: tests, docs, headers, type stubs, debug symbols."""
    parts = rel.lower().split("/")
    return parts[-1].endswith(_JUNK_SUFFIXES) or any(p in _JUNK_DIRS for p in parts[:-1])


@dataclass
class Unit:
    """Files that are removed or kept together. ``files`` are ``/``-separated paths inside the target."""

    id: str
    files: List[str]
    size: int = 0
    kind: str = "data"  # "junk" | "native" | "code" | "data" | "cache" (bytecode split from its source)
    package: str = ""  # top-level package (or loose file) it belongs to
    third_party: bool = False  # False: may be the user's own file, never a candidate
    protected: str = ""  # why it is always kept, if it is
    used: bool = False  # seen being read during the untouched runs


@dataclass
class Tree:
    root: Path
    layout: str  # "venv" | "pyinstaller" | "packages" | "folder"
    base: str  # where top-level packages live, "" or "some/dir/"
    units: List[Unit]
    files: Dict[str, int] = field(default_factory=dict)  # rel -> size (links: 0)
    imported: Set[str] = field(default_factory=set)  # packages that your own code imports, used or not
    dists: Dict[str, List[str]] = field(default_factory=dict)  # "x-1.0.dist-info" path -> its files
    notes: List[str] = field(default_factory=list)

    @property
    def size(self) -> int:
        return sum(self.files.values())


def walk_files(root: Path) -> Dict[str, os.stat_result]:
    """``{relative path: lstat}`` of files and links, including links to folders (which are not entered)."""
    out: Dict[str, os.stat_result] = {}
    stack = [("", str(root))]
    while stack:
        prefix, folder = stack.pop()
        with os.scandir(folder) as it:
            for e in it:
                rel = prefix + e.name
                if e.is_dir(follow_symlinks=False):
                    stack.append((rel + "/", e.path))
                else:
                    out[rel] = os.lstat(e.path)  # not e.stat(): on Windows that may be out of date
    return out


def detect_layout(root: Path) -> str:
    if (root / "pyvenv.cfg").is_file():
        return "venv"
    if (root / "_internal").is_dir() or (root / "base_library.zip").is_file():
        return "pyinstaller"
    if any(_META_DIR.search(p.name) for p in root.iterdir() if p.is_dir()):
        return "packages"
    return "folder"


def _package_base(root: Path, layout: str) -> str:
    if layout == "venv":
        for sp in [root / "Lib" / "site-packages", *sorted(root.glob("lib/python*/site-packages"))]:
            if sp.is_dir():
                return sp.relative_to(root).as_posix() + "/"
        raise TargetError(f"{root} has a pyvenv.cfg but no site-packages folder", "no-packages")
    if layout == "pyinstaller" and (root / "_internal").is_dir():
        return "_internal/"
    return ""


def _read_records(root: Path, base: str) -> Dict[str, List[str]]:
    """Files each installed distribution owns, from ``RECORD`` (or ``installed-files.txt``)."""
    out: Dict[str, List[str]] = {}
    folder = root / base if base else root
    for meta in sorted(folder.iterdir()):
        if not meta.is_dir() or not _META_DIR.search(meta.name):
            continue
        rels: List[str] = []
        try:
            if (meta / "RECORD").is_file():
                with open(meta / "RECORD", encoding="utf-8", newline="") as fh:
                    names = [row[0] for row in csv.reader(fh) if row]
                start = base
            elif (meta / "installed-files.txt").is_file():
                names = (meta / "installed-files.txt").read_text(encoding="utf-8").splitlines()
                start = base + meta.name + "/"
            else:
                names, start = [], base
        except (OSError, UnicodeError, csv.Error):
            continue
        for n in names:
            rel = os.path.normpath(start + n.replace("\\", "/")).replace(os.sep, "/")
            if not rel.startswith("..") and not os.path.isabs(n):
                rels.append(rel)
        out[base + meta.name] = rels
    return out


def _source_of(rel: str) -> str:
    """The module a bytecode file belongs to: ``a/__pycache__/b.cpython-313.pyc`` -> ``a/b.py``."""
    if not rel.lower().endswith(".pyc"):
        return rel
    folder, _, name = rel.rpartition("/")
    if folder == "__pycache__" or folder.endswith("/__pycache__"):
        folder = folder[: -len("__pycache__")].rstrip("/")
        name = name.split(".", 1)[0] + ".py"
    else:
        name = name[:-1]
    return f"{folder}/{name}" if folder else name


def is_spare_bytecode(rel: str, files: Iterable[str]) -> bool:
    """Bytecode in ``__pycache__`` that Python can do without, because the module's source is in ``files``."""
    return "__pycache__" in rel.split("/")[:-1] and rel.lower().endswith(".pyc") and _source_of(rel) in files


def spare_bytecode(tree: Tree) -> int:
    """Bytes of ``__pycache__`` files that ``--no-bytecode`` would try to leave out."""
    kept = {f for u in tree.units if u.protected for f in u.files}
    return sum(n for f, n in tree.files.items() if f not in kept and is_spare_bytecode(f, tree.files))


def load_tree(root: Path, *, keep: Sequence[str] = (), also: Sequence[str] = (), split_bytecode: bool = False) -> Tree:
    """Read ``root``. ``keep`` / ``also``: patterns that are always kept / may also be removed.
    ``split_bytecode``: bytecode that has its source next to it becomes a unit of its own."""
    layout = detect_layout(root)
    base = _package_base(root, layout)
    stats = walk_files(root)
    real_root = os.path.realpath(root)

    # 1. Put files into units.
    unit_of: Dict[str, str] = {}
    fixed_links: Set[str] = set()
    for rel in stats:
        full = root / rel
        if full.is_symlink():
            target = os.path.realpath(full)
            inside = os.path.relpath(target, real_root).replace(os.sep, "/") if target.startswith(real_root + os.sep) else ""
            if inside in stats and not os.path.isdir(target):
                unit_of[rel] = _source_of(inside)
            else:  # a folder, something outside, or broken: leave it alone
                unit_of[rel] = rel
                fixed_links.add(rel)
        elif split_bytecode and is_spare_bytecode(rel, stats):
            unit_of[rel] = rel
        else:
            unit_of[rel] = _source_of(rel)
    members: Dict[str, List[str]] = {}
    for rel, uid in unit_of.items():
        members.setdefault(uid, []).append(rel)

    # 2. Describe them.
    dists = _read_records(root, base) if layout in ("venv", "packages") else {}
    owned = {f for files in dists.values() for f in files}
    owned_units = {unit_of[f] for f in owned if f in unit_of}
    sizes = {rel: (0 if (root / rel).is_symlink() else st.st_size) for rel, st in stats.items()}
    units: List[Unit] = []
    for uid, files in members.items():
        u = Unit(uid, sorted(files), sum(sizes[f] for f in files))
        u.kind = "junk" if is_junk(uid) else "native" if is_native(uid) else "code" if uid.lower().endswith((".py", ".pyc")) else "data"
        if split_bytecode and is_spare_bytecode(uid, stats) and uid not in fixed_links:
            u.kind = "cache"
        if uid.startswith(base):
            u.package = uid[len(base):].split("/", 1)[0]
            if layout in ("pyinstaller", "folder") and (
                    "/lib-dynload/" in uid or u.package in _TCL or ("/" not in uid[len(base):] and is_extension(uid))):
                u.package = STDLIB
        u.protected = "link" if uid in fixed_links else _always_keep(uid, layout, base)
        units.append(u)

    # 3. Which of them are third-party? The user's own files are never candidates.
    if layout in ("venv", "packages"):
        for u in units:
            u.third_party = u.id in owned_units
    else:  # no install records in a frozen app: a folder with native libraries is a package, plain data may be yours
        packages = {u.package for u in units if u.package and any(is_native(f) for f in u.files)}
        for u in units:
            u.third_party = u.package in packages or u.package == STDLIB
    for u in units:
        if u.kind == "cache":
            u.third_party = True  # also next to the user's own modules: the source stays
        elif also and matches(u, also):
            u.third_party = True
            u.kind = "junk"
        if keep and matches(u, keep):
            u.protected = "--keep"
    tree = Tree(root, layout, base, sorted(units, key=lambda u: u.id), files=sizes, dists=dists)
    if layout == "venv" and re.search(r"include-system-site-packages\s*=\s*true",
                                      (root / "pyvenv.cfg").read_text(encoding="utf-8", errors="replace"), re.I):
        tree.notes.append(Note("this environment also uses the system's packages; a package found there can hide "
                               "that its copy here was removed", "system-packages"))
    if layout in ("venv", "packages") and not owned:
        tree.notes.append(Note("no install records (*.dist-info/RECORD) found, so nothing here can be told apart "
                               "from your own files", "no-records"))
    return tree


def _always_keep(rel: str, layout: str, base: str) -> str:
    parts = rel.split("/")
    name = parts[-1]
    if _LICENSE.search(name) or any(p.lower() in ("licenses", "license") for p in parts[:-1]):
        return "license"
    if any(_META_DIR.search(p) for p in parts):
        return "metadata"
    if name.endswith((".pth", ".egg-link")) or name in ("pyvenv.cfg", "base_library.zip", "sitecustomize.py"):
        return "startup"
    if _RUNTIME_DLL.match(name):
        return "runtime"
    if name == "cacert.pem":
        return "certificates"
    if layout == "venv" and not rel.startswith(base):
        return "environment"
    if layout in ("pyinstaller", "folder") and name.lower().endswith(".exe"):
        return "program"
    if layout in ("pyinstaller", "folder") and "/" not in rel and not is_native(rel):
        return "program"
    return ""


def matches(u: Unit, patterns: Iterable[str]) -> bool:
    """A pattern is a package name, a path inside the folder (or the package folder), or a wildcard for one."""
    for pat in patterns:
        pat = pat.replace("\\", "/").strip("/")
        if pat and (u.package == pat or any(_match_path(f, pat) for f in u.files)):
            return True
    return False


def _match_path(rel: str, pat: str) -> bool:
    if rel == pat or rel.startswith(pat + "/") or fnmatch.fnmatch(rel, pat):
        return True
    return ("/" + rel).endswith("/" + pat) or ("/" + pat + "/") in ("/" + rel) or fnmatch.fnmatch(rel, "*/" + pat)


def candidates(tree: Tree, level: str, *, hidden_native: Optional[Set[str]] = None, blind: bool = False) -> List[Unit]:
    """Units that ``level`` allows to try without.

    ``hidden_native``: library names whose use could go unnoticed. ``blind``: reading a file goes unnoticed.
    """
    if level not in LEVELS:
        raise ValueError(f"level must be one of {', '.join(LEVELS)}")
    used_packages = {u.package for u in tree.units if u.used} | tree.imported | {STDLIB}
    linked = _still_linked(tree, used_packages) if level == "balanced" else set()
    out = []
    for u in tree.units:
        if (u.used and u.kind != "cache") or u.protected or not u.third_party:
            continue  # reading bytecode does not mean it is needed: the source does the same
        if u.kind not in ("junk", "cache"):
            if level == "safe":
                continue
            if u.kind == "native" and hidden_native and any(f.rsplit("/", 1)[-1].lower() in hidden_native for f in u.files):
                continue
            if blind and u.kind == "data" and u.package == STDLIB:
                continue  # hundreds of small Tcl/Tk files, most of them read at start: not worth the runs
            if level == "balanced" and (u.id in linked if u.kind == "native" else u.package in used_packages):
                continue  # part of a package that is used: may be loaded later, by a feature nobody checked
        out.append(u)
    return out


def _still_linked(tree: Tree, used_packages: Set[str]) -> Set[str]:
    """Unused libraries that a used package can still load: its extension modules, everything those are linked
    to, and the plugins that work with just that. (A plugin that alone needs more libraries does not count.)"""
    natives = {u.id: u for u in tree.units if u.kind == "native" and u.protected != "link"}
    by_name: Dict[str, Set[str]] = {}
    for u in natives.values():
        for f in u.files:
            by_name.setdefault(f.rsplit("/", 1)[-1].lower(), set()).add(u.id)
    links: Dict[str, Set[str]] = {}

    def links_of(uid: str) -> Set[str]:
        if uid not in links:
            links[uid] = {t for name in needed(tree.root / uid) for t in by_name.get(name, ())} - {uid}
        return links[uid]

    file_name = {uid: uid.rsplit("/", 1)[-1].lower() for uid in natives}
    draws = any(u.used and re.search(r"qt\w*(opengl|quick|webengine)", file_name[uid]) for uid, u in natives.items())
    kept: Set[str] = set()
    stack = [uid for uid, u in natives.items()
             if u.used or u.protected or not u.third_party or (is_extension(uid) and u.package in used_packages)
             or "/plugins/platforms/" in uid.lower()  # Qt picks one of these by the desktop it runs on
             or _LOADED_BY_NAME.match(file_name[uid]) or (draws and file_name[uid] in _GRAPHICS_FALLBACK)]
    while stack:
        uid = stack.pop()
        if uid not in kept:
            kept.add(uid)
            stack.extend(links_of(uid))
    plugins = {uid for uid, u in natives.items() if "/plugins/" in uid.lower() and u.package in used_packages} - kept
    while True:
        more = {uid for uid in plugins if links_of(uid) <= kept}
        if not more:
            return kept
        kept |= more
        plugins -= more


def find_imported(tree: Tree, sources: Sequence[Path] = ()) -> Set[str]:
    """Packages that your own code imports, whether or not a check got there.

    Your own code: ``sources``, and the Python files in the folder that no installed package owns.
    """
    code: List[Path] = []
    if tree.layout == "packages":
        code += [tree.root / u.id for u in tree.units if u.id.endswith(".py") and not u.third_party and not u.protected]
    for s in sources:
        code += sorted(p for p in s.rglob("*.py") if tree.root not in p.parents) if s.is_dir() else [s]
    tops = {top for path in code for top in _imports(path)}
    # "six.py" and "_cffi_backend.cpython-313-x86_64-linux-gnu.so" are packages of one file
    return {u.package for u in tree.units if u.third_party and u.package.split(".")[0] in tops}


def requirements(tree: Tree) -> Dict[str, Set[str]]:
    """``{package: packages it needs}``: what its distribution declares as required (not as an optional extra),
    directly or through others, and the packages that come in the same distribution."""
    contents: Dict[str, Set[str]] = {}
    requires: Dict[str, Set[str]] = {}
    package_of = {f: u.package for u in tree.units for f in u.files}
    for meta, files in tree.dists.items():
        name = _dist_name(re.sub(r"-[^-]*$", "", meta[len(tree.base):].rsplit(".", 1)[0]))
        contents[name] = {package_of[f] for f in files if f in package_of and not f.startswith(meta + "/")} - {""}
        requires[name] = set()
        for file in ("METADATA", "PKG-INFO"):
            try:
                text = (tree.root / meta / file).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for line in text.split("\n\n", 1)[0].splitlines():
                m = re.match(r"Requires-Dist:\s*([\w.-]+)(.*)", line)
                if m and not re.search(r"\bextra\s*==", m.group(2)):
                    requires[name].add(_dist_name(m.group(1)))
    out: Dict[str, Set[str]] = {}
    for start, inside in contents.items():
        seen: Set[str] = set()
        todo = [start]
        while todo:
            n = todo.pop()
            if n not in seen:
                seen.add(n)
                todo.extend(requires[n] & contents.keys())
        needs = {p for n in seen for p in contents[n]}
        for p in inside:
            out[p] = out.get(p, set()) | needs
    return out


def _dist_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _imports(path: Path) -> Set[str]:
    try:
        nodes = list(ast.walk(ast.parse(path.read_bytes())))
    except (OSError, SyntaxError, ValueError, RecursionError):
        return set()
    out: Set[str] = set()
    for n in nodes:
        if isinstance(n, ast.Import):
            out.update(a.name.split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom) and not n.level and n.module:
            out.add(n.module.split(".")[0])
        elif isinstance(n, ast.Call) and n.args and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str):
            f = n.func
            if getattr(f, "attr", getattr(f, "id", "")) in ("import_module", "__import__"):
                out.add(n.args[0].value.split(".")[0])
    return out


def human(n: float) -> str:
    sign, n = ("-" if n < 0 else ""), abs(float(n))
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{sign}{n:.0f} {unit}" if unit == "B" or n >= 100 else f"{sign}{n:.1f} {unit}"
        n /= 1024
    raise AssertionError


if sys.version_info < (3, 9):  # pragma: no cover
    raise RuntimeError("safetrim needs Python 3.9 or newer")
