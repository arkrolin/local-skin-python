"""Desktop skin manager. All game reads and installation work run off the Tk thread."""

import logging
import queue
import threading
import tkinter as tk
from collections import Counter
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import VERSION
from .generator import apply_selection, generate
from .grid import FACE, GREEN, INK, MUTED, PAPER, Grid, rounded
from .library import KINDS, Preferences, find_game, scan
from .previews import Previews

NAV = "#182F2A"
SECTIONS = {
    "all": "全部皮肤",
    "selected": "已勾选",
    "installed": "当前加载",
    "new": "版本新增",
    **KINDS,
}
ALL_GROUPS = "全部角色与物品"


def button(parent, text, command, *, color=INK, bg="#E7ECE6", primary=False):
    bg, color = (GREEN, "white") if primary else (bg, color)
    widget = tk.Button(
        parent,
        text=text,
        command=command,
        font=(FACE, -14, "bold" if primary else "normal"),
        relief="flat",
        borderwidth=0,
        highlightthickness=0,
        cursor="hand2",
        bg=bg,
        fg=color,
        activebackground="#10563F" if primary else "#D3E3DA",
        activeforeground=color,
        disabledforeground="#97A79F",
        padx=15,
        pady=7,
    )
    widget.bind("<Enter>", lambda e: widget.configure(bg="#10563F" if primary else "#D9E8DF"))
    widget.bind("<Leave>", lambda e: widget.configure(bg=bg))
    return widget


class Progress(logging.Handler):
    def __init__(self, events):
        super().__init__(logging.INFO)
        self.events = events

    def emit(self, record):
        self.events.put(("log", record.getMessage()))


