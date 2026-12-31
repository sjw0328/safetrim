"""Command line: ``safetrim trim | scan | restore | spec``."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from typing import Dict, List, Optional

from . import __version__
from .core import Check, restore, scan, spec_snippet, trim
from .errors import SafetrimError
from .runner import split_command
from .tree import LEVELS, human, spare_bytecode

_EPILOG = """\
examples:
  safetrim trim dist/MyApp -o dist/MyApp-slim
  safetrim trim .venv -o .venv-slim --check "{python} -m pytest -q"
  safetrim trim build/lambda -o build/lambda-slim --check "{python} smoke.py"

In a check, {python} is the Python that uses the trimmed copy and {dir} is the copy itself.
A feature that no check runs can break without being noticed.
"""


TOO_BIG = 3  # exit code; 1 is an error of safetrim, 2 a wrong command line
_LIMITS = {"lambda": 262_144_000}  # AWS Lambda: function and layers together, unzipped


def parse_size(text: str) -> int:
    """``250MB`` -> bytes (1 MB = 1024 KB, as in everything safetrim prints)."""
    if text.strip().lower() in _LIMITS:
        return _LIMITS[text.strip().lower()]
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(?:([kmg])i?)?b?\s*", text, re.I)
    if not m:
        raise argparse.ArgumentTypeError(f"{text!r} is not a size (examples: 250MB, 1.5GB, lambda)")
    return int(float(m.group(1)) * 1024 ** " kmg".index((m.group(2) or " ").lower()))


def _verdict(size: int, limit: Optional[int]) -> int:
    if limit is None or size <= limit:
        return 0
    print(f"safetrim: {size:,} bytes is {human(size - limit)} over the limit of {limit:,} bytes", file=sys.stderr)
    return TOO_BIG


def make_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="safetrim", formatter_class=argparse.RawDescriptionHelpFormatter, epilog=_EPILOG,
        description="Make a packaged Python app smaller: remove unused files, run it, put back what broke.")
    p.add_argument("--version", action="version", version=f"safetrim {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True, metavar="COMMAND")

    t = sub.add_parser("trim", help="make a smaller copy of a folder", epilog=_EPILOG,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    t.add_argument("target", help="PyInstaller --onedir folder, virtual environment or folder of installed packages")
    t.add_argument("-o", "--output", required=True, help="where the trimmed copy goes")
    t.add_argument("-c", "--check", action="append", default=[], metavar="COMMAND",
                   help="must keep working; can be given several times (default for an app: start it)")
    t.add_argument("--alive", type=float, metavar="SECONDS",
                   help="for programs that stay open: still running after SECONDS counts as working")
    t.add_argument("--timeout", type=float, default=300, metavar="SECONDS", help="limit for one check (default 300)")
    t.add_argument("--same-output", action="store_true", help="a check must also print exactly the same text")
    t.add_argument("--level", choices=LEVELS, default="balanced",
                   help="safe: tests, docs, headers, stubs; balanced: also unused packages and libraries; "
                        "max: every unused file (default: balanced)")
    t.add_argument("--keep", action="append", default=[], metavar="PATTERN", help="package, path or wildcard to keep")
    t.add_argument("--also", action="append", default=[], metavar="PATTERN",
                   help="unused files to try that would be left alone, such as your own data")
    t.add_argument("--source", action="append", default=[], metavar="PATH",
                   help="your own code outside the folder: packages it imports are kept even if no check uses them")
    t.add_argument("--by-hand", action="store_true",
                   help="first start the app for you: what you use until you close it is kept too")
    t.add_argument("--no-bytecode", action="store_true",
                   help="also leave out __pycache__ files that have their source: smaller, but slower imports "
                        "where Python cannot write them again")
    t.add_argument("--max-size", type=parse_size, metavar="SIZE",
                   help=f"exit with code {TOO_BIG} if the result is larger, such as 250MB; 'lambda' is the unzipped "
                        "limit of AWS Lambda. The result is kept")
    t.add_argument("--max-runs", type=int, default=40, metavar="N", help="limit for the search (default 40)")
    t.add_argument("--force", action="store_true", help="replace an earlier result")
    t.add_argument("--json", action="store_true", help="print the result as JSON")
    t.add_argument("-q", "--quiet", action="store_true", help="no progress lines")

    s = sub.add_parser("scan", help="show what takes the space, without running anything")
    s.add_argument("target")
    s.add_argument("--max-size", type=parse_size, metavar="SIZE",
                   help=f"exit with code {TOO_BIG} if the folder is larger, such as 250MB or 'lambda'")
    s.add_argument("--json", action="store_true")

    r = sub.add_parser("restore", help="put removed files back")
    r.add_argument("output", help="the trimmed folder")
    r.add_argument("pattern", nargs="+", help="package, path or wildcard ('*' for everything)")

    sub.add_parser("gui", help="open the window")

    e = sub.add_parser("spec", help="print lines for a PyInstaller .spec that leave the same files out")
    e.add_argument("output", help="the trimmed folder")
    return p


def _trim(a: argparse.Namespace) -> int:
    checks = [Check(split_command(c), a.alive, a.timeout, a.same_output) for c in a.check]
    log = None if a.quiet else (lambda m: print(m, file=sys.stderr, flush=True))
    res = trim(a.target, a.output, checks, level=a.level, keep=a.keep, also=a.also, sources=a.source, max_runs=a.max_runs,
               force=a.force, by_hand=a.by_hand, no_bytecode=a.no_bytecode, log=log)
    print(json.dumps(res.to_dict(), ensure_ascii=False) if a.json else "\n".join(res.lines()), flush=True)
    return _verdict(res.size_after, a.max_size)


def _scan(a: argparse.Namespace) -> int:
    tree = scan(a.target)
    kinds: Dict[str, int] = {}
    packages: Dict[str, int] = {}
    for u in tree.units:
        kinds[u.kind] = kinds.get(u.kind, 0) + u.size
        packages[u.package or "(environment)"] = packages.get(u.package or "(environment)", 0) + u.size
    ranked = sorted(packages.items(), key=lambda kv: -kv[1])
    spare = spare_bytecode(tree)
    if a.json:
        print(json.dumps({"layout": tree.layout, "size": tree.size, "files": len(tree.files), "kinds": kinds,
                          "packages": dict(ranked), "bytecode": spare, "notes": tree.notes}, ensure_ascii=False), flush=True)
        return _verdict(tree.size, a.max_size)
    names = {"native": "libraries", "code": "Python code", "data": "data", "junk": "tests, docs, headers, stubs"}
    print(f"{human(tree.size)}, {len(tree.files)} files, {tree.layout}")
    for k, n in sorted(kinds.items(), key=lambda kv: -kv[1]):
        print(f"  {human(n):>8}  {names[k]}")
    if spare:
        print(f"  {human(spare):>8}  of this is bytecode that has its source (see trim --no-bytecode)")
    print("largest:")
    for name, n in ranked[:15]:
        print(f"  {human(n):>8}  {name}")
    for n in tree.notes:
        print(f"note: {n}")
    sys.stdout.flush()
    return _verdict(tree.size, a.max_size)


def _restore(a: argparse.Namespace) -> int:
    files = restore(a.output, a.pattern)
    print(f"restored {len(files)} file(s)" if files else "nothing that was removed matches")
    return 0 if files else 1


def _spec(a: argparse.Namespace) -> int:
    print(spec_snippet(a.output), end="")
    return 0


def _gui(_: argparse.Namespace) -> int:
    from .gui import main as window

    return window()


def main(argv: Optional[List[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):  # paths may not fit the console's code page
            stream.reconfigure(errors="backslashreplace")
    a = make_parser().parse_args(argv)
    try:
        code = {"trim": _trim, "scan": _scan, "restore": _restore, "spec": _spec, "gui": _gui}[a.cmd](a)
        sys.stdout.flush()
        return code
    except BrokenPipeError:  # the reader (such as `more` or `head`) has seen enough
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0
    except (SafetrimError, ValueError) as exc:
        print(f"safetrim: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("safetrim: stopped, nothing was left behind", file=sys.stderr)
        return 130
