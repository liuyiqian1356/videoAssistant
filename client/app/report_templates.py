"""Immutable, verifiable report backgrounds with calibrated overlay fields."""
from __future__ import annotations
import contextlib
import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
import uuid
import zipfile

from PIL import Image,ImageDraw,ImageOps
from .process_utils import hidden_process_options
from .project_store import write_json

SCHEMA='videoassistant.report-template.v1'
FIELDS={'title':'作品名称','episode_count':'集数','duration':'总时长','institution':'报审机构',
        'investment_wan':'总投资额','actor_pay_percent':'演员片酬占比','signatory_role':'签署职务',
        'signatory':'签署姓名','report_date':'填报日期','seal':'公章','signature':'签名'}
ALIASES={'title':('微短剧名称','作品名称','剧名'),'episode_count':('集数',),'duration':('总时长',),
         'institution':('报审机构','制作机构'),'investment_wan':('总投资额',),'actor_pay_percent':('片酬占比','总片酬'),
         'signatory':('签署人','负责人','法定代表人'),'report_date':('填报日期','申请日期')}


def directory():
    from .report_settings import directory as reports
    return reports()/'templates'


def sha(path):
    with Path(path).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()


def validate(value):
    if not isinstance(value,dict) or value.get('schema')!=SCHEMA:raise ValueError('报审模板版本不受支持')
    pages=value.get('pages');fields=value.get('fields')
    if not isinstance(pages,list) or not 1<=len(pages)<=20 or not isinstance(fields,list) or len(fields)>100:raise ValueError('模板页数或字段数量不受支持')
    for index,page in enumerate(pages):
        if page.get('file')!=f'page-{index+1:04d}.png' or not re.fullmatch('[a-f0-9]{64}',str(page.get('sha256',''))):raise ValueError('模板底稿信息无效')
    for field in fields:
        if not isinstance(field,dict) or field.get('key') not in FIELDS:raise ValueError('模板包含未知字段')
        if type(field.get('page')) is not int or not 0<=field['page']<len(pages):raise ValueError('字段页码超出模板范围')
        for key in ('x','y','width','height','fontSize'):
            v=field.get(key)
            if isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v):raise ValueError('字段坐标和字号必须是有限数值')
        if not 0<=field['x']<1 or not 0<=field['y']<1 or not 0<field['width']<=1-field['x']+.000001 or not 0<field['height']<=1-field['y']+.000001:raise ValueError('字段边框超出页面，请调整位置或尺寸')
        if not 4<=field['fontSize']<=100:raise ValueError('字号须为4～100（按1000像素页宽折算）')
        if not re.fullmatch('#[0-9a-fA-F]{6}',str(field.get('color','#111111'))) or field.get('align','left') not in ('left','center','right'):raise ValueError('字段颜色或对齐方式无效')
        if type(field.get('clear',False)) is not bool:raise ValueError('清理底稿选项无效')
    return value


def load(path):
    path=Path(path)
    if path.stat().st_size>1024*1024:raise ValueError('模板描述文件过大')
    value=validate(json.loads(path.read_text(encoding='utf-8')))
    for page in value['pages']:
        image=path.parent/page['file']
        if image.is_symlink() or not image.is_file() or sha(image)!=page['sha256']:raise ValueError('模板底稿缺失或已变化，请重新导入')
        with Image.open(image) as im:
            if im.width*im.height>16_000_000:raise ValueError('模板图片尺寸过大')
            im.verify()
    return value


def field(key,page=0,x=.15,y=.3,width=.6,height=.045):
    return dict(key=key,page=page,x=x,y=y,width=width,height=height,fontSize=20,color='#111111',align='left',clear=False)


