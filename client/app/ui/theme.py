"""Shared look for the shell: dark sidebar, light content area, white cards.
Uses the 'clam' ttk theme on every platform -- the native macOS 'aqua'
theme ignores background/colour options, so the same styling wouldn't
apply there."""
import sys
import tkinter as tk
from tkinter import ttk

SIDEBAR = "#172435"
SIDEBAR_HOVER = "#27324d"
SIDEBAR_ACTIVE = "#304765"
SIDEBAR_TEXT = "#c9d1e6"
SIDEBAR_MUTED = "#a4b1c3"

BG = "#f3f6fa"
CARD = "#ffffff"
FIELD = "#f1f5f9"
BORDER = "#dfe3ee"
TEXT = "#1f2937"
MUTED = "#6b7280"
ACCENT = "#2563eb"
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
    from .gc_policy import install
    install(root._root())
    root.configure(bg=BG)
    s = ttk.Style(root)
    s.theme_use("clam")

    s.configure(".", background=BG, foreground=TEXT, font=FONT, bordercolor=BORDER, focuscolor=BG)
    s.configure("TFrame", background=BG)
    s.configure("Card.TFrame", background=CARD, bordercolor=BORDER, relief="flat", borderwidth=0)
    s.configure("TLabel", background=BG, foreground=TEXT)
    s.configure("Card.TLabel", background=CARD)
    s.configure("PageSection.TLabel",background=BG,foreground=TEXT,font=FONT_SECTION)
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

    s.configure("TButton", background=FIELD, foreground=TEXT, borderwidth=0, relief="flat", padding=(14, 8))
    s.layout("TButton", [("Button.padding", {"sticky": "nswe", "children": [("Button.label", {"sticky": "nswe"})]})])
    s.map("TButton", background=[("disabled", BG), ("pressed", "#dbe5f1"), ("active", "#e3ebf5"), ("focus", "#e3ebf5")], foreground=[("disabled", MUTED), ("!disabled", TEXT)])
    s.configure("Accent.TButton", background=ACCENT, foreground="#ffffff", bordercolor=ACCENT, padding=(18, 7))
    s.map("Accent.TButton", background=[("disabled", "#dce6fa"), ("pressed", ACCENT_HOVER), ("active", ACCENT_HOVER), ("focus", ACCENT_HOVER)], foreground=[("disabled", MUTED), ("!disabled", "white")])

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

    # Clam expands selected tabs by default. Keep every state the same size
    # and retain a background element so the selected fill is actually painted.
    tab_selected = "#dbeafe"
    tab_hover = "#e7eef8"
    s.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(0, 0, 0, 8))
    s.configure("TNotebook.Tab", background=BG, foreground=MUTED,
                padding=(16, 9), borderwidth=0, anchor="center", relief="flat", shiftrelief=0)
    s.map("TNotebook.Tab",
          padding=[("selected", (16, 9)), ("!selected", (16, 9))],
          expand=[("selected", (0, 0, 0, 0)), ("!selected", (0, 0, 0, 0))],
          background=[("selected", tab_selected), ("active", tab_hover), ("!selected", BG)],
          foreground=[("selected", ACCENT), ("active", TEXT), ("!selected", MUTED)],
          lightcolor=[("selected", tab_selected), ("active", tab_hover), ("!selected", BG)],
          darkcolor=[("selected", tab_selected), ("active", tab_hover), ("!selected", BG)],
          bordercolor=[("selected", tab_selected), ("active", tab_hover), ("!selected", BG)])
    s.layout("TNotebook.Tab", [
        ("Notebook.tab", {"sticky": "nswe", "children": [
            ("Notebook.padding", {"sticky": "nswe", "children": [
                ("Notebook.label", {"sticky": "nswe"}),
            ]}),
        ]}),
    ])

    s.layout("TCheckbutton", s.layout("Card.TCheckbutton"))

    s.configure("Treeview", background=CARD, fieldbackground=CARD, bordercolor=BORDER, rowheight=30)
    s.configure("Treeview.Heading", background=FIELD, font=FONT_BOLD, padding=6)
    s.map("Treeview", background=[("selected", ACCENT)], foreground=[("selected", "#ffffff")])

    s.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor=FIELD, borderwidth=0)

    s.configure("Repair.TButton",foreground="#dc2626")
    s.map("Repair.TButton",foreground=[("!disabled","#dc2626")])
    s.configure("Nav.TButton", background=SIDEBAR, foreground=SIDEBAR_TEXT, anchor="w", padding=(14, 9), font=FONT)
    s.map("Nav.TButton", background=[("pressed", SIDEBAR_ACTIVE), ("active", SIDEBAR_HOVER), ("focus", SIDEBAR_HOVER)], foreground=[("!disabled", SIDEBAR_TEXT)])
    s.configure("Selected.Nav.TButton", background=SIDEBAR_ACTIVE, foreground="white")
    s.map("Selected.Nav.TButton", background=[("!disabled", SIDEBAR_ACTIVE)], foreground=[("!disabled", "white")])
