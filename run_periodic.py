# -*- coding: utf-8 -*-
"""
MarketAgent - 柬埔寨航空及市场周报 / 月报独立引擎
Commands:
  python run_periodic.py build --mode weekly            # 仅生成周报（每周四 09:00 KHT）
  python run_periodic.py notify --mode weekly           # 仅推送周报
  python run_periodic.py build --mode monthly           # 仅生成月报（每月最后一个周四 10:00 KHT）
  python run_periodic.py notify --mode monthly          # 仅推送月报（按 YYYY-MM 去重，确保每月只推一次）
  python run_periodic.py check-monthly                  # 判断目标日期是否为当月最后一个周四且当月未推送
  python run_periodic.py build | notify | all [--mode weekly|monthly|auto] [--force-month] [--force] [--date YYYY-MM-DD]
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


def _load_env_file(env_path: Path | None = None) -> None:
    """支持本地运行从 .env 读取环境变量（不覆盖已存在的系统环境变量，绝不打印密钥）。"""
    path = env_path or (BASE_DIR / ".env")
    if not path.exists():
        return
    try:
        from dotenv import load_dotenv  # type: ignore
        load_dotenv(dotenv_path=path, override=False)
        return
    except Exception:
        pass
    try:
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val
    except Exception:
        pass


_load_env_file()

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

# 六大固定监测板块
CATEGORIES_ORDER = [
    "中文媒体头条",
    "经济贸易旅游",
    "民航行业动态",
    "竞争对手监测",
    "重要会议会展及节庆活动",
    "法律法规与政策监测",
]

POLICY_COMPLIANCE_DOMAINS = [
    "1. 民航监管与航空运输政策",
    "2. 航空安全、安保及机场运行管理",
    "3. 出入境管理、签证及外国人居留政策",
    "4. 海关、进出口及货运监管",
    "5. 税务、增值税及财政政策",
    "6. 劳动用工、薪酬及社会保障",
    "7. 外商投资、商业登记及企业经营",
    "8. 外汇管理、银行及金融监管",
    "9. 数据保护、网络安全及个人信息管理",
    "10. 消费者权益、票务销售及服务管理",
    "11. 反洗钱、反恐融资及商业合规",
    "12. 环境保护、公共卫生及其他经营监管",
]

POLICY_STATUS_OPTIONS = [
    "已发布、尚未生效",
    "已正式生效",
    "征求意见稿",
    "政策草案",
    "政策修订",
    "已废止或失效",
    "官方信息尚未核实",
]

# 状态优先级（用于同一政策跨日合并时保留更权威或较新状态）
POLICY_AUTHORITY_RANK = {
    "官方原文直连": 2,
    "媒体报道（待核实官方原文）": 1,
}


def log(message: str) -> None:
    print(message, flush=True)


def parse_target_date(argv: list[str]) -> date:
    for i, arg in enumerate(argv):
        if arg == "--date" and i + 1 < len(argv):
            return datetime.strptime(argv[i + 1].strip(), "%Y-%m-%d").date()
        if arg.startswith("--date="):
            return datetime.strptime(arg.split("=", 1)[1].strip(), "%Y-%m-%d").date()
    return NOW_KH.date()


def parse_mode(argv: list[str]) -> str:
    for i, arg in enumerate(argv):
        if arg == "--mode" and i + 1 < len(argv):
            val = argv[i + 1].strip().lower()
            if val in {"weekly", "monthly", "auto"}:
                return val
        if arg.startswith("--mode="):
            val = arg.split("=", 1)[1].strip().lower()
            if val in {"weekly", "monthly", "auto"}:
                return val
    return "auto"


def is_last_thursday_of_month(target_date: date) -> bool:
    """判断 target_date 是否为当月最后一个周四（weekday()==3）。"""
    if target_date.weekday() != 3:
        return False
    days_in_month = calendar.monthrange(target_date.year, target_date.month)[1]
    return (target_date.day + 7) > days_in_month


def is_last_wednesday_of_month(target_date: date) -> bool:
    """保留历史函数名以兼容旧脚本调用，实际判断已升级为最后一个周四规则请在外部使用 is_last_thursday_of_month。"""
    if target_date.weekday() != 2:
        return False
    days_in_month = calendar.monthrange(target_date.year, target_date.month)[1]
    return (target_date.day + 7) > days_in_month


def get_period_ranges(target_date: date) -> dict[str, tuple[date, date]]:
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


_KNOWN_ENDED_EVENTS: list[dict[str, Any]] = [
    {
        "end_date": date(2026, 11, 15),
        "keywords": [
            "法语国家峰会", "法语国家组织峰会", "法语国家国际组织峰会", "法语峰会",
            "francophonie summit", "francophone summit", "oif summit",
            "sommet de la francophonie", "20th francophonie", "xxe sommet",
        ],
        "future_exemptions": [
            "2027", "2028", "2029", "2030", "21st", "xxie", "第21届", "下一届", "下届",
        ],
    },
]


def _is_known_ended_event_text(text: str, ref_date: date) -> bool:
    if not text:
        return False
    lower = text.lower()
    for ev in _KNOWN_ENDED_EVENTS:
        if ref_date <= ev["end_date"]:
            continue
        if any(kw in lower for kw in ev["keywords"]):
            if any(ex in lower for ex in ev["future_exemptions"]):
                continue
            return True
    return False


def merge_events_across_days(raw_events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """跨日合并第5板块重点会议会展及节庆活动，保留最新预测与出现次数"""
    merged: list[dict[str, Any]] = []
    # 按归档日期升序遍历，确保相同活动用较新报道覆盖或补充
    for ev in sorted(raw_events, key=lambda x: x.get("归档日期", "")):
        name = str(ev.get("活动名称", "")).strip()
        if not name:
            continue
        if _is_known_ended_event_text(f"{name} {ev.get('举办时间', '')}", NOW_KH.date()):
            continue
        link = canonicalize_url(ev.get("来源链接", ""))
        matched = None
        for ex in merged:
            ex_link = canonicalize_url(ex.get("来源链接", ""))
            if (link and ex_link and link == ex_link) or (
                _title_similarity(name, ex.get("活动名称", "")) >= 0.72
            ):
                matched = ex
                break

        if matched is not None:
            matched["跟踪天数"] = matched.get("跟踪天数", 1) + 1
            if ev.get("归档日期") and ev["归档日期"] not in matched.get("出现日期列表", []):
                matched.setdefault("出现日期列表", []).append(ev["归档日期"])
            # 若新记录置信度更高，或人数不再是“公开资料未披露”，则更新关键预测字段
            if (
                ("公开资料未披露" in str(matched.get("预计参与人数", "")) and "公开资料未披露" not in str(ev.get("预计参与人数", "")))
                or (ev.get("置信度") == "高" and matched.get("置信度") != "高")
            ):
                for k, v in ev.items():
                    if k not in {"跟踪天数", "出现日期列表"} and v:
                        matched[k] = v
        else:
            rec = dict(ev)
            rec["跟踪天数"] = 1
            rec["出现日期列表"] = [ev.get("归档日期", "")] if ev.get("归档日期") else []
            merged.append(rec)

    conf_rank = {"高": 3, "中": 2, "低": 1}
    merged.sort(key=lambda x: (conf_rank.get(x.get("置信度", "低"), 0), x.get("跟踪天数", 1), x.get("归档日期", "")), reverse=True)
    return merged


def merge_policies_across_days(raw_policies: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    跨日合并第6板块法规与政策：
    同一法规出现多日跟踪时，优先保留“官方原文直连”及较新归档日期的记录。
    """
    merged: list[dict[str, Any]] = []
    for pol in sorted(raw_policies, key=lambda x: x.get("归档日期", "")):
        name = str(pol.get("政策或法规名称", "")).strip()
        if not name:
            continue
        o_link = canonicalize_url(pol.get("原始官方链接", ""))
        n_link = canonicalize_url(pol.get("新闻来源链接", ""))

        matched = None
        for ex in merged:
            ex_o = canonicalize_url(ex.get("原始官方链接", ""))
            ex_n = canonicalize_url(ex.get("新闻来源链接", ""))
            if (
                (o_link and ex_o and o_link == ex_o)
                or (n_link and ex_n and n_link == ex_n)
                or (_title_similarity(name, ex.get("政策或法规名称", "")) >= 0.72)
            ):
                matched = ex
                break

        if matched is not None:
            matched["跟踪天数"] = matched.get("跟踪天数", 1) + 1
            if pol.get("归档日期") and pol["归档日期"] not in matched.get("出现日期列表", []):
                matched.setdefault("出现日期列表", []).append(pol["归档日期"])
            old_rank = POLICY_AUTHORITY_RANK.get(matched.get("来源权威级别", ""), 0)
            new_rank = POLICY_AUTHORITY_RANK.get(pol.get("来源权威级别", ""), 0)
            if new_rank > old_rank or (new_rank == old_rank and pol.get("归档日期", "") >= matched.get("归档日期", "")):
                for k, v in pol.items():
                    if k not in {"跟踪天数", "出现日期列表"} and v:
                        matched[k] = v
        else:
            rec = dict(pol)
            rec["跟踪天数"] = 1
            rec["出现日期列表"] = [pol.get("归档日期", "")] if pol.get("归档日期") else []
            merged.append(rec)

    def sort_key(p: dict[str, Any]) -> tuple[int, int, int, str]:
        need_action = 1 if p.get("是否需要营业部采取行动") == "是" else 0
        need_flow = 1 if p.get("是否需要调整现有业务流程") == "是" else 0
        auth = POLICY_AUTHORITY_RANK.get(p.get("来源权威级别", ""), 0)
        return (need_action, need_flow, auth, str(p.get("归档日期", "")))

    merged.sort(key=sort_key, reverse=True)
    return merged


