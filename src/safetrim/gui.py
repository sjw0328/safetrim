"""The window: ``safetrim gui``. Three pages: setup, at work, result."""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import traceback
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .core import Check, Result, find_program, load_manifest, restore_if, scan, spec_snippet, trim
from .errors import Note, SafetrimError
from .gui_text import TEXT, system_language
from .runner import split_command
from .tree import LEVELS, human

try:
    import tkinter as tk
    from tkinter import filedialog, font, messagebox, ttk
except ImportError:  # Linux distributions package it separately
    tk = None  # type: ignore[assignment]

PAGE, CARD, INK, SOFT, LINE, GOOD, WARN = "#f4f4f5", "#ffffff", "#18181b", "#6b6b73", "#dcdce0", "#15803d", "#b45309"
FROZEN = ("pyinstaller", "folder")


def app_folder(path: Path) -> Path:
    """The folder to trim when the user picked the exe in it."""
    if path.is_file() and ((path.parent / "_internal").is_dir() or (path.parent / "base_library.zip").is_file()):
        return path.parent
    return path


def main_file(units: List[dict]) -> str:
    """Name of the library that makes up most of ``units``, if there is one."""
    big = max(units, key=lambda r: r["size"])
    alone = big["kind"] == "native" and big["size"] > sum(r["size"] for r in units) / 2
    return big["id"].rsplit("/", 1)[-1] if alone or len(units) == 1 else ""


