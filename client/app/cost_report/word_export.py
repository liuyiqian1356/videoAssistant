"""Renders a list of CostEntry into a .docx report via python-docx."""
from __future__ import annotations

import datetime
from pathlib import Path

from docx import Document
from docx.shared import Pt

from .models import CostEntry
from .service import grand_total, totals_by_category


def export_docx(entries: list[CostEntry], out_path, title: str = "成本配置报告", template_path=None, *, report_profile=None) -> Path:
    # The selected .docx supplies the page styling and any cover/instructions;
    # generated report content is appended after its existing template content.
    doc = Document(str(template_path)) if template_path else Document()
    doc.add_heading(title, level=1)
    doc.add_paragraph(f"生成时间：{datetime.datetime.now().strftime('%Y-%m-%d %H:%M')}")

    table = doc.add_table(rows=1, cols=4)
    table.style = "Light Grid Accent 1"
    hdr = table.rows[0].cells
    hdr[0].text, hdr[1].text, hdr[2].text, hdr[3].text = "日期", "类别", "说明", "金额"

    for e in sorted(entries, key=lambda x: x.date):
        row = table.add_row().cells
        row[0].text = e.date
        row[1].text = e.category
        row[2].text = e.description
        row[3].text = f"{e.amount:.2f} {e.currency}"

    doc.add_paragraph("")
    doc.add_heading("分类汇总", level=2)
    for cat, total in sorted(totals_by_category(entries).items()):
        doc.add_paragraph(f"{cat}：{total:.2f}")

    doc.add_paragraph("")
    p = doc.add_paragraph()
    run = p.add_run(f"总计：{grand_total(entries):.2f}")
    run.bold = True
    run.font.size = Pt(14)

    if report_profile is not None:_append_profile(doc,report_profile)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_path))
    return out_path


def export_work_summary(out_path, title, episode_count, duration_seconds, template_path=None, *, report_profile=None) -> Path:
    """Prepare a work-specific draft, leaving unverified financial fields open."""
    from .. import report_settings
    profile = report_profile if report_profile is not None else report_settings.snapshot()
    if profile.get('_error'):raise ValueError(profile['_error'])
    profile = report_settings.validate(profile)
    selected=template_path or profile.get('cost_template')
    if selected and Path(selected).suffix.lower()=='.json':
        import io
        from ..report_templates import render_pages
        from docx.shared import Inches
        doc=Document()
        for index,image in enumerate(render_pages(selected,title,episode_count,duration_seconds,profile)):
            if index:doc.add_page_break()
            stream=io.BytesIO();image.save(stream,format='PNG');stream.seek(0);doc.add_picture(stream,width=Inches(6.2))
        Path(out_path).parent.mkdir(parents=True,exist_ok=True);doc.save(str(out_path));return Path(out_path)
    doc = Document(str(template_path)) if template_path else Document()
    heading = doc.add_heading("成本配置比例情况报告", level=1)
    heading.alignment = 1
    doc.add_paragraph("微短剧成本配置情况（待填报核实）")
    table = doc.add_table(rows=2, cols=5)
    table.style = "Table Grid"
    for cell, value in zip(table.rows[0].cells, ("序号", "微短剧名称", "集数和总时长", "总投资额", "演员总片酬占比")):
        cell.text = value
    duration = f"{duration_seconds / 60:.2f} 分钟" if duration_seconds is not None else "待填写"
    for cell, value in zip(table.rows[1].cells, ("1", title, f"{episode_count} 集，总时长 {duration}", (profile["investment_wan"]+" 万元") if profile["investment_wan"] else "待填写", (profile["actor_pay_percent"]+" %") if profile["actor_pay_percent"] else "待填写")):
        cell.text = value
    _append_profile(doc,profile)
    Path(out_path).parent.mkdir(parents=True,exist_ok=True)
    doc.save(str(out_path))
    return Path(out_path)


def _append_profile(doc,profile):
    from .. import report_settings
    from docx.shared import Inches
    profile=profile if profile is not None else report_settings.snapshot()
    if profile.get('_error'):raise ValueError(profile['_error'])
    p=report_settings.validate(profile)
    doc.add_paragraph('报审机构：'+(p['institution'] or '待填写'))
    doc.add_paragraph(f"总投资额：{p['investment_wan'] or '待填写'} 万元；演员总片酬占比：{p['actor_pay_percent'] or '待填写'} %")
    doc.add_paragraph(p['signatory_role']+'：'+(p['signatory'] or '待填写'))
    for key,width in [('signature',1.5),('seal',1.6)]:
        if p[key]:doc.add_picture(p[key],width=Inches(width))
    doc.add_paragraph('填报日期：'+(p['report_date'] or datetime.date.today().isoformat()))
