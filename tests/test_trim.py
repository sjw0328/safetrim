import json
import os
import sys
from pathlib import Path

import pytest
from conftest import BIG, make_package

import safetrim
from safetrim import Check, CheckError, TargetError, restore, trim


def files(root):
    return {p.relative_to(root).as_posix() for p in Path(root).rglob("*") if p.is_file()}


def test_safe_only_takes_tests_and_stubs(site, tmp_path, cmd):
    r = trim(site, tmp_path / "out", [cmd], level="safe")
    assert files(site) - files(r.output) == {"alpha/_types.pyi", "alpha/tests/__init__.py", "alpha/tests/test_a.py"}


def test_balanced_drops_unused_packages_and_their_metadata(site, tmp_path, cmd):
    r = trim(site, tmp_path / "out", [cmd])
    left = files(r.output)
    assert "gamma/__init__.py" not in left and "gamma-1.0.dist-info/METADATA" not in left
    assert "beta/__init__.py" not in left
    assert {"alpha/lazy.py", "alpha/table.dat", "alpha/LICENSE.md"} <= left  # rest of a used package
    assert set(r.packages_removed) >= {"beta", "gamma"}
    assert r.size_after == sum(p.stat().st_size for p in Path(r.output).rglob("*") if p.is_file())
    assert r.files_after == len(left)


def test_source_is_untouched(site, tmp_path, cmd):
    before = {f: (site / f).read_bytes() for f in files(site)}
    trim(site, tmp_path / "out", [cmd], level="max")
    assert {f: (site / f).read_bytes() for f in files(site)} == before


def test_max_drops_everything_unused_but_never_your_files_or_licenses(site, tmp_path, cmd):
    left = files(trim(site, tmp_path / "out", [cmd], level="max").output)
    assert "alpha/lazy.py" not in left and "alpha/table.dat" not in left
    assert {"app.py", "extra.py", "alpha/__init__.py", "alpha/LICENSE.md"} <= left


def test_packages_your_code_imports_stay(site, tmp_path, cmd):
    (site / "reports.py").write_text("def f():\n    import gamma\n", encoding="utf-8")
    r = trim(site, tmp_path / "out", [cmd])
    assert "gamma/sub/deep.py" in files(r.output) and "beta/__init__.py" not in files(r.output)
    assert any("gamma" in n for n in r.notes)


def test_requirements_of_used_packages_stay(tmp_path):
    root = tmp_path / "site"
    make_package(root, "alpha-1.0", {"alpha.py": "X = 1\n"}, requires=["The.Beta (>=1)", "gamma; extra == 'x'"])
    make_package(root, "the_beta-1.0", {"beta/__init__.py": BIG}, requires=["delta"])
    make_package(root, "gamma-1.0", {"gamma/__init__.py": BIG})
    make_package(root, "delta-1.0", {"delta/__init__.py": BIG})
    r = trim(root, tmp_path / "out", [["{python}", "-c", "import alpha"]])
    assert {"beta/__init__.py", "delta/__init__.py"} <= files(r.output)
    assert "gamma/__init__.py" not in files(r.output)


def test_source_option(site, tmp_path, cmd):
    code = tmp_path / "src"
    code.mkdir()
    (code / "main.py").write_text("import importlib\nimportlib.import_module('gamma.sub')\n", encoding="utf-8")
    left = files(trim(site, tmp_path / "out", [cmd], sources=[code]).output)
    assert "gamma/__init__.py" in left and "beta/__init__.py" not in left


def test_file_only_looked_at_is_found_by_the_checks(site, tmp_path):
    """``exists()`` does not read the file, so only running without it shows that it matters."""
    (site / "app.py").write_text(
        "import os, alpha\nassert os.path.exists(os.path.join(os.path.dirname(alpha.__file__), 'table.dat'))\n",
        encoding="utf-8")
    r = trim(site, tmp_path / "out", [["{python}", "-c", "import app"]], level="max")
    left = files(r.output)
    assert "alpha/table.dat" in left and "alpha/table.dat" in r.needed_after_all
    assert "alpha/lazy.py" not in left and "gamma/__init__.py" not in left