class Window:
    def __init__(self, root: "tk.Tk", language: Optional[int] = None):
        self.root = root
        self.language = system_language() if language is None else language
        self.queue: "queue.Queue[Tuple[Any, ...]]" = queue.Queue()
        self.scale = max(1.0, root.winfo_fpixels("1i") / 96)
        self.page = ""  # "setup" | "work" | "result" | "failed"
        self.layout = ""
        self.program: Optional[Path] = None
        self.reading = 0  # number of the newest folder scan; answers to older ones are ignored
        self.working = False
        self.stop, self.done = threading.Event(), threading.Event()
        self.data: dict = {}  # manifest of the result on screen
        self.rows: Dict[str, Tuple[str, str]] = {}
        self.closing = False

        self.v_target, self.v_info = tk.StringVar(), tk.StringVar()
        self.v_mode, self.v_seconds = tk.StringVar(value="app"), tk.StringVar(value="10")
        self.v_by_hand, self.v_file = tk.BooleanVar(value=True), tk.StringVar()
        self.v_level = tk.StringVar(value="balanced")
        self.v_output, self.v_keep, self.v_source = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self.v_more, self.v_message = tk.BooleanVar(value=False), tk.StringVar()
        self.commands_text = ""
        self.output_is_ours = True  # the output name follows the folder until the user types one

        root.title("safetrim")
        root.configure(background=PAGE)
        self._style()
        root.minsize(self.px(600), self.px(480))
        width = min(self.px(700), root.winfo_screenwidth() - 40)
        height = min(self.px(720), root.winfo_screenheight() - 100)
        root.geometry(f"{width}x{height}")
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.body = tk.Frame(root, background=PAGE)
        self.body.pack(fill="both", expand=True)
        self.show_setup()
        self._poll()

    # -------------------------------------------------------------- looks
    def t(self, key: str, **values: object) -> str:
        text = TEXT[key][self.language]
        for name, value in values.items():
            text = text.replace("{" + name + "}", str(value))
        return text

    def px(self, n: float) -> int:
        return round(n * self.scale)

    def _style(self) -> None:
        names = set(font.families(self.root))
        wanted = {"nt": ["Malgun Gothic", "Segoe UI"], "posix": ["Apple SD Gothic Neo", "Noto Sans CJK KR", "NanumGothic"]}
        family = next((f for f in wanted.get(os.name, []) if f in names), font.nametofont("TkDefaultFont").actual("family"))
        mono = next((f for f in ("Consolas", "Menlo", "DejaVu Sans Mono") if f in names), "TkFixedFont")
        self.f = {k: font.Font(self.root, family=family, size=s, weight=w) for k, s, w in (
            ("body", 10, "normal"), ("small", 9, "normal"), ("bold", 10, "bold"), ("title", 17, "bold"), ("huge", 24, "bold"))}
        self.f["mono"] = font.Font(self.root, family=mono, size=9)
        st = ttk.Style(self.root)
        st.theme_use("clam")
        pad = self.px(6)
        st.configure(".", font=self.f["body"], background=CARD, foreground=INK, bordercolor=LINE, lightcolor=CARD,
                     darkcolor=CARD, troughcolor=PAGE, focuscolor=SOFT, insertcolor=INK)
        st.configure("TButton", background=CARD, relief="raised", borderwidth=1, padding=(pad * 2, pad), width=0,
                     bordercolor="#c9c9cf")
        st.map("TButton", background=[("active", PAGE), ("disabled", PAGE)], foreground=[("disabled", "#a1a1aa")],
               bordercolor=[("focus", INK)], lightcolor=[], darkcolor=[])
        st.configure("Main.TButton", background=INK, foreground="#ffffff", bordercolor=INK, lightcolor=INK, darkcolor=INK,
                     font=self.f["bold"], padding=(pad * 3, self.px(8)))
        st.map("Main.TButton", background=[("disabled", "#a1a1aa"), ("active", "#3f3f46")], foreground=[("disabled", "#ffffff")],
               bordercolor=[("disabled", "#a1a1aa"), ("focus", "#71717a")])
        st.configure("Link.TButton", background=PAGE, foreground=SOFT, borderwidth=0, padding=pad // 2, lightcolor=PAGE,
                     darkcolor=PAGE, bordercolor=PAGE, font=self.f["small"])
        st.map("Link.TButton", background=[("active", PAGE)], foreground=[("active", INK)], bordercolor=[("focus", SOFT)])
        for w in ("TRadiobutton",):
            st.configure(w, background=CARD, indicatorsize=self.px(13), indicatormargin=(0, 0, self.px(8), 0), padding=(0, self.px(2)),
                         indicatorbackground=CARD, indicatorforeground=INK, upperbordercolor="#a1a1aa", lowerbordercolor="#a1a1aa")
            st.map(w, background=[], foreground=[("disabled", "#a1a1aa")], indicatorforeground=[("selected", INK)], indicatorbackground=[("selected", CARD)],
                   upperbordercolor=[("selected", INK)], lowerbordercolor=[("selected", INK)])
        self.marks = [self._box(False), self._box(True)]
        if "Mark.indicator" not in st.element_names():
            st.element_create("Mark.indicator", "image", self.marks[0], ("selected", self.marks[1]))
        st.layout("TCheckbutton", [("Checkbutton.padding", {"sticky": "nswe", "children": [
            ("Mark.indicator", {"side": "left", "sticky": ""}),
            ("Checkbutton.focus", {"side": "left", "sticky": "", "children": [("Checkbutton.label", {"sticky": "nswe"})]})]})])
        st.configure("TCheckbutton", background=CARD, padding=(0, self.px(2)))
        st.map("TCheckbutton", background=[])
        st.configure("TEntry", fieldbackground=CARD, padding=pad)
        st.map("TEntry", bordercolor=[("focus", INK)], lightcolor=[("focus", INK)])
        st.configure("TSpinbox", fieldbackground=CARD, arrowsize=self.px(10), padding=self.px(3))
        st.configure("Horizontal.TProgressbar", background=INK, troughcolor=LINE, bordercolor=LINE, lightcolor=INK, darkcolor=INK,
                     thickness=self.px(6))
        st.configure("Vertical.TScrollbar", background=LINE, troughcolor=CARD, bordercolor=CARD, arrowcolor=SOFT)
        st.map("Vertical.TScrollbar", background=[("active", "#c4c4ca")])
        st.configure("Treeview", background=CARD, fieldbackground=CARD, borderwidth=0, rowheight=self.px(24))
        st.configure("Treeview.Heading", background=CARD, foreground=SOFT, relief="flat", font=self.f["small"], padding=self.px(4))
        st.map("Treeview", background=[("selected", "#e4e4e7")], foreground=[("selected", INK)])
        st.map("Treeview.Heading", background=[("active", CARD)])

    def _box(self, on: bool) -> "tk.PhotoImage":
        """A check box; the theme's own shows a cross, which reads like "no"."""
        n = self.px(15)
        image = tk.PhotoImage(master=self.root, width=n + self.px(8), height=n)

        def near(x: float, y: float, ax: float, ay: float, bx: float, by: float) -> float:
            t = max(0.0, min(1.0, ((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / ((bx - ax) ** 2 + (by - ay) ** 2)))
            return float(((x - ax - t * (bx - ax)) ** 2 + (y - ay - t * (by - ay)) ** 2) ** 0.5)

        for y in range(n):
            for x in range(n):
                edge = min(x, y, n - 1 - x, n - 1 - y) < self.px(1)
                shade = 0x18 if on else 0xA1 if edge else 0xFF
                if on:
                    u, v = (x + 0.5) / n, (y + 0.5) / n
                    far = min(near(u, v, 0.24, 0.52, 0.43, 0.70), near(u, v, 0.43, 0.70, 0.77, 0.31)) * n
                    shade += round((0xFF - shade) * max(0.0, min(1.0, 0.065 * n + 0.5 - far)))
                image.put(f"#{shade:02x}{shade:02x}{shade:02x}", (x, y))
        return image

    def label(self, parent: Any, text: str = "", kind: str = "body", color: str = INK, **kw: Any) -> "tk.Label":
        """A label that wraps at its own width."""
        w = tk.Label(parent, text=text, font=self.f[kind], fg=color, bg=parent.cget("background"), justify="left",
                     anchor="w", padx=0, pady=0, bd=0, **kw)
        w.bind("<Configure>", lambda e: w.configure(wraplength=e.width) if e.width > 50 else None)
        return w

    def card(self, parent: Any, title: str = "") -> "tk.Frame":
        outer = tk.Frame(parent, background=CARD, highlightbackground=LINE, highlightthickness=1)
        outer.pack(fill="x", pady=(0, self.px(10)))
        inner = tk.Frame(outer, background=CARD)
        inner.pack(fill="both", expand=True, padx=self.px(16), pady=self.px(12))
        if title:
            self.label(inner, title, "bold").pack(fill="x", pady=(0, self.px(6)))
        return inner

    def button(self, parent: Any, text: str, command: Callable[[], object], style: str = "TButton") -> "ttk.Button":
        b = ttk.Button(parent, text=text, command=command, style=style, takefocus=True)
        b.bind("<Return>", lambda _e: b.invoke())
        return b

    def row(self, parent: Any, top: float = 0) -> "tk.Frame":
        f = tk.Frame(parent, background=parent.cget("background"))
        f.pack(fill="x", pady=(self.px(top), 0))
        return f

    def _new_page(self, name: str) -> "tk.Frame":
        for w in self.body.winfo_children():
            w.destroy()
        self.page = name
        f = tk.Frame(self.body, background=PAGE)
        f.pack(fill="both", expand=True, padx=self.px(24), pady=(self.px(18), self.px(16)))
        return f

    def _scrolling(self, parent: Any) -> "tk.Frame":
        """A frame that gets a scroll bar when the window is too low for it."""
        canvas = tk.Canvas(parent, background=PAGE, highlightthickness=0, bd=0)
        bar = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        inner = tk.Frame(canvas, background=PAGE)
        item = canvas.create_window(0, 0, window=inner, anchor="nw")
        canvas.configure(yscrollcommand=bar.set)
        canvas.pack(side="left", fill="both", expand=True)

        def fit(_e: object = None) -> None:
            canvas.configure(scrollregion=(0, 0, 1, inner.winfo_reqheight()))
            canvas.itemconfigure(item, width=canvas.winfo_width())
            if inner.winfo_reqheight() > canvas.winfo_height() + 1:
                bar.pack(side="right", fill="y", before=canvas, padx=(self.px(6), 0))
            else:
                bar.pack_forget()
                canvas.yview_moveto(0)

        def wheel(e: Any) -> None:
            if bar.winfo_ismapped():
                step = -1 if getattr(e, "num", 0) == 4 or getattr(e, "delta", 0) > 0 else 1
                canvas.yview_scroll(step * 2, "units")

        inner.bind("<Configure>", fit)
        canvas.bind("<Configure>", fit)
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            canvas.bind_all(seq, lambda e: wheel(e) if self.page == "setup" else None)
        return inner

    # -------------------------------------------------------------- setup page
    def show_setup(self) -> None:
        page = self._new_page("setup")
        head = self.row(page)
        self.label(head, "safetrim", "title").pack(side="left")
        self.button(head, self.t("other_language"), self.switch_language, "Link.TButton").pack(side="right")
        self.label(page, self.t("tagline"), color=SOFT).pack(fill="x", pady=(self.px(2), self.px(14)))

        foot = tk.Frame(page, background=PAGE)
        foot.pack(side="bottom", fill="x", pady=(self.px(10), 0))
        self.w_start = self.button(foot, self.t("start"), self.start, "Main.TButton")
        self.w_start.pack(side="right")
        self.button(foot, self.t("open_result"), self.pick_result, "Link.TButton").pack(side="left")
        middle = tk.Frame(page, background=PAGE)
        middle.pack(fill="both", expand=True)
        body = self._scrolling(middle)

        c = self.card(body, self.t("folder"))
        r = self.row(c)
        entry = ttk.Entry(r, textvariable=self.v_target, font=self.f["body"])
        entry.pack(side="left", fill="x", expand=True)
        entry.bind("<Return>", lambda _e: self.set_target(self.v_target.get()))
        entry.bind("<FocusOut>", lambda _e: self.set_target(self.v_target.get(), only_if_new=True))
        self.button(r, self.t("pick_exe"), self.pick_exe).pack(side="left", padx=(self.px(8), 0))
        self.button(r, self.t("pick_folder"), self.pick_folder).pack(side="left", padx=(self.px(8), 0))
        self.w_info = self.label(c, kind="small", color=SOFT, textvariable=self.v_info)
        self.w_info.pack(fill="x", pady=(self.px(6), 0))
        if not self.v_info.get() or not self.layout:
            self.v_info.set(self.t("folder_hint"))

        self.w_check = self.card(body, self.t("check"))
        self._fill_check()

        c = self.card(body, self.t("level"))
        for i, level in enumerate(LEVELS):
            r = self.row(c, 0 if i == 0 else 2)
            ttk.Radiobutton(r, text=self.t(f"level_{level}"), value=level, variable=self.v_level).pack(side="left")
            self.label(r, self.t(f"level_{level}_hint"), "small", SOFT).pack(side="left", fill="x", expand=True, padx=(self.px(8), 0))

        self.w_more = tk.Frame(body, background=PAGE)
        self.w_more.pack(fill="x")
        self._fill_more()

    def _fill_check(self) -> None:
        c = self.w_check
        self._save_commands()
        for w in c.winfo_children()[1:]:
            w.destroy()
        frozen = self.layout in FROZEN or not self.layout
        first = "app" if frozen and (self.program or not self.layout) else "" if frozen else "file"
        if self.v_mode.get() not in (first, "command"):
            self.v_mode.set(first or "command")
        change = {"variable": self.v_mode, "command": self._fill_check}
        if first == "app":
            r = self.row(c)
            ttk.Radiobutton(r, text=self.t("check_app"), value="app", **change).pack(side="left")
            on = "normal" if self.v_mode.get() == "app" else "disabled"
            ttk.Spinbox(r, textvariable=self.v_seconds, from_=1, to=600, width=4, font=self.f["body"], state=on).pack(
                side="left", padx=self.px(6))
            self.label(r, self.t("seconds")).pack(side="left")
        elif first == "file":
            ttk.Radiobutton(self.row(c), text=self.t("check_file"), value="file", **change).pack(side="left")
            if self.v_mode.get() == "file":
                r = self.row(c, 2)
                ttk.Entry(r, textvariable=self.v_file, font=self.f["body"]).pack(side="left", fill="x", expand=True, padx=(self.px(21), 0))
                self.button(r, self.t("choose"), self.pick_file).pack(side="left", padx=(self.px(8), 0))
        ttk.Radiobutton(self.row(c, 4), text=self.t("check_command"), value="command", **change).pack(side="left")
        self.w_commands = None
        if self.v_mode.get() == "command":
            r = self.row(c, 2)
            box = tk.Text(r, height=2, font=self.f["mono"], relief="flat", highlightthickness=1, highlightbackground=LINE,
                          highlightcolor=INK, bg=CARD, fg=INK, insertbackground=INK, padx=self.px(6), pady=self.px(5), wrap="none", undo=True)
            box.pack(fill="x", padx=(self.px(21), 0))
            box.insert("1.0", self.commands_text)
            box.bind("<Tab>", lambda e: (e.widget.tk_focusNext().focus(), "break")[1])
            self.w_commands = box
            self.label(c, self.t("command_hint"), "small", SOFT).pack(fill="x", padx=(self.px(21), 0), pady=(self.px(3), 0))
        if first == "app":
            ttk.Checkbutton(self.row(c, 6), text=self.t("by_hand"), variable=self.v_by_hand).pack(side="left")
        self.label(c, self.t("warning"), "small", WARN).pack(fill="x", pady=(self.px(6), 0))

    def _save_commands(self) -> None:
        box = getattr(self, "w_commands", None)
        if box is not None and box.winfo_exists():
            self.commands_text = box.get("1.0", "end-1c")

    def _fill_more(self) -> None:
        for w in self.w_more.winfo_children():
            w.destroy()
        opened = self.v_more.get()

        def toggle() -> None:
            self.v_more.set(not opened)
            self._fill_more()

        self.button(self.w_more, ("–  " if opened else "+  ") + self.t("more"), toggle, "Link.TButton").pack(anchor="w")
        if not opened:
            return
        c = self.card(self.w_more)
        c.columnconfigure(1, weight=1)
        fields = [("output", self.v_output, "", self.pick_output), ("keep", self.v_keep, "keep_hint", None)]
        if self.layout not in FROZEN:
            fields.append(("source", self.v_source, "source_hint", self.pick_source))
        for i, (name, var, hint, pick) in enumerate(fields):
            tk.Label(c, text=self.t(name), font=self.f["body"], bg=CARD, fg=INK).grid(
                row=2 * i, column=0, sticky="w", padx=(0, self.px(12)), pady=(self.px(3), 0))
            e = ttk.Entry(c, textvariable=var, font=self.f["body"])
            e.grid(row=2 * i, column=1, sticky="ew", pady=(self.px(3), 0))
            if name == "output":
                e.bind("<KeyRelease>", lambda _e: setattr(self, "output_is_ours", False))
            if pick:
                self.button(c, self.t("choose"), pick).grid(row=2 * i, column=2, padx=(self.px(8), 0), pady=(self.px(3), 0))
            if hint:
                self.label(c, self.t(hint), "small", SOFT).grid(row=2 * i + 1, column=1, sticky="ew")

    def switch_language(self) -> None:
        self._save_commands()
        self.language = 1 - self.language
        target = self.v_target.get()
        self.v_info.set("")
        self.show_setup()
        if self.layout and target:
            self.set_target(target)

    # -------------------------------------------------------------- choosing
    def _near(self) -> str:
        p = Path(self.v_target.get() or ".")
        return str(p.parent if p.exists() and self.v_target.get() else Path.cwd())

    def pick_exe(self) -> None:
        kinds = [("exe", "*.exe")] if os.name == "nt" else []
        self.set_target(filedialog.askopenfilename(parent=self.root, initialdir=self._near(), filetypes=kinds))

    def pick_folder(self) -> None:
        self.set_target(filedialog.askdirectory(parent=self.root, initialdir=self._near(), mustexist=True))

    def pick_file(self) -> None:
        p = filedialog.askopenfilename(parent=self.root, initialdir=self._near(), filetypes=[("Python", "*.py")])
        if p:
            self.v_file.set(os.path.normpath(p))

    def pick_output(self) -> None:
        p = filedialog.askdirectory(parent=self.root, initialdir=self._near())
        if p:
            self.output_is_ours = False
            self.v_output.set(os.path.join(os.path.normpath(p), Path(self.v_target.get() or "app").name + "-slim"))

    def pick_source(self) -> None:
        p = filedialog.askdirectory(parent=self.root, initialdir=self._near(), mustexist=True)
        if p:
            self.v_source.set(os.path.normpath(p))

    def pick_result(self) -> None:
        p = filedialog.askdirectory(parent=self.root, initialdir=self._near(), mustexist=True)
        if p:
            self.open_result(p)

    def open_result(self, path: str) -> None:
        try:
            self.data = load_manifest(path)[1]
        except (SafetrimError, OSError, ValueError) as exc:
            messagebox.showerror("safetrim", self.t("error_" + (getattr(exc, "code", "") or "no-result")), parent=self.root)
            return
        self.data["notes"] = []
        self.show_result()

    def set_target(self, text: str, only_if_new: bool = False) -> None:
        """Take a folder (or the exe in it) and find out what it is."""
        text = text.strip().strip('"')
        if not text or (only_if_new and text == getattr(self, "_target", "")):
            return
        path = app_folder(Path(os.path.abspath(text)))
        self._target = str(path)
        self.v_target.set(self._target)
        if self.output_is_ours:
            self.v_output.set(self._target + "-slim")
        self.layout, self.program = "", None
        self.w_info.configure(fg=SOFT)
        self.v_info.set(self.t("reading"))
        self.reading += 1
        number = self.reading

        def work() -> None:
            try:
                if path.is_file():
                    raise SafetrimError("one file", "one-file")
                tree = scan(path)
                answer: Any = (tree.layout, tree.size, len(tree.files), find_program(tree.root, tree.layout))
            except (SafetrimError, OSError) as exc:
                answer = exc
            self.queue.put(("scanned", number, answer))

        threading.Thread(target=work, daemon=True).start()

    def _scanned(self, number: int, answer: Any) -> None:
        if number != self.reading or self.page != "setup":
            return
        if isinstance(answer, Exception):
            self.v_info.set(self.t("error_" + (getattr(answer, "code", "") or "not-a-folder")))
            self.w_info.configure(fg=WARN)
        else:
            self.layout, size, files, self.program = answer
            self.v_info.set(self.t("found", kind=self.t("kind_" + self.layout), size=human(size), files=f"{files:,}"))
            self.w_info.configure(fg=GOOD)
        self._fill_check()
        self._fill_more()

    # -------------------------------------------------------------- start
    def _ask(self, key: str) -> None:
        messagebox.showinfo("safetrim", self.t(key), parent=self.root)

    def options(self) -> Optional[dict]:
        """Arguments for :func:`trim` as set on the page; ``None`` (after telling why) if something is missing."""
        self._save_commands()
        if not self.layout:
            self._ask("ask_folder")
            return None
        target = Path(self._target)
        out: dict = {"target": target, "output": Path(self.v_output.get().strip() or self._target + "-slim"),
                     "level": self.v_level.get(), "cwd": target.parent, "sources": [],
                     "keep": [k.strip() for k in self.v_keep.get().split(",") if k.strip()],
                     "by_hand": bool(self.program and self.v_by_hand.get())}
        if self.layout not in FROZEN and self.v_source.get().strip():
            out["sources"] = [self.v_source.get().strip()]
        mode = self.v_mode.get()
        if mode == "app":
            try:
                seconds = float(self.v_seconds.get())
            except ValueError:
                seconds = 0
            if not 1 <= seconds <= 86400:
                self._ask("ask_seconds")
                return None
            out["checks"] = [Check([str(self.program)], alive=seconds)]
        elif mode == "file":
            file = Path(self.v_file.get().strip().strip('"'))
            if not file.is_file():
                self._ask("ask_file")
                return None
            out["checks"], out["cwd"] = [Check(["{python}", str(file.resolve())])], file.resolve().parent
        else:
            try:
                out["checks"] = [Check(c) for c in map(split_command, self.commands_text.splitlines()) if c]
            except ValueError:
                self._ask("ask_quotes")
                return None
            if not out["checks"]:
                self._ask("ask_command")
                return None
        return out

    def start(self) -> None:
        if self.working:
            return
        if self.v_target.get().strip().strip('"') != getattr(self, "_target", ""):
            self.set_target(self.v_target.get())  # typed, and not read yet
            return
        opts = self.options()
        if opts is None:
            return
        stash = opts["output"].with_name(opts["output"].name + ".removed")
        if (stash / "safetrim.json").is_file():
            if not messagebox.askokcancel("safetrim", self.t("ask_replace", path=opts["output"]), parent=self.root):
                return
            opts["force"] = True
        self.stop.clear()
        self.done.clear()
        self.working = True
        self.show_work(frozen=self.layout in FROZEN)

        def work() -> None:
            try:
                res = trim(**opts, on_event=lambda name, d: self.queue.put(("event", name, d)), stop=self.stop.is_set,
                           hand_done=self.done.is_set)
                self.queue.put(("finished", res))
            except SafetrimError as exc:
                self.queue.put(("failed", exc.code or "unexpected", exc.detail or ("" if exc.code else str(exc))))
            except Exception:  # noqa: BLE001 - shown to the user instead of a silent dead thread
                self.queue.put(("failed", "unexpected", traceback.format_exc()))

        threading.Thread(target=work).start()

    # -------------------------------------------------------------- at work
    def show_work(self, frozen: bool) -> None:
        page = self._new_page("work")
        foot = tk.Frame(page, background=PAGE)
        foot.pack(side="bottom", fill="x", pady=(self.px(10), 0))
        self.w_stop = self.button(foot, self.t("stop"), self.ask_stop)
        self.w_stop.pack(side="right")
        self.w_status = self.label(page, self.t("copy"), "title")
        self.w_status.pack(fill="x", pady=(self.px(8), 0))
        self.w_sub = self.label(page, "", color=SOFT)
        self.w_sub.pack(fill="x", pady=(self.px(6), 0))
        self.w_done = self.button(page, self.t("hand_done"), self.done.set, "Main.TButton")
        self.w_bar = ttk.Progressbar(page, mode="indeterminate")
        self.w_bar.pack(fill="x", pady=self.px(16))
        self.w_bar.start(12)
        if frozen:
            self.label(page, self.t("on_off"), color=WARN).pack(fill="x", pady=(0, self.px(12)))
        self.w_log = tk.Text(page, font=self.f["body"], relief="flat", bg=CARD, fg=SOFT, highlightthickness=1,
                             highlightbackground=LINE, padx=self.px(12), pady=self.px(10), state="disabled", wrap="word",
                             spacing1=self.px(2), height=6, cursor="arrow")
        self.w_log.tag_configure("good", foreground=GOOD)
        self.w_log.tag_configure("back", foreground=WARN)
        self.w_log.pack(fill="both", expand=True)

    def say(self, text: str, tag: str = "") -> None:
        self.w_log.configure(state="normal")
        self.w_log.insert("end", text + "\n", tag)
        self.w_log.configure(state="disabled")
        self.w_log.see("end")

    def _event(self, name: str, d: dict) -> None:
        if self.page != "work" or self.stop.is_set():
            return
        if "size" in d:
            d = {**d, "size": human(d["size"])}
        if name == "ran":
            self.say(self.t("ran_ok" if d["ok"] else "ran_bad", size=d["size"]), "good" if d["ok"] else "back")
            return
        if name == "by-hand":
            self.w_status.configure(text=self.t("hand", **d))
            self.w_sub.configure(text=self.t("hand_sub"))
            self.w_done.pack(anchor="w", pady=self.px(16), after=self.w_sub)
            self.w_bar.pack_forget()
            return
        if name == "untouched" and self.w_done.winfo_ismapped():
            self.w_done.pack_forget()
            self.w_bar.pack(fill="x", pady=self.px(16), after=self.w_sub)
            self.root.lift()
        self.w_status.configure(text=self.t(name, **d))
        self.w_sub.configure(text=self.t(name + "_sub", **d) if name + "_sub" in TEXT else "")
        if name in ("untouched", "counter", "search"):
            self.say(self.t(name, **d))

    def ask_stop(self) -> None:
        self.stop.set()
        self.w_stop.configure(state="disabled")
        self.w_done.pack_forget()
        self.w_status.configure(text=self.t("stopping"))
        self.w_sub.configure(text="")

    # -------------------------------------------------------------- the end
    def _finished(self, res: Result) -> None:
        self.working = False
        self.data = {**load_manifest(res.output)[1], "notes": res.notes}  # the notes there have lost their codes
        self.show_result()

    def _failed(self, code: str, detail: str) -> None:
        self.working = False
        if code == "stopped":
            self._return_to_setup()
            return
        page = self._new_page("failed")
        foot = tk.Frame(page, background=PAGE)
        foot.pack(side="bottom", fill="x", pady=(self.px(10), 0))
        back = self.button(foot, self.t("back"), self._return_to_setup, "Main.TButton")
        back.pack(side="right")
        back.focus_set()
        self.label(page, self.t("failed"), "title").pack(fill="x", pady=(self.px(8), self.px(6)))
        key = "error_" + code
        self.label(page, self.t(key if key in TEXT else "error_unexpected")).pack(fill="x")
        self.label(page, self.t("nothing_left"), "small", SOFT).pack(fill="x", pady=(self.px(6), self.px(14)))
        if detail.strip():
            box = tk.Text(page, font=self.f["mono"], relief="flat", bg=CARD, fg=INK, highlightthickness=1,
                          highlightbackground=LINE, padx=self.px(12), pady=self.px(10), wrap="word", height=6)
            box.insert("1.0", detail.strip())
            box.bind("<Key>", lambda e: None if e.state & 0x4 or e.keysym in ("Up", "Down", "Prior", "Next") else "break")
            box.pack(fill="both", expand=True)

    def _return_to_setup(self) -> None:
        self.v_info.set("")
        self.show_setup()
        if getattr(self, "_target", ""):
            self.set_target(self._target)

    def show_result(self) -> None:
        d = self.data
        page = self._new_page("result")
        foot = tk.Frame(page, background=PAGE)
        foot.pack(side="bottom", fill="x", pady=(self.px(10), 0))
        gap = (0, self.px(8))
        program = find_program(Path(d["output"]), d["layout"]) if d["layout"] in FROZEN and Path(d["output"]).is_dir() else None
        if program:
            self.button(foot, self.t("run_app"), lambda: self._open(program, run=True), "Main.TButton").pack(side="left", padx=gap)
        self.button(foot, self.t("open_folder"), lambda: self._open(Path(d["output"]))).pack(side="left", padx=gap)
        if d["layout"] == "pyinstaller" and d["removed"]:
            self.button(foot, self.t("copy_spec"), self.copy_spec).pack(side="left", padx=gap)
        self.button(foot, self.t("again"), self._return_to_setup, "Link.TButton").pack(side="right")

        r = self.row(page, 4)
        tk.Label(r, text=human(d["size_before"]), font=self.f["huge"], bg=PAGE, fg="#a1a1aa", padx=0).pack(side="left")
        tk.Label(r, text="→", font=self.f["huge"], bg=PAGE, fg="#a1a1aa").pack(side="left", padx=self.px(8))
        self.w_after = tk.Label(r, text=human(d["size_after"]), font=self.f["huge"], bg=PAGE, fg=INK, padx=0)
        self.w_after.pack(side="left")
        if not d["removed"]:
            self.label(page, self.t("saved_nothing"), "bold").pack(fill="x", pady=(self.px(4), 0))
            if d["level"] != "max":
                self.label(page, self.t("saved_nothing_sub"), color=SOFT).pack(fill="x", pady=(self.px(2), 0))
        else:
            self.w_saved = self.label(page, self._saved_text(), "bold", GOOD)
            self.w_saved.pack(fill="x", pady=(self.px(4), 0))
            self.label(page, self.t("test_it"), color=WARN).pack(fill="x", pady=(self.px(2), 0))
        for n in d["notes"]:
            code = n.code if isinstance(n, Note) else ""
            text = self.t("note_" + code, detail=n.detail) if "note_" + code in TEXT else str(n)
            self.label(page, "· " + (text if len(text) < 300 else text[:300] + "…"), "small", SOFT).pack(fill="x", pady=(self.px(3), 0))
        if d["removed"]:
            self._removed_list(page)

    def _saved_text(self) -> str:
        before, after = self.data["size_before"], self.data["size_after"]
        return self.t("saved", size=human(before - after), percent=f"{100 * (before - after) / max(1, before):.0f}")

    def _removed_list(self, page: "tk.Frame") -> None:
        r = self.row(page, 14)
        self.button(r, self.t("restore"), self.restore_selected).pack(side="right", anchor="s")
        left = tk.Frame(r, background=PAGE)
        left.pack(side="left", fill="x", expand=True)
        self.label(left, self.t("removed"), "bold").pack(fill="x")
        self.v_message.set(self.t("removed_hint"))
        self.label(left, kind="small", color=SOFT, textvariable=self.v_message).pack(fill="x")
        box = tk.Frame(page, background=CARD, highlightbackground=LINE, highlightthickness=1)
        box.pack(fill="both", expand=True, pady=(self.px(6), 0))
        tree = ttk.Treeview(box, columns=("size",), selectmode="extended", height=4)
        bar = ttk.Scrollbar(box, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=bar.set)
        tree.heading("#0", text=self.t("column_name"), anchor="w")
        tree.heading("size", text=self.t("column_size"), anchor="e")
        tree.column("size", width=self.px(90), stretch=False, anchor="e")
        bar.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)
        self.w_tree = tree
        self._fill_removed()

    def _fill_removed(self) -> None:
        tree = self.w_tree
        tree.delete(*tree.get_children())
        self.rows = {}
        groups: Dict[str, List[dict]] = {}
        for u in self.data["removed"]:
            if not u["package"].endswith((".dist-info", ".egg-info")):  # comes and goes with its package
                groups.setdefault(u["package"], []).append(u)
        for name, units in sorted(groups.items(), key=lambda kv: -sum(u["size"] for u in kv[1])):
            most = main_file(units)
            label = (name or most) + (f"  ·  {most}" if most and most != name and name else "")
            row = tree.insert("", "end", text=" " + label, values=(human(sum(u["size"] for u in units)),))
            self.rows[row] = ("package", name)
            if len(units) > 1:
                for u in sorted(units, key=lambda u: -u["size"])[:300]:
                    child = tree.insert(row, "end", text=" " + u["id"], values=(human(u["size"]),))
                    self.rows[child] = ("unit", u["id"])

    def restore_selected(self) -> None:
        picked = [self.rows[i] for i in self.w_tree.selection()]
        if not picked:
            self.v_message.set(self.t("restore_none"))
            return
        packages = [n for kind, n in picked if kind == "package"]
        ids = {n for kind, n in picked if kind == "unit"}
        try:
            done = restore_if(self.data["output"], lambda u: u["id"] in ids, packages)
            fresh = load_manifest(self.data["output"])[1]
        except (SafetrimError, OSError) as exc:
            messagebox.showerror("safetrim", str(exc), parent=self.root)
            return
        self.data = {**fresh, "notes": self.data["notes"]}
        self.w_after.configure(text=human(fresh["size_after"]))
        self.w_saved.configure(text=self._saved_text())
        self._fill_removed()
        self.v_message.set(self.t("restored", files=len(done), size=human(fresh["size_after"])))

    def copy_spec(self) -> None:
        try:
            text = spec_snippet(self.data["output"])
        except (SafetrimError, OSError) as exc:
            messagebox.showerror("safetrim", str(exc), parent=self.root)
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.v_message.set(self.t("spec_copied"))

    def _open(self, path: Path, run: bool = False) -> None:
        try:
            if run:
                subprocess.Popen([str(path)], cwd=str(path.parent))
            elif os.name == "nt":
                os.startfile(str(path))  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])
        except OSError as exc:
            messagebox.showerror("safetrim", str(exc), parent=self.root)

    # -------------------------------------------------------------- plumbing
    def _poll(self) -> None:
        """Take over what the worker threads have put in the queue. Tk may only be used from this thread."""
        try:
            while True:
                kind, *args = self.queue.get_nowait()
                {"scanned": self._scanned, "event": self._event, "finished": self._finished, "failed": self._failed}[kind](*args)
        except queue.Empty:
            pass
        if self.closing and not self.working:
            self.root.destroy()
            return
        self.root.after(60, self._poll)

    def close(self) -> None:
        if not self.working:
            self.root.destroy()
        elif messagebox.askokcancel("safetrim", self.t("ask_quit"), parent=self.root):
            self.closing = True  # the window goes once the copy is cleaned up
            if self.page == "work":
                self.ask_stop()


def main() -> int:
    if tk is None:
        print("safetrim: the window needs tkinter (Debian, Ubuntu: sudo apt install python3-tk)", file=sys.stderr)
        return 1
    if os.name == "nt":
        import ctypes

        try:  # sharp text on scaled displays
            ctypes.WinDLL("shcore").SetProcessDpiAwareness(1)
        except (OSError, AttributeError):
            pass
    try:
        root = tk.Tk(className="safetrim")
    except tk.TclError as exc:
        print(f"safetrim: could not open a window: {exc}", file=sys.stderr)
        return 1
    Window(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
