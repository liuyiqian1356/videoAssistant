"""Generate storyboards and images without blocking the Tk event loop."""
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from ..ai_storyboard.generator import generate_storyboard
from ..ai_storyboard.providers import ProviderError
from ..ai_storyboard.routing import chat_client, image_client
from .ai_config_dialog import run_config_dialog


class AIStoryboardFrame(ttk.Frame):
    def __init__(self, master):
        super().__init__(master, padding=16)
        self.storyboard = None
        self._jobs = queue.Queue()
        self._closed = False
        self._buttons = []
        self.topic_var = tk.StringVar()
        self.count_var = tk.IntVar(value=6)
        self.status_var = tk.StringVar(value='个人 Key 优先；未配置时使用后台内置模型。')
        ttk.Label(self, text='主题：').grid(row=0, column=0, sticky='w')
        ttk.Entry(self, textvariable=self.topic_var, width=50).grid(row=0, column=1, sticky='we')
        ttk.Label(self, text='分镜数：').grid(row=0, column=2, sticky='e')
        ttk.Spinbox(self, from_=1, to=30, textvariable=self.count_var, width=4).grid(row=0, column=3)
        bar = ttk.Frame(self); bar.grid(row=1, column=0, columnspan=4, pady=10, sticky='w')
        for text, command in [('配置 AI 接口…', self.open_config), ('生成分镜', self.generate), ('为选中分镜生成图片', self.generate_image_for_selected)]:
            button = ttk.Button(bar, text=text, command=command)
            button.pack(side='left', padx=(0, 8)); self._buttons.append(button)
        self.tree = ttk.Treeview(self, columns=('narration', 'visual', 'image'), show='headings', height=14)
        for key, label, width in [('narration','旁白/台词',240), ('visual','画面描述',280), ('image','图片',120)]:
            self.tree.heading(key, text=label); self.tree.column(key, width=width)
        self.tree.grid(row=2, column=0, columnspan=4, sticky='nsew')
        ttk.Label(self, textvariable=self.status_var).grid(row=3, column=0, columnspan=4, sticky='w', pady=8)
        self.grid_columnconfigure(1, weight=1); self.grid_rowconfigure(2, weight=1)
        self._poll_id = self.after(100, self._poll)

    def _poll(self):
        if self._closed:
            return
        try:
            while True:
                callback, value, error = self._jobs.get_nowait()
                for button in self._buttons: button.configure(state='normal')
                if error:
                    self.status_var.set('生成失败')
                    messagebox.showerror('生成失败', error, parent=self)
                else:
                    callback(value)
        except queue.Empty:
            pass
        self._poll_id = self.after(100, self._poll)

    def _run(self, label, work, done):
        for button in self._buttons: button.configure(state='disabled')
        self.status_var.set(label)
        def worker():
            try: self._jobs.put((done, work(), None))
            except Exception as exc: self._jobs.put((done, None, str(exc)))
        threading.Thread(target=worker, daemon=True, name='ai-generation').start()

    def open_config(self):
        run_config_dialog(self)

    def generate(self):
        topic = self.topic_var.get().strip()
        try: count = self.count_var.get()
        except tk.TclError: count = 0
        if not topic or not 1 <= count <= 30:
            messagebox.showwarning('提示', '请填写主题，分镜数需为 1–30', parent=self); return
        def done(board):
            self.storyboard = board
            self.tree.delete(*self.tree.get_children())
            for scene in board.scenes:
                self.tree.insert('', 'end', iid=str(scene.index), values=(scene.narration, scene.visual_prompt, ''))
            self.status_var.set(f'已生成 {len(board.scenes)} 个分镜')
        self._run('正在生成分镜文字…', lambda: generate_storyboard(chat_client(), topic, scene_count=count, should_stop=lambda: self._closed), done)

    def generate_image_for_selected(self):
        if self.storyboard is None or not self.tree.selection():
            messagebox.showwarning('提示', '请先生成分镜并选中要出图的行', parent=self); return
        selected = set(self.tree.selection())
        scenes = [s for s in self.storyboard.scenes if str(s.index) in selected]
        out_dir = filedialog.askdirectory(title='选择图片保存目录', parent=self)
        if not out_dir: return
        def work():
            client = image_client()
            completed, errors = [], []
            for scene in scenes:
                try:
                    target = Path(out_dir) / f'scene_{scene.index:02d}.png'
                    from ..ai_storyboard.retry import generate_image
                    target.write_bytes(generate_image(client, scene.visual_prompt, should_stop=lambda: self._closed))
                    completed.append((scene, target))
                except (ProviderError, OSError) as exc:
                    errors.append(f'第 {scene.index} 镜：{exc}')
            return completed, errors
        def done(result):
            completed, errors = result
            for scene, target in completed:
                scene.image_path = str(target)
                self.tree.item(str(scene.index), values=(scene.narration, scene.visual_prompt, target.name))
            self.status_var.set(f'图片完成 {len(completed)}/{len(scenes)}，保存至 {out_dir}')
            if errors: messagebox.showerror('部分图片生成失败', '\n'.join(errors), parent=self)
        self._run(f'正在生成 {len(scenes)} 张分镜图片…', work, done)

    def shutdown(self):
        self._closed = True
        self.after_cancel(self._poll_id)
