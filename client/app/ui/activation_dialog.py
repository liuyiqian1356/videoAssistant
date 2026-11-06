"""First-run activation dialog, styled to match the Windows activation UI."""
import tkinter as tk
from tkinter import messagebox

from ..license import gate, hwid


BG = "#e1e2e6"
FG = "#343d58"
BLUE = "#3b6cf6"
FIELD_BG = "#f9f9fc"


def run_activation_flow(parent=None):
    """Blocks until the user activates successfully or closes the dialog."""
    result = {"activated": False}
    win = tk.Toplevel(parent) if parent else tk.Tk()
    win.title("软件激活")
    win.geometry("920x664")
    win.resizable(False, False)
    win.configure(bg=BG)
    win.grab_set()

    font = ("Microsoft YaHei UI", 15)
    label_font = ("Microsoft YaHei UI", 17)

    tk.Label(
        win,
        text="首次使用，请输入卡密激活（仅首次需要联网）。",
        bg=BG,
        fg="#56617e",
        font=("Microsoft YaHei UI", 18),
        anchor="w",
    ).place(x=32, y=78, width=850, height=42)

    tk.Label(win, text="本机机器码", bg=BG, fg=FG, font=label_font, anchor="w").place(
        x=32, y=145, width=850, height=36
    )

    machine_id = hwid.get_machine_id()
    machine_var = tk.StringVar(value=machine_id)
    machine_entry = tk.Entry(
        win,
        textvariable=machine_var,
        state="readonly",
        readonlybackground=FIELD_BG,
        fg=FG,
        font=font,
        relief="solid",
        bd=2,
        highlightthickness=0,
    )
    machine_entry.place(x=29, y=186, width=711, height=64)
    machine_entry.selection_range(0, "end")
    machine_entry.icursor("end")

    def copy_machine_id():
        win.clipboard_clear()
        win.clipboard_append(machine_id)
        win.update()

    tk.Button(
        win,
        text="复制",
        command=copy_machine_id,
        bg="#d1d9e8",
        fg=FG,
        activebackground="#c2cde1",
        font=("Microsoft YaHei UI", 17),
        relief="solid",
        bd=1,
    ).place(x=752, y=182, width=140, height=70)

    tk.Label(win, text="卡密", bg=BG, fg=FG, font=label_font, anchor="w").place(
        x=32, y=278, width=850, height=36
    )

    card_var = tk.StringVar()
    card_entry = tk.Entry(
        win,
        textvariable=card_var,
        bg=FIELD_BG,
        fg=FG,
        font=font,
        relief="solid",
        bd=2,
        highlightthickness=0,
    )
    card_entry.place(x=29, y=319, width=863, height=62)
    card_entry.focus_set()

    status_var = tk.StringVar()
    status = tk.Label(
        win, textvariable=status_var, bg=BG, fg="#a12e32", font=("Microsoft YaHei UI", 11),
        wraplength=850, anchor="center", justify="center"
    )
    status.place(x=32, y=397, width=856, height=74)

    def do_activate():
        code = card_var.get().strip()
        if not code:
            status_var.set("请输入卡密")
            card_entry.focus_set()
            return
        status_var.set("正在激活…")
        win.update_idletasks()
        ok, message = gate.activate(code)
        if ok:
            result["activated"] = True
            win.destroy()
        else:
            status_var.set(message)

    tk.Button(
        win,
        text="激活",
        command=do_activate,
        bg=BLUE,
        fg="#111827",
        activebackground="#2f58d0",
        activeforeground="#111827",
        font=("Microsoft YaHei UI", 18, "bold"),
        relief="raised",
        bd=2,
    ).place(x=394, y=576, width=132, height=74)

    win.bind("<Return>", lambda _event: do_activate())
    if parent is None:
        win.mainloop()
    else:
        win.wait_window()
    return result["activated"]
