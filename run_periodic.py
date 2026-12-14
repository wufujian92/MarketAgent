# -*- coding: utf-8 -*-
"""
MarketAgent - 柬埔寨航空及市场周报 / 月报独立引擎（第一阶段）
Commands:
  python run_periodic.py build                  # 生成本周周报（若为本月最后一个周三则同步生成月报）
  python run_periodic.py notify                 # 推送本周周报（若为本月最后一个周三则分两张卡片推送周报+月报）
  python run_periodic.py all                    # 生成并立即推送
  python run_periodic.py build --force-month    # 强制同时生成周报与月报（用于非月末周三的测试）
  python run_periodic.py build --date 2026-12-30  # 模拟指定日期运行（测试专用）
  python run_periodic.py notify --force         # 忽略当日已推送记录，强制重新发送微信卡片
"""

from __future__ import annotations

import calendar
import html
import json
import os
import re
import sys
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import requests
from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Pt, RGBColor
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

BASE_DIR = Path(__file__).resolve().parent
os.chdir(BASE_DIR)

REPORTS_DIR = BASE_DIR / "reports"
DOCS_DIR = BASE_DIR / "docs"
PERIODIC_DOCS_DIR = DOCS_DIR / "periodic"
PERIODIC_FILES_DIR = PERIODIC_DOCS_DIR / "files"

REPORTS_DIR.mkdir(exist_ok=True)
DOCS_DIR.mkdir(exist_ok=True)
PERIODIC_DOCS_DIR.mkdir(exist_ok=True)
PERIODIC_FILES_DIR.mkdir(exist_ok=True)

KH_TZ = timezone(timedelta(hours=7))
NOW_KH = datetime.now(KH_TZ)

GEMINI_KEY = os.getenv("GEMINI_API_KEY", "").strip()
WX_APPID = os.getenv("WX_APPID", "").strip()
WX_APPSECRET = os.getenv("WX_APPSECRET", "").strip()
WX_TEMPLATE_ID = os.getenv("WX_TEMPLATE_ID", "").strip()

GEMINI_MODELS = [
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-3-flash-preview",
]

PUSH_LOG_PATH = REPORTS_DIR / "periodic_push_log.json"

CATEGORIES_ORDER = [
    "中文媒体头条",
    "经济贸易旅游",
    "民航行业动态",
    "竞争对手监测",
]


def log(message: str) -> None:
    print(message, flush=True)


def parse_target_date(argv: list[str]) -> date:
    """支持通过 --date YYYY-MM-DD 传入模拟日期，默认返回柬埔寨当前日期"""
    for i, arg in enumerate(argv):
        if arg == "--date" and i + 1 < len(argv):
            return datetime.strptime(argv[i + 1].strip(), "%Y-%m-%d").date()
        if arg.startswith("--date="):
            return datetime.strptime(arg.split("=", 1)[1].strip(), "%Y-%m-%d").date()
    return NOW_KH.date()


def is_last_wednesday_of_month(target_date: date) -> bool:
    """判断 target_date 是否为当月最后一个周三（weekday() == 2 表示周三）"""
    if target_date.weekday() != 2:
        return False
    days_in_month = calendar.monthrange(target_date.year, target_date.month)[1]
    return (target_date.day + 7) > days_in_month


def get_period_ranges(target_date: date) -> dict[str, tuple[date, date]]:
    """
    计算统计区间：
    - 周报：上周三 至 本周二（共7天，截止推送日前一天）
    - 月报：当月1日 至 推送日前一天（周二），阶段性月报
    """
    end_date = target_date - timedelta(days=1)
    weekly_start = target_date - timedelta(days=7)
    monthly_start = date(end_date.year, end_date.month, 1)
    return {
        "weekly": (weekly_start, end_date),
        "monthly": (monthly_start, end_date),
    }


def _normalise_title(title: str) -> str:
    value = (title or "").lower().strip()
    value = re.sub(r"\s*[-|｜]\s*[^-|｜]{1,30}$", "", value)
    return re.sub(r"[\W_]+", "", value, flags=re.UNICODE)


def _title_similarity(a: str, b: str) -> float:
    aa, bb = _normalise_title(a), _normalise_title(b)
    if not aa or not bb:
        return 0.0
    return SequenceMatcher(None, aa, bb).ratio()


def canonicalize_url(url: str) -> str:
    clean = (url or "").strip()
    if not clean:
        return ""
    return re.sub(r"([?&])(utm_[^=&]+|ocid|ved|usg|hl|gl|ceid)=[^&]*", "", clean).rstrip("?&")


