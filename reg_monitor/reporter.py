# -*- coding: utf-8 -*-
"""
reg_monitor/reporter.py - V2.0
Generates HTML Report, Word (.docx) Weekly Compliance Report, and Excel (.xlsx) Ledger
"""

import os
from datetime import datetime
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from docx import Document
from docx.shared import Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH


def compute_report_stats(source_logs: list, raw_count: int, dup_count: int, analyzed_items: list) -> dict:
    formal_types = ("法律", "王令", "次级法令", "部长令", "通告", "官方PDF文件")
    formal_regs = [x for x in analyzed_items if any(t in x.get("doc_category_cn", "") for t in formal_types)]
    policy_news = [x for x in analyzed_items if x not in formal_regs]
    unverified = [x for x in analyzed_items if "待人工核实" in x.get("verification_status", "")]
    p0_items = [x for x in analyzed_items if x.get("priority") == "P0"]
    p1_items = [x for x in analyzed_items if x.get("priority") == "P1"]
    p2_items = [x for x in analyzed_items if x.get("priority") == "P2"]
    p3_items = [x for x in analyzed_items if x.get("priority") == "P3"]

    return {
        "total_scanned_pages": raw_count,
        "formal_regulations_count": len(formal_regs),
        "new_regulations_count": len([x for x in formal_regs if "已获取正文" in x.get("verification_status", "")]),
        "policy_dynamics_count": len(policy_news),
        "duplicate_filtered_count": dup_count,
        "unverified_count": len(unverified),
        "p0_count": len(p0_items),
        "p1_count": len(p1_items),
        "p2_p3_count": len(p2_items) + len(p3_items),
        "final_kept_count": len(analyzed_items),
    }


