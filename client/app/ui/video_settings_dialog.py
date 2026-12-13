"""Settings editor for the local video processing modes."""
from __future__ import annotations

import dataclasses
import tkinter as tk
from tkinter import messagebox, ttk

from ..dedup.processor import PRESETS, VideoSettings
from . import theme


FIELDS = (
    ("dedup_strategy", "去重策略"),
    ("trim_head", "片头裁剪（秒）"),
    ("trim_tail", "片尾裁剪（秒）"),
    ("speed", "播放倍速（1～2）"),
    ("crop_percent", "边缘裁剪（%）"),
    ("brightness", "亮度（-0.1～0.1）"),
    ("contrast", "对比度（0.8～1.2）"),
    ("saturation", "饱和度（0.8～1.2）"),
    ("noise", "额外加噪（0～10，建议 0）"),
    ("denoise", "降噪强度（0～4，0 关闭）"),
    ("sharpen", "锐化强度（0～1）"),
    ("gamma", "暗部提亮（0.8～1.3）"),
    ("deinterlace", "去梳齿 / 隔行画面"),
    ("bitrate_mbps", "视频码率（Mbps，最低 4.2）"),
    ("encoder_preset", "编码速度 / 压缩效率"),
    ("fps", "输出帧率（0 保留原帧率）"),
    ("encoder_mode", "编码设备"),
    ("subtitle_device", "字幕修复计算设备"),
)


