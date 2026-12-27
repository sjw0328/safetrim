"""Run a check and classify what happened.

The process handling and the output patterns started as pyi-doctor's start test (same author, MIT).
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Set

from .errors import Stopped

_MISSING_MODULE = (
    re.compile(r"No module named '?([\w.]+)'?"),
    re.compile(r"cannot import name '[\w.]+' from '([\w.]+)'"),
)
_MISSING_FILE = (
    re.compile(r"No such file or directory: ['\"]([^'\"\n]+)['\"]"),
    re.compile(r"([\w.+-]+\.so[\w.]*): cannot open shared object file"),
    re.compile(r"Library not loaded: (\S+)"),
    re.compile(r"Could not find module '([^'\n]+)'"),
    re.compile(r"couldn't read file \"([^\"\n]+)\""),  # Tcl
    re.compile(r"Failed to load Python DLL '([^'\n]+)'"),
)
# More of these than in the untouched run means that something broke, even when the program carries on.
_TROUBLE = re.compile(
    r"Traceback \(most recent call last\)|ModuleNotFoundError|ImportError|DLL load failed|"
    r"cannot open shared object file|\[PYI-\d+:ERROR\]|Failed to execute script")
_ERROR_TITLES = ("unhandled exception in script", "failed to execute script", "fatal error detected")
_ERROR_TEXTS = (
    "failed to start because", "qt platform plugin", "unhandled exception", "failed to execute script",
    "traceback (most recent call last)", "the code execution cannot proceed", "is not a valid win32 application",
)


# Without this, every console program started from the window would open a console of its own.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass
class Check:
    """A command that must keep working.

    ``alive``: for programs that stay open (windows, servers). Still running after this many seconds counts as
    success and the program is closed. Without it, the command has to end with exit code 0 within ``timeout``.
    """

    command: Sequence[str]
    alive: Optional[float] = None
    timeout: float = 300.0
    same_output: bool = False

    def label(self) -> str:
        return " ".join(quote(c) for c in self.command)


@dataclass
class Outcome:
    ok: bool
    status: str  # "exit" | "alive" | "timeout" | "dialog" | "not-started"
    code: Optional[int]
    seconds: float
    output: str = ""
    message: str = ""
    missing_modules: List[str] = field(default_factory=list)
    missing_files: List[str] = field(default_factory=list)

    @property
    def trouble(self) -> int:
        return len(_TROUBLE.findall(self.output))

    def tail(self, lines: int = 15) -> str:
        return "\n".join(self.output.rstrip().splitlines()[-lines:])


def quote(arg: str) -> str:
    return f'"{arg}"' if not arg or re.search(r"\s", arg) else arg


def split_command(text: str) -> List[str]:
    """Split a command line. On Windows backslashes are kept, as people write paths with them."""
    import shlex

    if os.name != "nt":
        return shlex.split(text)
    lexer = shlex.shlex(text, posix=True, punctuation_chars=False)
    lexer.whitespace_split = True
    lexer.commenters = ""
    lexer.escape = ""
    return list(lexer)


def run(check: Check, argv: Sequence[str], *, env: Dict[str, str], cwd: Path,
        watch: Optional[Callable[[Set[int]], None]] = None, stop: Optional[Callable[[], bool]] = None) -> Outcome:
    """Run ``argv`` for ``check``. ``watch`` is called with the running process ids, again and again.
    When ``stop`` returns true, the program is ended and :class:`Stopped` raised."""
    if stop and stop():
        raise Stopped
    kwargs: dict = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | NO_WINDOW
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 7  # minimized, without taking the focus
        kwargs["startupinfo"] = si
    else:
        kwargs["start_new_session"] = True
    start = time.monotonic()
    with tempfile.TemporaryFile() as out:
        try:
            proc = subprocess.Popen(list(argv), cwd=str(cwd), env=env, stdin=subprocess.DEVNULL, stdout=out,
                                    stderr=subprocess.STDOUT, **kwargs)
        except OSError as exc:
            return Outcome(False, "not-started", None, 0.0, message=f"could not start: {exc}")
        status, dialog, last_look = "exit", "", start
        limit = check.alive if check.alive is not None else check.timeout
        try:
            while True:
                try:
                    proc.wait(timeout=0.05)
                    break
                except subprocess.TimeoutExpired:
                    pass
                if stop and stop():
                    raise Stopped
                now = time.monotonic()
                if now - last_look >= 0.2 or now - start < 1.0:
                    last_look = now
                    if watch:
                        watch(process_tree(proc.pid))
                    if os.name == "nt":
                        dialog = _error_dialog(process_tree(proc.pid))
                        if dialog:
                            status = "dialog"
                            break
                if now - start >= limit:
                    status = "alive" if check.alive is not None else "timeout"
                    break
        finally:
            _kill(proc)
        seconds = time.monotonic() - start
        out.seek(0)
        text = out.read().decode("utf-8", "replace").replace("\r\n", "\n")
    res = Outcome(False, status, proc.returncode if status == "exit" else None, round(seconds, 2), text)
    res.ok = status == "alive" or (status == "exit" and res.code == 0)
    res.message = {
        "exit": f"exit code {res.code}",
        "alive": f"still running after {limit:g}s",
        "timeout": f"did not finish within {limit:g}s",
        "dialog": "showed an error window: " + " ".join(dialog.split())[:150],
    }[status]
    seen_text = text + ("\n" + dialog if dialog else "")
    res.missing_modules = _find(_MISSING_MODULE, seen_text)
    res.missing_files = [f.replace("\\\\", "\\") for f in _find(_MISSING_FILE, seen_text)]
    return res


def run_by_hand(argv: Sequence[str], *, env: Dict[str, str], cwd: Path, watch: Callable[[Set[int]], None],
                stop: Optional[Callable[[], bool]] = None, done: Optional[Callable[[], bool]] = None) -> Outcome:
    """Start a program for the user to work with, until they close it (or ``done`` returns true)."""
    kwargs: dict = {"creationflags": subprocess.CREATE_NEW_CONSOLE} if os.name == "nt" else {"start_new_session": True}
    start = time.monotonic()
    try:
        proc = subprocess.Popen(list(argv), cwd=str(cwd), env=env, **kwargs)
    except OSError as exc:
        return Outcome(False, "not-started", None, 0.0, message=f"could not start: {exc}")
    status = "exit"
    try:
        while True:
            watch(process_tree(proc.pid))
            try:
                proc.wait(timeout=0.2)
                break
            except subprocess.TimeoutExpired:
                pass
            if stop and stop():
                raise Stopped
            if done and done():
                watch(process_tree(proc.pid))
                status = "alive"
                break
    finally:
        _kill(proc)
    code = proc.returncode if status == "exit" else None
    return Outcome(status == "alive" or code == 0, status, code, round(time.monotonic() - start, 2),
                   message="closed for you" if status == "alive" else f"exit code {code}")


def judge(now: Outcome, before: Outcome, *, same_output: bool) -> str:
    """Why ``now`` is worse than the untouched run ``before``; empty if it is not."""
    if not now.ok:
        return now.message
    if now.status != before.status:
        return f"{now.message}, but {before.message} before"
    if now.trouble > before.trouble:
        return "printed new errors"
    if same_output and now.output != before.output:
        return "printed something else"
    return ""


def _find(patterns: Sequence["re.Pattern[str]"], text: str) -> List[str]:
    found: List[str] = []
    for rx in patterns:
        for m in rx.finditer(text):
            if m.group(1) not in found:
                found.append(m.group(1))
    return found


def _kill(proc: subprocess.Popen) -> None:
    """End the process and what it started. On POSIX the group is ended even after the main process is gone."""
    try:
        if os.name == "nt":
            if proc.poll() is None:
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=30, creationflags=NO_WINDOW)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    if proc.poll() is None:
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:  # pragma: no cover
        pass


def process_tree(root: int) -> Set[int]:
    """``root`` and the processes below it (Linux: its process group; macOS: only ``root``)."""
    if os.name == "nt":
        return _windows_tree(root)
    pids = {root}
    if sys.platform.startswith("linux"):
        for name in os.listdir("/proc"):
            if name.isdigit():
                try:
                    if os.getpgid(int(name)) == root:
                        pids.add(int(name))
                except OSError:
                    pass
    return pids


# ------------------------------------------------------------------ Windows
def _snapshot(flags: int, pid: int, struct, first: str, following: str):  # pragma: no cover - Windows only
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    for name in (first, following):
        getattr(k32, name).argtypes = [wintypes.HANDLE, ctypes.c_void_p]
        getattr(k32, name).restype = wintypes.BOOL
    snap = k32.CreateToolhelp32Snapshot(flags, pid)
    if snap in (None, ctypes.c_void_p(-1).value):
        return
    try:
        entry = struct()
        entry.dwSize = ctypes.sizeof(struct)
        ok = getattr(k32, first)(snap, ctypes.byref(entry))
        while ok:
            yield entry
            ok = getattr(k32, following)(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)


def _windows_tree(root: int) -> Set[int]:  # pragma: no cover - Windows only
    import ctypes
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_void_p), ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    children: Dict[int, List[int]] = {}
    for e in _snapshot(0x2, 0, PROCESSENTRY32W, "Process32FirstW", "Process32NextW"):
        children.setdefault(e.th32ParentProcessID, []).append(e.th32ProcessID)
    tree, stack = {root}, [root]
    while stack:
        for child in children.get(stack.pop(), []):
            if child not in tree:
                tree.add(child)
                stack.append(child)
    return tree


def loaded_modules(pid: int) -> List[str]:  # pragma: no cover - Windows only
    """Paths of the DLLs loaded in process ``pid``."""
    import ctypes
    from ctypes import wintypes

    class MODULEENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("th32ModuleID", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
            ("GlblcntUsage", wintypes.DWORD), ("ProccntUsage", wintypes.DWORD), ("modBaseAddr", ctypes.c_void_p),
            ("modBaseSize", wintypes.DWORD), ("hModule", wintypes.HMODULE), ("szModule", ctypes.c_wchar * 256),
            ("szExePath", ctypes.c_wchar * 260),
        ]

    return [e.szExePath for e in _snapshot(0x8 | 0x10, pid, MODULEENTRY32W, "Module32FirstW", "Module32NextW")]


def _error_dialog(pids: Set[int]) -> str:  # pragma: no cover - Windows only
    """Text of an error box that one of ``pids`` shows: such a program is "running", but did not start."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32")
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [callback, wintypes.LPARAM]
    user32.EnumChildWindows.argtypes = [wintypes.HWND, callback, wintypes.LPARAM]
    for f in (user32.GetWindowTextW, user32.GetClassNameW):
        f.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    found: List[str] = []

    def text_of(hwnd, getter) -> str:
        buf = ctypes.create_unicode_buffer(2048)
        getter(hwnd, buf, 2048)
        return buf.value

    @callback
    def each(hwnd, _):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
        if pid.value not in pids or not user32.IsWindowVisible(wintypes.HWND(hwnd)):
            return True
        title, texts = text_of(hwnd, user32.GetWindowTextW), []
        if text_of(hwnd, user32.GetClassNameW) == "#32770":
            @callback
            def child(ch, _):
                texts.append(text_of(ch, user32.GetWindowTextW))
                return True

            user32.EnumChildWindows(hwnd, child, 0)
        body = " ".join(t for t in texts if t)
        if any(t in title.lower() for t in _ERROR_TITLES) or any(t in body.lower() for t in _ERROR_TEXTS):
            found.append(f"{title}: {body}".strip(": ")[:1000])
            return False
        return True

    user32.EnumWindows(each, 0)
    return found[0] if found else ""
