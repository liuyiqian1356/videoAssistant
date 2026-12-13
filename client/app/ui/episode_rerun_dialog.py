"""Review the exact single-episode rerun scope before any model/encoder work."""
import dataclasses
import tkinter as tk
from tkinter import messagebox,ttk
from .. import episode_rerun
from . import theme
from .video_settings_dialog import edit_video_settings


def choose_episode(parent,journal):
    rows=episode_rerun.episodes(journal)
    if not rows:messagebox.showinfo('逐集重跑','尚无可用的逐集记录，整剧任务请先完成分段。',parent=parent);return None
    window=tk.Toplevel(parent);window.title('指定集数重新处理');window.transient(parent.winfo_toplevel());window.geometry('680x650');window.minsize(650,620)
    frame=ttk.Frame(window,padding=22);frame.pack(fill='both',expand=True)
    ttk.Label(frame,text='指定集数重新处理',style='Title.TLabel').pack(anchor='w')
    ttk.Label(frame,text='仅修改所选集；其他集、全剧海报和AI脚本保留。',foreground=theme.MUTED).pack(anchor='w',pady=(6,16))
    number=tk.StringVar(value=str(rows[0]['number']));video=tk.BooleanVar(value=bool(rows[0]['target']));delivery=tk.BooleanVar(value=True);fresh_analysis=tk.BooleanVar(value=False);fresh_vision=tk.BooleanVar(value=False)
    result=[];current={};note=tk.StringVar();summary=tk.StringVar();mode_var=tk.StringVar()
    select=ttk.Frame(frame);select.pack(fill='x')
    ttk.Label(select,text='选择集数').pack(side='left')
    box=ttk.Combobox(select,textvariable=number,values=[str(row['number']) for row in rows],state='readonly',width=10);box.pack(side='left',padx=10)
    from ..works import VIDEO_MODES
    ttk.Label(select,text='模式').pack(side='left',padx=(12,4))
    mode_box=ttk.Combobox(select,textvariable=mode_var,state='readonly',width=15);mode_box.pack(side='left')
    def selected():return next(row for row in rows if row['number']==int(number.get()))
    def change(*_):
        row=selected();mode,settings=episode_rerun.settings_for(journal,row);current.update(mode=mode,settings=settings);mode_var.set(mode)
        mode_box.configure(values=[mode] if row['segmented'] or not row['target'] else list(VIDEO_MODES))
        if not row['target']:video.set(False)
        video_check.configure(state='normal' if row['target'] else 'disabled')
        settings_button.configure(state='normal' if row['target'] else 'disabled')
        note.set('整剧已分段：仅对所选成片普通转码/画质调整，保持倍速1且不再次去重，不改变分段集数。' if row['segmented'] else '可使用此集原始素材调整参数；按组已合并的作品使用对应合并素材。')
        summary.set(f"当前模式：{mode}；码率 {settings.bitrate_mbps:g} Mbps；锐化 {settings.sharpen:g}；降噪 {settings.denoise:g}")
    video_check=ttk.Checkbutton(frame,text='重新输出此集视频',variable=video,style='Card.TCheckbutton');video_check.pack(anchor='w',pady=(14,6))
    ttk.Checkbutton(frame,text='重新生成此集已勾选的关联交付',variable=delivery,style='Card.TCheckbutton').pack(anchor='w',pady=6)
    ttk.Checkbutton(frame,text='重新检测场景和转写（默认复用分析缓存）',variable=fresh_analysis,style='Card.TCheckbutton').pack(anchor='w',pady=6)
    ttk.Checkbutton(frame,text='重新调用视觉模型（可能计费，并覆盖此集手动提示词）',variable=fresh_vision,style='Card.TCheckbutton').pack(anchor='w',pady=6)
    ttk.Label(frame,textvariable=note,foreground=theme.MUTED,wraplength=550).pack(fill='x',pady=(12,8))
    ttk.Label(frame,textvariable=summary,wraplength=550).pack(fill='x',pady=8)
    def settings():
        new=edit_video_settings(window,current['mode'],current['settings'])
        if new is None:return
        options=dict(video=True,delivery=True,mode=current['mode'],settings=dataclasses.asdict(new))
        try:episode_rerun.validate_options(journal,int(number.get()),options)
        except ValueError as error:messagebox.showwarning('参数不适用于此集',str(error),parent=window);return
        current['settings']=new;summary.set(f"当前模式：{current['mode']}；码率 {new.bitrate_mbps:g} Mbps；锐化 {new.sharpen:g}；降噪 {new.denoise:g}")
    settings_button=ttk.Button(frame,text='调整此集参数…',command=settings);settings_button.pack(anchor='w')
    ttk.Label(frame,text='关联交付可能调用AI，已有可复用内容会保留。工程图和剪辑器截图仍限前8集。关联内容改变后，已有跨集资产/演示会提示检查；结构化证明包按需更新。',foreground=theme.MUTED,wraplength=550).pack(fill='x',pady=12)
    def accept():
        options=dict(video=video.get(),delivery=delivery.get(),fresh_analysis=fresh_analysis.get(),fresh_vision=fresh_vision.get(),mode=current['mode'],settings=dataclasses.asdict(current['settings']))
        try:episode_rerun.validate_options(journal,int(number.get()),options)
        except ValueError as error:messagebox.showwarning('选择有误',str(error),parent=window);return
        text=f"将重新处理第 {number.get()} 集："+('视频输出；' if options['video'] else '')+('关联交付；' if options['delivery'] else '')
        if options['fresh_vision']:text+='\n会再次调用视觉模型，并替换该集已编辑的视觉提示词。'
        if not messagebox.askyesno('确认处理范围',text+'\n是否开始？',parent=window):return
        result.append((int(number.get()),options));window.destroy()
    buttons=ttk.Frame(frame);buttons.pack(side='bottom',fill='x',pady=(10,0))
    ttk.Button(buttons,text='开始此集重跑',command=accept,style='Accent.TButton').pack(side='right')
    ttk.Button(buttons,text='取消',command=window.destroy).pack(side='right',padx=8)
    def mode_changed(*_):
        current['mode']=mode_var.get();settings=current['settings'];summary.set(f"当前模式：{current['mode']}；码率 {settings.bitrate_mbps:g} Mbps；锐化 {settings.sharpen:g}；降噪 {settings.denoise:g}")
    mode_box.bind('<<ComboboxSelected>>',mode_changed)
    box.bind('<<ComboboxSelected>>',change);change();window.grab_set();parent.wait_window(window)
    return result[0] if result else None
