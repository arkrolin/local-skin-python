"""A virtualized, keyboard-accessible grid. Only draw the visible rows."""

import tkinter as tk
from tkinter import font, ttk
from functools import lru_cache
from math import ceil

from PIL import ImageTk

from .library import KINDS

PAPER = "#F6F6F1"
INK = "#1B322C"
MUTED = "#64756E"
GREEN = "#176D53"
FACE = "Microsoft YaHei UI"


def rounded(canvas, x, y, w, h, r, fill, outline="", width=1):
    points = (
        x + r,
        y,
        x + w - r,
        y,
        x + w,
        y,
        x + w,
        y + r,
        x + w,
        y + h - r,
        x + w,
        y + h,
        x + w - r,
        y + h,
        x + r,
        y + h,
        x,
        y + h,
        x,
        y + h - r,
        x,
        y + r,
        x,
        y,
    )
    return canvas.create_polygon(
        points, smooth=True, splinesteps=14, fill=fill, outline=outline, width=width
    )


def symbol(canvas, x, y, kind, color):
    """Small category line icons used when the game supplies no preview."""
    shapes = {
        "body": [
            -7,
            -13,
            -16,
            -7,
            -11,
            1,
            -8,
            -1,
            -8,
            13,
            8,
            13,
            8,
            -1,
            11,
            1,
            16,
            -7,
            7,
            -13,
            4,
            -9,
            -4,
            -9,
        ],
        "legs": [-10, -14, 10, -14, 12, 14, 3, 14, 0, -1, -3, 14, -12, 14],
        "feet": [-12, -12, 0, -12, 1, 0, 13, 5, 15, 11, -12, 11],
        "hand": [-9, 12, -9, 2, -15, -6, -12, -9, -6, -5, -6, -12, 0, -15, 8, -12, 10, -4, 8, 5, 8, 12],
        "base": [-12, 12, -9, 4, -4, 1, -7, -4, -6, -11, 0, -14, 6, -11, 7, -4, 4, 1, 9, 4, 12, 12],
        "item": [0, -15, 14, -7, 14, 8, 0, 16, -14, 8, -14, -7],
    }
    pts = shapes[kind]
    canvas.create_polygon(
        [v + (y if i % 2 else x) for i, v in enumerate(pts)],
        fill="",
        outline=color,
        width=2,
        joinstyle="round",
    )
    if kind == "item":
        canvas.create_line(x - 14, y - 7, x, y, x + 14, y - 7, fill=color, width=2)
        canvas.create_line(x, y, x, y + 15, fill=color, width=2)
    elif kind in ("legs", "feet", "hand"):
        dy = {"legs": -9, "feet": 7, "hand": 6}[kind]
        canvas.create_line(x - 8, y + dy, x + 8, y + dy, fill=color, width=2)