def aggregate_historical_reports(start_date: date, end_date: date) -> dict[str, Any]:
    """
    严格基于 reports/daily_YYYY-MM-DD.json 汇总指定日期范围的历史数据。
    兼容旧版（4板块）与新版（6板块，含 events_analysis 与 policies_analysis）。
    明确区分“有数据日期”与“缺失日期”，绝不将缺失日期当作零数据。
    """
    total_days = (end_date - start_date).days + 1
    available_dates: list[str] = []
    missing_dates: list[str] = []
    daily_snapshots: list[dict[str, Any]] = []
    raw_items: list[dict[str, Any]] = []
    raw_events: list[dict[str, Any]] = []
    raw_policies: list[dict[str, Any]] = []
    holiday_reminders: list[dict[str, Any]] = []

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
                kept_count = 0
                for item in news_list:
                    if isinstance(item, dict):
                        item_text = f"{item.get('标题', '')} {item.get('原标题', '')}"
                        if _is_known_ended_event_text(item_text, end_date):
                            continue
                        enriched = dict(item)
                        enriched["归档日期"] = d_str
                        raw_items.append(enriched)
                        kept_count += 1
                daily_snapshots[-1]["count"] = kept_count

                for ev in data.get("events_analysis") or []:
                    if isinstance(ev, dict):
                        e_copy = dict(ev)
                        e_copy["归档日期"] = d_str
                        raw_events.append(e_copy)

                for pol in data.get("policies_analysis") or []:
                    if isinstance(pol, dict):
                        p_copy = dict(pol)
                        p_copy["归档日期"] = d_str
                        raw_policies.append(p_copy)

                if data.get("fixed_holiday_reminders"):
                    holiday_reminders = list(data.get("fixed_holiday_reminders") or [])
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
    merged_events = merge_events_across_days(raw_events)
    merged_policies = merge_policies_across_days(raw_policies)

    category_counts = Counter(item.get("分类", "未分类") for item in merged_items)
    event_conf_counts = Counter(ev.get("置信度", "低") for ev in merged_events)
    policy_status_counts = Counter(p.get("政策状态", "官方信息尚未核实") for p in merged_policies)
    policy_domain_counts = Counter(p.get("涉及合规领域", "未分类") for p in merged_policies)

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
        "events_analysis": merged_events,
        "event_conf_counts": dict(event_conf_counts),
        "policies_analysis": merged_policies,
        "policy_status_counts": dict(policy_status_counts),
        "policy_domain_counts": dict(policy_domain_counts),
        "policy_action_count": sum(1 for p in merged_policies if p.get("是否需要营业部采取行动") == "是"),
        "policy_flow_count": sum(1 for p in merged_policies if p.get("是否需要调整现有业务流程") == "是"),
        "holiday_reminders": holiday_reminders,
    }