def generate_html_report(output_path: str, period_str: str, stats: dict, source_logs: list, items: list):
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    badge_colors = {
        "P0": ("#dc2626", "#fef2f2"),
        "P1": ("#d97706", "#fffbeb"),
        "P2": ("#2563eb", "#eff6ff"),
        "P3": ("#4b5563", "#f3f4f6"),
    }

    cards_html = []
    if not items:
        cards_html.append(
            '<div style="padding:24px;background:#f8fafc;border:1px solid #cbd5e1;border-radius:8px;text-align:center;color:#475569;">'
            '本监测周期（近7天）内，已监测信源暂未发现新的有效法律法规或实质性政策调整。</div>'
        )
    else:
        for idx, it in enumerate(items, 1):
            prio = it.get("priority", "P3")
            fg, bg = badge_colors.get(prio, ("#4b5563", "#f3f4f6"))
            cards_html.append(f"""
            <div style="border:1px solid #e2e8f0;border-left:5px solid {fg};border-radius:8px;padding:16px;margin-bottom:16px;background:#ffffff;">
              <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
                <span style="background:{bg};color:{fg};font-weight:700;padding:3px 10px;border-radius:4px;font-size:13px;">{prio} | {it.get("domain","合规监测")}</span>
                <span style="font-size:12px;color:#64748b;">核验状态：{it.get("verification_status","待核实")}</span>
              </div>
              <h3 style="margin:6px 0;font-size:16px;color:#0f172a;">{idx}. {it.get("cn_title","")}</h3>
              <div style="font-size:12px;color:#64748b;margin-bottom:10px;">
                原文标题：{it.get("title","")} | 发布机构：{it.get("source_name","")} | 文件性质：{it.get("doc_category_cn","")} | 文号：{it.get("doc_number","待核实")} | 发布日期：{it.get("publish_date","待核实")} | 生效日期：{it.get("effective_date","待核实")}
              </div>
              <p style="margin:6px 0;font-size:14px;color:#1e293b;line-height:1.6;"><strong>核心条款与中文译述：</strong>{it.get("core_summary","")}</p>
              <p style="margin:6px 0;font-size:14px;color:#1e293b;line-height:1.6;"><strong>对国航金边营业部影响：</strong>{it.get("ca_impact","")}</p>
              <p style="margin:6px 0;font-size:14px;color:#0f766e;line-height:1.6;"><strong>建议合规措施：</strong>{it.get("action_required","")}</p>
              <div style="margin-top:8px;"><a href="{it.get("url","#")}" target="_blank" style="font-size:13px;color:#2563eb;text-decoration:none;">查看官方原始链接 &rarr;</a></div>
            </div>
            """)

    src_rows = []
    for s in source_logs:
        src_rows.append(
            f"<tr><td style='padding:8px;border:1px solid #e2e8f0;'>{s.get('source_id')}</td>"
            f"<td style='padding:8px;border:1px solid #e2e8f0;'>{s.get('source_name')}</td>"
            f"<td style='padding:8px;border:1px solid #e2e8f0;'>{s.get('status')}</td>"
            f"<td style='padding:8px;border:1px solid #e2e8f0;'>{s.get('raw_links_scanned',0)}</td>"
            f"<td style='padding:8px;border:1px solid #e2e8f0;'>{s.get('items_fetched',0)}</td>"
            f"<td style='padding:8px;border:1px solid #e2e8f0;'>{s.get('error_detail','')}</td></tr>"
        )

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<title>柬埔寨法律法规动态与驻柬航司合规周报 ({period_str})</title>
</head>
<body style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'PingFang SC','Microsoft YaHei',sans-serif;background:#f1f5f9;margin:0;padding:20px;color:#0f172a;">
  <div style="max-width:960px;margin:0 auto;background:#ffffff;padding:28px;border-radius:12px;box-shadow:0 2px 10px rgba(0,0,0,0.06);">
    <div style="border-bottom:2px solid #b91c1c;padding-bottom:14px;margin-bottom:20px;">
      <h1 style="margin:0;font-size:22px;color:#991b1b;">柬埔寨法律法规动态与驻柬航司合规周报（V2.0 精准过滤版）</h1>
      <p style="margin:6px 0 0;font-size:13px;color:#475569;">适用主体：中国国际航空股份有限公司金边营业部 | 监测周期：{period_str}（仅收录本周最新动态）</p>
    </div>

    <div style="display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:24px;">
      <div style="background:#f8fafc;padding:12px;border-radius:8px;border:1px solid #e2e8f0;">
        <div style="font-size:12px;color:#64748b;">本期有效法规文件</div>
        <div style="font-size:22px;font-weight:700;color:#0f172a;">{stats['formal_regulations_count']}</div>
      </div>
      <div style="background:#fef2f2;padding:12px;border-radius:8px;border:1px solid #fecaca;">
        <div style="font-size:12px;color:#991b1b;">P0 立即处理预警</div>
        <div style="font-size:22px;font-weight:700;color:#dc2626;">{stats['p0_count']}</div>
      </div>
      <div style="background:#fffbeb;padding:12px;border-radius:8px;border:1px solid #fde68a;">
        <div style="font-size:12px;color:#92400e;">P1 重点关注事项</div>
        <div style="font-size:22px;font-weight:700;color:#d97706;">{stats['p1_count']}</div>
      </div>
      <div style="background:#f8fafc;padding:12px;border-radius:8px;border:1px solid #e2e8f0;">
        <div style="font-size:12px;color:#64748b;">政策动态 / 剔除重复</div>
        <div style="font-size:22px;font-weight:700;color:#334155;">{stats['policy_dynamics_count']} / {stats['duplicate_filtered_count']}</div>
      </div>
    </div>

    <h2 style="font-size:17px;border-left:4px solid #b91c1c;padding-left:10px;margin-bottom:14px;">一、本周有效法规与合规动态详情</h2>
    {"".join(cards_html)}

    <h2 style="font-size:17px;border-left:4px solid #334155;padding-left:10px;margin:24px 0 12px;">二、8大官方信源健康与深度巡检状态</h2>
    <table style="width:100%;border-collapse:collapse;font-size:13px;">
      <thead>
        <tr style="background:#f1f5f9;text-align:left;">
          <th style="padding:8px;border:1px solid #e2e8f0;">信源ID</th>
          <th style="padding:8px;border:1px solid #e2e8f0;">机构名称</th>
          <th style="padding:8px;border:1px solid #e2e8f0;">巡检状态</th>
          <th style="padding:8px;border:1px solid #e2e8f0;">扫描链接数</th>
          <th style="padding:8px;border:1px solid #e2e8f0;">本周有效捕获</th>
          <th style="padding:8px;border:1px solid #e2e8f0;">诊断说明</th>
        </tr>
      </thead>
      <tbody>{"".join(src_rows)}</tbody>
    </table>
  </div>