def _normalize(source,folder):
    source=Path(source);suffix=source.suffix.lower();texts=[];pages=[]
    if suffix=='.docx':
        candidates=[shutil.which('soffice'),'/Applications/LibreOffice.app/Contents/MacOS/soffice']
        candidates.extend(str(Path(os.environ[p])/'LibreOffice/program/soffice.exe') for p in ('ProgramFiles','ProgramFiles(x86)') if os.environ.get(p))
        office=next((p for p in candidates if p and Path(p).is_file()),None)
        if not office:raise ValueError('导入Word底稿需要LibreOffice，也可先将Word另存为PDF后导入')
        converted=folder/'convert';converted.mkdir()
        # Use a copied, neutral filename; the input is never modified.
        copy=converted/'source.docx';shutil.copyfile(source,copy)
        result=subprocess.run([office,f'-env:UserInstallation={(converted/"profile").resolve().as_uri()}','--headless','--convert-to','pdf','--outdir',str(converted),str(copy)],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=90,**hidden_process_options())
        source=converted/'source.pdf'
        if result.returncode or not source.is_file():raise ValueError('Word底稿转换失败：'+(result.stderr or result.stdout)[-1000:])
        suffix='.pdf'
    if suffix=='.pdf':
        import fitz
        with fitz.open(source) as doc:
            if doc.needs_pass or not 1<=len(doc)<=20:raise ValueError('请导入未加密、1～20页的PDF')
            for index,page in enumerate(doc):
                scale=min(2,3000/max(page.rect.width,page.rect.height))
                pix=page.get_pixmap(matrix=fitz.Matrix(scale,scale),alpha=False)
                path=folder/f'page-{index+1:04d}.png';pix.save(path)
                pages.append(dict(file=path.name,sha256=sha(path)))
                # Preserve native PDF text positions; OCR suggestions are used for images.
                texts.append([(line['bbox'],''.join(span['text'] for span in line['spans'])) for block in page.get_text('dict')['blocks'] if 'lines' in block for line in block['lines']])
                texts[-1]=[([b[0]/page.rect.width,b[1]/page.rect.height,b[2]/page.rect.width,b[3]/page.rect.height],t) for b,t in texts[-1]]
    elif suffix in ('.png','.jpg','.jpeg','.webp','.bmp'):
        with Image.open(source) as im:
            if im.width*im.height>40_000_000:raise ValueError('底稿图片不能超过4000万像素')
            im=ImageOps.exif_transpose(im).convert('RGB');im.thumbnail((2400,3000),Image.Resampling.LANCZOS)
            path=folder/'page-0001.png';im.save(path)
        pages=[dict(file=path.name,sha256=sha(path))];texts=[[]]
    else:raise ValueError('支持PDF、Word、PNG、JPG、WEBP底稿或模板ZIP包')
    return pages,texts


def suggestions(texts):
    result=[];used=set()
    for page,lines in enumerate(texts):
        for box,text in lines:
            for key,labels in ALIASES.items():
                if key in used or not any(label in text for label in labels):continue
                x=min(.85,max(.03,box[2]+.015));y=max(0,min(.95,box[1]))
                result.append(field(key,page,x,y,min(.4,.98-x),min(.05,1-y)));used.add(key)
    return result


