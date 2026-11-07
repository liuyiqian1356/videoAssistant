"""Shared look for the shell: dark sidebar, light content area, white cards.
Uses the 'clam' ttk theme on every platform -- the native macOS 'aqua'
theme ignores background/colour options, so the same styling wouldn't
apply there."""
import sys
import tkinter as tk
from tkinter import ttk

SIDEBAR = "#1b2338"
SIDEBAR_HOVER = "#27324d"
SIDEBAR_ACTIVE = "#334267"
SIDEBAR_TEXT = "#c9d1e6"
SIDEBAR_MUTED = "#7f8aa8"

BG = "#f3f5fa"
CARD = "#ffffff"
FIELD = "#f0f2f8"
BORDER = "#dfe3ee"
TEXT = "#1f2937"
MUTED = "#6b7280"
ACCENT = "#3b6cf6"
ACCENT_HOVER = "#2f58d0"

if sys.platform == "win32":
    FONT_FAMILY = "Microsoft YaHei UI"
elif sys.platform == "darwin":
    FONT_FAMILY = "PingFang SC"
else:
    FONT_FAMILY = "Noto Sans CJK SC"

FONT = (FONT_FAMILY, 10)
FONT_SMALL = (FONT_FAMILY, 9)
FONT_BOLD = (FONT_FAMILY, 10, "bold")
FONT_TITLE = (FONT_FAMILY, 20, "bold")
FONT_SECTION = (FONT_FAMILY, 12, "bold")


def apply(root):
    root.configure(bg=BG)
    s = ttk.Style(root)
    s.theme_use("clam")

    s.configure(".", background=BG, foreground=TEXT, font=FONT, bordercolor=BORDER, focuscolor=BG)
    s.configure("TFrame", background=BG)
    s.configure("Card.TFrame", background=CARD, bordercolor=BORDER, relief="solid", borderwidth=1)
    s.configure("TLabel", background=BG, foreground=TEXT)
    s.configure("Card.TLabel", background=CARD)
    s.configure("Muted.TLabel", background=CARD, foreground=MUTED, font=FONT_SMALL)
    s.configure("Title.TLabel", font=FONT_TITLE)
    s.configure("Section.TLabel", background=CARD, font=FONT_SECTION)

    s.configure("TEntry", fieldbackground=FIELD, bordercolor=BORDER, lightcolor=FIELD, darkcolor=FIELD, padding=6)
    s.configure("TCombobox", fieldbackground=FIELD, background=FIELD, bordercolor=BORDER, padding=5)
    s.map("TCombobox", fieldbackground=[("readonly", FIELD)])
    s.configure("TSpinbox", fieldbackground=FIELD, bordercolor=BORDER, padding=4)

    selection_bg = "#dce6fa"
    for control in ("TEntry", "TCombobox", "TSpinbox"):
        s.configure(control, foreground=TEXT, selectforeground=TEXT,
                    selectbackground=selection_bg, insertcolor=TEXT)
        s.map(
            control,
            foreground=[("disabled", MUTED), ("!disabled", TEXT)],
            fieldbackground=[("disabled", BG), ("!disabled", FIELD)],
            selectforeground=[("disabled", MUTED), ("!disabled", TEXT)],
            selectbackground=[("disabled", FIELD), ("!disabled", selection_bg)],
        )
    for option, value in (
        ("background", CARD), ("foreground", TEXT),
        ("selectBackground", selection_bg), ("selectForeground", TEXT),
    ):
        root.option_add(f"*TCombobox*Listbox.{option}", value)

    s.configure("TButton", background=CARD, bordercolor=BORDER, padding=(12, 6))
    s.map("TButton", background=[("active", FIELD), ("disabled", BG)])
    s.configure("Accent.TButton", background=ACCENT, foreground="#ffffff", bordercolor=ACCENT, padding=(18, 7))
    s.map("Accent.TButton", background=[("active", ACCENT_HOVER), ("disabled", "#a9bcf5")])

    s.configure("TCheckbutton", background=BG)
    s.configure("Card.TCheckbutton", background=CARD)
    s.map("Card.TCheckbutton", background=[("active", CARD)])
    unchecked = tk.PhotoImage(master=root, width=21, height=16)
    unchecked.put(MUTED, to=(0, 0, 16, 16))
    unchecked.put(CARD, to=(1, 1, 15, 15))
    checked = tk.PhotoImage(master=root, width=21, height=16)
    green = "#16834b"
    checked.put(green, to=(0, 0, 16, 16))
    tick = (
        "........##",
        ".......###",
        "......###.",
        "##...###..",
        "###.###...",
        ".#####....",
        "..###.....",
        "...#......",
    )
    for y, row in enumerate(tick, start=4):
        checked.put("{" + " ".join(CARD if pixel == "#" else green for pixel in row) + "}", to=(3, y))
    root._card_checkbox_images = (unchecked, checked)
    s.element_create("Card.Checkbutton.indicator", "image", unchecked,
                     ("selected", checked), sticky="w")
    s.layout("Card.TCheckbutton", [
        ("Checkbutton.padding", {"sticky": "nswe", "children": [
            ("Card.Checkbutton.indicator", {"side": "left", "sticky": ""}),
            ("Checkbutton.focus", {"side": "left", "sticky": "w", "children": [
                ("Checkbutton.label", {"sticky": "nswe"}),
            ]}),
        ]}),
    ])

    s.configure("Treeview", background=CARD, fieldbackground=CARD, bordercolor=BORDER, rowheight=26)
    s.configure("Treeview.Heading", background=FIELD, font=FONT_BOLD, padding=6)
    s.map("Treeview", background=[("selected", ACCENT)], foreground=[("selected", "#ffffff")])