def gemini_generate(prompt: str, timeout: int = 80) -> str:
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
    is_monthly = report_type == "monthly"
    period_label = "阶段性月报（当月1日至推送日前一日）" if is_monthly else "周报（过去7个自然日）"
    word_limit = "1800" if is_monthly else "1500"

    if agg["available_days"] == 0 or (
        agg["unique_event_count"] == 0 and not agg["events_analysis"] and not agg["policies_analysis"]
    ):
        return (
            f"本周期（{agg['start_date']} 至 {agg['end_date']}）共 {agg['total_days']} 天，"
            f"实际有效归档日报 {agg['available_days']} 天（缺失 {agg['missing_days']} 天），"
            "暂无足够的已归档市场动态可供综合分析。"
        )

    if not GEMINI_KEY:
        return "未配置 GEMINI_API_KEY，暂无AI综合研判；请查看下方统计表与六大板块明细。"

    missing_note = (
        f"缺失日期：{', '.join(agg['missing_dates'])}（共 {agg['missing_days']} 天无归档文件，严禁推测或补全这些日期的数据）"
        if agg["missing_dates"]
        else "无缺失日期，本周期每日归档数据完整。"
    )

    top_items = agg["items"][:40]
    events_text = "\n".join(
        f"{idx}. [{it.get('分类', '')}] {it.get('标题', '')} "
        f"(归档日:{it.get('归档日期', '')}, 媒体关注度:{it.get('报道热度', 1)}, 来源:{it.get('来源', '')})"
        for idx, it in enumerate(top_items, 1)
    ) or "无常规归档事件"

    sec5_digest = "\n".join(
        f"- {ev.get('活动名称', '')}｜类别:{ev.get('活动分类', '')}｜时间:{ev.get('举办时间', '')}｜地点:{ev.get('举办地点', '')}｜"
        f"数据性质:{ev.get('数据性质', '')}｜置信度:{ev.get('置信度', '')}｜机场影响:{ev.get('涉及机场影响', '')}"
        for ev in agg["events_analysis"][:15]
    ) or "本周期暂无新增第5板块结构化活动预测记录"

    sec6_digest = "\n".join(
        f"- {p.get('政策或法规名称', '')}｜领域:{p.get('涉及合规领域', '')}｜状态:{p.get('政策状态', '')}｜"
        f"来源级别:{p.get('来源权威级别', '')}｜需调整流程:{p.get('是否需要调整现有业务流程', '')}｜需采取行动:{p.get('是否需要营业部采取行动', '')}"
        for p in agg["policies_analysis"][:18]
    ) or "本周期暂无新增第6板块结构化合规政策记录"

    focus_guidance = (
        "请重点提炼当月市场趋势演进、供需与客流变化、政策法规落地进展、核心航司竞争格局（海航、东航、南航、厦航及选择性监测柬国航/柬埔寨航空/春秋航空等）与经营策略建议，严禁简单复制或罗列日报原文！"
        if is_monthly
        else "请重点汇总本周重要市场动态、新出台/修订的政策法规、航空竞争动态（海航、东航、南航、厦航及选择性监测柬国航/柬埔寨航空/春秋航空等）与经营影响分析，严禁简单复制或罗列日报原文！"
    )

    prompt = f"""
你是中国国际航空驻金边营业部的资深市场分析人员。请基于已归档的历史日报数据（六大监测板块），撰写内部市场{period_label}综合研判。
统计区间：{agg['start_date']} 至 {agg['end_date']}（共 {agg['total_days']} 天，已归档 {agg['available_days']} 天）。
数据完整性说明：{missing_note}

【核心写作导向】
{focus_guidance}

【硬性纪律】
1. 只能基于下方提供的已归档事件撰写，严禁编造任何未列出的航班、班次、票价、参与人数、增长百分比或政策；缺失日期不得当作“零新闻”或脑补。
2. 只输出以下七个部分，不要添加大标题或落款日期；全文控制在 {word_limit} 个汉字以内，短句分条，关键结论、航司、航线与风险使用**加粗**。
3. 航司与机场规范：统一写**国航金边—北京航线**、**深航金边—深圳航线**、**海航海口—金边航线**（海航统一使用简称“海航”）、**德崇国际机场**（严禁写TIA或CA KTI—PEK）。
4. 第5板块必须区分①已公布实际数据/②主办方预测数据/③AI推测，并保留置信度标注；已结束活动不得作为未来活动预测。
5. 第6板块必须准确引用7类法定状态，严禁把“官方信息尚未核实”或“政策草案/征求意见稿”写成“已正式生效”。
6. 第七部分行动建议直接用“1. 2. 3. 4.”编号列出具体业务动作，不要在开头写“建议：”二字。

**一、本周期宏观经贸与出入境政策趋势**
**二、柬埔寨民航与机场运行动态**
**三、同业航司与渠道竞争格局**
重点覆盖海航、东航、南航、厦航，并结合实际新闻动态分析柬国航、柬埔寨航空、春秋航空等航司及渠道竞争，不得只关注单一竞争对手。
**四、重要会议会展及节庆活动预测汇总**
总结未来重点活动分布、机场（德崇国际机场/暹粒吴哥机场/西哈努克机场）阶段性高峰窗口、团队客源与营销关注点，注明数据性质与置信度。
**五、法律法规与12大合规领域监测汇总**
按领域与政策状态归纳影响营业部的重点政策，单独突出“需调整业务流程”或“需营业部采取行动”的条目及核实状态。
**六、对国航金边—北京线与深航金边—深圳线的阶段性影响评估**
分条评估**客运市场**、**收益与价格压力**、**航线竞争格局**、**航空货运**及**核心机会与风险**。
**七、下阶段营业部重点工作建议**
提出 3—5 条可落地的具体跟进事项。

【本周期已归档重点事件（常规六板块去重）】
{events_text}

【第5板块结构化活动预测清单】
{sec5_digest}

【第6板块结构化合规政策清单】
{sec6_digest}
"""
    try:
        res = gemini_generate(prompt, timeout=90)
        return clean_markdown_symbols(res).replace("海南航空", "海航") if res else "AI未生成综合研判。"
    except Exception as exc:
        safe_err = re.sub(r"(key=)[^&\s\"']+", r"\1***", str(exc))
        if GEMINI_KEY:
            safe_err = safe_err.replace(GEMINI_KEY, "***")
        log(f"[警告] Gemini {report_type} 分析失败：{safe_err}")
        return "AI综合研判暂不可用，请查阅下方六大板块统计表与台账附件。"


def _set_cell_background(cell, hex_color: str) -> None:
    shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hex_color}"/>')
    cell._tc.get_or_add_tcPr().append(shading)


def _set_cell_margins(cell, top=90, bottom=90, left=110, right=110) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    tcMar = OxmlElement("w:tcMar")
    for m, val in [("top", top), ("bottom", bottom), ("left", left), ("right", right)]:
        node = OxmlElement(f"w:{m}")
        node.set(qn("w:w"), str(val))
        node.set(qn("w:type"), "dxa")
        tcMar.append(node)
    tcPr.append(tcMar)


