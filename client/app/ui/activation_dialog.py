"""Compact activation view shared by first use and license renewal."""
import queue
import threading
import tkinter as tk
from tkinter import ttk

from ..license import gate, hwid
from .theme import FONT_FAMILY

BG = '#f3f6fb'
CARD = '#ffffff'
TEXT = '#1e293b'
MUTED = '#64748b'
BLUE = '#2563eb'


class ActivationView(ttk.Frame):
    def __init__(self, win, *, reason='', on_success=lambda: None):
        from .gc_policy import install
        install(win._root())
        self.win = win
        self.on_success = on_success
        self.closed = False
        self.busy = False
        self.results = queue.Queue()
        self.timer = None
        style = ttk.Style(win)
        style.theme_use('clam')
        style.configure('Activation.TFrame', background=BG)
        style.configure('ActivationCard.TFrame', background=CARD)
        style.configure('Activation.TEntry', fieldbackground='#f8fafc', foreground=TEXT,
                        padding=(12, 11), bordercolor='#dbe3ef', lightcolor='#dbe3ef',
                        darkcolor='#dbe3ef', borderwidth=1, insertcolor=TEXT,
                        selectbackground='#dbeafe', selectforeground=TEXT)
        style.map('Activation.TEntry', bordercolor=[('focus', BLUE)],
                  fieldbackground=[('readonly', '#f1f5f9')], foreground=[('!disabled', TEXT)])
        # clam honors these colors on macOS; native Aqua buttons ignore bg.
        for name, color, foreground, hover in (
            ('ActivationPrimary.TButton', BLUE, 'white', '#1d4ed8'),
            ('ActivationCopy.TButton', '#eaf1ff', '#2457b8', '#dce8ff'),
        ):
            style.configure(name, background=color, foreground=foreground, borderwidth=0,
                            relief='flat', padding=(16, 11), font=(FONT_FAMILY, 11, 'bold'))
            style.map(name, background=[('disabled', '#e2e8f0'), ('pressed', hover), ('active', hover)],
                      foreground=[('disabled', '#94a3b8'), ('!disabled', foreground)])
        super().__init__(win, style='Activation.TFrame', padding=(30, 25))
        self.pack(fill='both', expand=True)
        brand = ttk.Frame(self, style='Activation.TFrame')
        self.columnconfigure(0, weight=1)
        self.rowconfigure(4, weight=1)
        brand.grid(row=0, column=0, sticky='ew', pady=(0, 18))
        tk.Label(brand, text='V', bg=BLUE, fg='white', font=(FONT_FAMILY, 18, 'bold'),
                 width=2, pady=3).pack(side='left')
        tk.Label(brand, text='视频助手', bg=BG, fg=TEXT, font=(FONT_FAMILY, 13, 'bold')).pack(side='left', padx=12)
        tk.Label(brand, text='软件授权', bg=BG, fg=MUTED, font=(FONT_FAMILY, 10)).pack(side='right')
        self.title_label = tk.Label(self, text='重新激活' if reason else '激活视频助手', bg=BG, fg=TEXT,
                 font=(FONT_FAMILY, 23, 'bold'), anchor='w')
        self.title_label.grid(row=1, column=0, sticky='ew')
        tk.Label(self, text='输入有效卡密，即可继续使用全部已授权功能。' if reason else '输入卡密，开启你的创作工作流。',
                 bg=BG, fg=MUTED, font=(FONT_FAMILY, 11), anchor='w').grid(row=2, column=0, sticky='ew', pady=(6, 16))
        if reason:
            tk.Label(self, text=reason+' · 请使用有效卡密重新激活', bg='#fff5e6', fg='#9a5b12',
                     font=(FONT_FAMILY, 10), anchor='w', padx=12, pady=9).grid(row=3, column=0, sticky='ew', pady=(0, 14))
        card = ttk.Frame(self, style='ActivationCard.TFrame', padding=(22, 18))
        card.grid(row=4, column=0, sticky='nsew')
        tk.Label(card, text='本机机器码', bg=CARD, fg=TEXT, font=(FONT_FAMILY, 11, 'bold'), anchor='w').pack(fill='x')
        row = ttk.Frame(card, style='ActivationCard.TFrame'); row.pack(fill='x', pady=(8, 6))
        self.machine_id = hwid.get_machine_id()
        self.machine = tk.StringVar(master=win, value=self.machine_id)
        self.machine_entry = ttk.Entry(row, textvariable=self.machine, state='readonly',
                                       style='Activation.TEntry', font=('Menlo' if win.tk.call('tk', 'windowingsystem')=='aqua' else 'Consolas', 10))
        self.machine_entry.pack(side='left', fill='x', expand=True)
        self.copy_button = ttk.Button(row, text='复制', style='ActivationCopy.TButton', command=self.copy_machine)
        self.copy_button.pack(side='left', padx=(10, 0))
        tk.Label(card, text='用于绑定当前设备，联系管理员时可提供此机器码。', bg=CARD, fg=MUTED,
                 font=(FONT_FAMILY, 9), anchor='w').pack(fill='x')
        tk.Label(card, text='授权卡密', bg=CARD, fg=TEXT, font=(FONT_FAMILY, 11, 'bold'), anchor='w').pack(fill='x', pady=(18, 8))
        self.card = tk.StringVar(master=win)
        self.card_entry = ttk.Entry(card, textvariable=self.card, style='Activation.TEntry', font=(FONT_FAMILY, 12))
        self.card_entry.pack(fill='x')
        self.status = tk.StringVar(master=win, value='激活需要联网，请确认网络连接正常。')
        self.status_label = tk.Label(card, textvariable=self.status, bg=CARD, fg=MUTED,
                                     font=(FONT_FAMILY, 10), anchor='w', justify='left', wraplength=450)
        self.status_label.pack(fill='x', pady=(9, 14))
        self.activate_button = ttk.Button(card, text='激活并进入', style='ActivationPrimary.TButton', command=self.activate)
        self.activate_button.pack(fill='x', side='bottom', before=card.winfo_children()[0])
        self.footer = tk.Label(self, text='卡密验证成功后将自动进入主界面', bg=BG, fg='#94a3b8',
                 font=(FONT_FAMILY, 9), wraplength=500)
        self.footer.grid(row=5, column=0, sticky='ew', pady=(14, 0))
        win.bind('<Return>', lambda _: self.activate())
        self.card_entry.focus_set()

    def copy_machine(self):
        self.win.clipboard_clear()
        self.win.clipboard_append(self.machine_id)
        self.status_label.configure(fg=BLUE)
        self.status.set('机器码已复制。')

    def activate(self):
        if self.closed or self.busy:
            return
        code = self.card.get().strip()
        if not code:
            self.status_label.configure(fg='#dc2626')
            self.status.set('请输入授权卡密。')
            self.card_entry.focus_set()
            return
        self.busy = True
        self.card_entry.configure(state='disabled')
        self.activate_button.configure(state='disabled', text='正在验证…')
        self.status_label.configure(fg=BLUE)
        self.status.set('正在验证卡密，请稍候…')
        def worker():
            try: self.results.put(gate.activate(code))
            except Exception as error: self.results.put((False, f'激活未完成：{error}'))
        threading.Thread(target=worker, daemon=True).start()
        self.timer = self.after(100, self.poll)

    def poll(self):
        self.timer = None
        if self.closed:
            return
        try: ok, message = self.results.get_nowait()
        except queue.Empty:
            self.timer = self.after(100, self.poll)
            return
        if ok:
            self.on_success()
            self.close()
        else:
            self.busy = False
            self.card_entry.configure(state='normal')
            self.activate_button.configure(state='normal', text='激活并进入')
            self.status_label.configure(fg='#dc2626')
            self.status.set(message)
            self.card_entry.focus_set()

    def close(self):
        self.closed = True
        if self.timer:
            self.after_cancel(self.timer)
            self.timer = None
        self.win.destroy()



def fit_activation_window(win):
    # Measure the actual fonts/theme/DPI, including footer, instead of assuming
    # a fixed height that can crop the last line on Retina or Windows scaling.
    win.update_idletasks()
    width = max(590, win.winfo_reqwidth())
    height = win.winfo_reqheight()+8
    x = max(0, (win.winfo_screenwidth()-width)//2)
    y = max(0, (win.winfo_screenheight()-height)//2)
    win.geometry(f'{width}x{height}+{x}+{y}')


def run_activation_flow(parent=None, *, reason=''):
    result = {'activated': False}
    win = tk.Toplevel(parent) if parent else tk.Tk()
    win.title('视频助手 · 软件激活')
    win.resizable(False, False)
    win.configure(bg=BG)
    def success(): result['activated'] = True
    view = ActivationView(win, reason=reason, on_success=success)
    fit_activation_window(win)
    win.protocol('WM_DELETE_WINDOW', view.close)
    win.grab_set()
    if parent is None: win.mainloop()
    else: win.wait_window()
    return result['activated']
