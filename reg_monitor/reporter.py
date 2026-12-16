# -*- coding: utf-8 -*-
"""HTML、Word、Excel报告输出。报告面向航空公司驻柬运营合规岗位。"""
import os, html
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH

def compute_report_stats(source_logs, raw_count, dup_count, items):
    formal={"法律","王令","次级法令","部长令","通告","官方通知","官方文件"}
    regs=[x for x in items if x.get("doc_category_cn") in formal and not x.get("is_event")]
    return {
        "total_scanned_pages":raw_count,"formal_regulations_count":len(regs),
        "new_regulations_count":sum(1 for x in regs if "已获取正文" in x.get("verification_status","")),
        "policy_dynamics_count":len(items)-len(regs),"duplicate_filtered_count":dup_count,
        "unverified_count":sum(1 for x in items if "待人工核实" in x.get("verification_status","")),
        "p0_count":sum(1 for x in items if x.get("priority")=="P0"),
        "p1_count":sum(1 for x in items if x.get("priority")=="P1"),
        "p2_p3_count":sum(1 for x in items if x.get("priority") in ("P2","P3")),
        "final_kept_count":len(items),
    }

def _e(v):
    return html.escape(str(v if v is not None else ""))

def generate_html_report(output_path,period_str,stats,source_logs,items):
    os.makedirs(os.path.dirname(output_path) or ".",exist_ok=True)
    colors={"P0":("#b91c1c","#fef2f2"),"P1":("#b45309","#fffbeb"),"P2":("#1d4ed8","#eff6ff"),"P3":("#475569","#f1f5f9")}
    cards=[]
    if not items:
        cards.append("<p>本监测周期内未发现符合筛选条件的新增法规或实质性监管动态。</p>")
    for n,it in enumerate(items,1):
        p=it.get("priority","P3"); fg,bg=colors.get(p,colors["P3"])
        action=it.get("action_required","") or "暂未形成具体行动要求。"
        cards.append(f"""
        <article style="border:1px solid #e2e8f0;border-left:5px solid {fg};border-radius:8px;padding:16px;margin:14px 0;background:white">
          <div style="display:flex;justify-content:space-between"><b style="color:{fg};background:{bg};padding:4px 9px">{p} · {_e(it.get('domain',''))}</b><small>{_e(it.get('verification_status','待核实'))}</small></div>
          <h3>{n}. {_e(it.get('cn_title','待生成中文标题'))}</h3>
          <p class="meta">发布机构：{_e(it.get('source_name',''))}　|　文件性质：{_e(it.get('doc_category_cn',''))}　|　文号：{_e(it.get('doc_number','待核实'))}<br>
          发布日期：{_e(it.get('publish_date','待核实'))}　|　生效日期：{_e(it.get('effective_date','待核实'))}</p>
          <p><b>中文内容摘要：</b>{_e(it.get('core_summary',''))}</p>
          <p><b>航空业务影响：</b>{_e(it.get('ca_impact',''))}</p>
          <p><b>建议处理：</b>{_e(action)}</p>
          <p><a href="{_e(it.get('url','#'))}" target="_blank" rel="noopener">查阅官方原文</a></p>
        </article>""")
    source_rows="".join(f"<tr><td>{_e(s.get('source_id'))}</td><td>{_e(s.get('source_name'))}</td><td>{_e(s.get('status'))}</td><td>{s.get('raw_links_scanned',0)}</td><td>{s.get('items_fetched',0)}</td><td>{_e(s.get('error_detail',''))}</td></tr>" for s in source_logs)
    html_doc=f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>柬埔寨航空业法规与政策动态</title>