def test_hidden_failure_counts(site, tmp_path):
    """The program catches the error and exits with 0, but prints a new traceback."""
    (site / "app.py").write_text(
        "import os, traceback, alpha\n"
        "try:\n    os.stat(os.path.join(os.path.dirname(alpha.__file__), 'table.dat'))\n"
        "except OSError:\n    traceback.print_exc()\n", encoding="utf-8")
    r = trim(site, tmp_path / "out", [["{python}", "-c", "import app"]], level="max")
    assert "alpha/table.dat" in files(r.output)


def test_same_output(site, tmp_path):
    (site / "app.py").write_text(
        "import os, alpha\nprint(os.path.exists(os.path.join(os.path.dirname(alpha.__file__), 'table.dat')))\n",
        encoding="utf-8")
    c = ["{python}", "-c", "import app"]
    assert "alpha/table.dat" not in files(trim(site, tmp_path / "a", [c], level="max").output)
    assert "alpha/table.dat" in files(trim(site, tmp_path / "b", [Check(c, same_output=True)], level="max").output)


def test_check_that_does_not_use_the_folder(site, tmp_path, py):
    with pytest.raises(CheckError, match="also passes when the folder is empty"):
        trim(site, tmp_path / "out", [[py, "-c", "print(1)"]])
    assert not (tmp_path / "out").exists() and not (tmp_path / "out.removed").exists()


def test_failing_check(site, tmp_path):
    with pytest.raises(CheckError, match="before anything is removed"):
        trim(site, tmp_path / "out", [["{python}", "-c", "import nope"]])
    assert not (tmp_path / "out").exists()


def test_flaky_check(site, tmp_path):
    flag = tmp_path / "flag"
    code = f"import app, os, sys; e = os.path.exists({str(flag)!r}); open({str(flag)!r}, 'w').close(); sys.exit(e)"
    with pytest.raises(CheckError, match="different results"):
        trim(site, tmp_path / "out", [["{python}", "-c", code]])


def test_files_written_by_the_check_are_undone(site, tmp_path):
    (site / "app.py").write_text(
        "import os, alpha\nh = os.path.dirname(alpha.__file__)\n"
        "open(os.path.join(h, 'run.log'), 'w').close()\nopen(os.path.join(h, 'table.dat'), 'a').write('!')\n",
        encoding="utf-8")
    r = trim(site, tmp_path / "out", [["{python}", "-c", "import app"]])
    out = Path(r.output)
    assert not (out / "alpha/run.log").exists()
    assert (out / "alpha/table.dat").read_bytes() == (site / "alpha/table.dat").read_bytes()
    assert any("wrote to the folder" in n for n in r.notes)


def test_no_empty_folders_left(site, tmp_path, cmd):
    out = Path(trim(site, tmp_path / "out", [cmd], level="max").output)
    assert not [d for d in out.rglob("*") if d.is_dir() and not any(d.iterdir())]


def test_keep_and_also(site, tmp_path, cmd):
    left = files(trim(site, tmp_path / "out", [cmd], keep=["gamma"], also=["extra.py"]).output)
    assert "gamma/sub/deep.py" in left and "gamma-1.0.dist-info/METADATA" in left
    assert "extra.py" not in left


def test_max_runs_still_gives_a_checked_result(site, tmp_path):
    (site / "app.py").write_text(
        "import os, alpha\nos.stat(os.path.join(os.path.dirname(alpha.__file__), 'table.dat'))\n", encoding="utf-8")
    r = trim(site, tmp_path / "out", [Check(["{python}", "-c", "import app"])], level="max", max_runs=1)
    assert files(r.output) == files(site) and any("--max-runs" in n for n in r.notes)


def test_restore(site, tmp_path, cmd):
    r = trim(site, tmp_path / "out", [cmd])
    assert set(restore(r.output, ["gamma/sub"])) == {"gamma/sub/deep.py"}
    restore(r.output, ["*"])
    assert files(r.output) == files(site)
    data = json.loads((Path(r.stash) / "safetrim.json").read_text(encoding="utf-8"))
    assert data["removed"] == [] and data["size_after"] == data["size_before"]
    assert restore(r.output, ["*"]) == []


def test_restoring_a_package_brings_what_it_requires(tmp_path):
    root = tmp_path / "site"
    make_package(root, "alpha-1.0", {"alpha.py": "X = 1\n"})
    make_package(root, "gamma-1.0", {"gamma/__init__.py": BIG}, requires=["delta"])
    make_package(root, "delta-1.0", {"delta/__init__.py": BIG})
    make_package(root, "omega-1.0", {"omega/__init__.py": BIG})
    r = trim(root, tmp_path / "out", [["{python}", "-c", "import alpha"]])
    restore(r.output, ["gamma"])
    left = files(r.output)
    assert {"gamma/__init__.py", "delta/__init__.py", "gamma-1.0.dist-info/METADATA", "delta-1.0.dist-info/RECORD"} <= left
    assert "omega/__init__.py" not in left