def aggregate_historical_reports(start_date: date, end_date: date) -> dict[str, Any]:
    """
    严格基于 reports/daily_YYYY-MM-DD.json 汇总指定日期范围的历史数据。
    明确区分“有数据日期”与“缺失日期”，绝不将缺失日期当作零数据。
    """
    total_days = (end_date - start_date).days + 1
    available_dates: list[str] = []
    missing_dates: list[str] = []
    daily_snapshots: list[dict[str, Any]] = []
    raw_items: list[dict[str, Any]] = []

    curr = start_date
    while curr <= end_date:
        d_str = curr.strftime("%Y-%m-%d")
        daily_file = REPORTS_DIR / f"daily_{d_str}.json"
        if not daily_file.exists():
            missing_dates.append(d_str)
        else:
            try:
                data = json.loads(daily_file.read_text(encoding="utf-8"))
                available_dates.append(d_str)
                news_list = data.get("news") or []
                daily_snapshots.append(
                    {
                        "date": d_str,
                        "count": len(news_list),
                        "analysis": str(data.get("analysis", "")).strip(),
                    }
                )
                for item in news_list:
                    if isinstance(item, dict):
                        enriched = dict(item)
                        enriched["归档日期"] = d_str
                        raw_items.append(enriched)
            except Exception as exc:
                log(f"[警告] 读取 {daily_file.name} 出错，标记为缺失：{exc}")
                missing_dates.append(d_str)
        curr += timedelta(days=1)

    merged_items: list[dict[str, Any]] = []
    for item in raw_items:
        title = str(item.get("标题", "")).strip()
        if not title:
            continue
        url = str(item.get("链接", "")).strip()
        c_url = canonicalize_url(url)

        matched = None
        for existing in merged_items:
            if (c_url and c_url == canonicalize_url(existing.get("链接", ""))) or (
                _title_similarity(title, existing.get("标题", "")) >= 0.68
            ):
                matched = existing
                break

        extra_count = len(item.get("其他来源") or [])
        if matched is not None:
            matched["报道热度"] += 1 + extra_count
            if item["归档日期"] not in matched["出现日期列表"]:
                matched["出现日期列表"].append(item["归档日期"])
            if item.get("来源") and item["来源"] not in matched["关联媒体"]:
                matched["关联媒体"].append(item["来源"])
        else:
            new_entry = dict(item)
            new_entry["报道热度"] = 1 + extra_count
            new_entry["出现日期列表"] = [item["归档日期"]]
            media_list = [item.get("来源", "未知来源")]
            for ex in item.get("其他来源") or []:
                if isinstance(ex, dict) and ex.get("来源") and ex["来源"] not in media_list:
                    media_list.append(ex["来源"])
            new_entry["关联媒体"] = media_list
            merged_items.append(new_entry)

    merged_items.sort(key=lambda x: (x["报道热度"], x.get("发布时间", "")), reverse=True)
    category_counts = Counter(item.get("分类", "未分类") for item in merged_items)

    return {
        "start_date": start_date.strftime("%Y-%m-%d"),
        "end_date": end_date.strftime("%Y-%m-%d"),
        "total_days": total_days,
        "available_days": len(available_dates),
        "available_dates": available_dates,
        "missing_days": len(missing_dates),
        "missing_dates": missing_dates,
        "raw_total_count": len(raw_items),
        "unique_event_count": len(merged_items),
        "category_counts": dict(category_counts),
        "daily_snapshots": daily_snapshots,
        "items": merged_items,
    }


def gemini_generate(prompt: str, timeout: int = 75) -> str:
    if not GEMINI_KEY:
        raise RuntimeError("环境变量 GEMINI_API_KEY 为空，请检查 GitHub Secrets 配置")

    last_err = ""
    for model in GEMINI_MODELS:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/"
            f"models/{model}:generateContent"
        )
        for attempt in range(2):
            try:
                response = requests.post(
                    url,
                    headers={
                        "x-goog-api-key": GEMINI_KEY,
                        "Content-Type": "application/json",
                    },
                    json={"contents": [{"parts": [{"text": prompt}]}]},
                    timeout=timeout,
                )
                if response.status_code == 200:
                    payload = response.json()
                    candidates = payload.get("candidates") or []
                    if candidates:
                        parts = candidates[0].get("content", {}).get("parts", [])
                        text = "\n".join(p.get("text", "") for p in parts).strip()
                        if text:
                            log(f"Gemini 调用成功（使用模型：{model}）")
                            return text
                elif response.status_code == 503 and attempt == 0:
                    log(f"[提示] 模型 {model} 临时拥堵(503)，等待4秒后重试...")
                    time.sleep(4)
                    continue
                else:
                    err_detail = response.text[:160].replace("\n", " ")
                    last_err = f"模型 {model} 返回状态码 {response.status_code}：{err_detail}"
                    break
            except Exception as exc:
                last_err = f"模型 {model} 请求异常：{exc}"
                break

    raise RuntimeError(last_err or "所有 Gemini 备选模型均调用失败")


def clean_markdown_symbols(text: str) -> str:
    lines = []
    for line in (text or "").splitlines():
        line = re.sub(r"^#{1,6}\s*", "", line).rstrip()
        line = re.sub(r"^(\s*\d+[\.、]\s*)(?:\*\*)?建议[：:]\s*(?:\*\*)?", r"\1", line)
        lines.append(line)
    return "\n".join(lines).strip()


