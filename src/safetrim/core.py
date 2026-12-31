"""Trim a folder: take unused files away, run the checks, put back what was needed after all."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, FrozenSet, Iterable, List, Optional, Sequence, Set, Tuple, Union

from . import runner
from .errors import CheckError, Note, TargetError
from .observe import Observer
from .runner import Check, Outcome
from .tree import LEVELS, Tree, Unit, _source_of, candidates, find_imported, human, load_tree, matches, requirements
from .workspace import Workspace, check_places, remove_tree

Log = Callable[[str], None]
Event = Callable[[str, dict], None]
MANIFEST = "safetrim.json"
_PYTHON_NAMES = {"python", "python3", "py", "python.exe", "python3.exe", "py.exe"}


@dataclass
class Result:
    source: str
    output: str
    stash: str
    layout: str
    level: str
    size_before: int
    size_after: int
    files_before: int
    files_after: int
    removed: List[dict]  # {"id", "files", "size", "kind", "package"}
    packages_removed: List[str]  # top-level packages with nothing left
    checks: List[str]
    runs: int
    seconds: float
    needed_after_all: List[str] = field(default_factory=list)  # looked unused, but a check failed without them
    notes: List[str] = field(default_factory=list)

    @property
    def saved(self) -> int:
        return self.size_before - self.size_after

    def to_dict(self) -> dict:
        return {"version": 1, **self.__dict__}

    def lines(self, top: int = 10) -> List[str]:
        pct = 100 * self.saved / self.size_before if self.size_before else 0
        out = [f"{human(self.size_before)} -> {human(self.size_after)}  (-{pct:.0f}%, {self.files_before} -> "
               f"{self.files_after} files, {self.runs} runs, {self.seconds:.0f}s)"]
        groups: Dict[str, int] = {}
        for r in self.removed:
            groups[r["package"] or "(other)"] = groups.get(r["package"] or "(other)", 0) + r["size"]
        if groups:
            out.append("removed:")
            whole = set(self.packages_removed)
            ranked = sorted(groups.items(), key=lambda kv: -kv[1])
            for name, n in ranked[:top]:
                biggest = max((r for r in self.removed if (r["package"] or "(other)") == name), key=lambda r: r["size"])
                file = biggest["id"].rsplit("/", 1)[-1]
                part = "" if name in whole or name == file else (
                    f"  (part of it, mostly {file})" if biggest["size"] > n / 2 else "  (part of it)")
                out.append(f"  {human(n):>8}  {name}{part}")
            if len(ranked) > top:
                out.append(f"  {human(sum(n for _, n in ranked[top:])):>8}  {len(ranked) - top} more")
        out += [f"note: {n}" for n in self.notes]
        out += [f"result:  {self.output}", f"removed files:  {self.stash}"]
        return out


class _Trimmer:
    def __init__(self, tree: Tree, ws: Workspace, checks: Sequence[Check], cwd: Path, scratch: Path,
                 max_runs: int, log: Log, event: Event, stop: Callable[[], bool]):
        self.tree, self.ws, self.checks, self.cwd, self.scratch = tree, ws, checks, cwd, scratch
        self.max_runs, self.log, self.event, self.stop = max_runs, log, event, stop
        self.runs = 0  # rounds after the untouched ones
        self.baseline: List[Outcome] = []
        self.cache: Dict[FrozenSet[str], bool] = {}
        self.last: Optional[Outcome] = None
        self.changed_by_checks: Set[str] = set()
        self.python = self._python()

    # -------------------------------------------------------------- commands
    def _python(self) -> str:
        """The Python that uses the copy: its own, or for a plain package folder one without other packages."""
        if self.tree.layout == "venv":
            for rel in ("Scripts/python.exe", "bin/python", "bin/python3"):
                if (self.ws.out / rel).exists():
                    return str(self.ws.out / rel)
            raise TargetError(f"no Python found in {self.tree.root}", "no-python")
        if self.tree.layout != "packages":
            return _console_python()
        env = self.scratch / "python"
        done = subprocess.run([_console_python(), "-m", "venv", "--without-pip", str(env)], stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, creationflags=runner.NO_WINDOW)
        exe = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        if done.returncode or not exe.exists():
            said = done.stdout.decode("utf-8", "replace").strip()[-500:]
            raise TargetError(f"could not make a clean Python for the checks: {said}", "no-clean-python", said)
        return str(exe)

    def argv(self, check: Check) -> List[str]:
        out = []
        source = str(self.tree.root)
        for i, arg in enumerate(check.command):
            arg = arg.replace("{dir}", str(self.ws.out)).replace("{python}", self.python)
            if i == 0 and self.tree.layout in ("venv", "packages") and arg.lower() in _PYTHON_NAMES:
                arg = self.python
            else:  # a path into the original means the same file in the copy
                full = os.path.normpath(os.path.join(self.cwd, arg)) if arg else arg
                if os.path.normcase(full).startswith(os.path.normcase(source) + os.sep):
                    arg = str(self.ws.out) + full[len(source):]
            out.append(arg)
        return out

    def env(self, extra: Optional[Dict[str, str]] = None, hook: Optional[Path] = None) -> Dict[str, str]:
        env = dict(os.environ)
        for key in ("PYTHONHOME", "PYTHONSTARTUP", "PYTHONUSERBASE", "VIRTUAL_ENV", "CONDA_PREFIX", "PYTHONSAFEPATH"):
            env.pop(key, None)
        env.update(PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1", **(extra or {}))
        path = [p for p in (env.get("PYTHONPATH") or "").split(os.pathsep) if p]
        if self.tree.layout == "packages":
            path.insert(0, str(self.ws.out))
        if hook:
            path.insert(0, str(hook))
        env.pop("PYTHONPATH", None)
        if path:
            env["PYTHONPATH"] = os.pathsep.join(path)
        if self.tree.layout == "venv":
            env["PATH"] = os.path.dirname(self.python) + os.pathsep + env.get("PATH", "")
        return env

    # -------------------------------------------------------------- untouched runs
    def measure(self, program: Optional[Path], done: Optional[Callable[[], bool]]) -> Observer:
        """Run the checks on the untouched copy twice and note the files they use. Before that, ``program`` is
        started for the user to try what the checks cannot reach."""
        seen = Observer(self.ws.out, self.scratch, self.tree.files)
        seen.start()
        if program:
            self.log("started the untouched copy: use the features that matter, then close it")
            self.event("by-hand", {"program": program.name})
            argv = self.argv(Check([str(program)]))
            out = runner.run_by_hand(argv, env=self.env(seen.env(), seen.hook_dir), cwd=self.cwd, watch=seen.watch,
                                     stop=self.stop, done=done)
            if not out.ok and out.seconds < 3:
                raise CheckError(f"the program ended by itself right after the start ({out.message})", "check-fails",
                                 f"{program.name}: {out.message}")
            seen.finish()  # before files the program changed are put back
            self.ws.reset()
        self.event("untouched", {})
        for attempt in (1, 2):
            for i, check in enumerate(self.checks):
                out = runner.run(check, self.argv(check), env=self.env(seen.env(), seen.hook_dir), cwd=self.cwd,
                                 watch=seen.watch, stop=self.stop)
                if attempt == 1:
                    self.log(f"untouched: {check.label()} -> {out.message} ({out.seconds:g}s)")
                    if not out.ok:
                        raise CheckError(f"this check fails before anything is removed ({out.message}):\n"
                                         f"  {check.label()}\n{out.tail()}", "check-fails",
                                         f"{check.label()}\n{out.message}\n{out.tail()}")
                    self.baseline.append(out)
                    continue
                why = runner.judge(out, self.baseline[i], same_output=check.same_output)
                if why:
                    raise CheckError(f"this check gives different results on the same untouched copy ({why}):\n"
                                     f"  {check.label()}\n{out.tail()}", "check-varies",
                                     f"{check.label()}\n{why}\n{out.tail()}")
                self.baseline[i] = max(self.baseline[i], out, key=lambda o: o.trouble)
        used = seen.finish()
        for u in self.tree.units:
            u.used = any(f in used for f in u.files)
        by_id = self.ws.units
        for u in self.tree.units:
            if u.kind == "cache" and u.used and _source_of(u.id) in by_id:
                by_id[_source_of(u.id)].used = True  # Python read the bytecode in place of the source
        self.changed_by_checks.update(self.ws.reset())
        return seen

    def counter_check(self) -> None:
        """Every check has to fail on an empty folder. One that does not is testing something else."""
        self.event("counter", {})
        self.ws.hide()
        try:
            for check, before in zip(self.checks, self.baseline):
                out = runner.run(check, self.argv(check), env=self.env(), cwd=self.cwd, stop=self.stop)
                if not runner.judge(out, before, same_output=check.same_output):
                    raise CheckError(
                        f"this check also passes when the folder is empty, so it cannot notice a missing file:\n"
                        f"  {check.label()}\n"
                        "It probably uses another copy. Start it with {python} (the Python of the trimmed copy) "
                        "or use {dir} (the trimmed copy) in the command.",
                        "check-unrelated", check.label())
        finally:
            self.ws.unhide()

    # -------------------------------------------------------------- search
    def passes(self, removed: Set[str], *, spend: bool = True) -> Optional[bool]:
        """Run the checks without ``removed``. ``None``: no runs left."""
        key = frozenset(removed)
        if key in self.cache:
            return self.cache[key]
        if spend and self.runs >= self.max_runs:
            return None
        self.runs += 1
        size = sum(self.ws.units[u].size for u in removed)
        self.event("run", {"run": self.runs, "size": size})
        self.ws.apply(set(removed))
        why = ""
        for check, before in zip(self.checks, self.baseline):
            out = runner.run(check, self.argv(check), env=self.env(), cwd=self.cwd, stop=self.stop)
            self.changed_by_checks.update(self.ws.reset())
            why = runner.judge(out, before, same_output=check.same_output)
            if why:
                self.last = out
                break
        self.log(f"run {self.runs}: without {human(size)} -> " + (f"broken ({why})" if why else "ok"))
        self.event("ran", {"run": self.runs, "size": size, "ok": not why, "why": why})
        self.cache[key] = not why
        return not why

    def _named_in(self, out: Optional[Outcome], among: Set[str]) -> Set[str]:
        """Units that the output of a failed run names as missing."""
        found: Set[str] = set()
        if out is None:
            return found
        wanted = [m.replace(".", "/") for m in out.missing_modules]
        files = [f.replace("\\", "/") for f in out.missing_files]
        for uid in among:
            u = self.ws.units[uid]
            for w in wanted:
                stem = u.id[len(self.tree.base):] if u.id.startswith(self.tree.base) else u.id
                if stem == w or stem.startswith((w + ".", w + "/__init__.")):
                    found.add(uid)
            for f in files:
                if any(f == r or f.endswith("/" + r) or ("/" not in f and r.endswith("/" + f)) for r in u.files):
                    found.add(uid)
        if not found:  # the module itself is not a file here: its whole package, then
            tops = {w.split("/")[0] for w in wanted}
            found = {uid for uid in among if self.ws.units[uid].package.split(".")[0] in tops}
        return found

    def search(self, cands: Sequence[Unit]) -> Tuple[Set[str], List[str]]:
        """The largest set of ``cands`` found that the checks do not miss, and what turned out to be needed."""
        needed: List[str] = []
        accepted: Set[str] = set()
        total = sum(u.size for u in cands)
        not_worth_it = max(64 * 1024, total // 500)
        unit = self.ws.units

        def try_group(group: List[str]) -> None:
            nonlocal accepted
            group = list(group)
            while group:
                ok = self.passes(accepted | set(group))
                if ok:
                    accepted |= set(group)
                    return
                if ok is None:
                    return
                named = self._named_in(self.last, set(group)) if self.last else set()
                self.last = None
                if len(group) == 1 or not named or named == set(group):
                    break
                needed.extend(sorted(named))
                group = [g for g in group if g not in named]
            if len(group) == 1:
                needed.extend(group)
                return
            if not group or sum(unit[g].size for g in group) < not_worth_it:
                return
            half, first, size = sum(unit[g].size for g in group) / 2, [], 0
            for g in group:  # split by size, neighbours stay together
                if first and size + unit[g].size / 2 > half:
                    break
                first.append(g)
                size += unit[g].size
            if len(first) == len(group):
                first = group[:-1]
            rest = group[len(first):]
            for part in sorted((first, rest), key=lambda p: -sum(unit[g].size for g in p)):
                try_group(part)

        caches = {u.id for u in cands if u.kind == "cache"}
        if caches and self.passes(caches):  # one run settles these, so they do not get in the way of the search
            accepted = caches
        try_group([u.id for u in sorted(cands, key=lambda u: (u.package, u.id)) if u.id not in accepted])
        return accepted, needed

    def drop_metadata(self, accepted: Set[str]) -> Set[str]:
        """Also drop the ``.dist-info`` of distributions that are gone, so ``pip list`` and scanners agree."""
        by_file = {f: u.id for u in self.tree.units for f in u.files}
        extra: Set[str] = set()
        for meta, files in self.tree.dists.items():
            owned = {by_file[f] for f in files if f in by_file}
            own_meta = {u.id for u in self.tree.units if u.id.startswith(meta + "/")}
            body = {o for o in owned - own_meta if o.startswith(self.tree.base) and not self._is_rest(o)
                    and self.ws.units[o].kind != "cache"}
            if not body or not body <= accepted or any(self.ws.units[m].used or self.ws.units[m].protected == "--keep"
                                                       for m in own_meta | owned):
                continue
            extra |= own_meta | {o for o in owned if self.ws.units[o].protected != "link"}
        if extra and self.passes(accepted | extra, spend=False):
            return accepted | extra
        return accepted

    def _is_rest(self, uid: str) -> bool:
        """Kept for its own sake (a license), not because the package is in use."""
        return self.ws.units[uid].protected in ("license", "metadata", "startup", "certificates")


def _system_libraries() -> Set[str]:
    """Names of libraries this system has anyway: taking them from the folder would only be missed elsewhere."""
    names: Set[str] = set()
    try:
        if os.name == "nt":
            names = {n.lower() for n in os.listdir(os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32"))}
        elif sys.platform.startswith("linux"):
            out = subprocess.run(["ldconfig", "-p"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout
            names = {line.split()[0].lower() for line in out.decode("utf-8", "replace").splitlines()[1:] if line.split()}
    except OSError:
        pass
    return names


def _console_python() -> str:
    """This Python; from the window (``pythonw.exe``) the one that can print."""
    p = Path(sys.executable)
    console = p.with_name(re.sub(r"^pythonw", "python", p.name, flags=re.I))
    return str(console) if console.exists() else sys.executable


def find_program(source: Path, layout: str) -> Optional[Path]:
    """The exe that starts a frozen app."""
    if layout in ("pyinstaller", "folder"):
        exes = [p for p in sorted(source.iterdir()) if p.is_file() and
                (p.suffix.lower() == ".exe" if os.name == "nt" else os.access(p, os.X_OK) and not p.suffix)]
        named = [p for p in exes if p.stem.lower() == source.name.lower()]
        if named or len(exes) == 1:
            return (named or exes)[0]
    return None


def _as_check(c: Union[str, Sequence[str], Check]) -> Check:
    if isinstance(c, Check):
        return Check(list(c.command), c.alive, c.timeout, c.same_output)
    return Check(runner.split_command(c) if isinstance(c, str) else list(c))


def trim(
    target: Union[str, Path],
    output: Union[str, Path],
    checks: Sequence[Union[str, Sequence[str], Check]] = (),
    *,
    level: str = "balanced",
    keep: Sequence[str] = (),
    also: Sequence[str] = (),
    sources: Sequence[Union[str, Path]] = (),
    max_runs: int = 40,
    cwd: Union[str, Path, None] = None,
    force: bool = False,
    by_hand: bool = False,
    no_bytecode: bool = False,
    log: Optional[Log] = None,
    on_event: Optional[Event] = None,
    stop: Optional[Callable[[], bool]] = None,
    hand_done: Optional[Callable[[], bool]] = None,
) -> Result:
    """Copy ``target`` to ``output`` and remove from the copy what ``checks`` can do without.

    ``sources`` is your own code outside the folder: packages it imports are kept (not at level ``max``), even
    when no check uses them. ``by_hand`` first starts a frozen app for the user: files used until they close it (or
    ``hand_done()`` returns true) are kept as well. ``no_bytecode`` also leaves out ``__pycache__`` files whose source is there (at every
    level): smaller, but imports are slower wherever Python cannot write them again. ``stop()`` returning true ends the work with
    :class:`~safetrim.Stopped`. ``on_event(name, data)`` reports progress. ``target`` is never changed. Removed files are kept in ``<output>.removed``. Raises
    :class:`~safetrim.SafetrimError` (and leaves nothing behind) if a check cannot be relied on.
    """
    if level not in LEVELS:
        raise ValueError(f"level must be one of {', '.join(LEVELS)}")
    say = log or (lambda _: None)
    event = on_event or (lambda _name, _data: None)
    stopping = stop or (lambda: False)
    started = time.monotonic()
    source = Path(os.path.realpath(target))
    out = Path(os.path.realpath(Path(output).parent)) / Path(os.path.abspath(output)).name
    stash = out.with_name(out.name + ".removed")
    check_places(source, out, stash, force=False if not (out.exists() or stash.exists()) else force)
    tree = load_tree(source, keep=keep, also=also, split_bytecode=no_bytecode)
    todo = [_as_check(c) for c in checks]
    program = find_program(source, tree.layout)
    if by_hand and program is None:
        raise TargetError("trying by hand needs a folder with the exe of an app", "no-program")
    notes = list(tree.notes)
    if not todo:
        if program is None:
            raise CheckError("say how to tell that it still works: --check \"COMMAND\" (for example "
                             "--check \"{python} smoke.py\")", "no-check")
        todo = [Check([str(program)], alive=15.0)]
        if not by_hand:
            notes.append(Note("only the start of the program was checked; use --check to cover the features that matter",
                              "start-only"))
    for c in todo:
        if not c.command:
            raise CheckError("empty check command", "no-check")
    for s in sources:
        if not Path(s).exists():
            raise TargetError(f"source {s} does not exist", "no-source", str(s))
    out.parent.mkdir(parents=True, exist_ok=True)

    ws = Workspace(source, out, stash, tree.units)
    scratch = Path(os.path.realpath(tempfile.mkdtemp(prefix="safetrim-")))
    try:
        say(f"copying {human(tree.size)} ({len(tree.files)} files, {tree.layout})")
        event("copy", {"size": tree.size, "files": len(tree.files)})
        ws.create(stopping)
        t = _Trimmer(tree, ws, todo, Path(cwd or os.getcwd()).resolve(), scratch, max_runs, say, event, stopping)
        seen = t.measure(program if by_hand else None, hand_done)
        t.counter_check()
        hidden = None if seen.watches_libraries else _system_libraries()
        needs = requirements(tree)
        if level == "balanced":
            tree.imported = find_imported(tree, [Path(s).resolve() for s in sources])
            in_use = tree.imported | {u.package for u in tree.units if u.used}
            tree.imported = tree.imported.union(*(n for p, n in needs.items() if p in in_use))
            idle = sorted(tree.imported - {u.package for u in tree.units if u.used} - {"bin", "Scripts"})
            if idle:
                notes.append(Note("no check used these, but your code imports them or a used package requires them, so "
                                  f"they stay: {', '.join(idle)}", "kept", ", ".join(idle)))
        blind = not seen.access_times and tree.layout in ("pyinstaller", "folder")
        cands = candidates(tree, level, hidden_native=hidden, blind=blind)
        if blind and by_hand:  # what the user's own turn read went unnoticed, and no check will miss it
            cands = [u for u in cands if u.kind in ("native", "junk", "cache")]
        unused = sum(u.size for u in cands)
        say(f"trying without {human(unused)} ({len(cands)} items that were not used)")
        event("search", {"size": unused, "items": len(cands), "max_runs": max_runs})
        accepted, needed = t.search(cands) if cands else (set(), [])
        accepted = t.drop_metadata(accepted)
        ws.apply(accepted)
        if accepted:
            t.cache.pop(frozenset(accepted), None)
            if not t.passes(accepted, spend=False):
                raise CheckError(f"the result passed once and then failed, so the checks are not reliable enough:\n"
                                 f"{t.last.tail() if t.last else ''}", "result-varies", t.last.tail() if t.last else "")
        if t.runs >= max_runs:
            notes.append(Note(f"stopped after {max_runs} runs; --max-runs allows a longer search", "max-runs", str(max_runs)))
        if t.changed_by_checks:
            some = ", ".join(sorted(t.changed_by_checks)[:3])
            notes.append(Note(f"the checks wrote to the folder ({some}); those changes were undone", "wrote", some))
        if blind and by_hand:
            notes.append(Note("this drive does not record when files are read, so only unused libraries were removed and "
                              "data files stay", "blind-kept"))
        elif blind:
            notes.append(Note("this drive does not record when files are read, so unused data files were judged by the "
                              "checks alone", "blind"))

        if any(ws.units[i].kind == "cache" for i in accepted):
            notes.append(Note("Python bytecode (__pycache__) was left out; imports are slower wherever Python cannot "
                              "write it again, such as a read-only folder", "no-bytecode"))

        left = {u.package for u in tree.units if u.id not in accepted and not t._is_rest(u.id)}
        gone = [ws.units[i] for i in sorted(accepted)]
        result = Result(
            source=str(source), output=str(out), stash=str(stash), layout=tree.layout, level=level,
            size_before=tree.size, size_after=tree.size - sum(u.size for u in gone),
            files_before=len(tree.files), files_after=len(tree.files) - sum(len(u.files) for u in gone),
            removed=[{"id": u.id, "files": u.files, "size": u.size, "kind": u.kind, "package": u.package} for u in gone],
            packages_removed=sorted({u.package for u in gone} - left - {""}),
            checks=[c.label() for c in todo], runs=t.runs, seconds=round(time.monotonic() - started, 1),
            needed_after_all=needed, notes=notes,
        )
        packages = {r["package"] for r in result.removed}
        meta_of: Dict[str, List[str]] = {}  # package -> the .dist-info folders that describe it
        for meta, files in tree.dists.items():
            for p in {u.package for u in tree.units if not set(u.files).isdisjoint(files)}:
                meta_of.setdefault(p, []).append(meta[len(tree.base):])
        together = {p: sorted((needs.get(p, set()) | {m for q in {p} | needs.get(p, set()) for m in meta_of.get(q, [])})
                              & packages - {p}) for p in packages}
        _write_manifest(stash, {**result.to_dict(), "base": tree.base,
                                "together": {p: names for p, names in together.items() if names}})
        return result
    except BaseException:
        ws.discard()
        raise
    finally:
        try:
            remove_tree(scratch)
        except OSError:
            pass


# ------------------------------------------------------------------ afterwards
def _write_manifest(stash: Path, data: dict) -> None:
    tmp = stash / (MANIFEST + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, stash / MANIFEST)


def load_manifest(output: Union[str, Path]) -> Tuple[Path, dict]:
    """The side folder and manifest that belong to a trimmed folder (either of the two can be given)."""
    out = Path(os.path.abspath(output))
    for stash in (out, out.with_name(out.name + ".removed")):
        if (stash / MANIFEST).is_file():
            return stash, json.loads((stash / MANIFEST).read_text(encoding="utf-8"))
    raise TargetError(f"no {MANIFEST} found for {out} (looked in {out.name}.removed)", "no-result", str(out))


def restore(output: Union[str, Path], patterns: Iterable[str]) -> List[str]:
    """Put removed files back. ``patterns``: package names, paths or wildcards. A package given by name brings
    the packages it requires. Returns the restored files."""
    pats = list(patterns)
    return restore_if(output, lambda r: matches(Unit(r["id"], r["files"], package=r["package"]), pats), pats)


def restore_if(output: Union[str, Path], wanted: Callable[[dict], bool], packages: Iterable[str] = ()) -> List[str]:
    """:func:`restore` for entries of :attr:`Result.removed`, chosen by a function and by exact package names."""
    stash, data = load_manifest(output)
    out = stash.with_name(stash.name[: -len(".removed")])
    whole = set(packages)
    whole.update(q for p in list(whole) for q in data.get("together", {}).get(p, ()))
    back: List[dict] = []
    stay: List[dict] = []
    for r in data["removed"]:
        (back if r["package"] in whole or wanted(r) else stay).append(r)
    done: List[str] = []
    for r in back:
        for rel in r["files"]:
            src, dst = stash / "files" / rel, out / rel
            if os.path.lexists(src):
                dst.parent.mkdir(parents=True, exist_ok=True)
                os.replace(src, dst)
                done.append(rel)
    if back:
        data["removed"] = stay
        data["size_after"] += sum(r["size"] for r in back)
        data["files_after"] += sum(len(r["files"]) for r in back)
        data["packages_removed"] = [p for p in data["packages_removed"] if p not in {r["package"] for r in back}]
        _write_manifest(stash, data)
    return done


def spec_snippet(output: Union[str, Path]) -> str:
    """Lines for a PyInstaller ``.spec`` file that leave the same files out of the next build."""
    _, data = load_manifest(output)
    if data["layout"] != "pyinstaller":
        raise TargetError("this was not a PyInstaller folder", "not-frozen")
    base = data["base"]
    names = sorted(f[len(base):] for r in data["removed"] for f in r["files"] if f.startswith(base))
    body = "".join(f"    {n!r},\n" for n in names)
    return (
        "# safetrim: paste below the line `a = Analysis(...)`\n"
        "_safetrim = {\n" + body + "}\n"
        "def _safetrim_keep(entry):\n"
        "    dest = entry[0].replace('\\\\', '/')\n"
        "    file = entry[1].replace('\\\\', '/').rsplit('/', 1)[-1]\n"
        "    if entry[2] == 'EXTENSION' and dest.rsplit('/', 1)[-1] != file:  # 'package.module'\n"
        "        dest = '/'.join(dest.split('.')[:-1] + [file])\n"
        "    return dest not in _safetrim\n"
        "a.binaries = [e for e in a.binaries if _safetrim_keep(e)]\n"
        "a.datas = [e for e in a.datas if _safetrim_keep(e)]\n"
    )


def scan(target: Union[str, Path]) -> Tree:
    """Read a folder without running anything."""
    source = Path(os.path.realpath(target))
    if not source.is_dir():
        raise TargetError(f"{source} is not a folder", "not-a-folder", str(source))
    return load_tree(source)
