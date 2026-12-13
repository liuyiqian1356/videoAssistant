"""Editable subtitle cues and one-pass burn-in, independent of any cloud model."""
from __future__ import annotations
from .process_utils import managed_popen
import dataclasses
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from .dedup.processor import ProcessingCancelled, probe, quality_args, validate_av_timeline
from .media_tools import executable
from .process_utils import hidden_process_options


@dataclasses.dataclass
class Cue:
    start: float
    end: float
    text: str


@dataclasses.dataclass(frozen=True)
class Style:
    size: int = 30  # points on a 720-high script canvas, scaled with video
    color: str = '#FFFFFF'
    outline: int = 2
    position: str = '底部'
    margin: int = 35

    def validate(self):
        if not 12<=self.size<=96 or not 0<=self.outline<=6 or not 10<=self.margin<=180:
            raise ValueError('字号12～96、描边0～6、边距10～180（以720高画面为基准）')
        if self.position not in ('顶部','底部') or not re.fullmatch(r'#[0-9A-Fa-f]{6}',self.color):
            raise ValueError('请选择顶部或底部，颜色使用 #RRGGBB')


def timestamp(text):
    text=text.strip().replace(',','.')
    parts=text.split(':')
    if len(parts) not in (2,3):raise ValueError(f'无效时间：{text}，请用 时:分:秒.毫秒 或秒数')
    seconds=float(parts[-1]);minutes=int(parts[-2]);hours=int(parts[0]) if len(parts)==3 else 0
    if not (0<=seconds<60 and 0<=minutes<60 and hours>=0):raise ValueError('字幕时间格式不正确')
    return hours*3600+minutes*60+seconds


def validate(cues, duration=None, *, allow_overlap=False):
    if not cues:raise ValueError('尚无字幕，请导入字幕、分析缓存或进行语音转写')
    previous=None
    for index,cue in enumerate(cues,1):
        if not all(math.isfinite(v) for v in (cue.start,cue.end)) or not 0<=cue.start<cue.end:
            raise ValueError(f'第{index}条时间无效，结束时间必须大于开始时间')
        if duration is not None and cue.end>duration+.05:raise ValueError(f'第{index}条超出视频时长 {duration:.3f} 秒')
        if not allow_overlap and previous and cue.start<previous.end-.001:raise ValueError(f'第{index}条与上一条重叠，请调整时间')
        if not cue.text.strip() or len(cue.text)>2000 or '\x00' in cue.text:raise ValueError(f'第{index}条字幕为空或文本过长')
        previous=cue
    return cues


def read_subtitles(path):
    path=Path(path)
    if path.stat().st_size>10*1024*1024:raise ValueError('字幕文件超过10MB，请分集导入')
    raw=path.read_bytes()
    try:text=raw.decode('utf-8-sig')
    except UnicodeDecodeError:text=raw.decode('gb18030')
    text=text.replace('\r\n','\n').replace('\r','\n');cues=[]
    for block in re.split(r'\n\s*\n',text.strip()):
        lines=block.strip().splitlines()
        if not lines or lines[0].startswith(('WEBVTT','NOTE','STYLE','REGION')):continue
        timing=next((i for i,line in enumerate(lines) if '-->' in line),None)
        if timing is None:raise ValueError('未识别到字幕时间轴，仅支持 SRT / WebVTT')
        start,end=lines[timing].split('-->',1)
        content='\n'.join(lines[timing+1:]);content=re.sub(r'<[^>]+>','',content)
        cues.append(Cue(timestamp(start),timestamp(end.strip().split()[0]),content))
    return validate(cues,allow_overlap=True)


def from_analysis(path):
    data=json.loads(Path(path).read_text(encoding='utf-8'))
    return validate([Cue(float(row['start']),float(row['end']),str(row['text'])) for row in data.get('transcript',[])],allow_overlap=True)


def shift(cues, seconds):
    if not math.isfinite(seconds):raise ValueError('偏移必须为有限秒数')
    return validate([Cue(c.start+seconds,c.end+seconds,c.text) for c in cues])


def clock(seconds, decimals=3):
    factor=10**decimals;units=round(seconds*factor);sec,sub=divmod(units,factor);minutes,sec=divmod(sec,60);hours,minutes=divmod(minutes,60)
    return f'{hours:02d}:{minutes:02d}:{sec:02d}'+('.'+str(sub).zfill(decimals))


def srt(cues):
    validate(cues)
    return '\n\n'.join(f'{i}\n{clock(c.start).replace(".",",")} --> {clock(c.end).replace(".",",")}\n{c.text}' for i,c in enumerate(cues,1))+'\n'