def generate_periodic_analysis(report_type: str, agg: dict[str, Any]) -> str:
    """基于历史汇总数据生成周报或阶段性月报 AI 综合研判"""
    is_monthly = report_type == "monthly"
    period_label = "阶段性月报（当月1日至推送日前一日）" if is_monthly else "周报（过去7个自然日）"
    word_limit = "1500" if is_monthly else "1200"

    if agg["available_days"] == 0 or agg["unique_event_count"] == 0:
        return (
            f"本周期（{agg['start_date']} 至 {agg['end_date']}）共 {agg['total_days']} 天，"
            f"实际有效归档日报 {agg['available_days']} 天（缺失 {agg['missing_days']} 天），"
            "暂无足够的已归档市场动态可供综合分析。"
        )

    if not GEMINI_KEY:
        return "未配置 GEMINI_API_KEY，暂无AI综合研判；请查看下方统计表与重点新闻清单。"

    missing_note = (
        f"缺失日期：{', '.join(agg['missing_dates'])}（共 {agg['missing_days']} 天无归档文件，严禁推测或补全这些日期的数据）"
        if agg["missing_dates"]
        else "无缺失日期，本周期每日归档数据完整。"
    )

    top_items = agg["items"][:45]
    events_text = "\n".join(
        f"{idx}. [{it.get('分类', '')}] {it.get('标题', '')} "
        f"(归档日:{it.get('归档日期', '')}, 媒体关注度:{it.get('报道热度', 1)}, 来源:{it.get('来源', '')})"
        for idx, it in enumerate(top_items, 1)
    )

    prompt = f"""
你是中国国际航空驻金边营业部的资深市场分析人员。请基于已归档的历史日报数据，撰写内部市场{period_label}综合研判。
统计区间：{agg['start_date']} 至 {agg['end_date']}（共 {agg['total_days']} 天，已归档 {agg['available_days']} 天）。
数据完整性说明：{missing_note}

【硬性纪律】
1. 只能基于下方提供的已归档事件撰写，严禁编造任何未在列表中的航班、班次、票价、客座率或政策；若存在缺失日期，不得将其当作“零新闻”或自行脑补。
2. 只输出以下五个部分，不要添加大标题或落款日期；全文控制在 {word_limit} 个汉字以内，短句分条，关键结论、航司、航线与风险使用**加粗**。
3. 航司与机场规范：统一写**国航金边—北京航线**、**深航金边—深圳航线**、**德崇国际机场**（或德崇机场），海口—金边航线按海南航空分析。
4. 第五部分行动建议直接用“1. 2. 3. 4.”编号列出具体业务动作，不要在开头写“建议：”二字，不得对已结束的历史事件提出过期动作。

**一、本周期宏观经贸与出入境政策趋势**
提炼本周期内柬埔寨经济、贸易、旅游、签证及出入境政策的核心动向（2—4条）。

**二、柬埔寨民航与机场运行动态**
总结德崇国际机场、暹粒吴哥机场、西港机场及民航局（SSCA）在本周期的重点动态与吞吐趋势（2—4条）。

**三、同业航司与渠道竞争格局**
梳理中柬航线（南航、东航、厦航、海航、春秋、柬国航、柬埔寨航空等）及东南亚/日韩中转航司、代理人/旅行社的运力与市场动作。

**四、对国航金边—北京线与深航金边—深圳线的阶段性影响评估**
分条评估**客运市场**、**收益与价格压力**、**航线竞争格局**、**航空货运**及**核心机会与风险**。

**五、下阶段营业部重点工作建议**
提出 3—5 条针对航线维护、大客户/旅行社渠道、OTA 与货运代理的可落地跟进建议。

【本周期已归档去重重点事件（按媒体报道热度排序）】
{events_text}
"""
    try:
        res = gemini_generate(prompt, timeout=85)
        return clean_markdown_symbols(res) if res else "AI未生成综合研判。"
    except Exception as exc:
        safe_err = re.sub(r"(key=)[^&\s\"']+", r"\1***", str(exc))
        if GEMINI_KEY:
            safe_err = safe_err.replace(GEMINI_KEY, "***")
        log(f"[警告] Gemini {report_type} 分析失败：{safe_err}")
        return "AI综合研判暂不可用，请查阅下方数据统计与新闻明细。"


def _set_cell_background(cell, hex_color: str) -> None:
    shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hex_color}"/>')
    cell._tc.get_or_add_tcPr().append(shading)


def _set_cell_margins(cell, top=100, bottom=100, left=140, right=140) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    tcMar = OxmlElement("w:tcMar")
    for m, val in [("top", top), ("bottom", bottom), ("left", left), ("right", right)]:
        node = OxmlElement(f"w:{m}")
        node.set(qn("w:w"), str(val))
        node.set(qn("w:type"), "dxa")
        tcMar.append(node)
    tcPr.append(tcMar)