def edit_video_settings(parent, mode: str, current: VideoSettings | None) -> VideoSettings | None:
    window = tk.Toplevel(parent)
    window.title(f"{mode}参数")
    window.transient(parent.winfo_toplevel())
    window.configure(bg=theme.BG)
    window.resizable(True, True)
    window.geometry('860x690')
    window.minsize(790, 640)
    if 'Card.Checkbutton.indicator' not in ttk.Style(window).element_names():
        theme.apply(window._root())
    variables = {}
    frame = ttk.Frame(window, padding=(24,20))
    frame.pack(fill="both", expand=True)
    frame.columnconfigure(0,weight=1)
    frame.rowconfigure(1,weight=1)
    heading=ttk.Frame(frame)
    heading.grid(row=0,column=0,sticky='ew',pady=(0,16))
    ttk.Label(heading,text='视频处理设置',style='Title.TLabel').pack(anchor='w')
    ttk.Label(heading,text=f'{mode} · 按画质、画面和输出分别调整',foreground=theme.MUTED).pack(anchor='w',pady=(5,0))
    tabs=ttk.Notebook(frame)
    tabs.grid(row=1,column=0,sticky='nsew')
    quality=ttk.Frame(tabs,padding=16);picture=ttk.Frame(tabs,padding=16);output=ttk.Frame(tabs,padding=16)
    retime=ttk.Frame(tabs,padding=16)
    for page,title in ((quality,'画质增强'),(picture,'裁剪与变速'),(output,'编码与字幕'),(retime,'智能重切')):tabs.add(page,text=title)
    choices = {
        'dedup_strategy': {'adaptive':'自适应分段（试用）','fixed':'固定参数（兼容）'},
        'deinterlace': {'auto':'自动识别隔行画面','off':'关闭','on':'强制去梳齿'},
        'subtitle_device': {'auto':'自动 · 可用GPU优先，失败回退CPU','cpu':'CPU · 兼容模式'},
        'encoder_mode': {'auto':'自动 · 硬件优先','cpu':'CPU · libx264'},
        'encoder_preset': {'fast':'快速','medium':'均衡（推荐）','slow':'精细（更慢）'},
    }
    labels=dict(FIELDS)
    preset_var=tk.StringVar(master=window,value='自定义')
    preset_row=ttk.Frame(quality,style='Card.TFrame',padding=(16,12));preset_row.pack(fill='x',pady=(0,12))
    ttk.Label(preset_row,text='画质方案',style='Card.TLabel').pack(side='left')
    selector=ttk.Combobox(preset_row,textvariable=preset_var,state='readonly',width=28,
        values=('保真（关闭增强）','轻度增强','噪点 / 压缩块较多','灰暗 / 色彩寡淡','运动边缘有梳齿'))
    selector.pack(side='left',padx=12,fill='x',expand=True)
    base=current or PRESETS[mode]
    retime_var=tk.BooleanVar(master=window,value=base.smart_retime)
    retime_max=tk.StringVar(master=window,value=str(base.retime_max_cut_seconds))
    retime_model=tk.StringVar(master=window,value=base.retime_whisper_model)
    retime_card=ttk.Frame(retime,style='Card.TFrame',padding=20);retime_card.pack(fill='x')
    ttk.Checkbutton(retime_card,text='智能重切 · 保护对白，缩短已确认的静音停顿',variable=retime_var,style='Card.TCheckbutton').grid(row=0,column=0,columnspan=2,sticky='w')
    ttk.Label(retime_card,text='默认关闭。先用本地Whisper建立台词时间轴，再与静音检测交叉确认；保留对白边界、片头片尾。\n单处最多裁1.5秒，累计不超过原片5%；台词覆盖不足40%时自动跳过。静音画面仍可能包含剧情动作，请预览成片。',style='Muted.TLabel',wraplength=690,justify='left').grid(row=1,column=0,columnspan=2,sticky='w',pady=(10,20))
    ttk.Label(retime_card,text='每个视频最多裁剪（秒）',style='Card.TLabel').grid(row=2,column=0,sticky='w',padx=(0,12))
    ttk.Entry(retime_card,textvariable=retime_max,width=12).grid(row=2,column=1,sticky='w')
    ttk.Label(retime_card,text='本地转写模型',style='Card.TLabel').grid(row=3,column=0,sticky='w',pady=(16,0))
    ttk.Combobox(retime_card,textvariable=retime_model,values=('tiny','base','small','medium'),state='readonly',width=12).grid(row=3,column=1,sticky='w',pady=(16,0))
    ttk.Label(retime_card,text='首次使用未缓存模型时需要下载。重切与画质处理共用一次编码，同步裁剪画面与音轨；成片旁保存重切计划JSON。',style='Muted.TLabel',wraplength=690).grid(row=4,column=0,columnspan=2,sticky='w',pady=(20,0))
    auto_var=tk.BooleanVar(master=window,value=base.auto_quality)
    auto_card=ttk.Frame(quality,style='Card.TFrame',padding=16);auto_card.pack(fill='x',pady=(0,12))
    ttk.Checkbutton(auto_card,text='自动检测并优化画质',variable=auto_var,style='Card.TCheckbutton').pack(anchor='w')
    ttk.Label(auto_card,text='逐集抽帧检测，自动调整降噪、锐化、亮度、色彩与码率。手动调节时请关闭。',
        style='Muted.TLabel',wraplength=700).pack(anchor='w',padx=(25,0),pady=(6,0))
    def columns(page):
        row=ttk.Frame(page);row.pack(fill='both',expand=True)
        row.columnconfigure((0,1),weight=1,uniform='settings');row.rowconfigure(0,weight=1)
        return row
    def card(parent,title,column=None):
        box=ttk.Frame(parent,style='Card.TFrame',padding=16)
        if column is None:box.pack(fill='both',expand=True)
        else:box.grid(row=0,column=column,sticky='nsew',padx=(0,6) if column==0 else (6,0))
        box.columnconfigure(1,weight=1)
        ttk.Label(box,text=title,style='Section.TLabel').grid(row=0,column=0,columnspan=2,sticky='w',pady=(0,14))
        return box
    def fields(box,names):
        for row,field in enumerate(names,1):
            label=labels[field]
            if field=='bitrate_mbps':label='目标码率（Mbps，≥4.2）'
            ttk.Label(box,text=label,style='Card.TLabel',wraplength=170).grid(row=row,column=0,sticky='w',pady=8,padx=(0,12))
            variable=tk.StringVar(master=window);variables[field]=variable
            if field in choices:
                control=ttk.Combobox(box,textvariable=variable,state='readonly',values=tuple(choices[field].values()),width=17)
            else:control=ttk.Entry(box,textvariable=variable,width=11,justify='left')
            control.grid(row=row,column=1,sticky='ew',pady=8)
    row=columns(quality)
    fields(card(row,'清晰度与层次',0),('denoise','sharpen','gamma'))
    fields(card(row,'色彩与噪点',1),('brightness','contrast','saturation','noise'))
    ttk.Label(quality,text='适度降噪和锐化更自然；过强可能丢失细节或产生白边。',foreground=theme.MUTED,wraplength=700).pack(anchor='w',pady=(12,0))
    box=card(picture,'时间与画面')
    fields(box,('dedup_strategy','trim_head','trim_tail','speed','crop_percent','fps'))
    ttk.Label(box,text='本版本在Mac和Windows均使用FFmpeg统一处理，未加载R50原生内核。自适应策略仅用于智能/深度去重；帧率填0保留原帧率。',style='Muted.TLabel',wraplength=650).grid(row=7,column=0,columnspan=2,sticky='w',pady=(14,0))
    row=columns(output)
    box=card(row,'编码输出',0)
    fields(box,('bitrate_mbps','encoder_preset','encoder_mode','deinterlace','subtitle_device'))
    ttk.Label(box,text='自动模式优先硬件编码，不可用时回退CPU。成片视频码率最低4 Mbps。',style='Muted.TLabel',wraplength=310).grid(row=6,column=0,columnspan=2,sticky='w',pady=(14,0))
    box=card(row,'字幕处理',1)
    erase_var=tk.BooleanVar(master=window,value=base.erase_subtitles)
    temporal_var=tk.BooleanVar(master=window,value=base.subtitle_temporal)
    top_var=tk.StringVar(master=window,value=str(base.subtitle_top));bottom_var=tk.StringVar(master=window,value=str(base.subtitle_bottom))
    ttk.Checkbutton(box,text='整片字幕擦除',variable=erase_var,style='Card.TCheckbutton').grid(row=1,column=0,columnspan=2,sticky='w')
    ttk.Label(box,text='本地AI处理，耗时较长；原音轨保留。',style='Muted.TLabel',wraplength=310).grid(row=2,column=0,columnspan=2,sticky='w',pady=(6,16))
    ttk.Label(box,text='识别区域（距顶部百分比）',style='Card.TLabel').grid(row=3,column=0,columnspan=2,sticky='w')
    region=ttk.Frame(box,style='Card.TFrame');region.grid(row=4,column=0,columnspan=2,sticky='w',pady=(8,14))
    ttk.Entry(region,textvariable=top_var,width=5).pack(side='left')
    ttk.Label(region,text='%  至',style='Card.TLabel').pack(side='left',padx=6)
    ttk.Entry(region,textvariable=bottom_var,width=5).pack(side='left')
    ttk.Label(region,text='%',style='Card.TLabel').pack(side='left',padx=6)
    ttk.Checkbutton(box,text='字幕时序稳定',variable=temporal_var,style='Card.TCheckbutton').grid(row=5,column=0,columnspan=2,sticky='w')
    ttk.Label(box,text='运动补偿以减少闪烁，切镜或字幕变化时自动重置；仅在字幕擦除时生效。',style='Muted.TLabel',wraplength=310).grid(row=6,column=0,columnspan=2,sticky='w',pady=(6,0))
    def fill(settings: VideoSettings):
        retime_var.set(settings.smart_retime);retime_max.set(str(settings.retime_max_cut_seconds));retime_model.set(settings.retime_whisper_model)
        auto_var.set(settings.auto_quality)
        erase_var.set(settings.erase_subtitles)
        temporal_var.set(settings.subtitle_temporal)
        top_var.set(str(settings.subtitle_top))
        bottom_var.set(str(settings.subtitle_bottom))
        for field, _label in FIELDS:
            value = getattr(settings, field)
            variables[field].set(choices[field][value] if field in choices else str(value))

    fill(current or PRESETS[mode])

    def apply_quality(_event=None):
        auto_var.set(False)
        adjustments = {
            "保真（关闭增强）": dict(denoise=0, sharpen=0, gamma=1, brightness=0, contrast=1, saturation=1, deinterlace="off"),
            "轻度增强": dict(denoise=0, sharpen=.3, gamma=1, brightness=0, contrast=1.02, saturation=1.03, deinterlace="auto"),
            "噪点 / 压缩块较多": dict(denoise=1.5, sharpen=.2, gamma=1, brightness=0, contrast=1, saturation=1, deinterlace="auto"),
            "灰暗 / 色彩寡淡": dict(denoise=0, sharpen=.25, gamma=1.08, brightness=.01, contrast=1.04, saturation=1.08, deinterlace="auto"),
            "运动边缘有梳齿": dict(denoise=0, sharpen=.2, gamma=1, brightness=0, contrast=1, saturation=1, deinterlace="on"),
        }
        for field, value in adjustments[preset_var.get()].items():
            variables[field].set(choices[field][value] if field in choices else str(value))

    selector.bind("<<ComboboxSelected>>", apply_quality)
    result = None

    def save():
        nonlocal result
        try:
            values = {"auto_quality": auto_var.get(), "erase_subtitles": erase_var.get(),
                      "smart_retime":retime_var.get(),"retime_max_cut_seconds":float(retime_max.get()),"retime_whisper_model":retime_model.get(),
                      "subtitle_temporal": temporal_var.get(), "subtitle_top": float(top_var.get()), "subtitle_bottom": float(bottom_var.get())}
            for field, _ in FIELDS:
                raw = variables[field].get()
                if field in choices:
                    values[field] = next(key for key, label in choices[field].items() if label == raw)
                else:
                    values[field] = int(raw) if field in {"noise", "fps"} else float(raw)
            candidate = dataclasses.replace(base, **values)
            candidate.validate()
        except (ValueError, TypeError) as exc:
            messagebox.showwarning("参数有误", str(exc), parent=window)
            return
        result = candidate
        window.destroy()

    buttons = ttk.Frame(frame)
    buttons.grid(row=2,column=0,sticky='ew',pady=(18,0))
    def reset():
        fill(PRESETS[mode]);preset_var.set('自定义')
    ttk.Button(buttons,text='恢复默认',command=reset).pack(side='left')
    ttk.Button(buttons,text='取消',command=window.destroy).pack(side='right')
    ttk.Button(buttons,text='保存设置',style='Accent.TButton',command=save).pack(side='right',padx=10)
    window.update_idletasks()
    width=max(860,window.winfo_reqwidth());height=max(690,window.winfo_reqheight())
    window.geometry(f'{width}x{height}+{max(0,(window.winfo_screenwidth()-width)//2)}+{max(0,(window.winfo_screenheight()-height)//2)}')
    window.grab_set()
    window.wait_window()
    return result
