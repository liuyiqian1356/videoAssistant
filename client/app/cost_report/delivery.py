"""Publish a cost-configuration PNG with the video delivery package."""
from __future__ import annotations

import datetime
import html
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image

from ..browser_capture import capture_png
from ..process_utils import hidden_process_options
from .word_export import export_work_summary


def export_cost_png(source, target, title, count, seconds, template, should_stop, *, reuse_source=True, report_profile=None):
    if should_stop():
        return None
    from .. import report_settings
    profile=report_profile if report_profile is not None else report_settings.snapshot()
    if profile.get('_error'):raise ValueError(profile['_error'])
    profile=report_settings.validate(profile)
    template=Path(template or profile['cost_template']) if template or profile['cost_template'] else None
    profile_id=report_settings.identity(profile)
    marker=target/'.cost-report-state.json'
    import json
    signature=dict(title=title,count=str(count),seconds=seconds,profile=profile_id,
                   template=str(template) if template else '', template_mtime=Path(template).stat().st_mtime_ns if template else 0)
    existing = sorted(target.glob("成本配置_*.png"))
    if existing and marker.is_file():
        try:
            state=json.loads(marker.read_text(encoding='utf-8'))
            selected=target/state.get('file',existing[-1].name)
            if state.get('signature',state)==signature and selected.parent.resolve()==target.resolve() and selected.is_file():return selected
        except ValueError:pass
    supplied = sorted(source.glob("成本配置_*.png"))
    with tempfile.TemporaryDirectory(prefix="cost-report-", dir=target) as folder:
        temp = Path(folder)
        if supplied and template is None and reuse_source and not any(profile.get(k) for k in ('institution','signatory','investment_wan','actor_pay_percent','seal','signature')):
            path = target / supplied[-1].name
            staged = temp / path.name
            with Image.open(supplied[-1]) as image:
                if image.format != "PNG":
                    raise ValueError("源目录成本配置文件不是有效的 PNG")
                image.verify()
            shutil.copyfile(supplied[-1], staged)
        else:
            timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
            path = target / f"成本配置_{timestamp}.png"
            staged = temp / path.name
            if template:
                _render_template(temp, staged, title, count, seconds, template, profile)
            else:
                report_settings.render_cost_report(staged,title,count,seconds,profile)
        if should_stop():
            return None
        staged.replace(path)
        from ..project_store import write_json
        write_json(marker,dict(signature=signature,file=path.name))
        return path


def _render_template(folder, target, title, count, seconds, template, profile=None):
    if Path(template).suffix.lower()=='.json':
        from ..report_templates import render
        return render(template,target,title,count,seconds,profile or {})
    import fitz

    candidates = [
        shutil.which("soffice"),
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
        *(str(Path(os.environ[key]) / "LibreOffice/program/soffice.exe")
          for key in ("ProgramFiles", "ProgramFiles(x86)") if os.environ.get(key)),
    ]
    soffice = next((candidate for candidate in candidates if candidate and Path(candidate).is_file()), None)
    if not soffice:
        raise RuntimeError("将 Word 模板输出为成本配置 PNG 需要 LibreOffice。")
    docx = export_work_summary(folder / "report.docx", title, count, seconds, template, report_profile=profile)
    profile = (folder / "lo-profile").resolve().as_uri()
    result = subprocess.run(
        [soffice, f"-env:UserInstallation={profile}", "--headless", "--convert-to", "pdf",
         "--outdir", str(folder), str(docx)], capture_output=True, timeout=60,
        **hidden_process_options(),
    )
    pdf = folder / "report.pdf"
    if result.returncode or not pdf.is_file():
        raise RuntimeError("Word 模板转 PDF 失败")
    with fitz.open(pdf) as doc:
        pages = [page.get_pixmap(matrix=fitz.Matrix(2, 2)) for page in doc]
        image = Image.new("RGB", (max(page.width for page in pages), sum(page.height for page in pages)), "white")
        offset = 0
        for page in pages:
            image.paste(Image.frombytes("RGB", (page.width, page.height), page.samples), (0, offset))
            offset += page.height
        image.save(target)


def _draft_html(title, count, seconds):
    duration = f"{seconds / 60:.2f} 分钟" if seconds is not None else "待填写"
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>成本配置比例情况报告</title>
<style>
body{{box-sizing:border-box;margin:0;width:1472px;min-height:2082px;padding:190px 150px;background:white;
font:32px/1.7 "PingFang SC","Microsoft YaHei",sans-serif;color:#111}}
h1{{text-align:center;font-size:48px}}table{{width:100%;border-collapse:collapse}}
th,td{{border:1px solid #777;padding:20px;text-align:center;overflow-wrap:anywhere}}
.sign{{margin:180px 0 0 52%}}
</style><h1>成本配置比例情况报告</h1>
<p>微短剧成本配置情况（待填报核实）</p>
<table><tr><th>序号</th><th>微短剧名称</th><th>集数和总时长</th><th>总投资额</th><th>演员总片酬占比</th></tr>
<tr><td>1</td><td>{html.escape(title)}</td><td>{html.escape(count)} 集，总时长 {duration}</td>
<td>待填写</td><td>待填写</td></tr></table>
<div class="sign"><p>报审机构：________________</p><p>法定代表人或总编辑：________________</p><p>填报日期：________________</p></div></html>"""