def ass(cues, style=Style(), width=1280, height=720):
    validate(cues);style.validate()
    # Fixed canvas makes the same style readable on landscape and portrait media.
    canvas_w=round(width/height*720)
    bundled=Path(__file__).resolve().parent/'assets/fonts/NotoSansCJKsc-Regular.otf'
    font='Noto Sans CJK SC' if bundled.is_file() else 'Microsoft YaHei' if sys.platform=='win32' else 'PingFang SC' if sys.platform=='darwin' else 'DejaVu Sans'
    r,g,b=style.color[1:3],style.color[3:5],style.color[5:7];color=f'&H00{b}{g}{r}'
    lines=['[Script Info]','ScriptType: v4.00+',f'PlayResX: {canvas_w}','PlayResY: 720','WrapStyle: 0','ScaledBorderAndShadow: yes','','[V4+ Styles]',
           'Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding',
           f'Style: Default,{font},{style.size},{color},{color},&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,{style.outline},0,{8 if style.position=="顶部" else 2},20,20,{style.margin},1',
           '','[Events]','Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text']
    for cue in cues:
        # Ignore formatting commands in imported/user text; subtitle content is data.
        text=cue.text.replace('\\','\\\\').replace('{','\\{').replace('}','\\}').replace('\r','').replace('\n',r'\N')
        lines.append(f'Dialogue: 0,{clock(cue.start,2)},{clock(cue.end,2)},Default,,0,0,0,,{text}')
    return '\n'.join(lines)+'\n'


def atomic_text(path, text):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,delete=False) as stream:
        temporary=Path(stream.name);stream.write(text)
    try:os.replace(temporary,path)
    finally:temporary.unlink(missing_ok=True)


def _run(command, folder, stop, log, duration):
    with tempfile.TemporaryFile(mode='w+t',encoding='utf-8',errors='replace') as errors, (folder/'progress.txt').open('w',encoding='utf-8',errors='replace') as progress:
        process=managed_popen(command,cwd=folder,stdout=progress,stderr=errors,**hidden_process_options());reported=-1;last=time.monotonic()
        try:
            while process.poll() is None:
                if stop():raise ProcessingCancelled()
                with (folder/'progress.txt').open('rb') as reader:
                    reader.seek(max(0,reader.seek(0,2)-4000));text=reader.read().decode('utf-8',errors='replace')
                matches=re.findall(r'out_time_us=(\d+)',text)
                if matches:
                    percent=min(99,int(int(matches[-1])/1e6/max(duration,.001)*100))
                    if percent!=reported and time.monotonic()-last>1:log(f'字幕重烧：{percent}%');reported=percent;last=time.monotonic()
                time.sleep(.15)
            if process.returncode:
                errors.seek(0);raise RuntimeError(f'FFmpeg退出码 {process.returncode}：'+errors.read()[-4000:])
        finally:
            if process.poll() is None:
                process.terminate()
                try:process.wait(timeout=3)
                except subprocess.TimeoutExpired:process.kill();process.wait()


_FILTERS = {}

def _has_subtitle_filter(ffmpeg):
    if ffmpeg not in _FILTERS:
        result = subprocess.run([ffmpeg, '-hide_banner', '-filters'], capture_output=True, text=True,
                                encoding='utf-8', errors='replace', timeout=15, **hidden_process_options())
        _FILTERS[ffmpeg] = result.returncode == 0 and bool(re.search(r'\bsubtitles\s+V', result.stdout))
    return _FILTERS[ffmpeg]