<style>body{{font-family:Arial,'Microsoft YaHei',sans-serif;background:#f1f5f9;color:#172033;margin:0;padding:20px}}main{{max-width:1000px;margin:auto;background:#fff;padding:28px;border-radius:12px}}h1{{color:#8f1d1d;font-size:24px}}h2{{border-left:4px solid #991b1b;padding-left:10px}}.meta,small{{color:#64748b;font-size:13px}}.stats{{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px}}.stat{{background:#f8fafc;padding:12px;border:1px solid #e2e8f0;border-radius:8px}}table{{width:100%;border-collapse:collapse;font-size:13px}}td,th{{border:1px solid #cbd5e1;padding:8px;text-align:left}}th{{background:#f1f5f9}}a{{color:#1d4ed8}}</style></head>
<body><main><h1>柬埔寨航空业法规与政策动态</h1><p class="meta">监测周期：{_e(period_str)}　|　生成时间：{_e(__import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M'))}（柬埔寨时间）</p>
<div class="stats">
<div class="stat">有效法规文件<br><b>{stats['formal_regulations_count']}</b></div><div class="stat">P0紧急事项<br><b>{stats['p0_count']}</b></div>
<div class="stat">P1重点事项<br><b>{stats['p1_count']}</b></div><div class="stat">一般动态<br><b>{stats['policy_dynamics_count']}</b></div>
<div class="stat">待人工核实<br><b>{stats['unverified_count']}</b></div><div class="stat">去重剔除<br><b>{stats['duplicate_filtered_count']}</b></div></div>
<h2>一、法规与监管动态</h2>{''.join(cards)}
<h2>二、官方信源巡检情况</h2><table><thead><tr><th>信源</th><th>机构</th><th>状态</th><th>扫描链接</th><th>有效页面</th><th>说明</th></tr></thead><tbody>{source_rows}</tbody></table>
<p class="meta">说明：自动监测结果用于线索发现，不替代官方原文核验或公司法务/合规审查。未获取正文的项目不得据标题推断具体义务。</p></main></body></html>"""
    with open(output_path,"w",encoding="utf-8") as f: f.write(html_doc)

def generate_word_report(output_path,period_str,stats,source_logs,items):
    os.makedirs(os.path.dirname(output_path) or ".",exist_ok=True)
    doc=Document()
    p=doc.add_heading("柬埔寨航空业法规与政策动态",0); p.alignment=WD_ALIGN_PARAGRAPH.CENTER
    p=doc.add_paragraph(f"监测周期：{period_str}"); p.alignment=WD_ALIGN_PARAGRAPH.CENTER
    doc.add_heading("一、监测概况",1)
    t=doc.add_table(rows=2,cols=6); t.style="Table Grid"
    headers=["有效法规","新增正文","一般动态","去重剔除","待核实","P0事项"]
    vals=[stats["formal_regulations_count"],stats["new_regulations_count"],stats["policy_dynamics_count"],stats["duplicate_filtered_count"],stats["unverified_count"],stats["p0_count"]]
    for i,v in enumerate(headers): t.cell(0,i).text=v; t.cell(1,i).text=str(vals[i])
    doc.add_heading("二、法规与监管动态",1)
    if not items: doc.add_paragraph("本监测周期内未发现符合筛选条件的新增法规或实质性监管动态。")
    for i,it in enumerate(items,1):
        doc.add_heading(f"{i}. [{it.get('priority','P3')}] {it.get('cn_title','待生成中文标题')}",2)
        doc.add_paragraph(f"发布机构：{it.get('source_name','')} | 文件性质：{it.get('doc_category_cn','')} | 文号：{it.get('doc_number','待核实')} | 发布日期：{it.get('publish_date','待核实')} | 生效日期：{it.get('effective_date','待核实')}")
        doc.add_paragraph(f"中文内容摘要：{it.get('core_summary','')}")
        doc.add_paragraph(f"航空业务影响：{it.get('ca_impact','')}")
        doc.add_paragraph(f"建议处理：{it.get('action_required','')}")
        doc.add_paragraph(f"官方原文：{it.get('url','')}")
    doc.add_heading("三、信源巡检情况",1)
    t=doc.add_table(rows=1,cols=5); t.style="Table Grid"
    for j,h in enumerate(["信源","机构","状态","有效页面","说明"]): t.cell(0,j).text=h
    for s in source_logs:
        row=t.add_row().cells
        for j,v in enumerate([s.get("source_id",""),s.get("source_name",""),s.get("status",""),s.get("items_fetched",0),s.get("error_detail","")]): row[j].text=str(v)
    doc.save(output_path)

def generate_excel_ledger(output_path,period_str,items):
    os.makedirs(os.path.dirname(output_path) or ".",exist_ok=True)
    wb=Workbook(); ws=wb.active; ws.title="法规动态台账"
    cols=["序号","等级","监测周期","监管领域","发布机构","文件性质","文号","发布日期","生效日期","中文标题","原文标题","核验状态","中文摘要","航空业务影响","建议处理","官方链接"]
    ws.append(cols)
    for i,it in enumerate(items,1):
        ws.append([i,it.get("priority","P3"),period_str,it.get("domain",""),it.get("source_name",""),it.get("doc_category_cn",""),it.get("doc_number","待核实"),it.get("publish_date","待核实"),it.get("effective_date","待核实"),it.get("cn_title",""),it.get("title",""),it.get("verification_status",""),it.get("core_summary",""),it.get("ca_impact",""),it.get("action_required",""),it.get("url","")])
    fill=PatternFill("solid",fgColor="8F1D1D")
    for c in ws[1]:
        c.fill=fill; c.font=Font(color="FFFFFF",bold=True); c.alignment=Alignment(horizontal="center",vertical="center",wrap_text=True)
    for row in ws.iter_rows(min_row=2):
        p=row[1].value; color={"P0":"FECACA","P1":"FDE68A","P2":"BFDBFE","P3":"E2E8F0"}.get(p,"FFFFFF")
        for c in row:
            c.fill=PatternFill("solid",fgColor=color); c.alignment=Alignment(vertical="top",wrap_text=True)
    widths=[8,10,24,20,28,16,16,14,14,42,42,22,60,55,60,45]
    for i,w in enumerate(widths,1): ws.column_dimensions[ws.cell(1,i).column_letter].width=w
    ws.freeze_panes="A2"; ws.auto_filter.ref=ws.dimensions
    wb.save(output_path)
