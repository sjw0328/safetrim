import sys
import textwrap
from pathlib import Path

import pytest


def make_package(root: Path, dist: str, files: dict, requires=()) -> None:
    """Install a fake distribution into ``root``, with a RECORD like pip writes."""
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text) if isinstance(text, bytes) else p.write_text(textwrap.dedent(text), encoding="utf-8")
    meta = root / f"{dist}.dist-info"
    meta.mkdir()
    (meta / "METADATA").write_text(f"Name: {dist.split('-')[0]}\nVersion: 1.0\n"
                                   + "".join(f"Requires-Dist: {r}\n" for r in requires), encoding="utf-8")
    names = [*files, f"{dist}.dist-info/METADATA", f"{dist}.dist-info/RECORD"]
    (meta / "RECORD").write_text("".join(f"{n},,\n" for n in names), encoding="utf-8")


BIG = "#" * 200_000


@pytest.fixture
def site(tmp_path):
    """A folder of packages: ``alpha`` is used, ``beta`` only by an optional feature, ``gamma`` never."""
    root = tmp_path / "site"
    make_package(root, "alpha-1.0", {
        "alpha/__init__.py": "VALUE = 7\n",
        "alpha/lazy.py": "import beta\n" + BIG,
        "alpha/_types.pyi": "VALUE: int\n",
        "alpha/tests/__init__.py": "",
        "alpha/tests/test_a.py": BIG,
        "alpha/LICENSE.md": "license text\n",
        "alpha/table.dat": "x" * 100_000,
    }, requires=["beta>=1; extra == 'more'"])
    make_package(root, "beta-1.0", {"beta/__init__.py": "NAME = 'beta'\n" + BIG})
    make_package(root, "gamma-1.0", {"gamma/__init__.py": BIG, "gamma/sub/deep.py": BIG, "gamma/LICENSE": "text\n"})
    (root / "app.py").write_text("import alpha\nprint(alpha.VALUE)\n", encoding="utf-8")
    (root / "extra.py").write_text("import json\n" + BIG, encoding="utf-8")
    return root


@pytest.fixture(autouse=True)
def _own_folder(tmp_path, monkeypatch):
    """``python -c`` can import from the current folder, so use one without surprises."""
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def cmd():
    return ["{python}", "-c", "import app"]


@pytest.fixture
def py():
    return sys.executable
