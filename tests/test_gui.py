"""The window, driven without a user. Skipped where no window can be opened."""

import ast
import gc
import os
import re
import time
from pathlib import Path

import pytest

import safetrim
from safetrim.gui_text import TEXT, system_language

SRC = Path(safetrim.__file__).parent


def test_every_text_is_there_twice_with_the_same_fields():
    for key, (en, ko) in TEXT.items():
        assert en and ko, key
        if key != "error_check-unrelated":
            assert set(re.findall(r"{(\w+)}", en)) == set(re.findall(r"{(\w+)}", ko)), key


def test_every_code_has_a_text():
    seen = set()
    for file in ("core.py", "tree.py", "workspace.py"):
        for node in ast.walk(ast.parse((SRC / file).read_text(encoding="utf-8"))):
            name = getattr(getattr(node, "func", None), "id", "")
            if name in ("Note", "TargetError", "CheckError"):
                codes = [c.value for c in ast.walk(node.args[1]) if isinstance(c, ast.Constant)]
                assert codes, ast.dump(node)
                for code in codes:
                    key = ("note_" if name == "Note" else "error_") + code
                    assert key in TEXT, key
                    seen.add(key)
    assert len(seen) > 20


def test_language(monkeypatch):
    monkeypatch.setenv("SAFETRIM_LANG", "ko")
    assert system_language() == 1
    monkeypatch.setenv("SAFETRIM_LANG", "en")
    assert system_language() == 0


@pytest.fixture
def window(monkeypatch):
    tk = pytest.importorskip("tkinter")
    from safetrim import gui

    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(str(exc))
    asked = []
    for name, answer in (("showinfo", "ok"), ("showerror", "ok"), ("askokcancel", True)):
        monkeypatch.setattr(gui.messagebox, name, lambda *a, _r=answer, **k: (asked.append(a[1]), _r)[1])
    w = gui.Window(root, language=0)
    w.asked = asked

    def wait(until, seconds=60):
        end = time.monotonic() + seconds
        while not until():
            assert time.monotonic() < end, f"page {w.page}"
            root.update()
            time.sleep(0.01)

    w.wait = wait
    yield w
    w.stop.set()
    if not w.closing:
        wait(lambda: not w.working)
        root.destroy()
    del w, root, wait
    gc.collect()  # here, not by chance in a worker thread of the next window: Tk objects belong to this one


def _choose(w, site, command='{python} -c "import app"'):
    w.set_target(str(site))
    w.wait(lambda: w.layout)
    w.v_mode.set("command")
    w._fill_check()
    w.w_commands.delete("1.0", "end")
    w.w_commands.insert("1.0", command)


def test_trim_restore_and_open_again(window, site):
    w = window
    w.start()
    assert w.asked == [TEXT["ask_folder"][0]]
    _choose(w, site)
    w.start()
    w.wait(lambda: w.page == "result")
    out = site.with_name("site-slim")
    assert not (out / "gamma").joinpath("sub").exists()
    row = next(i for i, r in w.rows.items() if r == ("package", "gamma"))
    w.w_tree.selection_set(row)
    w.restore_selected()
    assert (out / "gamma/sub/deep.py").exists() and (out / "gamma-1.0.dist-info/METADATA").exists()
    assert ("package", "gamma") not in w.rows.values() and ("package", "beta") in w.rows.values()
    w._return_to_setup()
    w.open_result(str(out))
    assert w.page == "result" and ("package", "beta") in w.rows.values()
    w._return_to_setup()
    w.wait(lambda: w.layout)
    w.start()  # asks before it replaces the earlier result
    w.wait(lambda: w.page == "result")
    assert str(out) in w.asked[-1] and ("package", "gamma") in w.rows.values()


def test_failure_is_explained_and_settings_survive(window, site):
    w = window
    _choose(w, site, "{python} -c 'import nope'" if os.name != "nt" else '{python} -c "import nope"')
    w.start()
    w.wait(lambda: w.page == "failed")
    w._return_to_setup()
    w.wait(lambda: w.layout)
    assert "nope" in w.w_commands.get("1.0", "end") and not site.with_name("site-slim").exists()
    w.switch_language()
    w.wait(lambda: w.layout)
    assert "nope" in w.w_commands.get("1.0", "end")


def test_stop_and_close(window, site):
    w = window
    _choose(w, site, '{python} -c "import app, time; time.sleep(30)"')
    w.start()
    w.wait(lambda: w.w_status.cget("text") == TEXT["untouched"][0])
    w.ask_stop()
    w.wait(lambda: w.page == "setup", 20)
    assert not site.with_name("site-slim").exists()
    w.wait(lambda: w.layout)
    w.start()
    w.wait(lambda: w.w_status.cget("text") == TEXT["untouched"][0])
    w.close()
    w.wait(lambda: not w.working, 20)
    assert not site.with_name("site-slim.removed").exists()


def test_exe_stands_for_its_folder(tmp_path):
    from safetrim.gui import app_folder

    (tmp_path / "App/_internal").mkdir(parents=True)
    (tmp_path / "App/App.exe").write_bytes(b"MZ")
    (tmp_path / "One.exe").write_bytes(b"MZ")
    assert app_folder(tmp_path / "App/App.exe") == tmp_path / "App"
    assert app_folder(tmp_path / "One.exe") == tmp_path / "One.exe"