class Store:
    def __init__(self,root=None):
        self.root=Path(root or directory());self.root.mkdir(parents=True,exist_ok=True)
        with self.db() as db:db.execute('CREATE TABLE IF NOT EXISTS templates(id TEXT PRIMARY KEY,name TEXT UNIQUE COLLATE NOCASE,enabled INTEGER,current TEXT,updated REAL)')
    @contextlib.contextmanager
    def db(self):
        db=sqlite3.connect(self.root/'library.sqlite3',timeout=5)
        try:
            with db:yield db
        finally:db.close()
    def list(self):
        with self.db() as db:return [dict(id=r[0],name=r[1],enabled=bool(r[2]),path=str(self.root/r[3])) for r in db.execute('SELECT id,name,enabled,current FROM templates ORDER BY updated DESC')]
    def import_file(self,source,name):
        source=Path(source)
        if not isinstance(name,str) or not name.strip() or len(name)>80:raise ValueError('模板名称需为1～80个字符')
        if source.stat().st_size>100*1024*1024:raise ValueError('底稿文件不能超过100MB')
        key=uuid.uuid4().hex;version=uuid.uuid4().hex;folder=self.root/key/version;folder.mkdir(parents=True)
        try:
            if source.suffix.lower()=='.zip':
                with zipfile.ZipFile(source) as z:
                    members=z.infolist()
                    if len(members)>21 or sum(m.file_size for m in members)>100*1024*1024 or any(m.file_size>30*1024*1024 for m in members):raise ValueError('模板压缩包大小或文件数量超限')
                    if len({m.filename for m in members})!=len(members):raise ValueError('模板包包含重复文件名')
                    if z.testzip() is not None:raise ValueError('模板压缩包损坏')
                    for member in members:
                        if member.filename!='template.json' and not re.fullmatch(r'page-\d{4}\.png',member.filename):raise ValueError('模板包含不支持的文件路径')
                        (folder/member.filename).write_bytes(z.read(member))
                value=load(folder/'template.json');value=dict(value,name=name.strip())
            else:
                pages,texts=_normalize(source,folder)
                value=dict(schema=SCHEMA,name=name.strip(),pages=pages,fields=suggestions(texts))
            write_json(folder/'template.json',validate(value));load(folder/'template.json')
            with self.db() as db:db.execute('INSERT INTO templates VALUES(?,?,?,?,?)',(key,name.strip(),1,str((folder/'template.json').relative_to(self.root)),time.time()))
        except BaseException:
            shutil.rmtree(folder,ignore_errors=True);raise
        return key
    def save(self,key,fields):
        row=next((r for r in self.list() if r['id']==key),None)
        if row is None:raise ValueError('模板不存在')
        old=Path(row['path']);value=dict(load(old),fields=fields)
        validate(value);folder=self.root/key/uuid.uuid4().hex;folder.mkdir(parents=True)
        try:
            for page in value['pages']:shutil.copyfile(old.parent/page['file'],folder/page['file'])
            write_json(folder/'template.json',value);load(folder/'template.json')
            with self.db() as db:db.execute('UPDATE templates SET current=?,updated=? WHERE id=?',(str((folder/'template.json').relative_to(self.root)),time.time(),key))
        except BaseException:shutil.rmtree(folder,ignore_errors=True);raise
        return folder/'template.json'
    def enable(self,key,enabled):
        with self.db() as db:db.execute('UPDATE templates SET enabled=?,updated=? WHERE id=?',(int(bool(enabled)),time.time(),key))
    def export(self,key,target):
        row=next((r for r in self.list() if r['id']==key),None)
        if not row:raise ValueError('模板不存在')
        path=Path(row['path']);data=load(path);target=Path(target)
        if target.resolve().is_relative_to(self.root.resolve()):raise ValueError('请导出到模板库以外的目录')
        target.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.NamedTemporaryFile(suffix='.zip',dir=target.parent,delete=False) as f:temp=Path(f.name)
        try:
            with zipfile.ZipFile(temp,'w',compression=zipfile.ZIP_DEFLATED) as z:
                z.write(path,'template.json')
                for p in data['pages']:z.write(path.parent/p['file'],p['file'])
            with zipfile.ZipFile(temp) as z:
                if z.testzip() is not None:raise ValueError('模板导出CRC校验失败')
            temp.replace(target)
        finally:temp.unlink(missing_ok=True)
        return target


def values(title,count,seconds,profile):
    data={key:str(profile.get(key,'') or '待填写') for key in FIELDS}
    data.update(title=title,episode_count=str(count),duration=f'{seconds/60:.2f} 分钟' if seconds is not None else '待填写')
    if profile.get('investment_wan'):data['investment_wan']=str(profile['investment_wan'])+' 万元'
    if profile.get('actor_pay_percent'):data['actor_pay_percent']=str(profile['actor_pay_percent'])+'%'
    return data