def export_periodic_word(
    report_type: str,
    title: str,
    agg: dict[str, Any],
    analysis: str,
    output_path: Path,
) -> None:
    doc = Document()

    style_normal = doc.styles["Normal"]
    style_normal.font.name = "Microsoft YaHei"
    style_normal._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
    style_normal.font.size = Pt(10.5)
    style_normal.font.color.rgb = RGBColor(0x22, 0x2B, 0x3A)

    p_title = doc.add_paragraph()
    p_title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run_t = p_title.add_run(title)
    run_t.bold = True
    run_t.font.size = Pt(16)
    run_t.font.color.rgb = RGBColor(0x14, 0x4A, 0x7E)

    p_meta = doc.add_paragraph()
    p_meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
    meta_text = (
        f"统计区间：{agg['start_date']} 至 {agg['end_date']}（共 {agg['total_days']} 天） ｜ "
        f"生成时间：{NOW_KH.strftime('%Y-%m-%d %H:%M')}（柬埔寨时间）\n"
        f"数据覆盖：已归档 {agg['available_days']} 天，缺失 {agg['missing_days']} 天 ｜ "
        f"去重有效事件：{agg['unique_event_count']} 条"
    )
    if report_type == "monthly":
        meta_text += "\n【注：本报告为当月1日至推送日前一日之阶段性月报】"
    run_m = p_meta.add_run(meta_text)
    run_m.font.size = Pt(9.5)
    run_m.font.color.rgb = RGBColor(0x5A, 0x68, 0x7A)

    if agg["missing_dates"]:
        p_warn = doc.add_paragraph()
        r_warn = p_warn.add_run(
            f"⚠ 数据完整性提示：以下日期缺少每日归档文件，已如实标记未作补全：{', '.join(agg['missing_dates'])}"
        )
        r_warn.bold = True
        r_warn.font.size = Pt(9.5)
        r_warn.font.color.rgb = RGBColor(0xB4, 0x3C, 0x1E)

    h1 = doc.add_paragraph()
    r1 = h1.add_run("一、分类数据统计概览")
    r1.bold = True
    r1.font.size = Pt(12.5)
    r1.font.color.rgb = RGBColor(0x14, 0x4A, 0x7E)

    table = doc.add_table(rows=1, cols=3)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.style = "Table Grid"
    headers = ["监测板块", "去重有效事件数", "占比"]
    hdr_cells = table.rows[0].cells
    for idx, text in enumerate(headers):
        _set_cell_background(hdr_cells[idx], "174A7E")
        _set_cell_margins(hdr_cells[idx])
        p = hdr_cells[idx].paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = p.add_run(text)
        r.bold = True
        r.font.size = Pt(10)
        r.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)

    total_u = max(1, agg["unique_event_count"])
    for cat in CATEGORIES_ORDER:
        cnt = agg["category_counts"].get(cat, 0)
        row_cells = table.add_row().cells
        vals = [cat, f"{cnt} 条", f"{(cnt / total_u * 100):.1f}%" if agg["unique_event_count"] else "0.0%"]
        for idx, val in enumerate(vals):
            _set_cell_margins(row_cells[idx], top=70, bottom=70)
            p = row_cells[idx].paragraphs[0]
            p.alignment = WD_ALIGN_PARAGRAPH.LEFT if idx == 0 else WD_ALIGN_PARAGRAPH.CENTER
            r = p.add_run(val)
            r.font.size = Pt(10)

    h2 = doc.add_paragraph()
    h2.paragraph_format.space_before = Pt(12)
    r2 = h2.add_run("二、市场与竞争态势综合研判（AI 辅助汇总）")
    r2.bold = True
    r2.font.size = Pt(12.5)
    r2.font.color.rgb = RGBColor(0x14, 0x4A, 0x7E)

    for line in analysis.splitlines():
        clean_line = line.strip()
        if not clean_line:
            continue
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(4)
        parts = re.split(r"(\*\*.*?\*\*)", clean_line)
        for part in parts:
            if part.startswith("**") and part.endswith("**"):
                r = p.add_run(part[2:-2])
                r.bold = True
            else:
                p.add_run(part)

    h3 = doc.add_paragraph()
    h3.paragraph_format.space_before = Pt(12)
    r3 = h3.add_run("三、本周期重点新闻与事件明细（已去重）")
    r3.bold = True
    r3.font.size = Pt(12.5)
    r3.font.color.rgb = RGBColor(0x14, 0x4A, 0x7E)

    for cat in CATEGORIES_ORDER:
        cat_items = [it for it in agg["items"] if it.get("分类") == cat]
        p_cat = doc.add_paragraph()
        p_cat.paragraph_format.space_before = Pt(8)
        rc = p_cat.add_run(f"【{cat}】（共 {len(cat_items)} 条）")
        rc.bold = True
        rc.font.size = Pt(11)
        rc.font.color.rgb = RGBColor(0x28, 0x78, 0xB8)

        if not cat_items:
            p_empty = doc.add_paragraph("本周期该板块无新增归档记录。")
            p_empty.runs[0].font.size = Pt(9.5)
            continue

        for idx, it in enumerate(cat_items, 1):
            p_item = doc.add_paragraph()
            p_item.paragraph_format.space_after = Pt(3)
            r_idx = p_item.add_run(f"{idx}. {it.get('标题', '')}")
            r_idx.bold = True
            r_idx.font.size = Pt(10)

            meta_line = (
                f"\n    来源：{it.get('来源', '')} ｜ 归档日期：{it.get('归档日期', '')} ｜ "
                f"媒体热度：{it.get('报道热度', 1)} ｜ 链接：{it.get('链接', '')}"
            )
            r_sub = p_item.add_run(meta_line)
            r_sub.font.size = Pt(8.5)
            r_sub.font.color.rgb = RGBColor(0x66, 0x75, 0x88)

    doc.save(output_path)


