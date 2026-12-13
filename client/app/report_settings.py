"""Local reporting defaults, owned transparent marks and portable PNG rendering."""
from __future__ import annotations
import datetime
import hashlib
import json
import math
import tempfile
from decimal import Decimal, InvalidOperation
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps
from .dedup.settings_store import _path as video_settings_path
from .project_store import write_json

FIELDS = ('institution','signatory','signatory_role','investment_wan','actor_pay_percent','report_date','seal','signature','cost_template')
DEFAULTS = dict.fromkeys(FIELDS, '')
DEFAULTS['signatory_role'] = '法定代表人或总编辑'


def directory():
    return video_settings_path().parent / 'reporting'


def validate(values):
    data = {key: str(values.get(key, DEFAULTS[key])).strip() for key in FIELDS}
    for key in ('institution','signatory','signatory_role'):
        if len(data[key])>120:raise ValueError('机构、姓名及职务请控制在120字以内')
    for key, maximum in (('investment_wan', Decimal('1000000000')),('actor_pay_percent', Decimal('100'))):
        if data[key]:
            try:value=Decimal(data[key])
            except InvalidOperation:raise ValueError('投资额和片酬占比须为数字')
            if not value.is_finite() or not 0<=value<=maximum:raise ValueError('投资额须为非负数，片酬占比须在0～100之间')
            data[key]=format(value.normalize(),'f')
    if data['report_date']:
        try:datetime.date.fromisoformat(data['report_date'])
        except ValueError:raise ValueError('填报日期请使用 YYYY-MM-DD；留空自动使用当天')
    for key in ('seal','signature'):
        if data[key] and not Path(data[key]).is_file():raise ValueError('公章或签名文件已移动，请重新导入')
    if data['cost_template']:
        from .report_templates import load
        load(data['cost_template'])
    return data


def load():
    path=directory()/'settings.json'
    if not path.is_file():return dict(DEFAULTS)
    data=json.loads(path.read_text(encoding='utf-8'))
    return validate(data)


def snapshot():
    result=load()
    # The receipt is stable through later retries, even if the defaults change.
    if not result['report_date']:result['report_date']=datetime.date.today().isoformat()
    return result


def save(values):
    data=validate(values);write_json(directory()/'settings.json',data);return data


def import_mark(source, kind):
    if kind not in ('seal','signature'):raise ValueError('未知图片类型')
    source=Path(source)
    with Image.open(source) as original:
        if original.width*original.height>40_000_000:raise ValueError('图片过大，请先缩小到4000万像素以内')
        image=ImageOps.exif_transpose(original).convert('RGBA')
    image.thumbnail((1800,1800),Image.Resampling.LANCZOS)
    import numpy as np
    pixels=np.array(image);rgb=pixels[:,:,:3].astype(float)
    # Fade paper-white; retain red ink, dark strokes and pre-existing alpha.
    strength=np.max(255-rgb,axis=2)
    alpha=(np.clip((strength-18)/42,0,1)*pixels[:,:,3]).astype('uint8')
    pixels[:,:,3]=alpha
    image=Image.fromarray(pixels)
    bounds=image.getbbox()
    if not bounds:raise ValueError('未找到公章或签名笔迹，请选择清晰图片')
    image=image.crop(bounds)
    root=directory()/'marks';root.mkdir(parents=True,exist_ok=True)
    name=hashlib.sha256(image.tobytes()).hexdigest()[:24]+'.png'
    target=root/name
    with tempfile.NamedTemporaryFile(suffix='.png',dir=root,delete=False) as stream:temp=Path(stream.name)
    try:image.save(temp);temp.replace(target)
    finally:temp.unlink(missing_ok=True)
    return str(target.resolve())


def identity(profile):
    data=validate(profile or DEFAULTS)
    stamps={}
    for key in ('seal','signature'):
        if data[key]:
            with Path(data[key]).open('rb') as stream:stamps[key]=hashlib.file_digest(stream,'sha256').hexdigest()
    return hashlib.sha256(json.dumps([data,stamps],ensure_ascii=False,sort_keys=True).encode()).hexdigest()


def _text(draw,text,xy,size,width,fill='#19283e'):
    from .storyboard.workbench_render import _font,_wrap
    font=_font(size);y=xy[1]
    for line in _wrap(str(text),font,width):
        draw.text((xy[0],y),line,font=font,fill=fill);y+=int(size*1.6)
    return y


def render_cost_report(target,title,count,seconds,profile=None):
    data=validate(profile or snapshot())
    if data['cost_template']:
        from .report_templates import render
        return render(data['cost_template'],target,title,count,seconds,data)
    canvas=Image.new('RGB',(1472,2082),'white');d=ImageDraw.Draw(canvas)
    _text(d,'成本配置比例情况报告',(330,140),48,900)
    _text(d,'作品信息与填报资料',(130,270),26,1200,'#637087')
    duration=f'{seconds/60:.2f} 分钟' if seconds is not None else '待填写'
    rows=[('作品名称',title),('集数与总时长',f'{count} 集 / {duration}'),
          ('报审机构',data['institution'] or '待填写'),('总投资额',data['investment_wan']+' 万元' if data['investment_wan'] else '待填写'),
          ('演员总片酬占比',data['actor_pay_percent']+'%' if data['actor_pay_percent'] else '待填写')]
    y=350
    for label,value in rows:
        bottom=max(y+112,_text(d,value,(470,y+26),30,850)+22)
        d.rectangle((130,y,1342,bottom),outline='#c4ccd6',width=2)
        _text(d,label,(158,y+26),29,280);y=bottom
    y+=100
    _text(d,f"{data['signatory_role']}：{data['signatory'] or '待填写'}",(620,y),30,690)
    _text(d,'填报日期：'+(data['report_date'] or datetime.date.today().isoformat()),(620,y+240),30,690)
    for key,box in [('seal',(920,y+50,1280,y+350)),('signature',(630,y+65,930,y+190))]:
        if data[key]:
            with Image.open(data[key]) as mark:
                stamp=ImageOps.contain(mark.convert('RGBA'),(box[2]-box[0],box[3]-box[1]),Image.Resampling.LANCZOS)
                canvas.paste(stamp,(box[0],box[1]),stamp)
    _text(d,'以上资料由填报方提供；未填写项保留待填写。',(130,1910),23,1190,'#65728a')
    path=Path(target);path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix='.png',dir=path.parent,delete=False) as stream:temp=Path(stream.name)
    try:canvas.save(temp);temp.replace(path)
    finally:temp.unlink(missing_ok=True)
    return path