class Manager:
    def __init__(self, root, prefs):
        self.root, self.prefs = root, prefs
        self.game = self.library = self.icons = None
        self.busy = False
        self.current = "all"
        self.visible = []
        self.events = queue.Queue()
        self.query = tk.StringVar(root)
        self.group = tk.StringVar(root, ALL_GROUPS)
        self.note = tk.StringVar(root, "请先选择包含 data 文件夹的游戏根目录")
        self.pending_save = None
        self.nav = {}
        self.actions = []
        root.title("饥荒联机版 · 本地皮肤管理器")
        root.configure(bg=PAPER)
        w = min(1310, root.winfo_screenwidth() - 64)
        h = min(850, root.winfo_screenheight() - 94)
        root.geometry(f"{w}x{h}")
        root.minsize(940, 600)
        root.option_add("*TCombobox*Listbox.font", (FACE, -14))
        self.sidebar()
        self.page()
        self.query.trace_add("write", lambda *_: self.filter())
        root.bind("<Control-f>", lambda e: self.search.focus_set())
        root.bind("<Control-r>", lambda e: self.refresh())
        root.bind("<Escape>", lambda e: self.query.set(""))
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.controls()

    def sidebar(self):
        side = tk.Frame(self.root, bg=NAV, width=193)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        head = tk.Canvas(side, bg=NAV, height=79, highlightthickness=0)
        head.pack(fill="x")
        rounded(head, 18, 22, 36, 36, 9, "#D7EAB2")
        for dy in (0, 6, 12):
            head.create_polygon(
                24, 35 + dy, 36, 29 + dy, 48, 35 + dy, 36, 41 + dy, fill=NAV, outline="#D7EAB2"
            )
        head.create_text(65, 30, text="皮肤管理器", anchor="w", font=(FACE, -18, "bold"), fill="white")
        head.create_text(
            66, 51, text=f"DST    /    v{VERSION}", anchor="w", font=("Segoe UI", -12), fill="#ABC7B9"
        )
        tools = tk.Frame(side, bg=NAV)
        tools.pack(side="bottom", fill="x", padx=14, pady=(2, 16))
        for title, action in (("导入名单", self.import_list), ("导出名单", self.export_list)):
            b = tk.Button(
                tools,
                text=title,
                command=action,
                font=(FACE, -13),
                bg="#29453D",
                activebackground="#35584E",
                fg="#E0EEE4",
                activeforeground="white",
                relief="flat",
                borderwidth=0,
                padx=8,
                pady=7,
                cursor="hand2",
            )
            b.pack(side="left", expand=True, fill="x", padx=2)
            self.actions.append(b)
        for key, name in SECTIONS.items():
            if key in ("all", "base"):
                tk.Label(
                    side,
                    text="我的皮肤库" if key == "all" else "按类型浏览",
                    font=(FACE, -12),
                    fg="#91B0A2",
                    bg=NAV,
                    anchor="w",
                ).pack(fill="x", padx=24, pady=(13, 6))
            row = tk.Frame(side, bg=NAV, cursor="hand2", height=39)
            row.pack(fill="x", padx=12, pady=1)
            row.pack_propagate(False)
            bar = tk.Frame(row, bg=NAV, width=3)
            bar.pack(side="left", fill="y")
            title = tk.Label(row, text=name, font=(FACE, -14), fg="white", bg=NAV)
            title.pack(side="left", padx=12)
            count = tk.Label(row, text="–", font=("Segoe UI", -13), fg="#A3BCAF", bg=NAV)
            count.pack(side="right", padx=12)
            self.nav[key] = (row, bar, title, count)
            for item in self.nav[key]:
                item.bind("<Button-1>", lambda e, k=key: self.category(k))

    def page(self):
        main = tk.Frame(self.root, bg=PAPER)
        main.pack(side="left", fill="both", expand=True)
        footer = tk.Frame(main, bg="white", height=86)
        footer.pack(side="bottom", fill="x")
        footer.pack_propagate(False)
        tk.Frame(footer, bg="#DDE4DC", height=1).pack(fill="x")
        self.apply_btn = button(footer, "应用选择", lambda: self.commit(False), primary=True)
        self.apply_btn.configure(padx=28, pady=11)
        self.apply_btn.pack(side="right", padx=(10, 25))
        self.revert = button(footer, "恢复当前", self.restore, bg="white", color=GREEN)
        self.revert.pack(side="right")
        self.summary = tk.Label(footer, font=(FACE, -16, "bold"), fg=INK, bg="white", anchor="w")
        self.summary.pack(fill="x", padx=(26, 0), pady=(15, 2))
        self.hint = tk.Label(
            footer, font=(FACE, -12), fg=MUTED, bg="white", anchor="w", textvariable=self.note
        )
        self.hint.pack(fill="x", padx=(26, 0))

        body = tk.Frame(main, bg=PAPER)
        body.pack(fill="both", expand=True, padx=(25, 15), pady=(18, 0))
        location = tk.Frame(body, bg=PAPER)
        location.pack(fill="x", padx=(0, 10))
        self.browse = button(location, "更换目录", self.choose, bg=PAPER, color=GREEN)
        self.browse.pack(side="right")
        self.location = tk.Label(
            location, bg=PAPER, fg=MUTED, anchor="w", font=(FACE, -13), text="尚未选择游戏目录"
        )
        self.location.pack(side="left", fill="x", expand=True)

        top = tk.Frame(body, bg=PAPER)
        top.pack(fill="x", padx=(0, 10), pady=(9, 16))
        self.heading = tk.Label(top, text="全部皮肤", font=(FACE, -26, "bold"), bg=PAPER, fg=INK)
        self.heading.pack(side="left")
        self.version = tk.Label(top, font=(FACE, -12), fg=MUTED, bg=PAPER)
        self.version.pack(side="left", padx=12)
        self.update = button(top, "更新模组", lambda: self.commit(True), bg="#DAE9DD", color=GREEN)
        self.update.pack(side="right")
        self.refresh_btn = button(top, "刷新皮肤库", self.refresh, bg=PAPER, color=GREEN)
        self.refresh_btn.pack(side="right", padx=(0, 6))
        self.actions.append(self.refresh_btn)

        filters = tk.Frame(body, bg=PAPER)
        filters.pack(fill="x", padx=(0, 10))
        self.clear = button(filters, "清空勾选", self.clear_all, bg=PAPER, color="#A4513D")
        self.clear.pack(side="right")
        for text, yes in (("取消结果", False), ("全选结果", True)):
            b = button(filters, text, lambda flag=yes: self.batch(flag))
            b.configure(padx=11)
            b.pack(side="right", padx=(5, 0))
            self.actions.append(b)
        self.combo = ttk.Combobox(
            filters, textvariable=self.group, state="readonly", width=16, font=(FACE, -14)
        )
        self.combo.pack(side="right", fill="y", padx=(10, 6))
        self.combo.bind("<<ComboboxSelected>>", lambda e: self.filter())
        box = tk.Frame(filters, bg="white", highlightthickness=1, highlightbackground="#D2DDD6")
        box.pack(fill="both", expand=True)
        magnifier = tk.Canvas(box, width=32, height=28, bg="white", highlightthickness=0)
        magnifier.pack(side="left", padx=(6, 0))
        magnifier.create_oval(6, 5, 19, 18, outline=MUTED, width=2)
        magnifier.create_line(18, 17, 24, 23, fill=MUTED, width=2)
        tk.Button(
            box,
            text="×",
            font=(FACE, -18),
            fg=MUTED,
            bg="white",
            relief="flat",
            borderwidth=0,
            cursor="hand2",
            command=lambda: self.query.set(""),
        ).pack(side="right")
        self.search = tk.Entry(
            box,
            textvariable=self.query,
            fg=INK,
            insertbackground=INK,
            font=(FACE, -15),
            bg="white",
            relief="flat",
            width=12,
        )
        self.search.pack(fill="both", expand=True, pady=4)
        self.placeholder = tk.Label(
            self.search,
            text="搜索中文名、角色或皮肤 ID    Ctrl+F",
            fg="#849089",
            font=(FACE, -13),
            bg="white",
            anchor="w",
            cursor="xterm",
        )
        self.placeholder.bind("<Button-1>", lambda e: self.search.focus_set())
        self.search.bind("<FocusIn>", lambda e: self.placeholder.place_forget())
        self.search.bind("<FocusOut>", lambda e: self.placeholder_state())
        self.placeholder_state()
        info = tk.Frame(body, bg=PAPER)
        info.pack(fill="x", pady=(12, 8))
        self.matches = tk.Label(info, bg=PAPER, fg=MUTED, font=(FACE, -13), anchor="w")
        self.matches.pack(side="left")
        self.detail = tk.Label(info, bg=PAPER, fg=MUTED, font=(FACE, -12), anchor="e")
        self.detail.pack(side="right", padx=10, fill="x", expand=True)
        self.progress = ttk.Progressbar(body, mode="indeterminate")
        self.grid = Grid(body, self.toggle, self.describe)
        self.grid.pack(fill="both", expand=True)

    def placeholder_state(self):
        if not self.query.get() and self.root.focus_get() != self.search:
            self.placeholder.place(x=0, y=0, relwidth=1, relheight=1)
        else:
            self.placeholder.place_forget()

    def describe(self, key):
        if key and self.library and key in self.library.entries:
            e = self.library.entries[key]
            self.detail.configure(text=f"{e.name}   /   {e.group}   /   {key}")
        else:
            self.detail.configure(text="点击卡片勾选    ·    方向键浏览    ·    空格切换")

    def controls(self):
        lib = self.library
        ready = lib is not None and not self.busy
        active = ready and bool(lib.selected)
        for widget in self.actions:
            widget.configure(state="normal" if ready else "disabled")
        self.browse.configure(state="disabled" if self.busy else "normal")
        self.clear.configure(state="normal" if active else "disabled")
        self.revert.configure(state="normal" if ready and lib.installed_mod else "disabled")
        self.apply_btn.configure(
            state=(
                "normal"
                if active and lib.installed_mod and lib.selected != lib.installed
                else "disabled"
            )
        )
        self.update.configure(
            text="更新模组" if lib and lib.installed_mod else "安装模组",
            state="normal" if active else "disabled",
        )
        self.combo.configure(state="readonly" if ready else "disabled")
        self.search.configure(state="normal" if ready else "disabled")
        if not lib:
            self.summary.configure(text="本地皮肤库")
            return
        counts = Counter(e.kind for e in lib.entries.values())
        counts.update(
            {
                "all": len(lib.entries),
                "selected": len(lib.selected),
                "installed": len(lib.installed & lib.entries.keys()),
                "new": len(lib.added),
            }
        )
        for key, (row, bar, label, count) in self.nav.items():
            active_row = key == self.current
            color = "#305548" if active_row else NAV
            row.configure(bg=color)
            bar.configure(bg="#CCEB9C" if active_row else color)
            label.configure(bg=color, fg="white" if active_row else "#D8E6DD")
            count.configure(
                bg=color, text=f"{counts[key]:,}", fg="#CCEB9C" if active_row else "#9FBDB0"
            )
        self.summary.configure(
            text=f"已勾选  {len(lib.selected):,}  款     ·     加载  {len(lib.resources(lib.selected)):,}  组动画"
        )

    def category(self, key):
        if self.busy or not self.library:
            return
        self.current = key
        self.group.set(ALL_GROUPS)
        self.filter(rebuild_groups=True)

    def filter(self, reset=True, rebuild_groups=False):
        self.placeholder_state()
        if not self.library:
            return
        lib = self.library
        if rebuild_groups:
            groups = sorted({lib.entries[k].group for k in lib.match("", self.current)})
            self.combo.configure(values=[ALL_GROUPS] + groups)
            if self.group.get() not in groups:
                self.group.set(ALL_GROUPS)
        group = self.group.get()
        self.visible = lib.match(self.query.get(), self.current, "" if group == ALL_GROUPS else group)
        self.heading.configure(text=SECTIONS[self.current])
        self.matches.configure(
            text=f"共 {len(self.visible):,} 款    ·    结果中已勾选 {len(lib.selected.intersection(self.visible)):,} 款"
        )
        self.describe("")
        self.grid.show(lib, self.icons, self.visible, reset)
        self.controls()

    def change(self):
        lib = self.library
        plus, minus = len(lib.selected - lib.installed), len(lib.installed - lib.selected)
        self.note.set(
            f"待应用    新增 {plus:,} 款，停用 {minus:,} 款。磁盘资源保持不变。"
            if lib.installed_mod
            else "首次安装会复制完整资源，游戏只加载勾选项。"
        )
        if not lib.selected:
            self.note.set("请勾选要加载的皮肤。尚未修改模组。")
        self.filter(reset=False)
        if self.pending_save:
            self.root.after_cancel(self.pending_save)
        self.pending_save = self.root.after(350, self.save)

    def toggle(self, key):
        if self.busy:
            return
        self.library.selected.symmetric_difference_update({key})
        self.change()

    def batch(self, enable):
        if enable:
            self.library.selected.update(self.visible)
        else:
            self.library.selected.difference_update(self.visible)
        self.change()

    def clear_all(self):
        self.library.selected.clear()
        if self.current == "selected":
            self.category("all")
        self.change()

    def restore(self):
        self.library.selected = self.library.installed & self.library.entries.keys()
        self.change()

    def save(self):
        if self.pending_save:
            self.root.after_cancel(self.pending_save)
            self.pending_save = None
        if self.library is not None:
            try:
                self.prefs.save(self.game, self.library)
            except OSError as exc:
                self.note.set(f"勾选记录保存失败  {exc}")
                logging.exception("保存勾选记录失败")

    def import_list(self):
        name = filedialog.askopenfilename(
            parent=self.root, title="导入皮肤名单", filetypes=[("文本名单", "*.txt"), ("所有文件", "*")]
        )
        if not name:
            return
        try:
            items, missing = self.library.import_ids(Path(name))
            if not items:
                raise ValueError("没有匹配项。每行可填写一个中文名或 ID。")
            if messagebox.askyesno(
                "导入名单",
                f"匹配到 {len(items)} 款，未匹配 {len(missing)} 项。\n用此名单替换当前勾选？",
                parent=self.root,
            ):
                self.library.selected = items
                self.query.set("")
                self.category("selected")
                self.change()
        except (OSError, ValueError) as exc:
            messagebox.showerror("未能导入名单", str(exc), parent=self.root)

    def export_list(self):
        if not self.library.selected:
            self.note.set("勾选皮肤后才能导出名单。")
            return
        name = filedialog.asksaveasfilename(
            parent=self.root, title="导出勾选名单", initialfile="skins.txt", defaultextension=".txt"
        )
        if name:
            try:
                self.library.export_ids(Path(name))
                self.note.set(f"名单已保存到 {name}")
            except OSError as exc:
                messagebox.showerror("未能保存名单", str(exc), parent=self.root)

    def choose(self):
        folder = filedialog.askdirectory(
            parent=self.root,
            title="选择包含 data 的饥荒联机版根目录",
            initialdir=str(self.game or Path.home()),
            mustexist=True,
        )
        if folder:
            self.load(Path(folder))

    def refresh(self):
        if not self.busy and self.game:
            self.load(self.game)

    def load(self, game):
        if self.busy:
            return
        self.save()
        game = Path(game).resolve()
        profile = self.prefs.profile(game)
        if self.game == game and self.library:
            profile = self.library.snapshot()

        def work():
            return scan(game, profile), Previews(game)

        def done(result):
            changed = self.game != game
            self.game = game
            self.library, self.icons = result
            lib = self.library
            self.location.configure(text=str(game))
            self.version.configure(text=f"游戏版本  {lib.version or '未知'}")
            if changed:
                self.current = "all"
                self.query.set("")
            self.filter(rebuild_groups=True)
            self.save()
            self.note.set(
                f"皮肤库已刷新    新增 {len(lib.added)} 款，移除 {len(lib.removed)} 款。已有勾选按 ID 保留。"
            )
            if not lib.installed_mod:
                self.note.set("勾选所需皮肤后点击「安装模组」。首次安装会复制全部资源。")
            elif lib.installed_version and lib.version != lib.installed_version:
                self.note.set(
                    f"检测到游戏更新  {lib.installed_version} → {lib.version}，请点击「更新模组」。"
                )
            elif lib.selected != lib.installed:
                self.note.set(
                    f"已恢复勾选。模组当前加载 {len(lib.installed):,} 款，点击「应用选择」后生效。"
                )
            elif len(lib.selected) == len(lib.entries) and len(lib.selected) > 100:
                self.note.set("当前为全量加载。建议清空勾选，再选常用皮肤并应用。")

        self.run("正在读取本地皮肤库…", work, done)

    def commit(self, update):
        if self.busy or not self.library or not self.library.selected:
            return
        game, lib = self.game, self.library
        ids = set(lib.selected)
        action = ("更新模组" if lib.installed_mod else "安装模组") if update else "应用选择"
        changes = f"本次加载 {len(ids):,} 款，涉及 {len(lib.resources(ids)):,} 组动画。"
        if update:
            details = "按当前游戏文件重新安装全部资源，并备份已有模组。"
        else:
            details = f"新增 {len(ids-lib.installed)} 款，停用 {len(lib.installed-ids)} 款。\n只更改加载清单，保留全部资源文件。"
        if len(ids) == len(lib.entries) and len(ids) > 100:
            details += "\n当前为全量加载，可能再次出现内存不足。"
        if not messagebox.askyesno(
            action, f"{changes}\n{details}\n\n请先退出游戏。确认继续？", parent=self.root
        ):
            return
        self.save()
        profile = lib.snapshot()

        def work():
            if update:
                refreshed = scan(game, profile)
                icons = Previews(game)
                return generate(game, selected_ids=ids), refreshed, icons
            return apply_selection(game, ids), lib, self.icons

        def done(value):
            result, self.library, self.icons = value
            self.library.installed = ids
            self.library.installed_mod = True
            if update:
                self.library.installed_version = self.library.version
                self.version.configure(text=f"游戏版本  {self.library.version or '未知'}")
                self.save()
            self.filter(rebuild_groups=True)
            self.note.set(
                f"{action}成功    下次启动游戏加载 {result.prefabs} 款角色及物品、{result.clothing} 款服装。"
            )

        self.run(action + "…", work, done)

    def run(self, title, task, done):
        self.busy = True
        self.controls()
        self.note.set(title)
        self.progress.pack(fill="x", before=self.grid, pady=(0, 5))
        self.progress.start(15)

        def worker():
            handler = Progress(self.events)
            log = logging.getLogger("skins_generator")
            log.addHandler(handler)
            try:
                value = task()
            except Exception as exc:
                logging.exception("操作失败")
                self.events.put(("error", str(exc)))
            else:
                self.events.put(("done", value))
            finally:
                log.removeHandler(handler)

        threading.Thread(target=worker, daemon=False).start()
        self.root.after(35, self.poll, done)

    def poll(self, done):
        while not self.events.empty():
            kind, data = self.events.get_nowait()
            if kind == "log":
                self.note.set(data)
                continue
            self.progress.stop()
            self.progress.pack_forget()
            self.busy = False
            self.controls()
            if kind == "done":
                done(data)
            else:
                self.note.set("操作失败，请检查游戏目录与资源文件。")
                messagebox.showerror("操作失败", data, parent=self.root)
            return
        self.root.after(35, self.poll, done)

    def close(self):
        if self.busy:
            self.note.set("正在处理文件，请等待操作完成后再关闭。")
            return
        self.save()
        self.root.destroy()


def launch(game=None):
    root = tk.Tk()
    prefs = Preferences()
    app = Manager(root, prefs)
    folder = game or prefs.last_game or find_game()
    if folder and (folder / "data").is_dir():
        app.load(folder)
    else:
        root.after(150, app.choose)
    root.mainloop()
    return 0
