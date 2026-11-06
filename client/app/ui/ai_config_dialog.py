"""Personal AI settings; blank keys use the administrator's server relay."""
import tkinter as tk
from tkinter import ttk
from ..ai_storyboard import config
from ..ai_storyboard.routing import image_settings

PROVIDERS = {'volcengine': '火山引擎 Ark（豆包）', 'deepseek': 'DeepSeek'}
DEFAULT_MODELS = {'volcengine': '', 'deepseek': 'deepseek-flash'}


def run_config_dialog(parent=None):
    data = config.load()
    result = {'saved': False}
    win = tk.Toplevel(parent) if parent else tk.Tk()
    win.title('AI 接口配置')
    win.resizable(False, False)
    win.grab_set()
    frame = ttk.Frame(win, padding=20)
    frame.grid()
    provider = data.get('provider', 'deepseek')
    if provider not in PROVIDERS:
        provider = 'deepseek'
    model_var = tk.StringVar(value=data.get('model', DEFAULT_MODELS[provider]))
    key_var = tk.StringVar(value=data.get('api_key', ''))
    old_image_key, old_image_model = image_settings(data)
    image_key_var = tk.StringVar(value=old_image_key)
    image_model_var = tk.StringVar(value=old_image_model)
    ttk.Label(frame, text='个人 Key 优先；留空使用后台内置模型。文字和图片分别设置。').grid(row=0, column=0, columnspan=2, sticky='w', pady=(0, 12))
    ttk.Label(frame, text='文字服务商').grid(row=1, column=0, sticky='w')
    combo = ttk.Combobox(frame, state='readonly', values=list(PROVIDERS.values()), width=36)
    combo.set(PROVIDERS[provider]); combo.grid(row=1, column=1)
    for row, label, var, secret in [(2, '文字模型 ID', model_var, False), (3, '个人文字 API Key', key_var, True), (6, '图片模型 ID', image_model_var, False), (7, '个人图片 API Key', image_key_var, True)]:
        ttk.Label(frame, text=label).grid(row=row, column=0, sticky='w', pady=6)
        ttk.Entry(frame, textvariable=var, width=40, show='*' if secret else '').grid(row=row, column=1, pady=6)
    ttk.Separator(frame).grid(row=4, column=0, columnspan=2, sticky='ew', pady=12)
    ttk.Label(frame, text='图片服务商').grid(row=5, column=0, sticky='w')
    ttk.Label(frame, text='火山引擎 Ark').grid(row=5, column=1, sticky='w')
    ttk.Label(frame, text='个人 Key 仅发送到对应服务商；个人调用失败不会自动改用内置额度。', wraplength=470).grid(row=8, column=0, columnspan=2, sticky='w', pady=8)
    status = tk.StringVar()
    ttk.Label(frame, textvariable=status, foreground='red').grid(row=9, column=0, columnspan=2)

    def save():
        selected = next(k for k, v in PROVIDERS.items() if v == combo.get())
        if key_var.get().strip() and not model_var.get().strip():
            status.set('填写个人文字 Key 时，需要填写文字模型 ID'); return
        if image_key_var.get().strip() and not image_model_var.get().strip():
            status.set('填写个人图片 Key 时，需要填写图片模型 ID'); return
        try:
            config.save(dict(provider=selected, model=model_var.get().strip(), api_key=key_var.get().strip(),
                             image_provider='volcengine', image_model=image_model_var.get().strip(), image_api_key=image_key_var.get().strip()))
        except OSError:
            status.set('保存失败，请检查用户配置目录权限'); return
        result['saved'] = True
        win.destroy()
    ttk.Button(frame, text='保存', command=save).grid(row=10, column=0, columnspan=2, pady=8)
    win.mainloop() if parent is None else win.wait_window()
    return result['saved']
