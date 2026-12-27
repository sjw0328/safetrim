"""The copy being trimmed. Files leave it by moving to a side folder and can always come back."""

from __future__ import annotations

import os
import shutil
import stat
import time
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Set

from .errors import Stopped, TargetError
from .tree import Unit, walk_files


def retry(action: Callable[[], None], tries: int = 8, delay: float = 0.25) -> None:
    """Windows: a file can stay busy for a moment after its program ended (or while a scanner reads it)."""
    for i in range(tries):
        try:
            action()
            return
        except PermissionError:
            if os.name != "nt" or i == tries - 1:
                raise
            time.sleep(delay * (i + 1))


def remove_tree(path: Path) -> None:
    def writable(func, p, _exc):
        os.chmod(p, stat.S_IRWXU)
        func(p)

    if path.is_symlink() or path.is_file():
        retry(path.unlink)
    elif path.is_dir():
        retry(lambda: shutil.rmtree(path, onerror=writable))


class Workspace:
    def __init__(self, source: Path, out: Path, stash: Path, units: Iterable[Unit]):
        self.source, self.out, self.stash = source, out, stash
        self.stored = stash / "files"
        self.units: Dict[str, Unit] = {u.id: u for u in units}
        self.removed: Set[str] = set()
        self._state: Dict[str, tuple] = {}
        self._dirs: Set[str] = set()

    # -------------------------------------------------------------- life cycle
    def create(self, stop: Optional[Callable[[], bool]] = None) -> None:
        def copy(a: str, b: str) -> str:
            if stop and stop():
                raise Stopped
            return shutil.copy2(a, b, follow_symlinks=False)

        shutil.copytree(self.source, self.out, symlinks=True, copy_function=copy)
        self.stored.mkdir(parents=True)
        self._relink()
        for rel, st in walk_files(self.out).items():
            self._state[rel] = (st.st_size, st.st_mtime_ns)
        self._dirs = self._all_dirs()

    def _relink(self) -> None:
        """Absolute links into the source must point into the copy, or the source would be tested instead."""
        src = str(self.source)
        for folder, dirs, files in os.walk(self.out):
            for name in dirs + files:
                p = os.path.join(folder, name)
                if os.path.islink(p):
                    target = os.readlink(p)
                    if target == src or target.startswith(src + os.sep):
                        inside = os.path.join(str(self.out), os.path.relpath(target, src))
                        os.unlink(p)
                        os.symlink(os.path.relpath(inside, folder), p, target_is_directory=os.path.isdir(inside))

    def _all_dirs(self) -> Set[str]:
        found = set()
        for folder, dirs, _ in os.walk(self.out):
            for d in dirs:
                p = os.path.join(folder, d)
                if not os.path.islink(p):
                    found.add(os.path.relpath(p, self.out).replace(os.sep, "/"))
        return found

    def discard(self) -> None:
        for p in (self.out, self.stash):
            remove_tree(p)

    # -------------------------------------------------------------- moving files
    def apply(self, removed: Set[str]) -> None:
        """Make exactly the units ``removed`` absent. Folders that end up empty go too, so that an empty
        folder cannot pass for a (namespace) package while testing."""
        for uid in sorted(self.removed - removed):
            for rel in self.units[uid].files:
                self._move(self.stored / rel, self.out / rel)
            self.removed.discard(uid)
        parents: Set[str] = set()
        for uid in sorted(removed - self.removed):
            for rel in self.units[uid].files:
                self._move(self.out / rel, self.stored / rel)
                parents.add(rel.rpartition("/")[0])
            self.removed.add(uid)
        for d in sorted(parents, key=len, reverse=True):
            self._prune(d)

    def _move(self, a: Path, b: Path) -> None:
        b.parent.mkdir(parents=True, exist_ok=True)
        retry(lambda: os.replace(a, b))

    def _prune(self, rel: str) -> None:
        while rel:
            try:
                os.rmdir(self.out / rel)
            except OSError:
                return
            rel = rel.rpartition("/")[0]

    def reset(self) -> List[str]:
        """Undo what a check itself changed inside the copy (logs, caches, settings). Returns those paths."""
        gone = {rel for uid in self.removed for rel in self.units[uid].files}
        present = walk_files(self.out)
        touched: List[str] = []
        for rel, st in present.items():
            if rel not in self._state or rel in gone:
                remove_tree(self.out / rel)
                touched.append(rel)
                self._prune(rel.rpartition("/")[0])
            elif self._state[rel] != (st.st_size, st.st_mtime_ns):
                self._recopy(rel)
                touched.append(rel)
        for rel in self._state:
            if rel not in present and rel not in gone:
                self._recopy(rel)
                touched.append(rel)
        for d in sorted(self._all_dirs() - self._dirs, key=len, reverse=True):
            self._prune(d)
        return touched

    def _recopy(self, rel: str) -> None:
        dst = self.out / rel
        if dst.is_symlink() or dst.exists():
            remove_tree(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.source / rel, dst, follow_symlinks=False)

    # -------------------------------------------------------------- counter-check
    def hide(self) -> None:
        hidden = self._hidden()
        retry(lambda: os.replace(self.out, hidden))
        self.out.mkdir()

    def unhide(self) -> None:
        if self._hidden().exists():
            remove_tree(self.out)
            retry(lambda: os.replace(self._hidden(), self.out))

    def _hidden(self) -> Path:
        return self.stash / "hidden"


def check_places(source: Path, out: Path, stash: Path, force: bool) -> None:
    if not source.is_dir():
        hint = ""
        if source.is_file():
            hint = " (a single-file exe is not a folder: build with --onedir, trim that, then see 'safetrim spec')"
        raise TargetError(f"{source} is not a folder{hint}", "one-file" if hint else "not-a-folder", str(source))
    if source.suffix == ".app":
        raise TargetError("macOS .app bundles are not supported (removing files breaks their signature)", "app-bundle")
    for p in (out, stash):
        if p == source or source in p.parents or p in source.parents:
            raise TargetError(f"the output {p} must be outside {source}", "output-inside", str(p))
    if out.exists() or stash.exists():
        ours = (stash / "safetrim.json").is_file()
        if not force:
            raise TargetError(f"{out if out.exists() else stash} already exists"
                              + (" (use --force to replace it)" if ours else ""),
                              "output-ours" if ours else "output-exists", str(out if out.exists() else stash))
        if not ours:
            raise TargetError(f"{out} exists and was not made by safetrim, so --force does not replace it",
                              "output-exists", str(out))
        for p in (out, stash):
            remove_tree(p)