def _add_styled_heading(doc: Document, text: str, size: float = 12.5, space_before: int = 12) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(space_before)
    p.paragraph_format.space_after = Pt(4)
    r = p.add_run(text)
    r.bold = True
    r.font.size = Pt(size)
    r.font.color.rgb = RGBColor(0x14, 0x4A, 0x7E)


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
    style_normal.font.size = Pt(10)
    style_normal.font.color.rgb = RGBColor(0x22, 0x2B, 0x3A)

    p_title = doc.add_paragraph()
    p_title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run_t = p_title.add_run(title)
    run_t.bold = True
    run_t.font.size = Pt(15.5)
    run_t.font.color.rgb = RGBColor(0x14, 0x4A, 0x7E)

    p_meta = doc.add_paragraph()
    p_meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
    meta_text = (
        f"统计区间：{agg['start_date']} 至 {agg['end_date']}（共 {agg['total_days']} 天） ｜ "
        f"生成时间：{NOW_KH.strftime('%Y-%m-%d %H:%M')}（柬埔寨时间）\n"
        f"数据覆盖：已归档 {agg['available_days']} 天，缺失 {agg['missing_days']} 天 ｜ "
        f"去重事件：{agg['unique_event_count']} 条 ｜ 重点活动预测：{len(agg['events_analysis'])} 项 ｜ 法规政策：{len(agg['policies_analysis'])} 条"
    )
    if report_type == "monthly":
        meta_text += "\n【注：本报告为当月1日至推送日前一日之阶段性月报】"
    run_m = p_meta.add_run(meta_text)
    run_m.font.size = Pt(9)
    run_m.font.color.rgb = RGBColor(0x5A, 0x68, 0x7A)

    if agg["missing_dates"]:
        p_warn = doc.add_paragraph()
        r_warn = p_warn.add_run(
            f"⚠ 数据完整性提示：以下日期缺少每日归档文件，已如实标记未作补全：{', '.join(agg['missing_dates'])}"
        )
        r_warn.bold = True
        r_warn.font.size = Pt(9)
        r_warn.font.color.rgb = RGBColor(0xB4, 0x3C, 0x1E)

    # 一、六大板块统计
    _add_styled_heading(doc, "一、六大固定监测板块数据统计概览", space_before=8)
    table = doc.add_table(rows=1, cols=3)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.style = "Table Grid"
    for idx, text in enumerate(["监测板块", "去重有效事件数", "占比"]):
        cell = table.rows[0].cells[idx]
        _set_cell_background(cell, "174A7E")
        _set_cell_margins(cell)
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = p.add_run(text)
        r.bold = True
        r.font.size = Pt(9.5)
        r.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)

    total_u = max(1, agg["unique_event_count"])
    for cat in CATEGORIES_ORDER:
        cnt = agg["category_counts"].get(cat, 0)
        row_cells = table.add_row().cells
        vals = [cat, f"{cnt} 条", f"{(cnt / total_u * 100):.1f}%" if agg["unique_event_count"] else "0.0%"]
        for idx, val in enumerate(vals):
            _set_cell_margins(row_cells[idx], top=65, bottom=65)
            p = row_cells[idx].paragraphs[0]
            p.alignment = WD_ALIGN_PARAGRAPH.LEFT if idx == 0 else WD_ALIGN_PARAGRAPH.CENTER
            r = p.add_run(val)
            r.font.size = Pt(9.5)

    # 二、综合研判
    _add_styled_heading(doc, "二、市场与合规态势综合研判（AI 辅助汇总）")
    for line in analysis.splitlines():
        clean_line = line.strip()
        if not clean_line:
            continue
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(3)
        parts = re.split(r"(\*\*.*?\*\*)", clean_line)
        for part in parts:
            if part.startswith("**") and part.endswith("**"):
                r = p.add_run(part[2:-2])
                r.bold = True
            else:
                p.add_run(part)

    # 三、第5板块专章
    _add_styled_heading(doc, f"三、重要会议会展及节庆活动航空预测（第5板块，共 {len(agg['events_analysis'])} 项）")
    if agg["events_analysis"]:
        ev_table = doc.add_table(rows=1, cols=6)
        ev_table.alignment = WD_TABLE_ALIGNMENT.CENTER
        ev_table.style = "Table Grid"
        ev_headers = ["活动名称/类别", "时间/地点", "参与人数/数据性质", "机场与航线影响", "营销机会/高峰", "置信度/不确定性"]
        for idx, text in enumerate(ev_headers):
            c = ev_table.rows[0].cells[idx]
            _set_cell_background(c, "1E5B8E")
            _set_cell_margins(c, top=70, bottom=70, left=80, right=80)
            p = c.paragraphs[0]
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            r = p.add_run(text)
            r.bold = True
            r.font.size = Pt(8.5)
            r.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)

        for ev in agg["events_analysis"]:
            rc = ev_table.add_row().cells
            cols = [
                f"{ev.get('活动名称', '')}\n[{ev.get('活动分类', '')}]",
                f"时间：{ev.get('举办时间', '')}（{ev.get('持续天数', '')}）\n地点：{ev.get('举办地点', '')}",
                f"人数：{ev.get('预计参与人数', '')}\n性质：{ev.get('数据性质', '')}\n来源：{ev.get('人数与数据来源', '')}",
                f"机场：{ev.get('涉及机场影响', '')}\n航线：{ev.get('中柬及其他国际航线影响', '')}",
                f"高峰：{ev.get('集中到达与离境高峰研判', '')}\n机会：{ev.get('重点关注航线日期与营销机会', '')}",
                f"置信度：{ev.get('置信度', '')}\n说明：{ev.get('预测依据与不确定性说明', '')}",
            ]
            for idx, val in enumerate(cols):
                _set_cell_margins(rc[idx], top=55, bottom=55, left=70, right=70)
                p = rc[idx].paragraphs[0]
                r = p.add_run(val)
                r.font.size = Pt(8)
    else:
        doc.add_paragraph("本周期内无新增第5板块结构化活动预测记录。").runs[0].font.size = Pt(9)

    # 四、第6板块专章
    _add_styled_heading(doc, f"四、法律法规与政策监测合规台账（第6板块，共 {len(agg['policies_analysis'])} 条）")
    p_kpi = doc.add_paragraph(
        f"其中：需营业部采取行动 {agg['policy_action_count']} 条 ｜ "
        f"需调整业务流程 {agg['policy_flow_count']} 条 ｜ "
        f"官方信息尚未核实 {agg['policy_status_counts'].get('官方信息尚未核实', 0)} 条"
    )
    p_kpi.runs[0].font.size = Pt(9)
    p_kpi.runs[0].bold = True

    if agg["policies_analysis"]:
        pol_table = doc.add_table(rows=1, cols=6)
        pol_table.alignment = WD_TABLE_ALIGNMENT.CENTER
        pol_table.style = "Table Grid"
        pol_headers = ["政策/法规名称及机构", "合规领域", "政策状态/权威度", "发布/生效日", "航司与营业部影响", "流程调整/需行动"]
        for idx, text in enumerate(pol_headers):
            c = pol_table.rows[0].cells[idx]
            _set_cell_background(c, "174A7E")
            _set_cell_margins(c, top=70, bottom=70, left=80, right=80)
            p = c.paragraphs[0]
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            r = p.add_run(text)
            r.bold = True
            r.font.size = Pt(8.5)
            r.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)

        for pol in agg["policies_analysis"]:
            rc = pol_table.add_row().cells
            cols = [
                f"{pol.get('政策或法规名称', '')}\n机构：{pol.get('发布机构', '')}",
                str(pol.get("涉及合规领域", "")),
                f"{pol.get('政策状态', '')}\n[{pol.get('来源权威级别', '')}]",
                f"发布：{pol.get('发布日期', '')}\n生效：{pol.get('生效日期', '')}",
                f"核心：{pol.get('政策核心内容', '')}\n影响：{pol.get('对航空公司及金边营业部的具体影响', '')}",
                f"改流程：{pol.get('是否需要调整现有业务流程', '')}\n需行动：{pol.get('是否需要营业部采取行动', '')}\n{pol.get('行动事项建议', '')}",
            ]
            for idx, val in enumerate(cols):
                _set_cell_margins(rc[idx], top=55, bottom=55, left=70, right=70)
                p = rc[idx].paragraphs[0]
                r = p.add_run(val)
                r.font.size = Pt(8)
    else:
        doc.add_paragraph("本周期内无新增第6板块结构化法规政策记录。").runs[0].font.size = Pt(9)

    # 五、六大板块新闻明细
    _add_styled_heading(doc, "五、本周期全板块重点新闻与事件明细（已去重）")
    for cat in CATEGORIES_ORDER:
        cat_items = [it for it in agg["items"] if it.get("分类") == cat]
        p_cat = doc.add_paragraph()
        p_cat.paragraph_format.space_before = Pt(7)
        rc = p_cat.add_run(f"【{cat}】（共 {len(cat_items)} 条）")
        rc.bold = True
        rc.font.size = Pt(10.5)
        rc.font.color.rgb = RGBColor(0x28, 0x78, 0xB8)

        if not cat_items:
            p_empty = doc.add_paragraph("本周期该板块无新增归档记录。")
            p_empty.runs[0].font.size = Pt(9)
            continue

        for idx, it in enumerate(cat_items, 1):
            p_item = doc.add_paragraph()
            p_item.paragraph_format.space_after = Pt(2.5)
            r_idx = p_item.add_run(f"{idx}. {it.get('标题', '')}")
            r_idx.bold = True
            r_idx.font.size = Pt(9.5)
            meta_line = (
                f"\n    来源：{it.get('来源', '')} ｜ 归档日期：{it.get('归档日期', '')} ｜ "
                f"媒体热度：{it.get('报道热度', 1)} ｜ 链接：{it.get('链接', '')}"
            )
            r_sub = p_item.add_run(meta_line)
            r_sub.font.size = Pt(8)
            r_sub.font.color.rgb = RGBColor(0x66, 0x75, 0x88)

    doc.save(output_path)