def _caption_timeline(folder, cues, style, width, height, duration, stop):
    # Some macOS FFmpeg installations omit libass. Render transparent captions
    # once per cue, then let FFmpeg overlay them at precise timestamps.
    from PIL import Image, ImageDraw, ImageFont
    fonts = [str(Path(__file__).resolve().parent/'assets/fonts/NotoSansCJKsc-Regular.otf'),
             str(Path(os.environ.get('WINDIR', 'C:/Windows'))/'Fonts/msyh.ttc'),
             '/System/Library/Fonts/STHeiti Medium.ttc',
             str(Path(__file__).resolve().parent/'assets/fonts/MaShanZheng-Regular.ttf'),
             '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf']
    font = None
    for path in fonts:
        try:font = ImageFont.truetype(path, max(8, round(style.size*height/720)));break
        except OSError:continue
    if font is None:raise ValueError('未找到可用的字幕字体，请修复程序字体资源')
    blank = folder/'blank.png';Image.new('RGBA',(width,height)).save(blank)
    events = {0.0:blank.name};margin=round(style.margin*height/720);side=max(8,round(width*.035))
    stroke=max(0,round(style.outline*height/720));spacing=max(2,round(height*.008))
    for i,cue in enumerate(cues):
        if stop():raise ProcessingCancelled()
        image=Image.new('RGBA',(width,height));draw=ImageDraw.Draw(image);lines=[]
        for line in cue.text.splitlines():
            current=''
            for char in line:
                if current and draw.textlength(current+char,font=font)>width-2*side-2*stroke:
                    lines.append(current);current=''
                current+=char
            lines.append(current)
        text='\n'.join(lines);box=draw.multiline_textbbox((0,0),text,font=font,spacing=spacing,stroke_width=stroke)
        text_w,text_h=box[2]-box[0],box[3]-box[1]
        if text_h>height-2*margin or text_w>width-2*side:
            raise ValueError(f'第{i+1}条字幕太多，请拆分文本或减小字号')
        x=(width-text_w)/2-box[0];y=(height-margin-text_h if style.position=='底部' else margin)-box[1]
        draw.multiline_text((x,y),text,font=font,fill=style.color,stroke_width=stroke,stroke_fill='#000000',spacing=spacing,align='center')
        name=f'cue-{i:06d}.png';image.save(folder/name)
        events[cue.start]=name;events[cue.end]=blank.name
    rows=sorted(events.items());lines=['ffconcat version 1.0']
    for i,(start,name) in enumerate(rows):
        end=rows[i+1][0] if i+1<len(rows) else max(duration,start)+.001
        lines += [f"file '{name}'",'option framerate 1000',f'duration {end-start:.6f}']
    lines += ["file 'blank.png'",'option framerate 1000']
    timeline=folder/'timeline.txt';timeline.write_text('\n'.join(lines)+'\n',encoding='utf-8')
    return timeline


def burn(source, target, cues, style=Style(), stop=lambda:False, log=lambda _:None):
    source=Path(source).resolve();target=Path(target).resolve()
    if source==target:raise ValueError('输出不能覆盖原视频')
    stamp=source.stat();source_stamp=(stamp.st_size,stamp.st_mtime_ns)
    info=probe(source);validate(cues,info['duration']);style.validate()
    if stop():raise ProcessingCancelled()
    target.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.subtitle-',dir=target.parent) as temp:
        folder=Path(temp);subtitle=folder/'captions.ass';subtitle.write_text(ass(cues,style,info['width'],info['height']),encoding='utf-8')
        staged=folder/'output.mp4'
        ffmpeg=executable('ffmpeg')
        if _has_subtitle_filter(ffmpeg):
            import shutil
            fonts=folder/'fonts';fonts.mkdir()
            resources=Path(__file__).resolve().parent/'assets/fonts'
            for name in ('NotoSansCJKsc-Regular.otf','MaShanZheng-Regular.ttf'):
                if (resources/name).is_file():shutil.copyfile(resources/name,fonts/name)
            inputs=['-i',str(source)]
            filters=['-map','0:v:0','-map','0:a:0?','-vf','subtitles=filename=captions.ass:fontsdir=fonts,scale=trunc(iw/2)*2:trunc(ih/2)*2']
        else:
            log('使用内置字幕字形渲染，正在准备字幕画面…')
            _caption_timeline(folder,cues,style,info['width'],info['height'],info['duration'],stop)
            inputs=['-i',str(source),'-f','concat','-safe','0','-i','timeline.txt']
            filters=['-filter_complex','[0:v][1:v]overlay=eof_action=pass:repeatlast=0,scale=trunc(iw/2)*2:trunc(ih/2)*2[v]',
                     '-map','[v]','-map','0:a:0?']
        command=[ffmpeg,'-hide_banner','-nostdin','-v','error','-y',*inputs,*filters,
                 '-c:v','libx264',*quality_args(max(6,info['bit_rate']/1e6)),
                 '-c:a','aac','-b:a','192k','-movflags','+faststart','-progress','pipe:1',str(staged)]
        def run(args):_run(args,folder,stop,log,info['duration'])
        def check():
            actual=probe(staged)
            if abs(actual['duration']-info['duration'])>.25:raise ValueError('重烧后时长不一致，未替换成片')
            if info['has_audio'] and not actual['has_audio']:raise ValueError('重烧后音轨缺失')
            validate_av_timeline(actual,'字幕成片');return actual
        from .dedup.encoding import encode
        encode(command,run,check,size=(info['width']//2*2,info['height']//2*2),should_stop=stop,log=log)
        if stop():raise ProcessingCancelled()
        current=source.stat()
        if (current.st_size,current.st_mtime_ns)!=source_stamp:raise ValueError('源视频在重烧期间变化，未覆盖原有成片')
        os.replace(staged,target)
    log(f'字幕成片已交付：{target}')
    return target
