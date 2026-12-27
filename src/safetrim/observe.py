"""Notice which files the untouched program reads.

Several sources, because each one misses something:

* last access times, where the file system keeps them (usual on Linux and macOS, often off on Windows);
* an audit hook inside every Python the check starts from the folder (not possible in a frozen exe);
* the libraries loaded in the running processes (Linux, Windows).

This decides what is *worth trying* to remove. Whether it stays removed is decided by running the checks.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from typing import Dict, Iterable, Set

OLD = 946684800  # 2000-01-01, older than anything "relatime" would leave alone

SITECUSTOMIZE = '''\
# Written by safetrim for the length of a check: notes the files this Python opens.
import os as _os, sys as _sys


def _start():
    here = _os.path.dirname(_os.path.abspath(__file__))
    root = _os.path.normcase(_os.environ.get("SAFETRIM_ROOT", ""))
    normcase = _os.path.normcase
    fd = _os.open(_os.path.join(here, "log-%d" % _os.getpid()), _os.O_WRONLY | _os.O_CREAT | _os.O_APPEND, 0o600)
    seen = set()
    write, fspath, absname = _os.write, _os.fsdecode, _os.path.abspath

    def note(name):
        try:
            name = fspath(name)
            if name in seen:
                return
            seen.add(name)
            full = absname(name)
            if normcase(full).startswith(root):
                write(fd, (full + "\\n").encode("utf-8", "surrogateescape"))
        except Exception:
            pass

    def hook(event, args):
        if event == "open" or event == "ctypes.dlopen":
            if args and isinstance(args[0], (str, bytes)):
                note(args[0])
        elif event == "import" and len(args) > 1 and args[1]:
            note(args[1])

    _sys.addaudithook(hook)
    for m in list(_sys.modules.values()):
        for attr in ("__file__", "__cached__"):
            f = getattr(m, attr, None)
            if isinstance(f, str):
                note(f)
    return here


try:
    _here = _start()
except Exception:
    _here = _os.path.dirname(_os.path.abspath(__file__))
# Hand over to the sitecustomize this one hides, if there is one.
_sys.path[:] = [p for p in _sys.path if _os.path.abspath(p or ".") != _here]
_sys.path_importer_cache.pop(_here, None)
_mine = _sys.modules.pop("sitecustomize", None)
try:
    import sitecustomize  # noqa: F401
except ImportError:
    if _mine is not None:
        _sys.modules["sitecustomize"] = _mine
'''


def access_times_work(folder: Path) -> bool:
    """Whether access times in ``folder`` can be set to a past date, stay there, and move when a file is read."""
    with tempfile.TemporaryDirectory(prefix=".safetrim-", dir=folder) as d:
        names = [os.path.join(d, n) for n in ("read", "unread")]
        try:
            for n in names:
                with open(n, "wb") as fh:
                    fh.write(b"x")
                os.utime(n, (OLD, os.stat(n).st_mtime))
            if any(os.stat(n).st_atime > OLD + 1 for n in names):
                return False
            with open(names[0], "rb") as fh:
                fh.read()
            return os.stat(names[0]).st_atime > OLD + 1 >= os.stat(names[1]).st_atime
        except OSError:
            return False


class Observer:
    """Collects the files under ``root`` that are used between :meth:`start` and :meth:`finish`."""

    def __init__(self, root: Path, scratch: Path, files: Iterable[str]):
        self.root = root
        self.files = list(files)
        self.access_times = access_times_work(root.parent)
        self.hook_dir = scratch / "hook"
        self._loaded: Set[str] = set()
        self._used: Set[str] = set()

    @property
    def watches_libraries(self) -> bool:
        """Every library use is noticed. (Looking at running processes can miss one that ends quickly.)"""
        return self.access_times

    def env(self) -> Dict[str, str]:
        return {"SAFETRIM_ROOT": str(self.root) + os.sep}

    def start(self) -> None:
        self.hook_dir.mkdir(parents=True, exist_ok=True)
        (self.hook_dir / "sitecustomize.py").write_text(SITECUSTOMIZE, encoding="utf-8")
        self._mark_old()

    def _mark_old(self) -> None:
        if not self.access_times:
            return
        for rel in self.files:
            p = self.root / rel
            try:
                if not p.is_symlink():
                    os.utime(p, ns=(OLD * 10**9, os.stat(p).st_mtime_ns))
            except OSError:
                pass

    def watch(self, pids: Set[int]) -> None:
        for pid in pids:
            try:
                if os.name == "nt":
                    from .runner import loaded_modules

                    self._loaded.update(loaded_modules(pid))
                elif sys.platform.startswith("linux") and not self.access_times:
                    with open(f"/proc/{pid}/maps", encoding="utf-8", errors="surrogateescape") as fh:
                        for line in fh:
                            i = line.find("/")
                            if i > 0:
                                self._loaded.add(line[i:].rstrip("\n"))
            except OSError:
                pass

    def finish(self) -> Set[str]:
        """Relative paths of the files used so far. Can be called again later."""
        used = self._used
        if self.access_times:
            for rel in self.files:
                try:
                    if os.stat(self.root / rel).st_atime > OLD + 1:
                        used.add(rel)
                except OSError:
                    pass
        names = set(self._loaded)
        for log in self.hook_dir.glob("log-*"):
            names.update(log.read_text(encoding="utf-8", errors="surrogateescape").splitlines())
        known = {os.path.normcase(os.path.join(self.root, *rel.split("/"))): rel for rel in self.files}
        real = {os.path.normcase(os.path.realpath(self.root)): str(self.root)}
        for n in names:
            n = os.path.normcase(os.path.normpath(n))
            rel = known.get(n)
            if rel is None:
                for r, plain in real.items():
                    if n.startswith(r + os.sep):
                        rel = known.get(os.path.normcase(plain + n[len(r):]))
            if rel:
                used.add(rel)
        return used