class Grid(tk.Frame):
    row = 118

    def __init__(self, parent, toggle, describe):
        super().__init__(parent, bg=PAPER)
        self.canvas = c = tk.Canvas(self, bg=PAPER, highlightthickness=0, takefocus=True)
        bar = ttk.Scrollbar(self, command=self.scroll)
        c.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        c.pack(fill="both", expand=True)
        self.keys = []
        self.lib = self.icons = None
        self.toggle, self.describe = toggle, describe
        self.cols, self.col_width = 1, 240
        self.hover, self.cursor = -1, 0
        self.scheduled = False
        self.photo = lru_cache(maxsize=96)(self._photo)
        self.title = font.Font(family=FACE, size=-16, weight="bold")
        self.detail = font.Font(family=FACE, size=-12)
        self.code = font.Font(family="Segoe UI", size=-12)
        c.bind("<Configure>", self.layout)
        c.bind("<MouseWheel>", self.wheel)
        c.bind("<Button-4>", lambda e: self.scroll("scroll", -1, "units"))
        c.bind("<Button-5>", lambda e: self.scroll("scroll", 1, "units"))
        c.bind("<Button-1>", self.click)
        c.bind("<Motion>", self.motion)
        c.bind("<Leave>", lambda e: self.motion(None))
        c.bind("<Key>", self.key)
        for event in ("<FocusIn>", "<FocusOut>"):
            c.bind(event, lambda e: self.schedule())

    def _photo(self, key):
        if self.icons is not None:
            image = self.icons.get(key, self.lib.entries[key].kind)
            if image is not None:
                return ImageTk.PhotoImage(image, master=self.canvas)
        return None

    def show(self, lib, icons, keys, reset):
        if self.icons is not icons:
            self.photo.cache_clear()
        self.lib, self.icons, self.keys = lib, icons, keys
        self.cursor = 0 if reset else max(0, min(self.cursor, len(keys) - 1))
        self.hover = -1
        self.layout()
        if reset:
            self.canvas.yview_moveto(0)

    def layout(self, event=None):
        w = self.canvas.winfo_width()
        self.cols = max(1, w // 253)
        self.col_width = w / self.cols
        self.canvas.configure(
            scrollregion=(0, 0, w, ceil(len(self.keys) / self.cols) * self.row), yscrollincrement=1
        )
        self.schedule()

    def schedule(self):
        if not self.scheduled:
            self.scheduled = True
            self.after_idle(self.draw)

    def scroll(self, *args):
        self.canvas.yview(*args)
        self.hover = -1
        self.schedule()

    def wheel(self, event):
        self.scroll("scroll", -int(event.delta / 120 * self.row), "units")

    def index(self, event):
        x, y = event.x, self.canvas.canvasy(event.y)
        if x < 0 or y < 0 or x % self.col_width >= self.col_width - 10 or y % self.row >= self.row - 10:
            return -1
        idx = int(y // self.row * self.cols + x // self.col_width)
        return idx if idx < len(self.keys) else -1

    def motion(self, event):
        idx = self.index(event) if event else -1
        if self.hover != idx or not event:
            self.hover = idx
            self.canvas.configure(cursor="hand2" if idx >= 0 else "")
            self.describe(self.keys[idx] if idx >= 0 else "")
            self.schedule()

    def click(self, event):
        idx = self.index(event)
        if idx >= 0:
            self.canvas.focus_set()
            self.cursor = idx
            self.toggle(self.keys[idx])

    def key(self, event):
        if not self.keys:
            return
        if event.keysym in ("space", "Return"):
            self.toggle(self.keys[self.cursor])
            return "break"
        offsets = {
            "Up": -self.cols,
            "Down": self.cols,
            "Left": -1,
            "Right": 1,
            "Home": -len(self.keys),
            "End": len(self.keys),
        }
        if event.keysym not in offsets:
            return
        self.cursor = max(0, min(len(self.keys) - 1, self.cursor + offsets[event.keysym]))
        top = self.cursor // self.cols * self.row
        current = self.canvas.canvasy(0)
        delta = top - current
        if delta < 0 or delta + self.row > self.canvas.winfo_height():
            self.scroll(
                "scroll",
                int(delta if delta < 0 else delta + self.row - self.canvas.winfo_height()),
                "units",
            )
        self.describe(self.keys[self.cursor])
        self.schedule()
        return "break"

    @staticmethod
    def fit(text, face, width):
        if face.measure(text) <= width:
            return text
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if face.measure(text[:mid] + "…") <= width:
                lo = mid
            else:
                hi = mid - 1
        return text[:lo] + "…"

    def draw(self):
        self.scheduled = False
        c = self.canvas
        c.delete("all")
        if not self.keys:
            message = "没有符合条件的皮肤" if self.lib else "选择游戏目录，读取本地皮肤库"
            c.create_text(
                c.winfo_width() / 2, c.winfo_height() / 2, text=message, fill=MUTED, font=(FACE, -16)
            )
            return
        first = max(0, int(c.canvasy(0) // self.row)) * self.cols
        end = first + (ceil(c.winfo_height() / self.row) + 1) * self.cols
        w = self.col_width - 12
        for idx in range(first, min(end, len(self.keys))):
            key = self.keys[idx]
            entry = self.lib.entries[key]
            selected = key in self.lib.selected
            hot = idx == self.hover or (idx == self.cursor and c.focus_get() == c)
            x = int(idx % self.cols * self.col_width) + 2
            y = int(idx // self.cols * self.row) + 2
            rounded(
                c,
                x,
                y,
                w,
                105,
                11,
                "#F1FBF5" if selected else "#FFFFFF",
                GREEN if hot else "#65A88D" if selected else "#DFE4DD",
                2 if hot else 1,
            )
            bg, fg = {
                "base": ("#EFE9D9", "#987446"),
                "item": ("#E7F0E8", "#4B8268"),
                "hand": ("#F3E4D9", "#A16440"),
                "legs": ("#E0EBF2", "#537993"),
                "feet": ("#EEE6D9", "#936835"),
            }.get(entry.kind, ("#EBE6F4", "#826BA4"))
            rounded(c, x + 9, y + 9, 77, 87, 8, bg)
            photo = self.photo(key)
            if photo is not None:
                c.create_image(x + 48, y + 53, image=photo)
            else:
                symbol(c, x + 48, y + 52, entry.kind, fg)
            tx, right = x + 97, x + w - 10

            def label(dy, text, face, color, space):
                c.create_text(
                    tx, y + dy, text=self.fit(text, face, space), anchor="w", font=face, fill=color
                )

            label(24, entry.name, self.title, INK, right - tx - 25)
            group = entry.group
            if entry.rarity:
                group += "  ·  " + entry.rarity
            label(51, group, self.detail, GREEN if selected else MUTED, right - tx)
            label(79, entry.id, self.code, "#70807B", right - tx)
            cx, cy = right - 10, y + 23
            rounded(
                c,
                cx - 9,
                cy - 9,
                18,
                18,
                5,
                GREEN if selected else "#FFFFFF",
                GREEN if selected else "#AABAB1",
                1,
            )
            if selected:
                c.create_line(
                    cx - 5,
                    cy,
                    cx - 1,
                    cy + 4,
                    cx + 5,
                    cy - 4,
                    width=2,
                    fill="white",
                    capstyle="round",
                    joinstyle="round",
                )
            if key in self.lib.added:
                rounded(c, x + 6, y + 5, 32, 18, 5, "#E0AA4E")
                c.create_text(x + 22, y + 14, text="新增", font=(FACE, -10, "bold"), fill="#473013")