def render_pages(path,title,count,seconds,profile,*,fields=None,preview=False,only_page=None):
    data=load(path);fields=data['fields'] if fields is None else fields;validate(dict(data,fields=fields))
    if not fields and not preview:raise ValueError('模板尚未校准任何字段，请在模板库添加并保存字段')
    from .storyboard.workbench_render import _font,_wrap
    text=values(title,count,seconds,profile);result=[]
    for index,page in enumerate(data['pages']):
        if only_page is not None and index!=only_page:continue
        with Image.open(Path(path).parent/page['file']) as im:canvas=im.convert('RGB')
        draw=ImageDraw.Draw(canvas);width,height=canvas.size
        for item in fields:
            if item['page']!=index:continue
            x,y,w,h=[round(item[k]*(width if k in ('x','width') else height)) for k in ('x','y','width','height')]
            if min(w,h)<2:raise ValueError('字段边框太小：'+FIELDS[item['key']])
            if item.get('clear'):draw.rectangle((x,y,x+w,y+h),fill='white')
            if item['key'] in ('seal','signature'):
                image=profile.get(item['key'])
                if image:
                    with Image.open(image) as im:mark=ImageOps.contain(im.convert('RGBA'),(w,h),Image.Resampling.LANCZOS)
                    canvas.paste(mark,(x+(w-mark.width)//2,y+(h-mark.height)//2),mark)
                elif preview:draw.rectangle((x,y,x+w,y+h),outline='#cbd5e1');draw.text((x,y),FIELDS[item['key']]+'（预览占位）',font=_font(max(10,round(width*.015))),fill='#64748b')
                continue
            size=max(6,round(item['fontSize']*width/1000));value=text[item['key']]
            while size>=6:
                font=_font(size);lines=_wrap(value,font,w);line_height=math.ceil(size*1.35)
                if len(lines)*line_height<=h:break
                size-=1
            else:raise ValueError('字段文字放不下，请扩大边框：'+FIELDS[item['key']])
            for line in lines:
                line_width=draw.textlength(line,font=font);shift=(w-line_width)/2 if item.get('align')=='center' else w-line_width if item.get('align')=='right' else 0
                draw.text((x+shift,y),line,font=font,fill=item.get('color','#111111'));y+=line_height
        result.append(canvas)
    return result


def render(path,target,title,count,seconds,profile):
    pages=render_pages(path,title,count,seconds,profile)
    width=max(p.width for p in pages);height=sum(p.height for p in pages)
    if width*height>64_000_000:raise ValueError('合并模板图片超过6400万像素，请减少模板页数')
    image=Image.new('RGB',(width,height),'white');y=0
    for page in pages:image.paste(page,(0,y));y+=page.height
    target=Path(target);target.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix='.png',dir=target.parent,delete=False) as f:temp=Path(f.name)
    try:image.save(temp);temp.replace(target)
    finally:temp.unlink(missing_ok=True)
    return target


def locate_fields(path,page=0):
    """Optional OCR suggestions for raster backgrounds; always review the boxes."""
    import numpy as np
    from rapidocr import RapidOCR
    data=load(path)
    with Image.open(Path(path).parent/data['pages'][page]['file']) as im:
        image=im.convert('RGB');w,h=image.size
        result=RapidOCR()(np.asarray(image))
    if hasattr(result,'boxes'):
        boxes=result.boxes;words=result.txts
    else:
        rows=result[0] if isinstance(result,tuple) else result
        boxes=[row[0] for row in rows or []];words=[row[1] for row in rows or []]
    lines=[]
    if boxes is not None:
        for box,text in zip(boxes,words):
            xs=[float(p[0]) for p in box];ys=[float(p[1]) for p in box]
            lines.append(([min(xs)/w,min(ys)/h,max(xs)/w,max(ys)/h],str(text)))
    found=suggestions([lines])
    for item in found:item['page']=page
    return found
