import sys
from pathlib import Path

import pytest

from safetrim import runner
from safetrim.core import spec_snippet
from safetrim.natives import needed
from safetrim.tree import Tree, Unit, _source_of, candidates, is_extension, is_junk, is_native, load_tree


@pytest.mark.parametrize("rel, source", [
    ("a/__pycache__/b.cpython-313.pyc", "a/b.py"), ("__pycache__/b.cpython-313.opt-1.pyc", "b.py"),
    ("a/b.pyc", "a/b.py"), ("a/b.py", "a/b.py"), ("a/b.dll", "a/b.dll"),
])
def test_bytecode_belongs_to_its_module(rel, source):
    assert _source_of(rel) == source


def test_kinds():
    assert is_native("x/liba.so.6") and is_native("x/A.DLL") and not is_native("x/a.json")
    assert is_extension("m.cp313-win_amd64.pyd") and is_extension("m.cpython-313-darwin.so")
    assert not is_extension("libQt6Core.so.6") and not is_extension("Qt6Core.dll")
    assert is_junk("p/tests/data.bin") and is_junk("p/x.pyi") and not is_junk("p/testing.py") and not is_junk("tests")


def test_split_windows_command(monkeypatch):
    monkeypatch.setattr(runner.os, "name", "nt")
    assert runner.split_command(r'"C:\My App\a.exe" --x "b c" D:\d') == [r"C:\My App\a.exe", "--x", "b c", r"D:\d"]


def test_judge():
    def out(status="exit", code=0, text=""):
        return runner.Outcome(status == "alive" or code == 0, status, code, 1.0, text, message="m")

    assert not runner.judge(out(), out(), same_output=True)
    assert runner.judge(out("alive", None), out(), same_output=False)  # hangs now
    assert runner.judge(out(), out("alive", None), same_output=False)  # window closes at once now
    assert runner.judge(out(text="ImportError: x"), out(), same_output=False)
    assert not runner.judge(out(text="ImportError: x"), out(text="ImportError: x"), same_output=False)


def test_missing_names_are_read(tmp_path):
    code = "import sys; sys.stderr.write(\"ModuleNotFoundError: No module named 'a.b'\\n" \
           "OSError: libz.so.1: cannot open shared object file\\n\"); sys.exit(3)"
    import os

    out = runner.run(runner.Check(["x"]), [sys.executable, "-c", code], env=dict(os.environ), cwd=tmp_path)
    assert (out.ok, out.code, out.missing_modules, out.missing_files) == (False, 3, ["a.b"], ["libz.so.1"])


def test_timeout_ends_children_too(tmp_path):
    import os
    import time

    mark = tmp_path / "mark"
    child = f"import time; time.sleep(3); open({str(mark)!r}, 'w').close()"
    code = f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {child!r}]); time.sleep(30)"
    out = runner.run(runner.Check(["x"], timeout=1.5), [sys.executable, "-c", code], env=dict(os.environ), cwd=tmp_path)
    assert out.status == "timeout" and not out.ok
    time.sleep(3)
    assert not mark.exists()


def test_needed_never_raises(tmp_path):
    for data in (b"", b"MZ", b"\x7fELF", b"MZ" + b"\0" * 58 + b"\xff" * 40, b"\x7fELF\x02\x01" + b"\xff" * 200,
                 b"\xca\xfe\xba\xbe" + b"\xff" * 80, b"hello"):
        p = tmp_path / "x"
        p.write_bytes(data)
        assert needed(p) == set()


def _frozen(tmp_path, links, used):
    """A fake PyInstaller folder where the linked libraries are given instead of read."""
    root = tmp_path / "App"
    for rel in links:
        p = root / "_internal" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x")
    (root / "App.exe").write_bytes(b"x")
    (root / "_internal" / "assets").mkdir()
    (root / "_internal" / "assets" / "help.txt").write_text("mine")
    tree = load_tree(root)
    for u in tree.units:
        u.used = any(u.id == "_internal/" + r for r in used)
    return tree


def test_frozen_app(tmp_path, monkeypatch):
    links = {
        "Qt/QtCore.pyd": {"Core.dll"}, "Qt/QtSvg.pyd": {"Svg.dll"}, "Qt/Core.dll": set(), "Qt/Svg.dll": {"Core.dll"},
        "Qt/Quick.dll": {"Core.dll"}, "Qt/plugins/imageformats/qsvg.dll": {"Svg.dll"},
        "Qt/plugins/input/keyboard.dll": {"Quick.dll"}, "Qt/plugins/platforms/other.dll": set(),
        "Qt/translations/de.qm": set(), "Unused/x.pyd": {"Unused.dll"}, "Unused/Unused.dll": set(), "Unused/d.json": set(),
        "_ssl.pyd": {"libssl-3.dll"}, "libssl-3.dll": set(), "python313.dll": set(), "VCRUNTIME140.dll": set(),
    }
    by_name = {Path(k).name: v for k, v in links.items()}
    monkeypatch.setattr("safetrim.tree.needed", lambda p: {n.lower() for n in by_name[p.name]})
    tree = _frozen(tmp_path, links, used=["Qt/QtCore.pyd", "Qt/Core.dll"])

    def ids(level):
        return {u.id[len("_internal/"):] for u in candidates(tree, level)}

    assert ids("safe") == set()
    assert ids("balanced") == {"Qt/Quick.dll", "Qt/plugins/input/keyboard.dll", "Unused/x.pyd", "Unused/Unused.dll", "Unused/d.json"}
    assert ids("max") >= {"Qt/translations/de.qm", "_ssl.pyd", "Qt/QtSvg.pyd"}
    assert not ids("max") & {"python313.dll", "VCRUNTIME140.dll", "assets/help.txt", "Qt/Core.dll"}
    assert "Unused/x.pyd" not in {u.id[len("_internal/"):] for u in candidates(tree, "max", hidden_native={"x.pyd"})}


def test_spec_filter(tmp_path):
    import json

    stash = tmp_path / "App.removed"
    stash.mkdir()
    (stash / "safetrim.json").write_text(json.dumps({"layout": "pyinstaller", "base": "_internal/", "removed": [
        {"files": ["_internal/PIL/_webp.pyd", "_internal/Qt/Quick.dll", "_internal/_ssl.pyd"]}]}))

    class a:
        binaries = [("PIL\\_webp.pyd", "C:\\sp\\PIL\\_webp.pyd", "EXTENSION"), ("PIL._webp", "C:\\sp\\PIL\\_webp.pyd", "EXTENSION"),
                    ("Qt\\Quick.dll", "C:\\q\\Quick.dll", "BINARY"), ("_ssl.pyd", "C:\\D\\_ssl.pyd", "EXTENSION"),
                    ("Qt\\Core.dll", "C:\\q\\Core.dll", "BINARY"), ("zlib.pyd", "C:\\D\\zlib.pyd", "EXTENSION")]
        datas = [("Qt\\readme.txt", "C:\\q\\readme.txt", "DATA")]

    exec(spec_snippet(tmp_path / "App"), {"a": a})
    assert [e[0] for e in a.binaries] == ["Qt\\Core.dll", "zlib.pyd"] and len(a.datas) == 1


def test_unit_defaults():
    assert Tree(Path("."), "folder", "", [Unit("a", ["a"])], files={"a": 3}).size == 3