def test_stop_leaves_nothing_behind(site, tmp_path, cmd):
    events = []
    with pytest.raises(safetrim.Stopped):
        trim(site, tmp_path / "out", [cmd], on_event=lambda n, d: events.append(n), stop=lambda: "run" in events)
    assert events[:2] == ["copy", "untouched"]
    assert not (tmp_path / "out").exists() and not (tmp_path / "out.removed").exists()


@pytest.mark.skipif(os.name == "nt", reason="needs a script that can be started like an exe")
@pytest.mark.parametrize("recorded", [True, False])
def test_by_hand_keeps_what_was_used(tmp_path, monkeypatch, recorded):
    """The check only starts the app; the feature used by hand reads one more library."""
    app = tmp_path / "App"
    (app / "_internal" / "pkg").mkdir(parents=True)
    for n in ("used.so", "feature.so", "never.so"):
        (app / "_internal" / "pkg" / n).write_bytes(b"x" * 100_000)
    (app / "_internal" / "pkg" / "words.dat").write_bytes(b"x" * 100_000)
    if not recorded:
        monkeypatch.setattr("safetrim.observe.access_times_work", lambda _folder: False)
    mark = tmp_path / "by-hand"
    mark.touch()
    (app / "App").write_text(
        f'#!/bin/sh\ncd "$(dirname "$0")/_internal/pkg" || exit 1\ncat used.so > /dev/null || exit 1\n'
        f'if [ -e "{mark}" ]; then rm "{mark}"; cat feature.so > /dev/null; sleep 60; fi\n', encoding="utf-8")
    (app / "App").chmod(0o755)
    start = {}

    def done():
        import time

        return time.monotonic() - start.setdefault("t", time.monotonic()) > 1

    r = trim(app, tmp_path / "out", [str(app / "App")], by_hand=True, hand_done=done, max_runs=9, level="max")
    gone = {x["id"].rsplit("/", 1)[-1] for x in r.removed}
    if recorded:
        assert gone == {"never.so", "words.dat"}
    else:  # reading a file goes unnoticed, so data that the user may have needed stays
        assert "never.so" in gone and "words.dat" not in gone
        assert [n.code for n in r.notes] == ["blind-kept"]


def test_output_rules(site, tmp_path, cmd):
    with pytest.raises(TargetError, match="outside"):
        trim(site, site / "out", [cmd])
    other = tmp_path / "mine"
    other.mkdir()
    with pytest.raises(TargetError, match="not made by safetrim"):
        trim(site, other, [cmd], force=True)
    trim(site, tmp_path / "out", [cmd])
    with pytest.raises(TargetError, match="--force"):
        trim(site, tmp_path / "out", [cmd])
    trim(site, tmp_path / "out", [cmd], force=True)
    exe = tmp_path / "one.exe"
    exe.write_bytes(b"MZ")
    with pytest.raises(TargetError, match="--onedir"):
        trim(exe, tmp_path / "x")


def test_real_virtual_environment(tmp_path, py):
    import subprocess

    env = tmp_path / "env"
    subprocess.run([py, "-m", "venv", "--without-pip", str(env)], check=True)
    sp = next(env.glob("lib/python*/site-packages"), env / "Lib" / "site-packages")
    make_package(sp, "alpha-1.0", {"alpha/__init__.py": "print('ok')\n"})
    make_package(sp, "gamma-1.0", {"gamma/__init__.py": BIG})
    r = trim(env, tmp_path / "out", [["python", "-c", "import alpha"]])
    assert r.packages_removed == ["gamma", "gamma-1.0.dist-info"] or "gamma" in r.packages_removed
    assert any(f.endswith("alpha/__init__.py") for f in files(r.output))
    with pytest.raises(CheckError, match="empty"):  # the original's Python, spelled in a way we cannot redirect
        trim(env, tmp_path / "out2", [[py, "-c", f"import sys; sys.path.insert(0, {str(sp)!r}); import alpha"]])