def export_periodic_excel(
    report_type: str,
    title: str,
    agg: dict[str, Any],
    output_path: Path,
) -> None:
    wb = Workbook()

    ws_sum = wb.active
    ws_sum.title = "数据概览与完整性"

    header_fill = PatternFill(start_color="174A7E", end_color="174A7E", fill_type="solid")
    sub_fill = PatternFill(start_color="E8F1FA", end_color="E8F1FA", fill_type="solid")
    warn_fill = PatternFill(start_color="FCE4D6", end_color="FCE4D6", fill_type="solid")
    font_white = Font(name="Microsoft YaHei", size=10, bold=True, color="FFFFFF")
    font_bold = Font(name="Microsoft YaHei", size=10, bold=True)
    font_norm = Font(name="Microsoft YaHei", size=10)
    thin_side = Side(style="thin", color="D0D7DE")
    border_all = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    ws_sum["A1"] = title
    ws_sum["A1"].font = Font(name="Microsoft YaHei", size=14, bold=True, color="174A7E")
    ws_sum.merge_cells("A1:D1")

    meta_rows = [
        ("统计区间", f"{agg['start_date']} 至 {agg['end_date']}"),
        ("报告性质", "当月1日至推送日前一日之阶段性月报" if report_type == "monthly" else "每周市场动态周报（7个自然日）"),
        ("生成时间（柬埔寨时间）", NOW_KH.strftime("%Y-%m-%d %H:%M")),
        ("应统计总天数", f"{agg['total_days']} 天"),
        ("实际有归档天数", f"{agg['available_days']} 天"),
        ("缺失归档天数", f"{agg['missing_days']} 天"),
        ("缺失日期明细", ", ".join(agg["missing_dates"]) if agg["missing_dates"] else "无缺失"),
        ("去重后有效事件总数", f"{agg['unique_event_count']} 条"),
    ]
    for idx, (k, v) in enumerate(meta_rows, start=3):
        ws_sum.cell(row=idx, column=1, value=k).font = font_bold
        ws_sum.cell(row=idx, column=1).fill = sub_fill
        val_cell = ws_sum.cell(row=idx, column=2, value=v)
        val_cell.font = font_norm
        if k == "缺失日期明细" and agg["missing_dates"]:
            val_cell.fill = warn_fill
        ws_sum.cell(row=idx, column=1).border = border_all
        val_cell.border = border_all

    start_cat_row = 12
    for col_idx, h in enumerate(["监测板块", "有效事件数", "占比"], start=1):
        c = ws_sum.cell(row=start_cat_row, column=col_idx, value=h)
        c.fill = header_fill
        c.font = font_white
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.border = border_all

    total_u = max(1, agg["unique_event_count"])
    for offset, cat in enumerate(CATEGORIES_ORDER, start=1):
        r_idx = start_cat_row + offset
        cnt = agg["category_counts"].get(cat, 0)
        pct = f"{(cnt / total_u * 100):.1f}%" if agg["unique_event_count"] else "0.0%"
        for c_idx, val in enumerate([cat, cnt, pct], start=1):
            cell = ws_sum.cell(row=r_idx, column=c_idx, value=val)
            cell.font = font_norm
            cell.border = border_all
            if c_idx > 1:
                cell.alignment = Alignment(horizontal="center")

    ws_sum.column_dimensions["A"].width = 24
    ws_sum.column_dimensions["B"].width = 52
    ws_sum.column_dimensions["C"].width = 16
    ws_sum.column_dimensions["D"].width = 18

    ws_list = wb.create_sheet(title="重点事件明细台账")
    list_headers = ["序号", "监测板块", "事件标题", "主来源媒体", "报道热度", "首次归档日", "发布时间", "关联媒体", "原文链接"]
    for c_idx, h in enumerate(list_headers, start=1):
        c = ws_list.cell(row=1, column=c_idx, value=h)
        c.fill = header_fill
        c.font = font_white
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.border = border_all

    for idx, it in enumerate(agg["items"], start=1):
        r_idx = idx + 1
        row_vals = [
            idx,
            it.get("分类", ""),
            it.get("标题", ""),
            it.get("来源", ""),
            it.get("报道热度", 1),
            it.get("归档日期", ""),
            it.get("发布时间", ""),
            "；".join(it.get("关联媒体") or []),
            it.get("链接", ""),
        ]
        for c_idx, val in enumerate(row_vals, start=1):
            cell = ws_list.cell(row=r_idx, column=c_idx, value=val)
            cell.font = font_norm
            cell.border = border_all
            cell.alignment = Alignment(
                horizontal="center" if c_idx in {1, 5, 6} else "left",
                vertical="center",
                wrap_text=(c_idx in {3, 8}),
            )

    ws_list.freeze_panes = "A2"
    ws_list.auto_filter.ref = f"A1:I{max(2, len(agg['items']) + 1)}"
    col_widths = [8, 16, 48, 18, 12, 14, 18, 28, 36]
    for idx, w in enumerate(col_widths, start=1):
        ws_list.column_dimensions[get_column_letter(idx)].width = w

    wb.save(output_path)


def format_analysis_html(analysis: str) -> str:
    escaped = html.escape(analysis)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)
    return escaped.replace("\n", "<br>")