</body>
</html>"""
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)


def generate_word_report(output_path: str, period_str: str, stats: dict, source_logs: list, items: list):
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    doc = Document()

    title = doc.add_heading("柬埔寨法律法规动态与驻柬航司合规周报", level=0)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER

    meta = doc.add_paragraph(f"报送单位：中国国际航空金边营业部  |  监测周期：{period_str}（近7天最新动态）")
    meta.alignment = WD_ALIGN_PARAGRAPH.CENTER

    doc.add_heading("一、本期合规监测统计概览", level=1)
    stat_table = doc.add_table(rows=2, cols=6)
    stat_table.style = "Table Grid"
    headers = ["有效法规数", "新增已核实法规", "一般政策动态", "自动去重剔除", "待人工核实", "P0紧急预警"]
    vals = [
        str(stats["formal_regulations_count"]),
        str(stats["new_regulations_count"]),
        str(stats["policy_dynamics_count"]),
        str(stats["duplicate_filtered_count"]),
        str(stats["unverified_count"]),
        str(stats["p0_count"]),
    ]
    for i, h in enumerate(headers):
        stat_table.cell(0, i).text = h
        stat_table.cell(1, i).text = vals[i]

    doc.add_heading("二、本周有效法规与合规条款研判", level=1)
    if not items:
        doc.add_paragraph("本监测周期（近7天）内，已监测的柬埔寨官方监管部门暂未发布新的有效法律法规或强制性合规通知。")
    else:
        for idx, it in enumerate(items, 1):
            p_head = doc.add_heading(f"{idx}. [{it.get('priority','P3')}] {it.get('cn_title','')}", level=2)
            p_info = doc.add_paragraph()
            p_info.add_run(
                f"发布机构：{it.get('source_name','')}  |  文件性质：{it.get('doc_category_cn','')}  |  "
                f"文号：{it.get('doc_number','待核实')}  |  发布日期：{it.get('publish_date','待核实')}  |  "
                f"生效日期：{it.get('effective_date','待核实')}  |  核验状态：{it.get('verification_status','')}"
            ).bold = True

            doc.add_paragraph(f"【核心内容与译述】{it.get('core_summary','')}")
            doc.add_paragraph(f"【对国航金边营业部影响】{it.get('ca_impact','')}")
            doc.add_paragraph(f"【建议合规措施】{it.get('action_required','')}")
            doc.add_paragraph(f"【官方原始链接】{it.get('url','')}")

    doc.add_heading("三、官方信源巡检状态明细", level=1)
    s_table = doc.add_table(rows=1, cols=5)
    s_table.style = "Table Grid"
    s_headers = ["信源ID", "监管机构", "状态", "本周有效捕获", "诊断备注"]
    for i, h in enumerate(s_headers):
        s_table.cell(0, i).text = h
    for s in source_logs:
        row = s_table.add_row().cells
        row[0].text = str(s.get("source_id", ""))
        row[1].text = str(s.get("source_name", ""))
        row[2].text = str(s.get("status", ""))
        row[3].text = str(s.get("items_fetched", 0))
        row[4].text = str(s.get("error_detail", ""))

    doc.save(output_path)


def generate_excel_ledger(output_path: str, period_str: str, items: list):
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "本周法规合规台账"

    columns = [
        "序号", "预警等级", "监测周期", "业务归属领域", "发布机构", "文件性质",
        "文件编号", "发布日期", "生效日期", "中文文件名称", "原始标题",
        "核验状态", "核心条款译述", "对国航金边营业部影响", "建议措施", "官方链接"
    ]
    ws.append(columns)

    header_fill = PatternFill(start_color="991B1B", end_color="991B1B", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)
    for col_idx in range(1, len(columns) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    for idx, it in enumerate(items, 1):
        ws.append([
            idx,
            it.get("priority", "P3"),
            period_str,
            it.get("domain", ""),
            it.get("source_name", ""),
            it.get("doc_category_cn", ""),
            it.get("doc_number", "待核实"),
            it.get("publish_date", "待核实"),
            it.get("effective_date", "待核实"),
            it.get("cn_title", ""),
            it.get("title", ""),
            it.get("verification_status", ""),
            it.get("core_summary", ""),
            it.get("ca_impact", ""),
            it.get("action_required", ""),
            it.get("url", ""),
        ])

    for col in ws.columns:
        ws.column_dimensions[col[0].column_letter].width = 22

    wb.save(output_path)