@pytest.mark.skipif(os.name == "nt", reason="needs symbolic links")
def test_links(site, tmp_path, cmd):
    (site / "gamma/link.py").symlink_to("sub/deep.py")
    (site / "alpha/abs.dat").symlink_to(site / "alpha/table.dat")
    r = trim(site, tmp_path / "out", [cmd])
    out = Path(r.output)
    assert not os.path.lexists(out / "gamma/link.py")
    assert Path(os.path.realpath(out / "alpha/abs.dat")) == out.resolve() / "alpha/table.dat"
    restore(r.output, ["gamma"])
    assert (out / "gamma/link.py").read_text(encoding="utf-8").startswith("#")


def test_alive_program(site, tmp_path):
    (site / "app.py").write_text("import alpha, time\nprint('up', flush=True)\ntime.sleep(60)\n", encoding="utf-8")
    r = trim(site, tmp_path / "out", [Check(["{python}", "-c", "import app"], alive=1.5)])
    assert "gamma" in r.packages_removed and r.seconds < 60


def test_cli(site, tmp_path, capsys):
    from safetrim.cli import main

    out = str(tmp_path / "out")
    assert main(["scan", str(site)]) == 0
    assert main(["trim", str(site), "-o", out, "--check", '{python} -c "import app"', "--json", "-q"]) == 0
    data = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert data["version"] == 1 and "gamma" in data["packages_removed"]
    assert main(["restore", out, "gamma"]) == 0
    assert main(["restore", out, "nothing-like-this"]) == 1
    assert main(["spec", out]) == 1  # not a PyInstaller folder
    assert main(["trim", str(site), "-o", out + "2"]) == 1
    assert "--check" in capsys.readouterr().err


def test_version():
    assert safetrim.__version__.count(".") == 2 and sys.version_info >= (3, 9)


def compiled(site):
    """The folder as ``pip install`` leaves it: with bytecode next to the sources."""
    import compileall

    assert compileall.compile_dir(site, quiet=1)
    return {f for f in files(site) if f.endswith(".pyc")}


@pytest.mark.parametrize("level", ["safe", "balanced", "max"])
def test_no_bytecode(site, tmp_path, cmd, level):
    assert compiled(site)
    plain = files(trim(site, tmp_path / "a", [cmd], level=level).output)
    r = trim(site, tmp_path / "b", [cmd], level=level, no_bytecode=True)
    # the same sources stay: reading only the bytecode must still count as using the module
    assert files(r.output) == {f for f in plain if not f.endswith(".pyc")}
    assert "alpha/__init__.py" in files(r.output) and "alpha" not in r.packages_removed
    assert any(n.code == "no-bytecode" for n in r.notes)
    restore(r.output, ["*"])
    assert files(r.output) == files(site)


def test_bytecode_without_source_stays(site, tmp_path, cmd):
    import py_compile

    py_compile.compile(str(site / "alpha/lazy.py"), cfile=str(site / "alpha/only.pyc"))
    compiled(site)
    (site / "extra.py").unlink()
    orphan = {f for f in files(site) if f.startswith("__pycache__/extra.")}
    r = trim(site, tmp_path / "out", [cmd], keep=["beta"], no_bytecode=True)
    left = files(r.output)
    assert orphan and orphan <= left and "alpha/only.pyc" in left
    assert any(f.startswith("beta/__pycache__/") for f in left)  # --keep wins


def test_sizes():
    import argparse

    from safetrim.cli import parse_size

    assert parse_size("lambda") == parse_size("250MB") == parse_size("250 MiB") == 262_144_000
    assert (parse_size("10"), parse_size("1.5k"), parse_size("1GB")) == (10, 1536, 1024 ** 3)
    for bad in ("", "MB", "-1", "10 apples", "1TB"):
        with pytest.raises(argparse.ArgumentTypeError):
            parse_size(bad)


def test_max_size(site, tmp_path, capsys):
    from safetrim.cli import main

    out = str(tmp_path / "out")
    run = ["trim", str(site), "-o", out, "-q", "--json", "--check", '{python} -c "import app"']
    assert main(run + ["--max-size", "1KB"]) == 3
    said = capsys.readouterr()
    assert "over the limit" in said.err and Path(out).is_dir()
    size = json.loads(said.out)["size_after"]
    assert main(["scan", out, "--max-size", str(size)]) == 0
    assert main(["scan", out, "--max-size", str(size - 1)]) == 3
    assert main(["scan", out, "--max-size", "lambda", "--json"]) == 0