def export_periodic_excel(
    report_type: str,
    title: str,
    agg: dict[str, Any],
    output_path: Path,
) -> None:
    wb = Workbook()

    header_fill = PatternFill(start_color="174A7E", end_color="174A7E", fill_type="solid")
    sub_fill = PatternFill(start_color="E8F1FA", end_color="E8F1FA", fill_type="solid")
    warn_fill = PatternFill(start_color="FCE4D6", end_color="FCE4D6", fill_type="solid")
    green_fill = PatternFill(start_color="E6F4EA", end_color="E6F4EA", fill_type="solid")
    amber_fill = PatternFill(start_color="FEF7E0", end_color="FEF7E0", fill_type="solid")
    font_white = Font(name="Microsoft YaHei", size=9.5, bold=True, color="FFFFFF")
    font_bold = Font(name="Microsoft YaHei", size=9.5, bold=True)
    font_norm = Font(name="Microsoft YaHei", size=9.5)
    thin_side = Side(style="thin", color="D0D7DE")
    border_all = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    # ===== Sheet 1: 数据概览与完整性 =====
    ws_sum = wb.active
    ws_sum.title = "数据概览与完整性"
    ws_sum["A1"] = title
    ws_sum["A1"].font = Font(name="Microsoft YaHei", size=13.5, bold=True, color="174A7E")
    ws_sum.merge_cells("A1:D1")

    meta_rows = [
        ("统计区间", f"{agg['start_date']} 至 {agg['end_date']}"),
        ("报告性质", "当月1日至推送日前一日之阶段性月报" if report_type == "monthly" else "每周市场动态周报（7个自然日）"),
        ("生成时间（柬埔寨时间）", NOW_KH.strftime("%Y-%m-%d %H:%M")),
        ("应统计总天数", f"{agg['total_days']} 天"),
        ("实际有归档天数", f"{agg['available_days']} 天"),
        ("缺失归档天数", f"{agg['missing_days']} 天"),
        ("缺失日期明细", ", ".join(agg["missing_dates"]) if agg["missing_dates"] else "无缺失"),
        ("全板块去重有效事件总数", f"{agg['unique_event_count']} 条"),
        ("第5板块重点活动预测数", f"{len(agg['events_analysis'])} 项"),
        ("第6板块法规政策数", f"{len(agg['policies_analysis'])} 条（需行动 {agg['policy_action_count']} 条 / 需改流程 {agg['policy_flow_count']} 条）"),
    ]
    for idx, (k, v) in enumerate(meta_rows, start=3):
        c1 = ws_sum.cell(row=idx, column=1, value=k)
        c1.font = font_bold
        c1.fill = sub_fill
        c1.border = border_all
        c2 = ws_sum.cell(row=idx, column=2, value=v)
        c2.font = font_norm
        c2.border = border_all
        if k == "缺失日期明细" and agg["missing_dates"]:
            c2.fill = warn_fill

    # 六大板块表
    start_cat_row = 14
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

    # 政策状态分布表
    start_pol_row = start_cat_row + len(CATEGORIES_ORDER) + 3
    for col_idx, h in enumerate(["第6板块政策法定状态分布", "条数"], start=1):
        c = ws_sum.cell(row=start_pol_row, column=col_idx, value=h)
        c.fill = header_fill
        c.font = font_white
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.border = border_all

    for offset, st in enumerate(POLICY_STATUS_OPTIONS, start=1):
        r_idx = start_pol_row + offset
        cnt = agg["policy_status_counts"].get(st, 0)
        c1 = ws_sum.cell(row=r_idx, column=1, value=st)
        c2 = ws_sum.cell(row=r_idx, column=2, value=cnt)
        c1.font = font_norm
        c2.font = font_norm
        c1.border = border_all
        c2.border = border_all
        c2.alignment = Alignment(horizontal="center")

    ws_sum.column_dimensions["A"].width = 30
    ws_sum.column_dimensions["B"].width = 56
    ws_sum.column_dimensions["C"].width = 16
    ws_sum.column_dimensions["D"].width = 18

    # ===== Sheet 2: 重点事件明细台账（全6板块新闻） =====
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
    for idx, w in enumerate([7, 22, 48, 18, 10, 14, 18, 28, 36], start=1):
        ws_list.column_dimensions[get_column_letter(idx)].width = w

    # ===== Sheet 3: 会议会展与节庆预测（第5板块） =====
    ws_ev = wb.create_sheet(title="会议会展与节庆预测")
    ev_headers = [
        "序号", "活动名称", "活动分类（8大范围）", "举办时间", "持续天数", "举办地点",
        "预计参与人数", "数据性质（①/②/③）", "人数与数据来源",
        "国际及商务旅客比例", "主要客源国/城市", "涉及机场影响",
        "中柬及其他国际航线影响", "集中到达/离境高峰", "国航/深航经营影响",
        "重点关注航线日期与营销机会", "置信度", "预测依据与不确定性说明", "来源链接", "跟踪天数",
    ]
    for c_idx, h in enumerate(ev_headers, start=1):
        c = ws_ev.cell(row=1, column=c_idx, value=h)
        c.fill = header_fill
        c.font = font_white
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = border_all

    for idx, ev in enumerate(agg["events_analysis"], start=1):
        r_idx = idx + 1
        vals = [
            idx,
            ev.get("活动名称", ""),
            ev.get("活动分类", ""),
            ev.get("举办时间", ""),
            ev.get("持续天数", ""),
            ev.get("举办地点", ""),
            ev.get("预计参与人数", ""),
            ev.get("数据性质", ""),
            ev.get("人数与数据来源", ""),
            ev.get("国际参与者与商务旅客比例", ""),
            ev.get("主要客源国及客源城市", ""),
            ev.get("涉及机场影响", ""),
            ev.get("中柬及其他国际航线影响", ""),
            ev.get("集中到达与离境高峰研判", ""),
            ev.get("对国航客座率销售收益及团队客源影响", ""),
            ev.get("重点关注航线日期与营销机会", ""),
            ev.get("置信度", ""),
            ev.get("预测依据与不确定性说明", ""),
            ev.get("来源链接", ""),
            ev.get("跟踪天数", 1),
        ]
        for c_idx, val in enumerate(vals, start=1):
            cell = ws_ev.cell(row=r_idx, column=c_idx, value=val)
            cell.font = font_norm
            cell.border = border_all
            cell.alignment = Alignment(
                horizontal="center" if c_idx in {1, 17, 20} else "left",
                vertical="center",
                wrap_text=True,
            )
            if c_idx == 17:
                if val == "高":
                    cell.fill = green_fill
                elif val == "中":
                    cell.fill = amber_fill

    ws_ev.freeze_panes = "C2"
    ws_ev.auto_filter.ref = f"A1:T{max(2, len(agg['events_analysis']) + 1)}"
    ev_widths = [6, 30, 24, 16, 12, 18, 18, 22, 22, 18, 20, 26, 28, 24, 26, 28, 10, 30, 30, 10]
    for idx, w in enumerate(ev_widths, start=1):
        ws_ev.column_dimensions[get_column_letter(idx)].width = w

    # ===== Sheet 4: 法规政策12领域合规台账（第6板块） =====
    ws_pol = wb.create_sheet(title="法规政策12领域合规台账")
    pol_headers = [
        "序号", "政策或法规名称", "发布机构", "涉及合规领域（12大领域）", "次要领域",
        "政策状态（7类严格区分）", "来源权威级别", "发布日期", "生效日期", "适用对象",
        "政策核心内容", "对航司及金边营业部影响", "是否需调整业务流程", "是否需采取行动",
        "行动事项建议", "执行及跟踪状态", "核实说明", "原始官方链接", "新闻来源链接", "跟踪天数",
    ]
    for c_idx, h in enumerate(pol_headers, start=1):
        c = ws_pol.cell(row=1, column=c_idx, value=h)
        c.fill = header_fill
        c.font = font_white
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = border_all

    for idx, pol in enumerate(agg["policies_analysis"], start=1):
        r_idx = idx + 1
        vals = [
            idx,
            pol.get("政策或法规名称", ""),
            pol.get("发布机构", ""),
            pol.get("涉及合规领域", ""),
            pol.get("次要合规领域", ""),
            pol.get("政策状态", ""),
            pol.get("来源权威级别", ""),
            pol.get("发布日期", ""),
            pol.get("生效日期", ""),
            pol.get("适用对象", ""),
            pol.get("政策核心内容", ""),
            pol.get("对航空公司及金边营业部的具体影响", ""),
            pol.get("是否需要调整现有业务流程", ""),
            pol.get("是否需要营业部采取行动", ""),
            pol.get("行动事项建议", ""),
            pol.get("政策执行及跟踪状态", ""),
            pol.get("核实说明", ""),
            pol.get("原始官方链接", ""),
            pol.get("新闻来源链接", ""),
            pol.get("跟踪天数", 1),
        ]
        for c_idx, val in enumerate(vals, start=1):
            cell = ws_pol.cell(row=r_idx, column=c_idx, value=val)
            cell.font = font_norm
            cell.border = border_all
            cell.alignment = Alignment(
                horizontal="center" if c_idx in {1, 6, 8, 9, 13, 14, 20} else "left",
                vertical="center",
                wrap_text=True,
            )
            if c_idx == 6:
                if val == "已正式生效":
                    cell.fill = green_fill
                elif val in {"政策草案", "征求意见稿"}:
                    cell.fill = amber_fill
                elif val == "已废止或失效":
                    cell.fill = warn_fill
            if c_idx in {13, 14} and val == "是":
                cell.fill = warn_fill

    ws_pol.freeze_panes = "C2"
    ws_pol.auto_filter.ref = f"A1:T{max(2, len(agg['policies_analysis']) + 1)}"
    pol_widths = [6, 30, 20, 26, 18, 18, 22, 13, 14, 20, 32, 32, 14, 14, 28, 24, 28, 28, 28, 10]
    for idx, w in enumerate(pol_widths, start=1):
        ws_pol.column_dimensions[get_column_letter(idx)].width = w

    wb.save(output_path)