def render_periodic_html(
    report_type: str,
    title: str,
    agg: dict[str, Any],
    analysis: str,
    docx_rel_path: str,
    xlsx_rel_path: str,
) -> str:
    badge_text = "阶段性月报（当月1日至推送日前一日）" if report_type == "monthly" else "每周市场周报（7个自然日）"
    missing_banner = ""
    if agg["missing_dates"]:
        missing_banner = (
            f'<div class="warn"><strong>⚠ 数据完整性提示：</strong>本周期应统计 {agg["total_days"]} 天，'
            f'实际已归档 {agg["available_days"]} 天，缺失 {agg["missing_days"]} 天'
            f'（缺失日期：{html.escape(", ".join(agg["missing_dates"]))}）。缺失日期未作零值或AI补全处理。</div>'
        )

    cat_rows = []
    total_u = max(1, agg["unique_event_count"])
    for cat in CATEGORIES_ORDER:
        cnt = agg["category_counts"].get(cat, 0)
        pct = f"{(cnt / total_u * 100):.1f}%" if agg["unique_event_count"] else "0.0%"
        cat_rows.append(f"<tr><td>{html.escape(cat)}</td><td>{cnt} 条</td><td>{pct}</td></tr>")

    sections_html = []
    for cat in CATEGORIES_ORDER:
        cat_items = [it for it in agg["items"] if it.get("分类") == cat]
        if not cat_items:
            continue
        sections_html.append(f"<h2>{html.escape(cat)}（{len(cat_items)}条）</h2><ul>")
        for it in cat_items:
            t = html.escape(it.get("标题", ""))
            src = html.escape(it.get("来源", ""))
            d_str = html.escape(it.get("归档日期", ""))
            heat = it.get("报道热度", 1)
            link = html.escape(it.get("链接", ""), quote=True)
            t_html = f'<a href="{link}" target="_blank" rel="noopener">{t}</a>' if link else t
            sections_html.append(
                f"<li>{t_html}<small>主来源：{src} ｜ 归档日：{d_str} ｜ 媒体热度：{heat}</small></li>"
            )
        sections_html.append("</ul>")

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title>
<style>
body{{font-family:Arial,'Microsoft YaHei',sans-serif;max-width:920px;margin:24px auto;padding:0 16px;color:#243044;line-height:1.75}}
h1{{color:#174a7e;margin-bottom:8px}} h2{{border-left:4px solid #2878b8;padding-left:10px;margin-top:28px}}
.badge{{display:inline-block;background:#174a7e;color:#fff;padding:2px 10px;border-radius:4px;font-size:12px;margin-bottom:8px}}
.downloads{{background:#eef5fc;padding:12px 16px;border-radius:8px;margin:14px 0;border:1px solid #cfe2f3}}
.downloads a{{margin-right:18px;font-weight:bold;color:#145da0}}
.warn{{background:#fff4e5;border-left:4px solid #d97706;padding:12px 16px;border-radius:6px;margin:14px 0;color:#7c2d12;font-size:14px}}
.summary{{background:#f0f6fc;padding:18px;border-radius:8px;margin:18px 0}}
table{{width:100%;border-collapse:collapse;margin:14px 0;font-size:14px}}
th,td{{border:1px solid #d0d7de;padding:8px 12px;text-align:center}}
th{{background:#174a7e;color:#fff}} td:first-child{{text-align:left}}
li{{margin:10px 0}} small{{display:block;color:#687789}} a{{color:#145da0;text-decoration:none}}
footer{{margin-top:36px;color:#888;font-size:12px}}
</style>
</head>
<body>
<p><a href="../index.html">← 返回每日市场动态首页</a> ｜ <a href="index.html">查看全部周报/月报归档</a></p>
<span class="badge">{html.escape(badge_text)}</span>
<h1>{html.escape(title)}</h1>
<p>统计区间：{agg['start_date']} 至 {agg['end_date']}（共 {agg['total_days']} 天，已归档 {agg['available_days']} 天）｜ 生成时间：{NOW_KH.strftime('%Y-%m-%d %H:%M')}（柬埔寨时间）</p>
<div class="downloads">
  📎 <strong>附件下载：</strong>
  <a href="{html.escape(docx_rel_path, quote=True)}" download>下载 Word 正式报告 (.docx)</a>
  <a href="{html.escape(xlsx_rel_path, quote=True)}" download>下载 Excel 数据台账 (.xlsx)</a>
</div>
{missing_banner}
<table>
  <thead><tr><th>监测板块</th><th>去重有效事件数</th><th>占比</th></tr></thead>
  <tbody>{''.join(cat_rows)}</tbody>
</table>
<div class="summary"><strong>阶段性市场综合研判</strong><br><br>{format_analysis_html(analysis)}</div>
{''.join(sections_html) if sections_html else '<p>本周期暂无符合条件的新增归档记录。</p>'}
<footer>本页面由 MarketAgent 周报/月报引擎自动生成，严格基于历史日报归档数据汇总。</footer>
</body>
</html>"""


def update_periodic_index_html() -> None:
    """生成 docs/periodic/index.html 汇总所有周报与月报入口"""
    pages = sorted(PERIODIC_DOCS_DIR.glob("*.html"), reverse=True)
    weekly_links = []
    monthly_links = []
    for p in pages:
        if p.name == "index.html":
            continue
        if p.name.startswith("monthly_"):
            monthly_links.append(f'<li><a href="{p.name}">{p.stem.replace("monthly_", "市场阶段性月报（")}）</a></li>')
        elif p.name.startswith("weekly_"):
            weekly_links.append(f'<li><a href="{p.name}">{p.stem.replace("weekly_", "市场周报（")}）</a></li>')

    index_html = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>柬埔寨市场周报与月报归档</title>
<style>
body{{font-family:Arial,'Microsoft YaHei',sans-serif;max-width:860px;margin:24px auto;padding:0 16px;color:#243044;line-height:1.75}}
h1{{color:#174a7e}} h2{{border-left:4px solid #2878b8;padding-left:10px;margin-top:26px}}
li{{margin:8px 0}} a{{color:#145da0;text-decoration:none}}
</style>
</head>
<body>
<p><a href="../index.html">← 返回每日市场动态首页</a></p>
<h1>柬埔寨航空及市场周报 / 月报归档</h1>
<p>更新机制：每周三 14:00（柬埔寨时间）自动生成周报；每月最后一个周三 14:00 同步生成当月阶段性月报。</p>
<h2>月度阶段性报告归档</h2>
<ul>{''.join(monthly_links) if monthly_links else '<li>暂无月报归档</li>'}</ul>
<h2>每周市场周报归档</h2>
<ul>{''.join(weekly_links) if weekly_links else '<li>暂无周报归档</li>'}</ul>
</body>
</html>"""
    (PERIODIC_DOCS_DIR / "index.html").write_text(index_html, encoding="utf-8")


def build_single_periodic(
    report_type: str, start_date: date, end_date: date, target_date: date
) -> dict[str, Any]:
    target_str = target_date.strftime("%Y-%m-%d")
    is_monthly = report_type == "monthly"
    tag = end_date.strftime("%Y-%m") if is_monthly else target_str
    title = (
        f"柬埔寨航空与市场阶段性月报（{start_date.strftime('%Y-%m-%d')} 至 {end_date.strftime('%Y-%m-%d')}）"
        if is_monthly
        else f"柬埔寨航空与市场周报（{start_date.strftime('%Y-%m-%d')} 至 {end_date.strftime('%Y-%m-%d')}）"
    )

    log(f"开始汇总 {report_type} 报告：{start_date} -> {end_date}")
    agg = aggregate_historical_reports(start_date, end_date)
    analysis = generate_periodic_analysis(report_type, agg)

    base_name = f"{report_type}_{tag}"
    docx_filename = f"{base_name}.docx"
    xlsx_filename = f"{base_name}.xlsx"
    html_filename = f"{base_name}.html"

    for folder in (REPORTS_DIR, PERIODIC_FILES_DIR):
        export_periodic_word(report_type, title, agg, analysis, folder / docx_filename)
        export_periodic_excel(report_type, title, agg, folder / xlsx_filename)

    page_html = render_periodic_html(
        report_type=report_type,
        title=title,
        agg=agg,
        analysis=analysis,
        docx_rel_path=f"files/{docx_filename}",
        xlsx_rel_path=f"files/{xlsx_filename}",
    )
    (PERIODIC_DOCS_DIR / html_filename).write_text(page_html, encoding="utf-8")

    payload = {
        "report_type": report_type,
        "tag": tag,
        "title": title,
        "generated_date": target_str,
        "generated_at": NOW_KH.isoformat(),
        "timezone": "Asia/Phnom_Penh",
        "html_path": f"periodic/{html_filename}",
        "docx_file": docx_filename,
        "xlsx_file": xlsx_filename,
        "stats": {
            "start_date": agg["start_date"],
            "end_date": agg["end_date"],
            "total_days": agg["total_days"],
            "available_days": agg["available_days"],
            "missing_days": agg["missing_days"],
            "missing_dates": agg["missing_dates"],
            "unique_event_count": agg["unique_event_count"],
            "category_counts": agg["category_counts"],
        },
        "analysis": analysis,
    }
    (REPORTS_DIR / f"{base_name}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    log(f"已完成 {report_type} 报告生成：{html_filename} / {docx_filename} / {xlsx_filename}")
    return payload


def build(target_date: date, force_month: bool = False) -> None:
    target_str = target_date.strftime("%Y-%m-%d")
    ranges = get_period_ranges(target_date)
    include_monthly = force_month or is_last_wednesday_of_month(target_date)

    generated: list[dict[str, Any]] = []
    w_start, w_end = ranges["weekly"]
    generated.append(build_single_periodic("weekly", w_start, w_end, target_date))

    if include_monthly:
        log("检测到当前为本月最后一个周三（或已指定强制月报），同步生成当月阶段性月报...")
        m_start, m_end = ranges["monthly"]
        generated.append(build_single_periodic("monthly", m_start, m_end, target_date))

    update_periodic_index_html()

    manifest = {
        "date": target_str,
        "is_last_wednesday": include_monthly,
        "reports": generated,
    }
    (REPORTS_DIR / "latest_periodic.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    log("PERIODIC_BUILD_SUCCESS")


def _load_push_log() -> dict[str, Any]:
    if PUSH_LOG_PATH.exists():
        try:
            return json.loads(PUSH_LOG_PATH.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _save_push_log(data: dict[str, Any]) -> None:
    PUSH_LOG_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def send_wechat_card(date_label: str, content_text: str, target_url: str) -> None:
    if not all([WX_APPID, WX_APPSECRET, WX_TEMPLATE_ID]):
        raise RuntimeError(
            "缺少微信测试号配置参数，请检查 GitHub Secrets 中的 WX_APPID/WX_APPSECRET/WX_TEMPLATE_ID。"
        )

    wx_base = "https://api.weixin.qq.com"
    token_res = requests.get(
        f"{wx_base}/cgi-bin/token",
        params={
            "grant_type": "client_credential",
            "appid": WX_APPID,
            "secret": WX_APPSECRET,
        },
        timeout=15,
    ).json()
    access_token = token_res.get("access_token")
    if not access_token:
        raise RuntimeError(f"获取微信 access_token 失败：{token_res}")

    users_res = requests.get(
        f"{wx_base}/cgi-bin/user/get",
        params={"access_token": access_token},
        timeout=15,
    ).json()
    if "errcode" in users_res and users_res["errcode"] != 0:
        raise RuntimeError(f"获取关注用户列表失败：{users_res}")

    openids = users_res.get("data", {}).get("openid", [])
    if not openids:
        log("当前没有任何用户关注测试号，跳过推送。")
        return

    success_count = 0
    for openid in openids:
        payload = {
            "touser": openid,
            "template_id": WX_TEMPLATE_ID,
            "url": target_url,
            "data": {
                "date": {"value": date_label},
                "content": {"value": content_text},
            },
        }
        try:
            push_res = requests.post(
                f"{wx_base}/cgi-bin/message/template/send",
                params={"access_token": access_token},
                json=payload,
                timeout=20,
            ).json()
            if push_res.get("errcode") == 0:
                success_count += 1
                log(f"  [成功] 已推送给：{openid}")
            else:
                log(f"  [失败] 推送给 {openid} 异常：{push_res}")
        except Exception as exc:
            log(f"  [异常] 推送给 {openid} 请求出错：{exc}")
        time.sleep(0.2)

    if success_count == 0:
        raise RuntimeError("所有关注用户均推送失败，请检查日志。")
    log(f"卡片推送完成：成功 {success_count}/{len(openids)} 人 -> {target_url}")


def notify(target_date: date, force: bool = False) -> None:
    target_str = target_date.strftime("%Y-%m-%d")
    manifest_path = REPORTS_DIR / "latest_periodic.json"
    if not manifest_path.exists():
        raise FileNotFoundError("找不到 reports/latest_periodic.json，请先运行 build。")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("date") != target_str:
        raise RuntimeError(
            f"latest_periodic.json 日期为 {manifest.get('date')}，与目标日期 {target_str} 不符，已中止推送。"
        )

    push_log = _load_push_log()
    site_base = "https://wufujian92.github.io/MarketAgent"

    for rep in manifest.get("reports", []):
        r_type = rep["report_type"]
        push_key = f"{target_str}_{r_type}"
        if not force and push_log.get(push_key):
            log(f"[跳过] {target_str} 的 {r_type} 报告已推送过（如需重发请加 --force）。")
            continue

        stats = rep["stats"]
        ev_cnt = stats["unique_event_count"]
        avail = stats["available_days"]
        total = stats["total_days"]

        if r_type == "weekly":
            date_label = f"{target_str}（市场周报）"
            msg_text = (
                f"【柬埔寨航空市场周报】{stats['start_date']}至{stats['end_date']}，"
                f"已归档{avail}/{total}天共{ev_cnt}条重点动态，含Word/Excel附件下载，点击查看详情"
            )
        else:
            date_label = f"{target_str}（阶段性月报）"
            msg_text = (
                f"【柬埔寨航空市场阶段性月报】{stats['start_date']}至{stats['end_date']}，"
                f"已归档{avail}/{total}天共{ev_cnt}条重点动态，含Word/Excel附件下载，点击查看详情"
            )

        target_url = f"{site_base}/{rep['html_path']}?v={int(NOW_KH.timestamp())}"
        log(f"准备推送 {r_type} 卡片：{msg_text}")
        send_wechat_card(date_label, msg_text, target_url)

        push_log[push_key] = NOW_KH.isoformat()
        _save_push_log(push_log)
        time.sleep(1.0)


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in {"build", "notify", "all"}:
        print("用法：python run_periodic.py build | notify | all [--force-month] [--force] [--date YYYY-MM-DD]")
        return 2

    cmd = sys.argv[1]
    extra_args = sys.argv[2:]
    force_month = "--force-month" in extra_args
    force_push = "--force" in extra_args
    target_date = parse_target_date(extra_args)

    try:
        if cmd == "build":
            build(target_date=target_date, force_month=force_month)
        elif cmd == "notify":
            notify(target_date=target_date, force=force_push)
        elif cmd == "all":
            build(target_date=target_date, force_month=force_month)
            notify(target_date=target_date, force=force_push)
        return 0
    except Exception as exc:
        log(f"[ERROR] {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