def format_analysis_html(analysis: str) -> str:
    escaped = html.escape(analysis)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)
    return escaped.replace("\n", "<br>")


def _confidence_style(conf: str) -> str:
    if conf == "高":
        return "background:#e6f4ea;color:#137333;border:1px solid #ceead6;"
    if conf == "中":
        return "background:#fef7e0;color:#b06000;border:1px solid #feefc3;"
    return "background:#f1f3f4;color:#5f6368;border:1px solid #dadce0;"


def _policy_status_style(status: str) -> str:
    if status == "已正式生效":
        return "background:#e6f4ea;color:#137333;border:1px solid #ceead6;"
    if status == "已发布、尚未生效":
        return "background:#e8f0fe;color:#1967d2;border:1px solid #d2e3fc;"
    if status in {"征求意见稿", "政策草案"}:
        return "background:#fef7e0;color:#b06000;border:1px solid #feefc3;"
    if status == "政策修订":
        return "background:#f3e8fd;color:#7627bb;border:1px solid #e9d2fd;"
    if status == "已废止或失效":
        return "background:#fce8e6;color:#c5221f;border:1px solid #fad2cf;"
    return "background:#f1f5f9;color:#475569;border:1px solid #cbd5e1;"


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

    # 第5板块 HTML
    ev_cards = []
    for idx, ev in enumerate(agg["events_analysis"], 1):
        conf = ev.get("置信度", "低")
        link = html.escape(ev.get("来源链接", ""), quote=True)
        t_html = f'<a href="{link}" target="_blank" rel="noopener">{html.escape(ev.get("活动名称", ""))}</a>' if link else html.escape(ev.get("活动名称", ""))
        ev_cards.append(
            f'<div class="card">'
            f'<div class="card-head"><strong>{idx}. {t_html}</strong>'
            f'<span class="tags">'
            f'<span class="tag tag-neutral">{html.escape(ev.get("数据性质", ""))}</span>'
            f'<span class="tag" style="{_confidence_style(conf)}">置信度：{html.escape(conf)}</span>'
            f'</span></div>'
            f'<div class="meta">类别：{html.escape(ev.get("活动分类", ""))} ｜ 时间：{html.escape(ev.get("举办时间", ""))}（{html.escape(ev.get("持续天数", ""))}） ｜ 地点：{html.escape(ev.get("举办地点", ""))} ｜ 跟踪：{ev.get("跟踪天数", 1)}天</div>'
            f'<div class="detail"><strong>预计人数：</strong>{html.escape(ev.get("预计参与人数", ""))}（{html.escape(ev.get("人数与数据来源", ""))}）<br>'
            f'<strong>机场/航线影响：</strong>{html.escape(ev.get("涉及机场影响", ""))}；{html.escape(ev.get("中柬及其他国际航线影响", ""))}<br>'
            f'<strong>高峰与营销机会：</strong>{html.escape(ev.get("集中到达与离境高峰研判", ""))}；{html.escape(ev.get("重点关注航线日期与营销机会", ""))}<br>'
            f'<strong>依据与不确定性：</strong>{html.escape(ev.get("预测依据与不确定性说明", ""))}</div></div>'
        )

    # 第6板块 HTML
    pol_cards = []
    for idx, pol in enumerate(agg["policies_analysis"], 1):
        st = pol.get("政策状态", "官方信息尚未核实")
        o_link = html.escape(pol.get("原始官方链接", ""), quote=True)
        n_link = html.escape(pol.get("新闻来源链接", ""), quote=True)
        links = []
        if o_link:
            links.append(f'<a href="{o_link}" target="_blank" rel="noopener">原始官方链接</a>')
        if n_link and n_link != o_link:
            links.append(f'<a href="{n_link}" target="_blank" rel="noopener">新闻来源链接</a>')
        pol_cards.append(
            f'<div class="card">'
            f'<div class="card-head"><strong>{idx}. {html.escape(pol.get("政策或法规名称", ""))}</strong>'
            f'<span class="tags">'
            f'<span class="tag" style="{_policy_status_style(st)}">{html.escape(st)}</span>'
            f'<span class="tag tag-neutral">{html.escape(pol.get("来源权威级别", ""))}</span>'
            f'</span></div>'
            f'<div class="meta">领域：{html.escape(pol.get("涉及合规领域", ""))} ｜ 发布机构：{html.escape(pol.get("发布机构", ""))} ｜ 发布：{html.escape(pol.get("发布日期", ""))} ｜ 生效：{html.escape(pol.get("生效日期", ""))}</div>'
            f'<div class="detail"><strong>核心内容：</strong>{html.escape(pol.get("政策核心内容", ""))}<br>'
            f'<strong>对航司/营业部影响：</strong>{html.escape(pol.get("对航空公司及金边营业部的具体影响", ""))}<br>'
            f'<strong>流程与行动：</strong>需调整业务流程：<strong>{html.escape(pol.get("是否需要调整现有业务流程", ""))}</strong> ｜ '
            f'需采取行动：<strong>{html.escape(pol.get("是否需要营业部采取行动", ""))}</strong>'
            f'{("（" + html.escape(pol.get("行动事项建议", "")) + "）") if pol.get("行动事项建议") else ""}<br>'
            f'<strong>核实说明：</strong>{html.escape(pol.get("核实说明", ""))} ｜ {" ｜ ".join(links) if links else "无直连"}</div></div>'
        )

    sections_html = []
    for cat in CATEGORIES_ORDER:
        cat_items = [it for it in agg["items"] if it.get("分类") == cat]
        if not cat_items:
            continue
        sections_html.append(f"<h3>{html.escape(cat)}（{len(cat_items)}条）</h3><ul>")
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
body{{font-family:Arial,'Microsoft YaHei',sans-serif;max-width:980px;margin:24px auto;padding:0 16px;color:#243044;line-height:1.7}}
h1{{color:#174a7e;margin-bottom:8px}} h2{{border-left:4px solid #2878b8;padding-left:10px;margin-top:30px;color:#174a7e}}
h3{{color:#1e3a5f;margin-top:20px}}
.badge{{display:inline-block;background:#174a7e;color:#fff;padding:2px 10px;border-radius:4px;font-size:12px;margin-bottom:8px}}
.downloads{{background:#eef5fc;padding:12px 16px;border-radius:8px;margin:14px 0;border:1px solid #cfe2f3}}
.downloads a{{margin-right:18px;font-weight:bold;color:#145da0}}
.warn{{background:#fff4e5;border-left:4px solid #d97706;padding:12px 16px;border-radius:6px;margin:14px 0;color:#7c2d12;font-size:14px}}
.summary{{background:#f0f6fc;padding:18px;border-radius:8px;margin:18px 0}}
.card{{border:1px solid #dce3ec;border-radius:8px;padding:12px 14px;margin:12px 0;background:#fff}}
.card-head{{display:flex;justify-content:space-between;align-items:flex-start;gap:10px;flex-wrap:wrap}}
.tags{{display:flex;gap:6px;flex-wrap:wrap}}
.tag{{font-size:11.5px;padding:2px 8px;border-radius:4px;white-space:nowrap}}
.tag-neutral{{background:#f1f5f9;color:#334155;border:1px solid #cbd5e1}}
.meta{{font-size:12px;color:#5a687a;margin:4px 0 6px}}
.detail{{font-size:13px;color:#334155}}
table{{width:100%;border-collapse:collapse;margin:14px 0;font-size:13.5px}}
th,td{{border:1px solid #d0d7de;padding:7px 12px;text-align:center}}
th{{background:#174a7e;color:#fff}} td:first-child{{text-align:left}}
li{{margin:9px 0}} small{{display:block;color:#687789}} a{{color:#145da0;text-decoration:none}}
footer{{margin-top:36px;color:#888;font-size:12px;border-top:1px solid #e5e7eb;padding-top:12px}}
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
  <a href="{html.escape(xlsx_rel_path, quote=True)}" download>下载 Excel 四表台账 (.xlsx)</a>
</div>
{missing_banner}
<table>
  <thead><tr><th>监测板块（六大固定板块）</th><th>去重有效事件数</th><th>占比</th></tr></thead>
  <tbody>{''.join(cat_rows)}</tbody>
</table>
<div class="summary"><strong>阶段性市场与合规综合研判</strong><br><br>{format_analysis_html(analysis)}</div>
<h2>重要会议会展及节庆活动预测（第5板块 · {len(agg['events_analysis'])} 项）</h2>
{''.join(ev_cards) if ev_cards else '<p>本周期暂无第5板块结构化活动预测归档。</p>'}
<h2>法律法规与12大合规领域监测（第6板块 · {len(agg['policies_analysis'])} 条）</h2>
<p style="font-size:13px;color:#475569">需营业部采取行动：<strong>{agg['policy_action_count']}</strong> 条 ｜ 需调整现有业务流程：<strong>{agg['policy_flow_count']}</strong> 条 ｜ 官方信息待核实：<strong>{agg['policy_status_counts'].get('官方信息尚未核实', 0)}</strong> 条</p>
{''.join(pol_cards) if pol_cards else '<p>本周期暂无第6板块结构化合规政策归档。</p>'}
<h2>本周期全板块新闻明细（已去重）</h2>
{''.join(sections_html) if sections_html else '<p>本周期暂无符合条件的新增归档记录。</p>'}
<footer>本页面由 MarketAgent 周报/月报引擎自动生成，严格基于历史日报归档数据汇总（兼容旧版4板块历史JSON）。</footer>
</body>
</html>"""


def update_periodic_index_html() -> None:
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
<p>更新机制：每周四 09:00（柬埔寨时间）独立生成并推送周报；每月最后一个周四 10:00（柬埔寨时间）独立生成并推送当月阶段性月报（共用日报已采集原始数据）。</p>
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
            "events_forecast_count": len(agg["events_analysis"]),
            "policies_count": len(agg["policies_analysis"]),
            "policy_action_count": agg["policy_action_count"],
            "policy_flow_count": agg["policy_flow_count"],
            "policy_status_counts": agg["policy_status_counts"],
            "event_conf_counts": agg["event_conf_counts"],
        },
        "analysis": analysis,
    }
    (REPORTS_DIR / f"{base_name}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    log(f"已完成 {report_type} 报告生成：{html_filename} / {docx_filename} / {xlsx_filename}")
    return payload


def _manifest_path_for_mode(mode: str) -> Path:
    if mode == "weekly":
        return REPORTS_DIR / "latest_weekly.json"
    if mode == "monthly":
        return REPORTS_DIR / "latest_monthly.json"
    return REPORTS_DIR / "latest_periodic.json"


def _monthly_push_key(target_date: date) -> str:
    end_date = target_date - timedelta(days=1)
    return f"monthly_{end_date.strftime('%Y-%m')}"


def is_monthly_due(target_date: date, force: bool = False) -> tuple[bool, str]:
    """判断目标日期是否应执行月报任务：必须是当月最后一个周四，且当月尚未推送过。"""
    if not is_last_thursday_of_month(target_date):
        return False, f"{target_date.isoformat()} 不是本月最后一个周四，跳过月报。"
    push_log = _load_push_log()
    month_key = _monthly_push_key(target_date)
    if not force and push_log.get(month_key):
        return False, f"当月月报（{month_key}）已推送过，跳过重复执行。"
    return True, f"{target_date.isoformat()} 为本月最后一个周四，且 {month_key} 尚未推送，允许执行。"


def build(target_date: date, force_month: bool = False, mode: str = "auto") -> None:
    target_str = target_date.strftime("%Y-%m-%d")
    ranges = get_period_ranges(target_date)
    generated: list[dict[str, Any]] = []

    if mode == "weekly":
        w_start, w_end = ranges["weekly"]
        rep = build_single_periodic("weekly", w_start, w_end, target_date)
        generated.append(rep)
        (REPORTS_DIR / "latest_weekly.json").write_text(
            json.dumps({"date": target_str, "mode": "weekly", "reports": [rep]}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    elif mode == "monthly":
        if not force_month and not is_last_thursday_of_month(target_date):
            log(f"[跳过] {target_str} 不是本月最后一个周四，本次不生成月报。")
            return
        m_start, m_end = ranges["monthly"]
        rep = build_single_periodic("monthly", m_start, m_end, target_date)
        generated.append(rep)
        (REPORTS_DIR / "latest_monthly.json").write_text(
            json.dumps({"date": target_str, "mode": "monthly", "reports": [rep]}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    else:
        include_monthly = force_month or is_last_thursday_of_month(target_date)
        w_start, w_end = ranges["weekly"]
        w_rep = build_single_periodic("weekly", w_start, w_end, target_date)
        generated.append(w_rep)
        (REPORTS_DIR / "latest_weekly.json").write_text(
            json.dumps({"date": target_str, "mode": "weekly", "reports": [w_rep]}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        if include_monthly:
            log("检测到当前为本月最后一个周四（或已指定强制月报），同步生成当月阶段性月报...")
            m_start, m_end = ranges["monthly"]
            m_rep = build_single_periodic("monthly", m_start, m_end, target_date)
            generated.append(m_rep)
            (REPORTS_DIR / "latest_monthly.json").write_text(
                json.dumps({"date": target_str, "mode": "monthly", "reports": [m_rep]}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

    update_periodic_index_html()

    # 兼容保留 latest_periodic.json 索引
    manifest = {
        "date": target_str,
        "mode": mode,
        "is_last_thursday": is_last_thursday_of_month(target_date),
        "reports": generated,
    }
    (REPORTS_DIR / "latest_periodic.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    log(f"PERIODIC_BUILD_SUCCESS ({mode})")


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


def notify(target_date: date, force: bool = False, mode: str = "auto") -> None:
    target_str = target_date.strftime("%Y-%m-%d")
    manifest_path = _manifest_path_for_mode(mode)
    if not manifest_path.exists():
        raise FileNotFoundError(f"找不到 {manifest_path.name}，请先运行 build --mode {mode}。")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("date") != target_str:
        raise RuntimeError(
            f"{manifest_path.name} 日期为 {manifest.get('date')}，与目标日期 {target_str} 不符，已中止推送。"
        )

    push_log = _load_push_log()
    site_base = "https://wufujian92.github.io/MarketAgent"

    for rep in manifest.get("reports", []):
        r_type = rep["report_type"]
        if mode in {"weekly", "monthly"} and r_type != mode:
            continue

        push_key = f"{target_str}_{r_type}"
        month_key = _monthly_push_key(target_date) if r_type == "monthly" else ""

        if not force:
            if push_log.get(push_key):
                log(f"[跳过] {target_str} 的 {r_type} 报告已推送过（如需重发请加 --force）。")
                continue
            if month_key and push_log.get(month_key):
                log(f"[跳过] 本月月报 {month_key} 已推送过，确保每月只推送一次。")
                continue

        stats = rep["stats"]
        ev_cnt = stats["unique_event_count"]
        avail = stats["available_days"]
        total = stats["total_days"]
        fc_cnt = stats.get("events_forecast_count", 0)
        pol_cnt = stats.get("policies_count", 0)
        pol_act = stats.get("policy_action_count", 0)

        label_tag = "市场阶段性月报" if r_type == "monthly" else "市场周报"
        extra_str = ""
        if fc_cnt or pol_cnt:
            extra_str = f"，含活动预测{fc_cnt}项、法规政策{pol_cnt}条"
            if pol_act:
                extra_str += f"({pol_act}条需行动)"

        date_label = f"{target_str}（{label_tag}）"
        msg_text = (
            f"【柬埔寨航空{label_tag}】{stats['start_date']}至{stats['end_date']}，"
            f"已归档{avail}/{total}天共{ev_cnt}条重点动态{extra_str}，附Word/Excel四表台账，点击查看详情"
        )

        target_url = f"{site_base}/{rep['html_path']}?v={int(NOW_KH.timestamp())}"
        log(f"准备推送 {r_type} 卡片：{msg_text}")
        send_wechat_card(date_label, msg_text, target_url)

        push_log[push_key] = NOW_KH.isoformat()
        if month_key:
            push_log[month_key] = NOW_KH.isoformat()
        _save_push_log(push_log)
        time.sleep(1.0)


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in {"build", "notify", "all", "check-monthly"}:
        print(
            "用法：python run_periodic.py build | notify | all | check-monthly "
            "[--mode weekly|monthly|auto] [--force-month] [--force] [--date YYYY-MM-DD]"
        )
        return 2

    cmd = sys.argv[1]
    extra_args = sys.argv[2:]
    mode = parse_mode(extra_args)
    force_month = "--force-month" in extra_args
    force_push = "--force" in extra_args
    target_date = parse_target_date(extra_args)

    try:
        if cmd == "check-monthly":
            due, reason = is_monthly_due(target_date, force=force_push or force_month)
            log(reason)
            if os.getenv("GITHUB_OUTPUT"):
                with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
                    fh.write(f"should_run={'true' if due else 'false'}\n")
            print(f"MONTHLY_DUE={'true' if due else 'false'}")
            return 0
        if cmd == "build":
            build(target_date=target_date, force_month=force_month, mode=mode)
        elif cmd == "notify":
            notify(target_date=target_date, force=force_push, mode=mode)
        elif cmd == "all":
            build(target_date=target_date, force_month=force_month, mode=mode)
            notify(target_date=target_date, force=force_push, mode=mode)
        return 0
    except Exception as exc:
        log(f"[ERROR] {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
