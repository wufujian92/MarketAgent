# -*- coding: utf-8 -*-
"""
MarketAgent - Cambodia daily aviation & market report (6 fixed monitoring sections)
Commands:
  python run_daily.py build                  # collect news, analyze 6 sections, create HTML/JSON
  python run_daily.py notify                 # send daily report via WeChat test account
  python run_daily.py all                    # build and immediately notify
  python run_daily.py build --date 2026-12-19  # optional simulation date
"""

from __future__ import annotations

import html
import json
import os
import re
import sys
import time
import urllib.parse
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import requests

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
ARCHIVE_DIR = DOCS_DIR / "archive"
REPORTS_DIR.mkdir(exist_ok=True)
DOCS_DIR.mkdir(exist_ok=True)
ARCHIVE_DIR.mkdir(exist_ok=True)

KH_TZ = timezone(timedelta(hours=7))
NOW_KH = datetime.now(KH_TZ)
TODAY_DATE = NOW_KH.date()
TODAY = NOW_KH.strftime("%Y-%m-%d")

GEMINI_KEY = os.getenv("GEMINI_API_KEY", "").strip()
# GitHub Models 第二道 AI 审核配置（OpenAI Python SDK 兼容接口）
# 重要提示：经核实官方文档，GitHub Models (models.github.ai) 已于 2026-07-30 正式下线退役。
# 此处默认保留历史官方 Endpoint 与模型标识，并支持通过环境变量无缝切换至 Azure AI Foundry / OpenAI / DeepSeek 等现行 OpenAI 兼容接口。
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "").strip()
SECOND_AI_API_KEY = os.getenv("SECOND_AI_API_KEY", "").strip() or GITHUB_TOKEN
GITHUB_MODELS_BASE_URL = (
    os.getenv("SECOND_AI_BASE_URL", "").strip()
    or os.getenv("GITHUB_MODELS_BASE_URL", "").strip()
    or "https://models.github.ai/inference"
)
GITHUB_MODELS_MODEL = (
    os.getenv("SECOND_AI_MODEL", "").strip()
    or os.getenv("GITHUB_MODELS_MODEL", "").strip()
    or "openai/gpt-4o-mini"
)
try:
    _timeout_raw = (
        os.getenv("SECOND_AI_TIMEOUT", "").strip()
        or os.getenv("GITHUB_MODELS_TIMEOUT", "").strip()
        or "25"
    )
    GITHUB_MODELS_TIMEOUT = max(5, min(60, int(_timeout_raw)))
except Exception:
    GITHUB_MODELS_TIMEOUT = 25
GITHUB_MODELS_MAX_INPUT_CHARS = 6000

WX_APPID = os.getenv("WX_APPID", "").strip()
WX_APPSECRET = os.getenv("WX_APPSECRET", "").strip()
WX_OPENID = os.getenv("WX_OPENID", "").strip()
WX_TEMPLATE_ID = os.getenv("WX_TEMPLATE_ID", "").strip()

GNEWS_BASE = "https://news.google.com/rss/search?q="

GEMINI_MODELS = [
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-3-flash-preview",
    "gemini-4-hydrogen",
]

# 重点航空竞争监测名单（统一使用简称“海航”）
COMPETITOR_CORE_AIRLINES = ["海航", "东航", "南航", "厦航"]
COMPETITOR_OPTIONAL_AIRLINES = ["柬国航", "柬埔寨航空", "春秋航空", "深航", "越航", "泰航", "亚洲航空", "韩国航司"]

# 六大固定监测板块
CATEGORIES_ORDER = [
    "中文媒体头条",
    "经济贸易旅游",
    "民航行业动态",
    "竞争对手监测",
    "重要会议会展及节庆活动",
    "法律法规与政策监测",
]

# 第5板块：8大监测范围分类
EVENT_SCOPE_CATEGORIES = [
    "国际性及区域性重要会议、峰会、论坛",
    "柬埔寨政府主办或参与的重要会议及商务活动",
    "国际展览会、贸易博览会、旅游展、航空展",
    "金边及柬埔寨各地大型商务会议和行业活动",
    "柬埔寨传统节庆、宗教节日及公共假期",
    "大型体育赛事、文化活动、演唱会及旅游活动",
    "国际组织、商协会及大型企业举办的重要活动",
    "可能对航空客流产生明显影响的其他活动",
]

# 第5板块：数据性质三类严格区分
DATA_NATURE_OPTIONS = [
    "① 已公布的活动及实际数据",
    "② 主办方预测数据",
    "③ AI基于历史规律推测",
]

CONFIDENCE_OPTIONS = ["高", "中", "低"]

# 第6板块：12大合规领域固定分类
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

# 第6板块：7类政策状态严格区分
POLICY_STATUS_OPTIONS = [
    "已发布、尚未生效",
    "已正式生效",
    "征求意见稿",
    "政策草案",
    "政策修订",
    "已废止或失效",
    "官方信息尚未核实",
]

# 权威官方域名白名单（用于识别是否为官方直连原文）
OFFICIAL_SOURCE_DOMAINS = [
    ".gov.kh",
    ".gov.cn",
    "ssca.gov.kh",
    "mfaic.gov.kh",
    "customs.gov.kh",
    "tax.gov.kh",
    "nbc.gov.kh",
    "mlvt.gov.kh",
    "moc.gov.kh",
    "mef.gov.kh",
    "cdc.gov.kh",
    "pressocm.gov.kh",
    "immigration.gov.kh",
    "tourismcambodia.org",
    "akp.gov.kh",
    "caac.gov.cn",
    "customs.gov.cn",
    "mofcom.gov.cn",
    "fmprc.gov.cn",
    "nia.gov.cn",
    "iata.org",
    "icao.int",
    "who.int",
    "asean.org",
    "cambodia-airports.aero",
]

# 柬埔寨固定公历法定节庆参考（仅包含日期固定的法定假日；农历节庆不编造日期，以政府当年公报为准）
FIXED_KH_HOLIDAYS: list[dict[str, Any]] = [
    {"month": 1, "day": 1, "name": "国际元旦（International New Year's Day）", "days": 1, "note": "跨境旅游及探亲短高峰"},
    {"month": 1, "day": 7, "name": "胜利纪念日（Victory over Genocide Day）", "days": 1, "note": "柬埔寨全国法定假日"},
    {"month": 3, "day": 8, "name": "国际妇女节（International Women's Day）", "days": 1, "note": "柬埔寨法定公共假期"},
    {"month": 5, "day": 1, "name": "国际劳动节（International Labour Day）", "days": 1, "note": "与中国五一假期叠加，需重点关注中柬往返客流"},
    {"month": 5, "day": 14, "name": "西哈莫尼国王诞辰（King's Birthday）", "days": 1, "note": "柬埔寨全国法定公共假期"},
    {"month": 6, "day": 18, "name": "王太后诞辰（Queen Mother's Birthday）", "days": 1, "note": "柬埔寨全国法定公共假期"},
    {"month": 9, "day": 24, "name": "宪法日（Constitutional Day）", "days": 1, "note": "柬埔寨全国法定公共假期"},
    {"month": 10, "day": 15, "name": "前国王西哈努克纪念日（Commemoration Day of King's Father）", "days": 1, "note": "柬埔寨全国法定公共假期"},
    {"month": 10, "day": 29, "name": "国王登基日（King's Coronation Day）", "days": 1, "note": "柬埔寨全国法定公共假期"},
    {"month": 11, "day": 9, "name": "柬埔寨独立节（Independence Day）", "days": 1, "note": "金边及全国重大庆典，公务与旅游关注度上升"},
    {"month": 12, "day": 29, "name": "和平日（Peace Day）", "days": 1, "note": "柬埔寨法定公共假期（具体放假安排以当年政府公报为准）"},
]

INVALID_TITLE_PATTERNS = [
    r"^[a-zA-Z0-9_\-\.\(\)\s]+$",
    r"^[\u4e00-\u9fff]{1,3}\d+\s*(\(\d+\))?$",
    r"^(图片|附件|未命名|测试|无标题|image|photo|attachment)",
    r"^暹粒吴哥机场$",
    r"^金边国际机场$",
    r"^德崇国际机场$",
]

BLOCKED_URL_PATTERNS = [
    r"carnoc\.com/airport/",
    r"carnoc\.com/airline/",
    r"baike\.baidu\.com",
    r"wikipedia\.org",
]

NOISE_KEYWORDS = [
    "varsity basketball",
    "high school",
    "nfhs network",
    "swimming nz",
    "new zealand",
    "paris insider",
    "holiday travel to europe",
    "london, paris, rome",
    "imessage",
]

# 硬性前提：标题或来源必须包含柬埔寨相关核心词
RELEVANCE_KEYWORDS = [
    "cambodia", "phnom penh", "siem reap", "sihanoukville", "techo",
    "angkor", "ssca", "air cambodia", "cambodia airways", "sky angkor",
    "lanmei", "khmer", "pnh", "sai", "kos", "kti", "c909", "c919", "arj21",
    "asean", "mekong", "rcep", "lancang",
    "柬埔寨", "金边", "暹粒", "西港", "西哈努克", "德崇", "吴哥",
    "柬航", "柬国航", "天空吴哥", "澜湄", "中柬", "柬中", "柬华", "高棉",
    "中柬航线", "柬中航线", "东盟", "澜沧江",
]

# 更严格的柬埔寨直接关联词（用于新闻分类校验，避免纯东盟无关国新闻混入）
CAMBODIA_DIRECT_KEYWORDS = [
    "cambodia", "phnom penh", "siem reap", "sihanoukville", "techo",
    "angkor", "ssca", "air cambodia", "cambodia airways", "sky angkor",
    "lanmei", "khmer", "pnh", "sai", "kos", "kti", "cambodian",
    "柬埔寨", "金边", "暹粒", "西港", "西哈努克", "德崇", "吴哥",
    "柬航", "柬国航", "天空吴哥", "澜湄", "中柬", "柬中", "柬华", "高棉",
    "中柬航线", "柬中航线",
]

INDUSTRY_REQUIRED_KEYWORDS = [
    "airport", "aviation", "airline", "flight", "route", "cargo", "passenger",
    "throughput", "traffic", "arrivals", "departures", "immigration", "visa",
    "ssca", "iata", "cata", "travel agent", "travel agency", "tour operator",
    "charter", "ticketing", "gds", "amadeus", "sabre", "travelsky", "c909",
    "arj21", "air cambodia", "cambodia airways", "sky angkor", "lanmei",
    "china eastern", "china southern", "xiamenair", "spring airlines",
    "airasia", "thai airways", "vietnam airlines", "singapore airlines",
    "techo international", "siem reap angkor", "bsp", "default", "accreditation",
    "机场", "民航", "航空", "航司", "航班", "航线", "复航", "增班", "包机",
    "首航", "交付", "客机", "货运", "客运", "票务", "代理人", "机票", "航协",
    "旅行社", "旅游团", "组团", "老年游", "银发游", "出境游", "首发团",
    "采风", "免签", "落地签", "过境", "德崇", "吴哥机场", "柬国航", "柬航",
    "东航", "南航", "厦航", "春秋航空", "春秋", "国航", "海航", "深航", "川航",
    "直飞", "换季", "时刻", "执飞", "民航资源网", "中国民航", "民航局",
    "吞吐量", "客流量", "旅客量", "人次", "架次", "起降", "出入境", "入境人数",
    "游客人数", "接待游客", "国际游客", "旅游部", "违约", "资质", "清退",
]

ECON_TOURISM_KEYWORDS = [
    "economy", "trade", "investment", "tariff", "sanction", "policy", "us ",
    "united states", "tourism", "tourist", "arrivals", "visitors", "immigration",
    "ministry of tourism", "ministry of commerce",
    "经贸", "贸易", "投资", "关税", "制裁", "美国", "对柬", "政策", "旅游",
    "游客", "国际游客", "入境人数", "接待游客", "出入境", "旅游部", "文旅",
]

# 第5板块：重要会议会展、节庆及大型活动识别词
EVENT_KEYWORDS = [
    "summit", "forum", "conference", "expo", "exhibition", "trade fair",
    "fair", "convention", "congress", "symposium", "airshow", "aviation expo",
    "travel mart", "tourism fair", "mice", "seminar", "business forum",
    "investment forum", "festival", "public holiday", "holiday", "water festival",
    "bon om touk", "pchum ben", "khmer new year", "songkran", "angkor sankranta",
    "sea festival", "river festival", "independence day", "coronation day",
    "concert", "marathon", "half marathon", "championship", "tournament",
    "sports event", "sea games", "cultural festival", "ceremony", "delegation",
    "peak travel", "golden week", "spring festival", "national day",
    "峰会", "论坛", "大会", "国际会议", "博览会", "展览会", "会展", "展销会",
    "贸易展", "旅游展", "航空展", "洽谈会", "招商会", "经贸会", "推介会",
    "商协会", "节庆", "节日", "假期", "公共假期", "法定假日", "放假", "公休",
    "送水节", "亡人节", "柬新年", "宋干节", "吴哥宋干", "海洋节", "河水节",
    "独立节", "国王诞辰", "王太后诞辰", "登基日", "胜利日", "和平日", "佛诞节",
    "御耕节", "宪法日", "演唱会", "音乐节", "马拉松", "体育赛事", "锦标赛",
    "文化节", "旅游节", "庆典", "黄金周", "春节", "五一", "十一", "国庆",
]

# 第6板块：法律法规与政策监测识别词（严格聚焦12大航空经营合规领域）
POLICY_KEYWORDS = [
    "regulation", "regulations", "law", "legislation", "sub-decree", "decree",
    "prakas", "circular", "directive", "notification", "announcement", "order",
    "guideline", "amendment", "draft law", "draft", "consultation", "repeal",
    "revoked", "enacted", "effective date", "takes effect", "compliance",
    "ssca", "civil aviation", "air service agreement", "aviation safety",
    "aviation security", "slot", "airport fee", "landing fee", "passenger service charge",
    "e-arrival", "ce-arrival", "visa", "visa-free", "e-visa", "work permit",
    "immigration", "residence permit", "border", "customs", "tariff", "duty",
    "import", "export", "cargo inspection", "vat", "tax", "gdt", "withholding tax",
    "corporate tax", "fiscal", "labor law", "minimum wage", "nssf", "social security",
    "severance", "fdi", "investment law", "business registration", "cdc", "moc",
    "foreign exchange", "nbc", "bakong", "capital control", "banking", "remittance",
    "data protection", "cybersecurity", "personal data", "privacy", "consumer protection",
    "refund", "ticket", "overbooking", "aml", "cft", "anti-money laundering", "sanction",
    "carbon", "corsia", "saf", "emission", "environment", "public health", "quarantine",
    "法规", "法律", "法令", "部令", "公告", "通告", "通知", "指南", "草案",
    "征求意见", "修订", "废止", "失效", "生效", "实施", "合规", "监管", "条例",
    "民航局", "民航国务秘书处", "航权", "时刻", "机场收费", "安保", "适航",
    "出入境", "签证", "免签", "电子签", "落地签", "电子入境卡", "居留", "工作证",
    "海关", "关税", "进出口", "清关", "货运监管", "检疫", "税务", "增值税",
    "企业所得税", "预提税", "税收", "财政", "劳动法", "最低工资", "社保", "NSSF",
    "外商投资", "商业登记", "营业执照", "外汇", "央行", "汇出", "跨境结算",
    "数据保护", "网络安全", "个人信息", "隐私", "消费者权益", "退改签", "票务",
    "反洗钱", "反恐融资", "制裁", "环保", "碳排放", "SAF", "公共卫生", "传染病",
]

# 航空经营相关性校验词（过滤掉与航空运输和营业部经营无关的泛政治/地方社会政策）
POLICY_AVIATION_RELEVANCE_TERMS = [
    "aviation", "airline", "airport", "flight", "air ", "cargo", "passenger",
    "ssca", "iata", "icao", "travel", "tourism", "visa", "immigration", "border",
    "customs", "import", "export", "tariff", "tax", "vat", "labor", "wage",
    "nssf", "social security", "work permit", "foreign", "investment", "company",
    "business", "bank", "exchange", "remittance", "payment", "data", "cyber",
    "consumer", "ticket", "refund", "aml", "money laundering", "sanction",
    "environment", "emission", "health", "quarantine", "safety", "security",
    "航空", "民航", "航司", "机场", "航班", "航权", "货运", "客运", "旅客",
    "旅游", "签证", "免签", "出入境", "入境", "口岸", "海关", "关税", "进出口",
    "清关", "税", "增值税", "财政", "劳动", "工资", "薪酬", "社保", "用工",
    "工作证", "外国人", "外商", "投资", "企业", "商业登记", "外汇", "银行",
    "结算", "汇款", "支付", "数据", "网络", "个人信息", "消费者", "票务",
    "退改", "机票", "反洗钱", "反恐", "制裁", "环保", "碳排放", "卫生", "检疫",
    "安全", "安保", "德崇", "暹粒", "西港", "代理", "旅行社", "营业部",
]


def log(message: str) -> None:
    print(message, flush=True)


def parse_target_date(argv: list[str]) -> date:
    for i, arg in enumerate(argv):
        if arg == "--date" and i + 1 < len(argv):
            return datetime.strptime(argv[i + 1].strip(), "%Y-%m-%d").date()
        if arg.startswith("--date="):
            return datetime.strptime(arg.split("=", 1)[1].strip(), "%Y-%m-%d").date()
    return NOW_KH.date()


def canonicalize_url(url: str) -> str:
    clean = (url or "").strip()
    if not clean:
        return ""
    return re.sub(r"([?&])(utm_[^=&]+|ocid|ved|usg|hl|gl|ceid)=[^&]*", "", clean).rstrip("?&")


def is_official_url(url: str, source_name: str = "") -> bool:
    """判断链接或来源是否属于官方/政府/国际民航权威机构域名"""
    target = f"{url} {source_name}".lower()
    if any(dom in target for dom in OFFICIAL_SOURCE_DOMAINS):
        return True
    official_names = [
        "agencie kampuchea presse", "akp", "state secretariat of civil aviation",
        "ministry of foreign affairs", "ministry of tourism", "ministry of commerce",
        "general department of taxation", "general department of customs",
        "national bank of cambodia", "ministry of labour", "中国民航局", "外交部",
        "商务部", "海关总署", "国家移民管理局", "柬埔寨民航国务秘书处",
        "柬埔寨旅游部", "柬埔寨税务总局", "柬埔寨海关总署", "柬埔寨国家银行",
        "柬埔寨劳工部", "柬埔寨商务部", "柬埔寨内政部", "柬埔寨移民总局",
    ]
    return any(n in target for n in official_names)


def get_upcoming_fixed_holidays(ref_date: date, window_days: int = 60) -> list[dict[str, Any]]:
    """
    生成未来 window_days 天内的柬埔寨固定公历法定节庆提醒。
    严格区分：仅收录公历固定法定假日，农历节日绝不臆测具体日期。
    """
    results: list[dict[str, Any]] = []
    for year in (ref_date.year, ref_date.year + 1):
        for h in FIXED_KH_HOLIDAYS:
            try:
                h_date = date(year, h["month"], h["day"])
            except ValueError:
                continue
            delta = (h_date - ref_date).days
            if 0 <= delta <= window_days:
                results.append(
                    {
                        "活动名称": h["name"],
                        "活动分类": "柬埔寨传统节庆、宗教节日及公共假期",
                        "举办时间": h_date.strftime("%Y-%m-%d"),
                        "持续天数": f"{h['days']}天（参考法定日，连休安排以当年政府公报为准）",
                        "举办地点": "柬埔寨全国",
                        "距今天数": delta,
                        "数据性质": "① 已公布的活动及实际数据",
                        "备注": h["note"],
                    }
                )
    results.sort(key=lambda x: x["举办时间"])
    return results


def load_historical_news(lookback_days: int = 14) -> list[dict[str, str]]:
    history_items: list[dict[str, str]] = []
    cutoff_date = (TODAY_DATE - timedelta(days=lookback_days)).strftime("%Y-%m-%d")

    for json_file in sorted(REPORTS_DIR.glob("daily_*.json"), reverse=True):
        name = json_file.name
        if name.startswith(f"daily_{TODAY}"):
            continue
        date_match = re.match(r"^daily_(\d{4}-\d{2}-\d{2})", name)
        if date_match and date_match.group(1) < cutoff_date:
            continue
        try:
            data = json.loads(json_file.read_text(encoding="utf-8"))
            news_list = data.get("news") or []
            for item in news_list:
                if isinstance(item, dict):
                    history_items.append(item)
                    for extra in item.get("其他来源") or []:
                        if isinstance(extra, dict):
                            history_items.append(extra)
        except Exception as exc:
            log(f"[警告] 读取历史报告 {name} 失败（已跳过）：{exc}")

    return history_items


def is_in_history(
    title: str,
    link: str,
    history_items: list[dict[str, str]],
    history_urls: set[str],
    history_keys: set[str],
    threshold: float = 0.62,
) -> bool:
    canon_url = canonicalize_url(link)
    if canon_url and canon_url in history_urls:
        return True

    norm_key = _normalise_title(title)
    if norm_key and norm_key in history_keys:
        return True

    fp = _event_fingerprint(title)
    for hist in history_items:
        hist_title = hist.get("标题", "")
        if not hist_title:
            continue
        old_fp = _event_fingerprint(hist_title)
        if fp and old_fp and fp == old_fp:
            return True
        if _title_similarity(title, hist_title) >= threshold:
            return True
    return False


def filter_historical_duplicates(
    items: list[dict[str, Any]],
    history_items: list[dict[str, str]],
    threshold: float = 0.62,
) -> list[dict[str, Any]]:
    if not items or not history_items:
        return items

    history_urls = {
        canonicalize_url(h.get("链接", ""))
        for h in history_items
        if h.get("链接")
    }
    history_urls.discard("")

    history_keys = {
        _normalise_title(h.get("标题", ""))
        for h in history_items
        if h.get("标题")
    }
    history_keys.discard("")

    filtered: list[dict[str, Any]] = []
    skipped = 0
    for item in items:
        if is_in_history(
            item.get("标题", ""),
            item.get("链接", ""),
            history_items,
            history_urls,
            history_keys,
            threshold=threshold,
        ):
            skipped += 1
            continue
        filtered.append(item)

    if skipped:
        log(f"历史去重：已过滤 {skipped} 条往期已报道新闻。")
    return filtered


def is_relevant_aviation_policy(text: str) -> bool:
    """判断政策法规新闻是否与航空运输/营业部经营合规相关，过滤无关泛政策"""
    lower = text.lower()
    has_policy_signal = any(kw in lower for kw in POLICY_KEYWORDS)
    has_aviation_biz = any(kw in lower for kw in POLICY_AVIATION_RELEVANCE_TERMS)
    return has_policy_signal and has_aviation_biz


def detect_policy_status_fallback(title: str, source: str = "", url: str = "") -> str:
    """基于关键词和来源域名给出政策状态的保守判定（防止误将草案或报道标为已生效）"""
    lower = f"{title} {source}".lower()
    if any(k in lower for k in ["repeal", "revoked", "abolish", "expired", "废止", "失效", "取消实施"]):
        return "已废止或失效"
    if any(k in lower for k in ["consultation", "public comment", "征求意见", "公开征求"]):
        return "征求意见稿"
    if any(k in lower for k in ["draft", "proposal", "bill", "草案", "拟出台", "计划出台"]):
        return "政策草案"
    if any(k in lower for k in ["amend", "revision", "revise", "update rule", "修订", "修正案", "调整"]):
        return "政策修订"
    if any(k in lower for k in ["will take effect", "effective from", "to take effect", "scheduled to start", "将于", "拟于", "尚未生效", "下月起实施"]):
        return "已发布、尚未生效"
    if is_official_url(url, source):
        if any(k in lower for k in ["takes effect", "in effect", "entered into force", "effective immediately", "正式生效", "正式实施", "即日起生效"]):
            return "已正式生效"
        return "已发布、尚未生效"
    return "官方信息尚未核实"


def detect_policy_domain_fallback(text: str) -> str:
    """兜底匹配12大合规领域"""
    lower = text.lower()
    domain_rules = [
        ("2. 航空安全、安保及机场运行管理", ["aviation safety", "aviation security", "slot", "airport operation", "runway", "适航", "安保", "机场运行", "时刻", "安全审计", "icao audit"]),
        ("1. 民航监管与航空运输政策", ["ssca", "civil aviation", "air service", "air route", "traffic rights", "民航局", "民航国务秘书处", "航权", "航线审批", "航空运输", "包机审批"]),
        ("3. 出入境管理、签证及外国人居留政策", ["visa", "immigration", "e-arrival", "ce-arrival", "residence", "border", "work permit", "签证", "免签", "电子签", "落地签", "电子入境卡", "出入境", "居留", "移民"]),
        ("4. 海关、进出口及货运监管", ["customs", "cargo", "import", "export", "tariff", "duty", "hs code", "海关", "进出口", "清关", "货运监管", "关税", "保税", "货物"]),
        ("5. 税务、增值税及财政政策", ["tax", "vat", "gdt", "withholding", "fiscal", "excise", "invoice", "税务", "增值税", "所得税", "预提税", "财政", "发票", "免税政策"]),
        ("6. 劳动用工、薪酬及社会保障", ["labor", "labour", "minimum wage", "nssf", "social security", "severance", "payroll", "pension", "劳动法", "最低工资", "社保", "薪酬", "用工", "劳工"]),
        ("7. 外商投资、商业登记及企业经营", ["fdi", "investment law", "cdc", "business registration", "moc", "license", "qips", "外商投资", "商业登记", "营业执照", "公司法", "外资"]),
        ("8. 外汇管理、银行及金融监管", ["foreign exchange", "nbc", "bakong", "remittance", "banking", "capital", "currency", "riel", "外汇", "央行", "汇出", "跨境结算", "银行", "金融监管"]),
        ("9. 数据保护、网络安全及个人信息管理", ["data protection", "cybersecurity", "personal data", "privacy", "pdpa", "cyber", "数据保护", "网络安全", "个人信息", "隐私", "数据出境"]),
        ("10. 消费者权益、票务销售及服务管理", ["consumer", "refund", "ticket", "fare rule", "overbooking", "passenger rights", "消费者", "退改签", "票务", "机票销售", "服务质量", "投诉"]),
        ("11. 反洗钱、反恐融资及商业合规", ["aml", "cft", "anti-money laundering", "fatf", "sanction", "bribery", "compliance", "反洗钱", "反恐融资", "制裁", "商业合规", "反腐"]),
        ("12. 环境保护、公共卫生及其他经营监管", ["environment", "carbon", "corsia", "saf", "emission", "public health", "quarantine", "health", "环保", "碳排放", "公共卫生", "检疫", "传染病", "噪音"]),
    ]
    for domain, kws in domain_rules:
        if any(k in lower for k in kws):
            return domain
    return "1. 民航监管与航空运输政策"


def detect_event_scope_fallback(text: str) -> str:
    """兜底匹配第5板块8大活动范围"""
    lower = text.lower()
    if any(k in lower for k in ["water festival", "bon om touk", "pchum ben", "khmer new year", "holiday", "independence day", "coronation", "送水节", "亡人节", "柬新年", "假期", "节日", "独立节", "法定", "黄金周", "春节"]):
        return "柬埔寨传统节庆、宗教节日及公共假期"
    if any(k in lower for k in ["airshow", "expo", "exhibition", "trade fair", "travel mart", "tourism fair", "博览会", "展览会", "旅游展", "航空展", "贸易展", "展销"]):
        return "国际展览会、贸易博览会、旅游展、航空展"
    if any(k in lower for k in ["marathon", "concert", "music festival", "sea games", "championship", "tournament", "sports", "马拉松", "演唱会", "音乐节", "赛事", "文化节"]):
        return "大型体育赛事、文化活动、演唱会及旅游活动"
    if any(k in lower for k in ["asean", "un ", "united nations", "regional", "international summit", "东盟", "国际峰会", "区域峰会", "全球论坛"]):
        return "国际性及区域性重要会议、峰会、论坛"
    if any(k in lower for k in ["government", "ministry", "prime minister", "hun manet", "政府主办", "部长", "首相"]):
        return "柬埔寨政府主办或参与的重要会议及商务活动"
    if any(k in lower for k in ["chamber", "association", "corporate", "iata", "cata", "商协会", "商会", "企业", "协会"]):
        return "国际组织、商协会及大型企业举办的重要活动"
    if any(k in lower for k in ["conference", "forum", "summit", "convention", "论坛", "大会", "会议", "商务"]):
        return "金边及柬埔寨各地大型商务会议和行业活动"
    return "可能对航空客流产生明显影响的其他活动"


def classify_news(title: str, default_category: str, source: str = "", link: str = "") -> str:
    """保留专题抓取板块，并在常规新闻中自动纠偏归类至六大固定板块"""
    lower = title.lower()
    if default_category in {"竞争对手监测", "重要会议会展及节庆活动", "法律法规与政策监测"}:
        return default_category
    if is_relevant_aviation_policy(f"{title} {source}") and any(
        k in lower for k in [
            "prakas", "sub-decree", "decree", "draft", "regulation", "tax", "vat",
            "nssf", "minimum wage", "visa", "e-arrival", "customs", "aml", "corsia",
            "法规", "法令", "部令", "草案", "征求意见", "修订", "废止", "生效",
            "增值税", "社保", "最低工资", "电子入境卡", "反洗钱", "退改签", "数据保护",
        ]
    ):
        return "法律法规与政策监测"
    if any(k in lower for k in [
        "summit", "forum", "expo", "exhibition", "trade fair", "airshow",
        "water festival", "pchum ben", "khmer new year", "marathon", "concert",
        "峰会", "论坛", "博览会", "展览会", "航空展", "旅游展", "送水节",
        "亡人节", "柬新年", "独立节", "马拉松", "演唱会", "公共假期",
    ]):
        return "重要会议会展及节庆活动"
    if any(kw in lower for kw in INDUSTRY_REQUIRED_KEYWORDS):
        aviation_strong = [
            "c909", "arj21", "机场", "民航", "航空", "航司", "航班", "航线",
            "复航", "增班", "包机", "首航", "客机", "吞吐量", "客流量", "起降",
            "架次", "德崇国际机场", "德崇机场", "iata", "cata", "ssca", "代理人", "旅行社",
            "airport", "aviation", "airline", "flight", "route", "throughput",
            "air cambodia", "cambodia airways", "sky angkor", "lanmei",
        ]
        if any(ak in lower for ak in aviation_strong):
            return "民航行业动态"
    return default_category


def is_valid_and_relevant(title: str, source: str = "", category: str = "", link: str = "") -> bool:
    clean = title.strip()
    if len(clean) < 7:
        return False
    for pattern in INVALID_TITLE_PATTERNS:
        if re.match(pattern, clean, re.IGNORECASE):
            return False

    if link:
        for bp in BLOCKED_URL_PATTERNS:
            if re.search(bp, link, re.IGNORECASE):
                return False

    lower_text = f"{clean} {source}".lower()
    for noise in NOISE_KEYWORDS:
        if noise in lower_text:
            return False

    if not any(kw in lower_text for kw in RELEVANCE_KEYWORDS):
        return False

    # 第5、6板块允许少部分直接影响柬埔寨航线的区域东盟/澜湄事件，但常规板块必须直接包含柬埔寨词
    if category in {"中文媒体头条", "经济贸易旅游", "民航行业动态", "竞争对手监测"}:
        if not any(kw in lower_text for kw in CAMBODIA_DIRECT_KEYWORDS):
            return False

    if category == "民航行业动态":
        if not any(kw in lower_text for kw in INDUSTRY_REQUIRED_KEYWORDS):
            return False

    if category == "重要会议会展及节庆活动":
        if not any(kw in lower_text for kw in EVENT_KEYWORDS):
            return False

    if category == "法律法规与政策监测":
        if not is_relevant_aviation_policy(lower_text):
            return False

    return True


def entry_datetime(entry: Any) -> datetime | None:
    value = getattr(entry, "published", None) or getattr(entry, "updated", None)
    if value:
        try:
            dt = parsedate_to_datetime(value)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(KH_TZ)
        except Exception:
            pass

    parsed = getattr(entry, "published_parsed", None) or getattr(
        entry, "updated_parsed", None
    )
    if parsed:
        try:
            from time import mktime
            return datetime.fromtimestamp(mktime(parsed), timezone.utc).astimezone(KH_TZ)
        except Exception:
            pass
    return None


def _reference_now_kh() -> datetime:
    """当通过 --date 指定模拟日期时，确保时效性判断与目标日期一致。"""
    if TODAY_DATE != NOW_KH.date():
        return datetime(TODAY_DATE.year, TODAY_DATE.month, TODAY_DATE.day, 8, 0, tzinfo=KH_TZ)
    return NOW_KH


def is_recent_news(entry: Any, max_hours: int = 48) -> bool:
    published = entry_datetime(entry)
    if published is None:
        return False
    ref_now = _reference_now_kh()
    age_hours = (ref_now - published).total_seconds() / 3600
    return -1 <= age_hours <= max_hours


def _sanitize_secret_text(text: str) -> str:
    """对异常与日志中的敏感 Token / Key 进行脱敏处理。"""
    out = str(text or "")
    for secret in (GEMINI_KEY, GITHUB_TOKEN, SECOND_AI_API_KEY, WX_APPSECRET):
        if secret:
            out = out.replace(secret, "***")
    out = re.sub(r"(Bearer\s+)[A-Za-z0-9._\-]+", r"\1***", out, flags=re.IGNORECASE)
    out = re.sub(r"(key=|api_key=|secret=)[A-Za-z0-9._\-]+", r"\1***", out, flags=re.IGNORECASE)
    out = re.sub(r"\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{10,}\b", r"\1_***", out)
    out = re.sub(r"\bgithub_pat_[A-Za-z0-9_]{10,}\b", "github_pat_***", out)
    return out


_MONTH_MAP = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

_PAST_EVENT_MARKERS = [
    "已结束", "已闭幕", "圆满落幕", "圆满结束", "圆满举行", "顺利闭幕", "顺利结束",
    "成功举办", "成功召开", "闭幕", "落幕", "回顾", "总结", "峰会后", "会后", "成果",
    "concluded", "ended", "wrapped up", "closed", "came to a close", "post-summit",
    "held on", "held in", "took place on", "took place in", "was held", "successfully concluded",
    "hosted the", "hailed as", "reflects on", "recap", "outcomes of", "results of", "legacy of",
]

# 已知已闭幕的重大活动黑名单（仅拦截对应届次，明确提及未来届次如2027/2028/下一届时不误伤）
KNOWN_ENDED_EVENTS: list[dict[str, Any]] = [
    {
        "name": "2026年第20届法语国家峰会",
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


def matches_known_ended_event(text: str, ref_date: date) -> tuple[bool, str]:
    """检查文本是否命中已知已结束活动（例如2026年11月15日已闭幕的法语国家峰会）。"""
    if not text:
        return False, ""
    lower = text.lower()
    for ev in KNOWN_ENDED_EVENTS:
        if ref_date <= ev["end_date"]:
            continue
        if any(kw in lower for kw in ev["keywords"]):
            if any(ex in lower for ex in ev["future_exemptions"]):
                continue
            return True, f"命中已闭幕活动：{ev['name']}（已于{ev['end_date'].isoformat()}结束）"
    return False, ""


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def extract_dates_from_text(text: str, ref_date: date | None = None) -> list[date]:
    """从新闻标题/活动时间文本中提取显式公历日期，用于区分事件发生日与发布日。"""
    if not text:
        return []
    base_year = (ref_date or TODAY_DATE).year
    found: list[date] = []
    seen_iso: set[str] = set()

    def _add(d: date | None) -> None:
        if d is None:
            return
        iso = d.isoformat()
        if iso not in seen_iso:
            seen_iso.add(iso)
            found.append(d)

    # 1. ISO / 斜杠日期区间：2026-11-15 至 2026-11-17 或 2026-11-15
    for m in re.finditer(r"(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})", text):
        _add(_safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3))))

    # 2. 中文完整日期（含可选结束日）：2026年11月15日（至17日 / -17日）
    for m in re.finditer(
        r"(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日"
        r"(?:\s*(?:至|到|—|–|-|~)\s*(?:(20\d{2})\s*年\s*)?(?:(\d{1,2})\s*月\s*)?(\d{1,2})\s*日)?",
        text,
    ):
        y1, mo1, d1 = int(m.group(1)), int(m.group(2)), int(m.group(3))
        _add(_safe_date(y1, mo1, d1))
        if m.group(6):
            y2 = int(m.group(4)) if m.group(4) else y1
            mo2 = int(m.group(5)) if m.group(5) else mo1
            d2 = int(m.group(6))
            _add(_safe_date(y2, mo2, d2))

    # 3. 英文 Month DD(-DD), YYYY
    month_pat = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    for m in re.finditer(
        rf"\b({month_pat})\.?\s+(\d{{1,2}})(?:\s*(?:[-–—]|to)\s*(?:({month_pat})\.?\s*)?(\d{{1,2}}))?\s*,?\s*(20\d{{2}})\b",
        text,
        flags=re.IGNORECASE,
    ):
        mo1 = _MONTH_MAP.get(m.group(1).lower(), 0)
        d1 = int(m.group(2))
        y = int(m.group(5))
        _add(_safe_date(y, mo1, d1))
        if m.group(4):
            mo2 = _MONTH_MAP.get((m.group(3) or m.group(1)).lower(), mo1)
            _add(_safe_date(y, mo2, int(m.group(4))))

    # 4. 英文 DD(-DD) Month YYYY
    for m in re.finditer(
        rf"\b(\d{{1,2}})(?:\s*(?:[-–—]|to)\s*(\d{{1,2}}))?\s+({month_pat})\.?\s+(20\d{{2}})\b",
        text,
        flags=re.IGNORECASE,
    ):
        mo = _MONTH_MAP.get(m.group(3).lower(), 0)
        y = int(m.group(4))
        _add(_safe_date(y, mo, int(m.group(1))))
        if m.group(2):
            _add(_safe_date(y, mo, int(m.group(2))))

    # 5. 无年份中文日期（如 "11月15日"），仅在尚未提取出带年份日期时补充
    if not found:
        for m in re.finditer(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日", text):
            mo, d = int(m.group(1)), int(m.group(2))
            candidate = _safe_date(base_year, mo, d)
            if candidate:
                _add(candidate)

    # 6. 仅含年份+月份（如 "2026年11月" / "November 2026" / "2026-11"），取当月最后一天作为结束日
    if not found:
        import calendar as _cal
        for m in re.finditer(r"(20\d{2})\s*年\s*(\d{1,2})\s*月", text):
            y, mo = int(m.group(1)), int(m.group(2))
            if 1 <= mo <= 12:
                _add(_safe_date(y, mo, _cal.monthrange(y, mo)[1]))
        for m in re.finditer(r"\b(20\d{2})[-/](0?[1-9]|1[0-2])\b", text):
            y, mo = int(m.group(1)), int(m.group(2))
            _add(_safe_date(y, mo, _cal.monthrange(y, mo)[1]))
        for m in re.finditer(rf"\b({month_pat})\.?\s+(20\d{{2}})\b", text, flags=re.IGNORECASE):
            mo = _MONTH_MAP.get(m.group(1).lower(), 0)
            y = int(m.group(2))
            if 1 <= mo <= 12:
                _add(_safe_date(y, mo, _cal.monthrange(y, mo)[1]))

    found.sort()
    return found


def source_authority_score(url: str, source_name: str = "") -> int:
    """来源权威度排序权重：政府/民航官方 > 机场/航司/国际组织 > 权威媒体 > 普通来源。"""
    if is_official_url(url, source_name):
        return 3
    target = f"{url} {source_name}".lower()
    authoritative_media = [
        "reuters", "apnews", "afp", "xinhua", "news.cn", "chinanews", "people.com.cn",
        "caacnews", "carnoc", "akp", "khmertimeskh", "phnompenhpost", "freshnewsasia",
        "kiripost", "cc-times", "jianhuadaily", "央视", "新华社", "中新网", "民航资源网",
        "中国民航", "柬中时报", "柬华日报", "air cambodia", "cambodia airways",
        "hainan airlines", "china eastern", "china southern", "xiamenair", "spring airlines",
    ]
    if any(k in target for k in authoritative_media):
        return 2
    return 1


def assess_temporal_validity(
    title: str,
    pub_time_str: str,
    ref_date: date,
    category: str = "",
    orig_title: str = "",
) -> dict[str, Any]:
    """
    区分新闻发布日期、事件实际发生日期与活动计划举办日期：
    - 检测活动是否早于 ref_date 已结束；
    - 检测新闻发布日期与文本内事件日期相差过大（疑似旧闻重发）。
    """
    combined = f"{title} {orig_title}".strip()
    lower = combined.lower()
    pub_date: date | None = None
    pub_match = re.match(r"^(\d{4}-\d{2}-\d{2})", (pub_time_str or "").strip())
    if pub_match:
        pub_date = _safe_date(
            int(pub_match.group(1)[0:4]),
            int(pub_match.group(1)[5:7]),
            int(pub_match.group(1)[8:10]),
        )

    event_dates = extract_dates_from_text(combined, ref_date=pub_date or ref_date)
    event_start = event_dates[0] if event_dates else None
    event_end = event_dates[-1] if event_dates else None

    has_past_marker = any(mk in lower for mk in _PAST_EVENT_MARKERS)
    is_ended = False
    date_mismatch = False
    status = "time_verified"
    credibility = "高" if pub_date else "低"
    note = ""

    matched_ended, ended_reason = matches_known_ended_event(combined, ref_date)
    if matched_ended:
        is_ended = True
        date_mismatch = True
        status = "event_ended"
        credibility = "低"
        note = ended_reason
    elif not pub_date:
        status = "unknown_publish_date"
        credibility = "低"
        note = "缺少有效发布日期，降低可信度"
    elif event_end is not None:
        gap_days = abs((pub_date - event_end).days)
        if event_end < ref_date:
            is_ended = True
            status = "event_ended"
            if (pub_date - event_end).days > 7:
                date_mismatch = True
                credibility = "低"
                note = f"发布日期({pub_date.isoformat()})晚于事件日期({event_end.isoformat()})达{(pub_date - event_end).days}天，疑似旧闻回顾/重新包装"
            else:
                credibility = "中"
                note = f"活动/事件已于{event_end.isoformat()}结束，不得作为未来活动预测"
        elif gap_days > 180 and event_start and event_start < ref_date:
            date_mismatch = True
            credibility = "低"
            status = "date_mismatch"
            note = f"发布日期({pub_date.isoformat()})与事件日期({event_start.isoformat()})跨度过大，需人工核实"
        elif event_start and event_start <= ref_date <= event_end:
            status = "ongoing"
            note = f"活动正在进行（{event_start.isoformat()} 至 {event_end.isoformat()}）"
        else:
            status = "upcoming"
            note = f"计划举办日期：{event_start.isoformat()}" + (
                f" 至 {event_end.isoformat()}" if event_end != event_start else ""
            )
    elif has_past_marker and category == "重要会议会展及节庆活动":
        is_ended = True
        status = "event_ended"
        credibility = "低"
        note = "标题含闭幕/已结束/回顾表述，不得作为未来活动预测"

    return {
        "published_date": pub_date.isoformat() if pub_date else "",
        "event_start_date": event_start.isoformat() if event_start else "",
        "event_end_date": event_end.isoformat() if event_end else "",
        "is_ended": is_ended,
        "date_mismatch": date_mismatch,
        "temporal_status": status,
        "credibility": credibility,
        "temporal_note": note,
    }


def is_event_record_ended(record: dict[str, Any], ref_date: date) -> bool:
    """对第5板块结构化活动进行二次日期守卫，剔除已结束活动（如 2026-11-15 法语国家峰会）。"""
    time_text = str(record.get("举办时间", "") or "")
    name_text = str(record.get("活动名称", "") or "")
    summary_text = str(record.get("预测依据与不确定性说明", "") or "")
    combined = f"{time_text} {name_text} {summary_text}"
    combined_lower = combined.lower()
    matched_ended, _ = matches_known_ended_event(combined, ref_date)
    if matched_ended:
        return True
    if any(mk in combined_lower for mk in ["已结束", "已闭幕", "圆满落幕", "顺利闭幕", "圆满举行", "成功举办", "成功召开", "concluded", "ended", "wrapped up", "post-summit"]):
        return True
    dates = extract_dates_from_text(time_text, ref_date=ref_date)
    if not dates:
        dates = extract_dates_from_text(name_text, ref_date=ref_date)
    if dates and dates[-1] < ref_date:
        return True
    return False


def has_chinese(text: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", text or ""))


def clean_markdown_symbols(text: str) -> str:
    lines = []
    for line in (text or "").splitlines():
        line = re.sub(r"^#{1,6}\s*", "", line).rstrip()
        line = re.sub(r"^(\s*\d+[\.、]\s*)(?:\*\*)?建议[：:]\s*(?:\*\*)?", r"\1", line)
        lines.append(line)
    return "\n".join(lines).strip()


def extract_json_from_llm(text: str) -> Any:
    """稳健提取 LLM 返回的 JSON 对象或数组"""
    raw = (text or "").strip()
    if not raw:
        return None
    raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.IGNORECASE)
    raw = re.sub(r"\s*```$", "", raw)
    try:
        return json.loads(raw)
    except Exception:
        pass
    for start_char, end_char in [("[", "]"), ("{", "}")]:
        s = raw.find(start_char)
        e = raw.rfind(end_char)
        if s != -1 and e > s:
            try:
                return json.loads(raw[s : e + 1])
            except Exception:
                continue
    return None


def normalize_aviation_terms(text: str) -> str:
    """统一航司、航线与机场表述规范（海航统一使用简称“海航”）"""
    if not text:
        return ""
    out = str(text)
    out = re.sub(r"(?<![A-Za-z])TIA(?![A-Za-z])", "德崇国际机场", out)
    out = re.sub(r"CA\s*KTI\s*[—\-–/]\s*PEK", "国航金边—北京航线", out, flags=re.IGNORECASE)
    out = re.sub(r"ZH\s*KTI\s*[—\-–/]\s*SZX", "深航金边—深圳航线", out, flags=re.IGNORECASE)
    out = out.replace("海南航空", "海航")
    return out.strip()


def gemini_generate(prompt: str, timeout: int = 45) -> str:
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


def translate_titles_to_zh(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    indexes = [i for i, item in enumerate(items) if not has_chinese(item["标题"])]
    if not indexes:
        return items
    if not GEMINI_KEY:
        log("[警告] 未配置 GEMINI_API_KEY，跳过英文标题翻译。")
        return items

    # 保存原始英文标题，便于政策状态/活动关键字精确复核
    for i in indexes:
        items[i].setdefault("原标题", items[i]["标题"])

    batch_size = 50
    total_translated = 0
    for start in range(0, len(indexes), batch_size):
        chunk = indexes[start : start + batch_size]
        lines = "\n".join(f"{i}: {items[i]['标题']}" for i in chunk)
        prompt = (
            "请把以下英文新闻标题准确翻译为简练中文，保留航空公司名称、机型代码（如C909）、"
            "机场代码（如PNH/SAI/KOS/KTI）、政府或协会简称（如SSCA/CATA/IATA/NSSF/GDT/NBC）、"
            "以及法规状态词（如草案/征求意见稿/修订/正式生效/废止）。"
            "严格按“序号: 中文标题”逐行返回，不要添加任何解释或多余符号：\n"
            + lines
        )
        try:
            reply = gemini_generate(prompt)
            for line in reply.splitlines():
                match = re.match(r"^\s*(\d+)\s*[:：]\s*(.+?)\s*$", line)
                if match:
                    idx = int(match.group(1))
                    if 0 <= idx < len(items):
                        items[idx]["标题"] = match.group(2)
                        total_translated += 1
        except Exception as exc:
            log(f"[警告] 标题翻译批次失败，保留原文：{exc}")
    log(f"英文新闻标题翻译处理完成，成功翻译 {total_translated}/{len(indexes)} 条。")
    return items


def build_feed_url(query: str, language: str = "en-US") -> str:
    if language == "zh-CN":
        suffix = "&hl=zh-CN&gl=CN&ceid=CN:zh-Hans"
    else:
        suffix = "&hl=en-US&gl=US&ceid=US:en"
    return GNEWS_BASE + urllib.parse.quote(query) + suffix


def get_feed_configs() -> list[dict[str, Any]]:
    return [
        # ================= 1. 中文媒体头条（柬埔寨本地华文媒体） =================
        {
            "category": "中文媒体头条",
            "max_hours": 48,
            "url": build_feed_url(
                '("柬华日报" OR "柬中时报" OR "柬中時報" OR "柬埔寨头条" OR '
                '"柬埔寨商业观察" OR "华商日报" OR "高棉日报" OR "柬埔寨通") '
                '(Cambodia OR 柬埔寨) when:3d',
                "zh-CN",
            ),
            "limit": 12,
        },
        {
            "category": "中文媒体头条",
            "max_hours": 48,
            "url": build_feed_url(
                '(site:cc-times.com OR site:jianhuadaily.com OR site:tnaot.cn OR site:58cam.com OR site:cambodiabusinesswatch.com) '
                '(柬埔寨 OR 金边 OR 暹粒 OR 西港 OR 西哈努克港 OR 西哈努克市 OR 吴哥窟 OR 马德望 OR 七星海 OR 太子集团 OR 电诈) when:3d',
                "zh-CN",
            ),
            "limit": 8,
        },

        # ================= 2. 经济贸易旅游 =================
        {
            "category": "经济贸易旅游",
            "max_hours": 48,
            "url": build_feed_url(
                '(Cambodia OR "Phnom Penh" OR "Siem Reap") '
                '(economy OR trade OR investment OR tourism OR tourist OR "Ministry of Tourism" '
                'OR "Ministry of Commerce" OR "United States" OR US OR tariff OR sanction OR policy) '
                '(site:khmertimeskh.com OR site:phnompenhpost.com OR site:freshnewsasia.com '
                'OR site:akp.gov.kh OR site:cambodiadaily.com OR site:kiripost.com) when:3d'
            ),
            "limit": 12,
        },
        {
            "category": "经济贸易旅游",
            "max_hours": 48,
            "url": build_feed_url(
                '("Cambodia" OR "柬埔寨") '
                '("international tourists" OR "foreign tourists" OR "tourist arrivals" OR "immigration" '
                'OR "US policy" OR "US tariff" OR "国际游客" OR "游客人数" OR "接待游客" OR "出入境" '
                'OR "入境人数" OR "旅游部" OR "美国对柬" OR "美国关税" OR "美国制裁") when:3d',
                "zh-CN",
            ),
            "limit": 10,
        },
        {
            "category": "经济贸易旅游",
            "max_hours": 48,
            "url": build_feed_url(
                '(site:news.cn OR site:chinanews.com.cn OR site:people.com.cn OR '
                'site:thepaper.cn OR site:jiemian.com OR site:yicai.com) '
                '("柬埔寨" OR "金边" OR "暹粒" OR "西港" OR "西哈努克" OR "吴哥" OR "中柬") when:3d',
                "zh-CN",
            ),
            "limit": 10,
        },
        {
            "category": "经济贸易旅游",
            "max_hours": 72,
            "url": build_feed_url(
                '("Cambodia" OR "柬埔寨") '
                '(GDP OR economy OR trade OR export OR import OR investment OR FDI OR tariff OR '
                'exchange rate OR riel OR employment OR wage OR tourism policy OR visa OR '
                '经济增长 OR 贸易 OR 出口 OR 投资 OR 关税 OR 汇率 OR 就业 OR 工资 OR 旅游政策 OR 免签) '
                'when:7d',
                "en-US",
            ),
            "limit": 15,
        },

        # ================= 3. 民航行业动态 =================
        {
            "category": "民航行业动态",
            "max_hours": 48,
            "url": build_feed_url(
                '("Cambodia" OR "Phnom Penh" OR "Siem Reap" OR "Sihanoukville" OR '
                '"Techo International Airport" OR "Siem Reap Angkor" OR "SSCA" OR "KTI") '
                '(airport OR aviation OR airline OR flight OR route OR cargo OR passenger OR '
                'throughput OR traffic OR arrivals OR C909 OR "Air Cambodia" OR "Cambodia Airways" OR '
                '"Sky Angkor" OR "Lanmei" OR "CATA" OR "IATA" OR "travel agent" OR "travel agency") when:3d'
            ),
            "limit": 14,
        },
        {
            "category": "民航行业动态",
            "max_hours": 48,
            "url": build_feed_url(
                '("柬埔寨" OR "金边" OR "暹粒" OR "西港" OR "德崇" OR "吴哥机场") '
                '("吞吐量" OR "客流量" OR "旅客量" OR "人次" OR "架次" OR "起降" OR '
                '"出入境" OR "民航局" OR "民航国务秘书处" OR "德崇国际机场" OR "C909" OR "C919") when:3d',
                "zh-CN",
            ),
            "limit": 12,
        },
        {
            "category": "民航行业动态",
            "max_hours": 48,
            "url": build_feed_url(
                '(site:carnoc.com OR site:caacnews.com.cn OR "民航资源网" OR "中国民航网" OR '
                '"国航" OR "南航" OR "东航" OR "厦航" OR "春秋航空" OR "深航" OR "川航") '
                '("柬埔寨" OR "金边" OR "暹粒" OR "西港" OR "德崇" OR "吴哥" OR "中柬航线" OR "柬国航") '
                '("航线" OR "航班" OR "复航" OR "增班" OR "直飞" OR "包机" OR "交付" OR "C909" OR "C919" OR "时刻" OR "换季") when:3d',
                "zh-CN",
            ),
            "limit": 10,
        },
        {
            "category": "民航行业动态",
            "max_hours": 48,
            "url": build_feed_url(
                '("柬埔寨" OR "金边" OR "暹粒" OR "吴哥" OR "西港") '
                '("IATA" OR "CATA" OR "代理人" OR "票务" OR "旅行社" OR "包机" OR '
                '"老年游" OR "银发游" OR "首发团" OR "出境游" OR "违约") when:3d',
                "zh-CN",
            ),
            "limit": 10,
        },

        # ================= 4. 竞争对手监测（核心：海航/东航/南航/厦航；选择性：柬国航/柬埔寨航空/春秋航空等） =================
        {
            "category": "竞争对手监测",
            "max_hours": 72,
            "url": build_feed_url(
                '("Cambodia" OR "Phnom Penh" OR "Siem Reap" OR "Techo" OR "KTI" OR "PNH" OR 柬埔寨 OR 金边 OR 德崇) '
                '("Hainan Airlines" OR "海航" OR "China Eastern" OR "东航" OR '
                '"China Southern" OR "南航" OR "XiamenAir" OR "Xiamen Airlines" OR "厦航" OR '
                '"Air Cambodia" OR "Cambodia Airways" OR "柬埔寨航空" OR "柬国航" OR '
                '"Spring Airlines" OR "春秋航空" OR "Shenzhen Airlines" OR "深航" OR '
                '"Vietnam Airlines" OR "越南航空" OR "Thai Airways" OR "泰国航空" OR '
                'AirAsia OR "亚洲航空" OR "Korean Air" OR "大韩航空" OR Asiana OR "韩亚航空") '
                '(route OR flight OR frequency OR schedule OR fare OR ticket OR price OR capacity OR '
                '航线 OR 航班 OR 班次 OR 时刻 OR 票价 OR 运力 OR 增班 OR 复航) when:7d',
                "en-US",
            ),
            "limit": 24,
        },
        {
            "category": "竞争对手监测",
            "max_hours": 72,
            "url": build_feed_url(
                '("金边" OR "柬埔寨" OR "德崇" OR "KTI" OR "PNH") '
                '("北京" OR "深圳" OR "广州" OR "昆明" OR "海口" OR "上海" OR "成都" OR '
                '"新加坡" OR "曼谷" OR "河内" OR "胡志明" OR "首尔" OR "釜山") '
                '("航班" OR "航线" OR "机票" OR "票价" OR "增班" OR "减班" OR "旅行社" OR '
                '"代理人" OR "包机" OR "团队") when:7d',
                "zh-CN",
            ),
            "limit": 18,
        },
        {
            "category": "竞争对手监测",
            "max_hours": 72,
            "url": build_feed_url(
                '("Cambodia" OR "Phnom Penh" OR "Siem Reap" OR "KTI" OR "PNH" OR 柬埔寨 OR 金边) '
                '("travel agency" OR "tour operator" OR "IATA agent" OR "ticket agent" OR '
                '旅行社 OR 代理人 OR 票务 OR 包机 OR 团队游 OR 组团) '
                '(airline OR flight OR fare OR ticket OR route OR 航司 OR 航班 OR 票价) when:7d',
                "en-US",
            ),
            "limit": 15,
        },

        # ================= 5. 重要会议会展及节庆活动（扩大至7天窗口避免漏报预告） =================
        {
            "category": "重要会议会展及节庆活动",
            "max_hours": 168,
            "url": build_feed_url(
                '("Cambodia" OR "Phnom Penh" OR "Siem Reap" OR "Sihanoukville") '
                '(summit OR forum OR conference OR expo OR exhibition OR "trade fair" OR '
                '"travel mart" OR "tourism fair" OR airshow OR convention OR MICE OR '
                '"investment forum" OR "business forum") when:7d',
                "en-US",
            ),
            "limit": 16,
        },
        {
            "category": "重要会议会展及节庆活动",
            "max_hours": 168,
            "url": build_feed_url(
                '("Cambodia" OR "Phnom Penh" OR "Siem Reap" OR "Angkor" OR "Sihanoukville") '
                '("water festival" OR "Bon Om Touk" OR "Pchum Ben" OR "Khmer New Year" OR '
                '"Angkor Sankranta" OR "Sea Festival" OR "River Festival" OR "public holiday" OR '
                'marathon OR concert OR championship OR "Independence Day" OR "cultural festival") when:7d',
                "en-US",
            ),
            "limit": 14,
        },
        {
            "category": "重要会议会展及节庆活动",
            "max_hours": 168,
            "url": build_feed_url(
                '("柬埔寨" OR "金边" OR "暹粒" OR "西港" OR "西哈努克" OR "吴哥") '
                '("峰会" OR "论坛" OR "国际会议" OR "博览会" OR "展览会" OR "会展" OR "贸易展" OR '
                '"旅游展" OR "航空展" OR "招商会" OR "送水节" OR "亡人节" OR "柬新年" OR '
                '"公共假期" OR "演唱会" OR "马拉松" OR "赛事" OR "海洋节" OR "河水节" OR "独立节") when:7d',
                "zh-CN",
            ),
            "limit": 14,
        },
        {
            "category": "重要会议会展及节庆活动",
            "max_hours": 168,
            "url": build_feed_url(
                '("Cambodia" OR "Phnom Penh") '
                '("ASEAN" OR "Lancang-Mekong" OR "RCEP" OR "Chamber of Commerce" OR "EuroCham" OR "AmCham" OR "CCC") '
                '(summit OR forum OR conference OR expo OR gala OR event OR delegation) when:7d',
                "en-US",
            ),
            "limit": 10,
        },

        # ================= 6. 法律法规与政策监测（12大合规领域，权威官方优先） =================
        # 领域1-2：民航监管、安全安保与机场运行
        {
            "category": "法律法规与政策监测",
            "max_hours": 168,
            "url": build_feed_url(
                '("Cambodia" OR "SSCA" OR "Techo International Airport" OR "Phnom Penh" OR "Siem Reap") '
                '(regulation OR prakas OR decree OR directive OR law OR draft OR amendment OR compliance OR fee OR slot) '
                '(aviation OR airline OR airport OR "civil aviation" OR safety OR security OR "air service" OR cargo) when:14d',
                "en-US",
            ),
            "limit": 14,
        },
        # 领域3-4：出入境签证 + 海关货运监管
        {
            "category": "法律法规与政策监测",
            "max_hours": 168,
            "url": build_feed_url(
                '("Cambodia" OR "柬埔寨") '
                '(visa OR "visa-free" OR "e-arrival" OR "Ce-Arrival" OR immigration OR "work permit" OR '
                'customs OR tariff OR "import duty" OR "export" OR "cargo inspection" OR '
                '"签证" OR "免签" OR "电子入境卡" OR "出入境" OR "居留" OR "工作证" OR "海关" OR "清关" OR "关税") '
                '(policy OR rule OR regulation OR law OR notice OR prakas OR sub-decree OR draft OR effective OR '
                '"政策" OR "法规" OR "公告" OR "通知" OR "草案" OR "生效" OR "实施" OR "修订") when:14d',
                "en-US",
            ),
            "limit": 14,
        },
        # 领域5-8：财税 + 劳动社保 + 外商投资 + 外汇金融
        {
            "category": "法律法规与政策监测",
            "max_hours": 168,
            "url": build_feed_url(
                '("Cambodia") '
                '("GDT" OR "VAT" OR "tax" OR "NSSF" OR "minimum wage" OR "labor law" OR "CDC" OR '
                '"investment law" OR "business registration" OR "NBC" OR "foreign exchange" OR "remittance") '
                '(prakas OR sub-decree OR notification OR circular OR regulation OR draft OR amendment OR effective) when:14d',
                "en-US",
            ),
            "limit": 14,
        },
        # 领域9-12：数据网络安全 + 消费者票务 + 反洗钱 + 环保公共卫生
        {
            "category": "法律法规与政策监测",
            "max_hours": 168,
            "url": build_feed_url(
                '("Cambodia") '
                '("data protection" OR "cybersecurity" OR "personal data" OR "consumer protection" OR '
                '"AML" OR "CFT" OR "anti-money laundering" OR "CORSIA" OR "SAF" OR "carbon" OR "quarantine" OR "public health") '
                '(law OR draft OR regulation OR prakas OR decree OR compliance OR effective OR aviation OR business) when:14d',
                "en-US",
            ),
            "limit": 12,
        },
        # 中文权威与本地媒体政策汇总（覆盖12大领域）
        {
            "category": "法律法规与政策监测",
            "max_hours": 168,
            "url": build_feed_url(
                '("柬埔寨" OR "中柬") '
                '("法规" OR "法令" OR "部令" OR "公告" OR "通告" OR "草案" OR "征求意见" OR "修订" OR "废止" OR "正式生效") '
                '("民航" OR "机场" OR "签证" OR "出入境" OR "电子入境卡" OR "海关" OR "增值税" OR "税务" OR '
                '"最低工资" OR "社保" OR "外汇" OR "投资法" OR "数据保护" OR "反洗钱" OR "退改签" OR "环保" OR "检疫") when:14d',
                "zh-CN",
            ),
            "limit": 14,
        },
        # 官方站点直采加强（柬埔寨政府/民航/通讯社）
        {
            "category": "法律法规与政策监测",
            "max_hours": 168,
            "url": build_feed_url(
                '(site:akp.gov.kh OR site:ssca.gov.kh OR site:customs.gov.kh OR site:tax.gov.kh OR '
                'site:nbc.gov.kh OR site:mfaic.gov.kh OR site:mlvt.gov.kh OR site:moc.gov.kh) '
                '(aviation OR visa OR immigration OR customs OR tax OR labor OR investment OR compliance OR prakas OR regulation) when:14d',
                "en-US",
            ),
            "limit": 12,
        },
    ]


def collect_news(history_items: list[dict[str, str]] | None = None) -> list[dict[str, Any]]:
    import feedparser

    log(f"开始采集柬埔寨及区域市场动态（六大固定板块，自动过滤往期已报道）：{TODAY}")
    headers = {"User-Agent": "Mozilla/5.0 MarketAgent/2.0"}
    collected: list[dict[str, Any]] = []
    seen: set[str] = set()

    history_items = history_items or []
    history_urls = {
        canonicalize_url(h.get("链接", ""))
        for h in history_items
        if h.get("链接")
    }
    history_urls.discard("")
    history_keys = {
        _normalise_title(h.get("标题", ""))
        for h in history_items
        if h.get("标题")
    }
    history_keys.discard("")
    skipped_history = 0

    for cfg in get_feed_configs():
        max_hours = int(cfg.get("max_hours", 48))
        try:
            response = requests.get(
                cfg["url"], headers=headers, timeout=(10, 25)
            )
            response.raise_for_status()
            feed = feedparser.parse(response.content)
            count = 0

            for entry in feed.entries:
                if not is_recent_news(entry, max_hours=max_hours):
                    continue
                raw_title = str(getattr(entry, "title", "")).strip()
                if not raw_title:
                    continue
                clean_title = raw_title.rsplit(" - ", 1)[0].strip()
                if len(clean_title) > 160:
                    continue
                source = getattr(entry, "source", None)
                source_name = getattr(source, "title", "") if source else ""
                link = str(getattr(entry, "link", "")).strip()

                final_category = classify_news(clean_title, cfg["category"], source_name, link)
                if not is_valid_and_relevant(clean_title, source_name, final_category, link):
                    continue

                dedupe_key = re.sub(r"\W+", "", clean_title.lower())
                if not dedupe_key or dedupe_key in seen:
                    continue
                seen.add(dedupe_key)

                if history_items and is_in_history(
                    clean_title, link, history_items, history_urls, history_keys
                ):
                    skipped_history += 1
                    continue

                published = entry_datetime(entry)
                pub_str = published.strftime("%Y-%m-%d %H:%M") if published else ""
                matched_ended, ended_reason = matches_known_ended_event(clean_title, TODAY_DATE)
                if matched_ended:
                    log(f"  [时效过滤] 跳过已知已结束活动新闻：{clean_title[:50]}（{ended_reason}）")
                    continue
                temporal = assess_temporal_validity(clean_title, pub_str, TODAY_DATE, final_category, clean_title)
                if temporal["date_mismatch"] and final_category == "重要会议会展及节庆活动":
                    log(f"  [时效过滤] 跳过旧闻重发活动：{clean_title[:40]}（{temporal['temporal_note']}）")
                    continue

                item: dict[str, Any] = {
                    "分类": final_category,
                    "标题": clean_title,
                    "原标题": clean_title,
                    "来源": source_name or "Google News",
                    "发布时间": pub_str,
                    "链接": link,
                    "发布日期": temporal["published_date"],
                    "事件日期": temporal["event_start_date"],
                    "事件结束日期": temporal["event_end_date"],
                    "时效状态": temporal["temporal_status"],
                    "可信度": temporal["credibility"],
                    "来源权威分": source_authority_score(link, source_name),
                }
                if temporal["temporal_note"]:
                    item["时效核验说明"] = temporal["temporal_note"]
                if final_category == "重要会议会展及节庆活动":
                    item["活动范围分类"] = detect_event_scope_fallback(f"{clean_title} {source_name}")
                    if temporal["is_ended"]:
                        log(f"  [时效过滤] 跳过已结束活动（不得作为未来预测）：{clean_title[:40]}")
                        continue
                elif final_category == "法律法规与政策监测":
                    item["合规领域"] = detect_policy_domain_fallback(f"{clean_title} {source_name}")
                    item["政策状态初判"] = detect_policy_status_fallback(clean_title, source_name, link)
                    item["官方直连"] = is_official_url(link, source_name)

                collected.append(item)
                count += 1
                if count >= cfg["limit"]:
                    break

            log(f"  {cfg['category']}：本批次采集 {count} 条")
        except Exception as exc:
            log(f"[警告] {cfg['category']}采集失败：{exc}")

    # 优先排序权威官方来源及较新发布时间
    collected.sort(key=lambda x: (x.get("来源权威分", 1), x.get("发布时间", "")), reverse=True)
    before = len(collected)
    collected = deduplicate_news(collected)
    log(
        f"采集完成：跳过往期已抓 {skipped_history} 条，当日原始候选 {before} 条，事件去重后 {len(collected)} 条。"
    )
    return collected


def sanitize_event_record(raw: dict[str, Any]) -> dict[str, Any]:
    """严格校验第5板块结构化分析字段，杜绝编造数字、错误置信度或模糊数据性质"""
    name = normalize_aviation_terms(raw.get("活动名称", "")).strip()
    if not name:
        return {}

    raw_scope = str(raw.get("活动分类", "")).strip()
    scope = raw_scope if raw_scope in EVENT_SCOPE_CATEGORIES else detect_event_scope_fallback(name)

    raw_nature = str(raw.get("数据性质", "")).strip()
    if "①" in raw_nature or "已公布" in raw_nature or "实际" in raw_nature:
        nature = DATA_NATURE_OPTIONS[0]
    elif "②" in raw_nature or "主办方" in raw_nature:
        nature = DATA_NATURE_OPTIONS[1]
    else:
        nature = DATA_NATURE_OPTIONS[2]

    raw_conf = str(raw.get("置信度", "")).strip()
    conf = raw_conf if raw_conf in CONFIDENCE_OPTIONS else ("低" if nature == DATA_NATURE_OPTIONS[2] else "中")

    def clean_field(key: str, default: str = "公开资料未披露") -> str:
        val = normalize_aviation_terms(str(raw.get(key, "") or "")).strip()
        return val if val else default

    return {
        "活动名称": name,
        "活动分类": scope,
        "举办时间": clean_field("举办时间", "具体日期待主办方确认"),
        "持续天数": clean_field("持续天数", "未披露"),
        "举办地点": clean_field("举办地点", "柬埔寨（具体场馆待确认）"),
        "预计参与人数": clean_field("预计参与人数", "公开资料未披露（不得编造）"),
        "数据性质": nature,
        "人数与数据来源": clean_field("人数与数据来源", "无可靠人数来源，仅基于公开活动新闻"),
        "国际参与者与商务旅客比例": clean_field("国际参与者与商务旅客比例", "公开资料未披露"),
        "主要客源国及客源城市": clean_field("主要客源国及客源城市", "公开资料未披露，需结合主办方名录研判"),
        "涉及机场影响": clean_field("涉及机场影响", "需视具体举办城市评估德崇国际机场/暹粒吴哥机场/西哈努克机场影响"),
        "中柬及其他国际航线影响": clean_field("中柬及其他国际航线影响", "暂无法量化增减量，建议结合后续团队询价观察国航金边—北京航线及深航金边—深圳航线需求"),
        "集中到达与离境高峰研判": clean_field("集中到达与离境高峰研判", "待举办日程明确后进一步研判"),
        "对国航客座率销售收益及团队客源影响": clean_field("对国航客座率销售收益及团队客源影响", "暂缺客观规模依据，不作增长百分比预测"),
        "重点关注航线日期与营销机会": clean_field("重点关注航线日期与营销机会", "待进一步核实代表团/参展商来源后再制定针对性营销动作"),
        "置信度": conf,
        "预测依据与不确定性说明": clean_field("预测依据与不确定性说明", "当前公开信息有限，实际航空客流受签证、航班时刻、参会规模变化等不确定因素影响"),
        "来源链接": str(raw.get("来源链接", "") or "").strip(),
        "来源": str(raw.get("来源", "") or "").strip(),
        "发布时间": str(raw.get("发布时间", "") or "").strip(),
    }


def analyze_events_aviation_impact(
    all_items: list[dict[str, Any]],
    upcoming_holidays: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """
    第5板块专项引擎：提取并深度分析重要会议会展、节庆及大型活动对柬埔寨航空市场的影响。
    严格区分 ①已公布实际数据 / ②主办方预测数据 / ③AI推测，严禁编造数字。
    """
    event_items = [n for n in all_items if n.get("分类") == "重要会议会展及节庆活动"]
    if not event_items:
        return []

    if not GEMINI_KEY:
        log("[警告] 未配置 GEMINI_API_KEY，第5板块输出基础未加工清单。")
        return [
            sanitize_event_record({
                "活动名称": e["标题"],
                "活动分类": e.get("活动范围分类", ""),
                "举办时间": "详见原始报道",
                "数据性质": DATA_NATURE_OPTIONS[0],
                "人数与数据来源": f"来源：{e.get('来源', '')}",
                "置信度": "低",
                "预测依据与不确定性说明": "未配置AI分析密钥，暂仅列出原始活动报道。",
                "来源链接": e.get("链接", ""),
                "来源": e.get("来源", ""),
                "发布时间": e.get("发布时间", ""),
            })
            for e in event_items[:12]
        ]

    events_text = "\n".join(
        f"{i}. 标题：{e['标题']} | 原标题：{e.get('原标题', e['标题'])} | 初步类别：{e.get('活动范围分类', '')} | "
        f"来源：{e['来源']} | 发布时间：{e['发布时间']} | 链接：{e['链接']}"
        for i, e in enumerate(event_items[:16], 1)
    )
    holidays_text = "\n".join(
        f"- {h['活动名称']}（{h['举办时间']}，距今{h['距今天数']}天）"
        for h in upcoming_holidays
    ) or "未来60天无固定公历法定假日"

    scope_str = "；".join(EVENT_SCOPE_CATEGORIES)
    prompt = f"""
你是中国国际航空驻金边营业部的航空市场预测分析师。
报告日期：{TODAY}（柬埔寨时间）。

请从以下新闻中筛选出真正对柬埔寨航空市场（客流、商务代表团、旅游团队、机场运行）有参考价值的重要会议、会展、节庆或大型活动，并对每项活动输出严格的 JSON 数组分析（剔除纯花边、已结束的活动）。

【未来60天内固定公历法定假日参考】
{holidays_text}

【8大活动分类（"活动分类"字段必须严格从中选择一项）】
{scope_str}

【硬性反幻觉、时效核验与预测规范】
1. 必须严格区分三类数据性质（"数据性质"字段只能填以下三项之一）：
   - ① 已公布的活动及实际数据
   - ② 主办方预测数据
   - ③ AI基于历史规律推测
2. 如果新闻标题和已知事实中没有提供具体的参与人数、外国代表团比例、客流规模或增长百分比，必须在对应字段填写“公开资料未披露”，严禁编造任何数字或百分比！
3. "置信度"字段只能填“高”、“中”、“低”之一，并在"预测依据与不确定性说明"中说明依据与不确定因素。
4. 机场名称统一使用“德崇国际机场”、“暹粒吴哥国际机场”、“西哈努克国际机场”（严禁写TIA）。
5. 航线表达统一使用“国航金边—北京航线”、“深航金边—深圳航线”、“海航海口—金边航线”，不得写成三字码拼接形式，不得把深圳航线写成国航航线。
6. 严格区分新闻发布日期、事件实际发生日期与活动计划举办日期：凡实际举办/结束日期早于 {TODAY} 的活动（例如已于2026年11月15日闭幕的第20届法语国家峰会），一律剔除，不得作为未来活动预测收录，更不得提出过期营销建议。
7. 只输出纯 JSON 数组，不要输出任何 markdown 解释文字。每个对象必须包含以下键：
   活动名称, 活动分类, 举办时间, 持续天数, 举办地点, 预计参与人数, 数据性质, 人数与数据来源,
   国际参与者与商务旅客比例, 主要客源国及客源城市, 涉及机场影响, 中柬及其他国际航线影响,
   集中到达与离境高峰研判, 对国航客座率销售收益及团队客源影响, 重点关注航线日期与营销机会,
   置信度, 预测依据与不确定性说明, 来源, 来源链接, 发布时间。

【待分析活动新闻】
{events_text}
"""
    try:
        raw_reply = gemini_generate(prompt, timeout=90)
        parsed = extract_json_from_llm(raw_reply)
        if not isinstance(parsed, list):
            raise ValueError("AI返回的会议活动分析不是合法JSON数组")
        results = []
        skipped_ended = 0
        for entry in parsed:
            if isinstance(entry, dict):
                cleaned = sanitize_event_record(entry)
                if not cleaned:
                    continue
                if is_event_record_ended(cleaned, TODAY_DATE):
                    skipped_ended += 1
                    continue
                results.append(cleaned)
        if skipped_ended:
            log(f"第5板块时效守卫：已自动拦截并剔除 {skipped_ended} 项已结束活动。")
        log(f"第5板块（会议会展及节庆航空预测）完成：结构化输出 {len(results)} 项未来/进行中重点活动。")
        return results
    except Exception as exc:
        log(f"[警告] 第5板块AI结构化预测失败，改用保守兜底清单：{exc}")
        fallback_list = []
        for e in event_items[:10]:
            rec = sanitize_event_record({
                "活动名称": e["标题"],
                "活动分类": e.get("活动范围分类", ""),
                "举办时间": "详见原文（未完成自动解析）",
                "数据性质": DATA_NATURE_OPTIONS[0],
                "人数与数据来源": f"来源：{e.get('来源', '')}",
                "置信度": "低",
                "预测依据与不确定性说明": "AI结构化解析暂不可用，请点击原文链接人工核实日期与规模。",
                "来源链接": e.get("链接", ""),
                "来源": e.get("来源", ""),
                "发布时间": e.get("发布时间", ""),
            })
            if rec and not is_event_record_ended(rec, TODAY_DATE):
                fallback_list.append(rec)
        return fallback_list


def enforce_policy_status_guard(raw: dict[str, Any]) -> dict[str, Any]:
    """
    第6板块强制防误判护栏：
    - 严格限定 7 类政策状态；
    - 严格限定 12 大合规领域；
    - 严禁将非官方媒体报道/解读、政策草案直接标记为“已正式生效”。
    """
    name = normalize_aviation_terms(str(raw.get("政策或法规名称", "") or "")).strip()
    if not name:
        return {}

    official_link = str(raw.get("原始官方链接", "") or "").strip()
    news_link = str(raw.get("新闻来源链接", "") or "").strip()
    agency = normalize_aviation_terms(str(raw.get("发布机构", "") or "")).strip() or "待核实"
    core_content = normalize_aviation_terms(str(raw.get("政策核心内容", "") or "")).strip()
    full_text = f"{name} {agency} {core_content} {raw.get('政策执行及跟踪状态', '')}"

    raw_domain = str(raw.get("涉及合规领域", "") or "").strip()
    if raw_domain not in POLICY_COMPLIANCE_DOMAINS:
        matched_domain = None
        for d in POLICY_COMPLIANCE_DOMAINS:
            # 容错匹配编号或领域关键字
            num_prefix = d.split(".", 1)[0] + "."
            name_part = d.split(".", 1)[1].strip()
            if raw_domain.startswith(num_prefix) or name_part[:4] in raw_domain:
                matched_domain = d
                break
        domain = matched_domain or detect_policy_domain_fallback(full_text)
    else:
        domain = raw_domain

    raw_status = str(raw.get("政策状态", "") or "").strip()
    if raw_status not in POLICY_STATUS_OPTIONS:
        raw_status = detect_policy_status_fallback(full_text, agency, official_link or news_link)

    has_verified_official_link = bool(official_link and is_official_url(official_link, agency))
    has_official_news_link = bool(news_link and is_official_url(news_link, agency))
    is_official_verified = has_verified_official_link or has_official_news_link

    verify_notes = []
    lower_check = full_text.lower()

    # 若文本明确指向征求意见或草案，禁止标为已正式生效
    if raw_status == "已正式生效":
        if any(k in lower_check for k in ["征求意见", "consultation", "public comment"]):
            raw_status = "征求意见稿"
            verify_notes.append("规则校核：检测到征求意见表述，已自动纠正为“征求意见稿”。")
        elif any(k in lower_check for k in ["草案", "draft", "proposal", "拟出台"]):
            raw_status = "政策草案"
            verify_notes.append("规则校核：检测到草案表述，已自动纠正为“政策草案”。")
        elif not is_official_verified:
            raw_status = "官方信息尚未核实"
            verify_notes.append("规则校核：当前来源非官方直连文件，依规禁止直接认定为“已正式生效”，已转为“官方信息尚未核实”。")

    authority_level = "官方原文直连" if is_official_verified else "媒体报道（待核实官方原文）"

    def yn_norm(val: Any, default: str = "待评估") -> str:
        s = str(val or "").strip()
        if s in {"是", "否", "待评估", "持续跟踪"}:
            return s
        if "是" in s or "需" in s and "无需" not in s:
            return "是"
        if "否" in s or "无" in s:
            return "否"
        return default

    raw_extra_note = str(raw.get("核实说明", "") or "").strip()
    if raw_extra_note:
        verify_notes.append(raw_extra_note)

    return {
        "政策或法规名称": name,
        "发布机构": agency,
        "原始官方链接": official_link if is_official_url(official_link) else "",
        "新闻来源链接": news_link or official_link,
        "来源权威级别": authority_level,
        "发布日期": str(raw.get("发布日期", "") or "未披露").strip(),
        "生效日期": str(raw.get("生效日期", "") or "未公布/待核实").strip(),
        "适用对象": normalize_aviation_terms(str(raw.get("适用对象", "") or "待核实")).strip(),
        "政策核心内容": core_content or "详见原始链接内容",
        "涉及合规领域": domain,
        "次要合规领域": str(raw.get("次要合规领域", "") or "").strip(),
        "政策状态": raw_status,
        "对航空公司及金边营业部的具体影响": normalize_aviation_terms(
            str(raw.get("对航空公司及金边营业部的具体影响", "") or "需结合官方细则进一步评估经营影响")
        ).strip(),
        "是否需要调整现有业务流程": yn_norm(raw.get("是否需要调整现有业务流程"), "待评估"),
        "是否需要营业部采取行动": yn_norm(raw.get("是否需要营业部采取行动"), "持续跟踪"),
        "行动事项建议": normalize_aviation_terms(str(raw.get("行动事项建议", "") or "")).strip(),
        "政策执行及跟踪状态": normalize_aviation_terms(
            str(raw.get("政策执行及跟踪状态", "") or f"当前状态：{raw_status}，需持续核查官方公报")
        ).strip(),
        "核实说明": "；".join(verify_notes) if verify_notes else ("已匹配官方域名来源" if is_official_verified else "建议营业部向民航局/主管机关或法务核实正式红头文件"),
    }


def analyze_policies_compliance(all_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    第6板块专项引擎：识别与柬埔寨航空运输及营业部经营合规直接相关的政策法规，
    按12大合规领域分类并严格标注7类法律状态。
    """
    policy_items = [n for n in all_items if n.get("分类") == "法律法规与政策监测"]
    if not policy_items:
        return []

    if not GEMINI_KEY:
        log("[警告] 未配置 GEMINI_API_KEY，第6板块输出保守核实状态清单。")
        return [
            enforce_policy_status_guard({
                "政策或法规名称": p["标题"],
                "发布机构": p.get("来源", "待核实"),
                "原始官方链接": p.get("链接", "") if p.get("官方直连") else "",
                "新闻来源链接": p.get("链接", ""),
                "发布日期": p.get("发布时间", "")[:10],
                "生效日期": "未公布/待核实",
                "政策核心内容": p["标题"],
                "涉及合规领域": p.get("合规领域", ""),
                "政策状态": p.get("政策状态初判", "官方信息尚未核实"),
                "是否需要调整现有业务流程": "待评估",
                "是否需要营业部采取行动": "持续跟踪",
            })
            for p in policy_items[:15]
        ]

    policies_text = "\n".join(
        f"{i}. 标题：{p['标题']} | 原标题：{p.get('原标题', p['标题'])} | 初步领域：{p.get('合规领域', '')} | "
        f"是否官方域名：{p.get('官方直连', False)} | 来源：{p['来源']} | 发布时间：{p['发布时间']} | 链接：{p['链接']}"
        for i, p in enumerate(policy_items[:20], 1)
    )
    domains_str = "；".join(POLICY_COMPLIANCE_DOMAINS)
    status_str = "；".join(POLICY_STATUS_OPTIONS)

    prompt = f"""
你是中国国际航空驻金边营业部的航空法律与合规专员。
报告日期：{TODAY}（柬埔寨时间）。

请从以下新闻/公告中筛选出与**柬埔寨航空运输经营、机场运行、跨境客货运输、外航营业部合规**直接相关的政策与法规，剔除泛泛政治新闻或与航空业务无关的内容。

【12大合规领域（"涉及合规领域"必须严格从以下12项中选择1项）】
{domains_str}

【7类法定状态（"政策状态"必须严格从以下7项中选择1项）】
{status_str}

【合规铁律】
1. 严禁将新闻报道、媒体解读、政策草案、征求意见稿直接标记为“已正式生效”。凡来源“是否官方域名”为 false 且无明确官方生效文号时，优先标记为“官方信息尚未核实”或对应的“政策草案 / 征求意见稿 / 政策修订”。
2. 没有明确公布生效日期时，填“未公布/待核实”，绝不臆测。
3. 原始官方链接：仅当提供列表中的链接确为政府/官方机构（如 .gov.kh、.gov.cn、akp.gov.kh、ssca.gov.kh、iata.org、icao.int 等）时填入；若只是普通媒体链接，请留空“原始官方链接”，只填“新闻来源链接”。
4. 输出以实际经营合规为导向，明确写清对航空公司及金边营业部的具体影响、是否需要调整业务流程（是/否/待评估）、是否需要采取行动（是/否/持续跟踪）。
5. 机场统一写“德崇国际机场”、“暹粒吴哥国际机场”、“西哈努克国际机场”；航线写“国航金边—北京航线”、“深航金边—深圳航线”、“海航海口—金边航线”（海航统一使用简称“海航”）。
6. 只输出纯 JSON 数组，不要添加任何 markdown 解释文字。每项包含键：
   政策或法规名称, 发布机构, 原始官方链接, 新闻来源链接, 发布日期, 生效日期, 适用对象,
   政策核心内容, 涉及合规领域, 次要合规领域, 政策状态, 对航空公司及金边营业部的具体影响,
   是否需要调整现有业务流程, 是否需要营业部采取行动, 行动事项建议, 政策执行及跟踪状态, 核实说明。

【待分析政策法规候选】
{policies_text}
"""
    try:
        raw_reply = gemini_generate(prompt, timeout=90)
        parsed = extract_json_from_llm(raw_reply)
        if not isinstance(parsed, list):
            raise ValueError("AI返回的法规政策分析不是合法JSON数组")
        results = []
        for entry in parsed:
            if isinstance(entry, dict):
                guarded = enforce_policy_status_guard(entry)
                if guarded:
                    results.append(guarded)
        log(f"第6板块（法律法规与12大合规领域监测）完成：结构化输出 {len(results)} 条相关政策。")
        return results
    except Exception as exc:
        log(f"[警告] 第6板块AI结构化解析失败，改用保守兜底清单：{exc}")
        return [
            enforce_policy_status_guard({
                "政策或法规名称": p["标题"],
                "发布机构": p.get("来源", "待核实"),
                "原始官方链接": p.get("链接", "") if p.get("官方直连") else "",
                "新闻来源链接": p.get("链接", ""),
                "发布日期": p.get("发布时间", "")[:10],
                "生效日期": "未公布/待核实",
                "政策核心内容": p["标题"],
                "涉及合规领域": p.get("合规领域", ""),
                "政策状态": p.get("政策状态初判", "官方信息尚未核实"),
                "是否需要调整现有业务流程": "待评估",
                "是否需要营业部采取行动": "持续跟踪",
                "核实说明": "AI合规解析暂不可用，请人工查阅原文并核实官方公报。",
            })
            for p in policy_items[:12]
        ]


def make_analysis(
    items: list[dict[str, Any]],
    events_analysis: list[dict[str, Any]],
    policies_analysis: list[dict[str, Any]],
) -> str:
    if not items and not events_analysis and not policies_analysis:
        return "截至本次采集，暂无符合条件的新增市场动态。"
    if not GEMINI_KEY:
        return "未配置 GEMINI_API_KEY，暂无AI综述；请查看下方六大固定板块明细。"

    items = deduplicate_news(items, threshold=0.55)
    core_news = [n for n in items if n.get("分类") in {"中文媒体头条", "经济贸易旅游", "民航行业动态", "竞争对手监测"}]
    news_text = "\n".join(
        f"{i}. [{n['分类']}] {n['标题']}；来源：{n['来源']}；发布时间：{n['发布时间']}"
        for i, n in enumerate(core_news[:40], 1)
    ) or "本日常规新闻无新增"

    events_digest = "\n".join(
        f"- {e['活动名称']}｜{e['举办时间']}｜{e['举办地点']}｜数据性质:{e['数据性质']}｜置信度:{e['置信度']}｜影响:{e['中柬及其他国际航线影响']}"
        for e in events_analysis[:8]
    ) or "本日无新增重要会议会展及节庆预告"

    policies_digest = "\n".join(
        f"- {p['政策或法规名称']}｜领域:{p['涉及合规领域']}｜状态:{p['政策状态']}｜来源级别:{p['来源权威级别']}｜需行动:{p['是否需要营业部采取行动']}"
        for p in policies_analysis[:10]
    ) or "本日无新增航空经营相关法规政策"

    prompt = f"""
你是中国国际航空驻金边营业部的市场分析人员。请为金边营业部撰写内部市场日报AI核心综述（覆盖六大固定板块）。
报告日期：{TODAY}（柬埔寨时间）。

【输出硬性要求】
1. 只输出以下七个部分，不要添加大标题、日期、导语或落款；网页会自动显示报告标题和日期；不要输出票价监测内容。
2. 全文控制在1350个汉字以内，优先短句、分条展示；关键航司、航线、合规风险与动作使用**加粗**。
3. 严格区分事实、主办方预测与AI推测；不得编造任何数字、航班、票价、客座率或增长百分比。
4. 航司与机场规范：统一写**国航金边—北京航线**、**深航金边—深圳航线**、**海航海口—金边航线**（海航统一使用简称“海航”）、**德崇国际机场**（严禁写TIA或CA KTI—PEK）。
5. 法规政策严格区分状态（不得把草案或未核实媒体报道写成已正式生效）。
6. 第七部分行动建议直接用“1. 2. 3. 4.”正常编号，不得在开头写“建议：”，不得提出针对已结束活动的过期动作。

**一、柬埔寨宏观经济与政策**
最多2—3条，提炼与客货运输直接相关的宏观动态。

**二、柬埔寨民航与机场**
最多2—3条，关注德崇国际机场及其他机场、航线/运力与吞吐动态。

**三、航司、代理人与渠道竞争**
重点梳理海航、东航、南航、厦航竞争动态，并结合实际新闻关注柬国航、柬埔寨航空、春秋航空等中柬航线及日韩/东南亚中转替代动作；无证据的航司不作推断，不得只关注单一竞争对手。

**四、重要会议会展及节庆活动预测**
提炼值得关注的未来重点活动与潜在客流高峰窗口，必须注明数据性质（①已公布/②主办方预测/③AI推测）和置信度；无依据不写人数或增幅，严禁收录已结束活动。

**五、法律法规与合规预警**
提炼涉及12大合规领域的政策动态，必须逐条标明政策状态（如“官方信息尚未核实”、“政策草案”、“已正式生效”等）以及是否需要营业部采取行动。

**六、对国航及深航经营影响**
简明分条写**客运**、**收益**、**竞争**、**货运**及**机会与风险**。

**七、国航/深航行动建议**
提出2—4条由本日事实触发的具体可选项，直接编号1. 2. 3. 4.。

【常规动态新闻】
{news_text}

【第5板块结构化活动】
{events_digest}

【第6板块结构化政策】
{policies_digest}
"""
    try:
        result = gemini_generate(prompt, timeout=85)
        return clean_markdown_symbols(result) if result else "AI未生成综述，请查看下方板块明细。"
    except Exception as exc:
        safe_err = re.sub(r"(key=)[^&\s\"']+", r"\1***", str(exc))
        if GEMINI_KEY:
            safe_err = safe_err.replace(GEMINI_KEY, "***")
        log(f"[警告] Gemini分析失败：{safe_err}")
        return "AI综述暂不可用，请查看下方六大固定板块明细。"


def format_analysis_html(analysis: str) -> str:
    escaped = html.escape(analysis)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)
    return escaped.replace("\n", "<br>")


def _confidence_badge_style(conf: str) -> str:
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


def render_events_section_html(
    events_analysis: list[dict[str, Any]],
    upcoming_holidays: list[dict[str, Any]],
    raw_event_news: list[dict[str, Any]],
) -> str:
    parts = [
        '<h2>五、重要会议会展及节庆、大型活动监测</h2>',
        '<p class="section-note">监测覆盖国际峰会/政府商务/展览博览/行业会议/传统节庆与公共假期/体育文化活动/商协会与大型企业活动等8大范围。严格区分：①已公布实际数据、②主办方预测数据、③AI基于历史规律推测。</p>',
    ]

    if upcoming_holidays:
        rows = "".join(
            f"<tr><td>{html.escape(h['举办时间'])}</td>"
            f"<td><strong>{html.escape(h['活动名称'])}</strong></td>"
            f"<td>距今 {h['距今天数']} 天</td>"
            f"<td>{html.escape(h['备注'])}</td>"
            f"<td><span class='tag tag-fact'>① 已公布法定节庆</span></td></tr>"
            for h in upcoming_holidays
        )
        parts.append(
            '<div class="sub-block"><h3>未来60天内柬埔寨固定公历法定节庆节点</h3>'
            '<p class="mini-note">注：仅收录日期固定的公历法定假日；柬新年、佛诞节、亡人节、送水节等农历节庆以当年政府正式公报为准。</p>'
            '<table><thead><tr><th>日期</th><th>节庆名称</th><th>倒计时</th><th>客流提示</th><th>数据性质</th></tr></thead>'
            f'<tbody>{rows}</tbody></table></div>'
        )

    if events_analysis:
        cards = []
        for idx, ev in enumerate(events_analysis, 1):
            conf = ev.get("置信度", "低")
            nature = ev.get("数据性质", DATA_NATURE_OPTIONS[2])
            link = html.escape(ev.get("来源链接", ""), quote=True)
            title_html = (
                f'<a href="{link}" target="_blank" rel="noopener">{html.escape(ev["活动名称"])}</a>'
                if link else html.escape(ev["活动名称"])
            )
            cards.append(
                f'<div class="event-card">'
                f'<div class="card-head">'
                f'<strong>{idx}. {title_html}</strong>'
                f'<span class="tags">'
                f'<span class="tag tag-nature">{html.escape(nature)}</span>'
                f'<span class="tag" style="{_confidence_badge_style(conf)}">置信度：{html.escape(conf)}</span>'
                f'</span></div>'
                f'<div class="meta-line">类别：{html.escape(ev["活动分类"])} ｜ 时间：{html.escape(ev["举办时间"])}（{html.escape(ev["持续天数"])}） ｜ 地点：{html.escape(ev["举办地点"])}</div>'
                f'<table class="kv-table">'
                f'<tr><th>预计参与人数</th><td>{html.escape(str(ev.get("预计参与人数", "公开资料未披露")))}（来源：{html.escape(str(ev.get("人数与数据来源", "无")))}）</td></tr>'
                f'<tr><th>国际/商务占比</th><td>{html.escape(str(ev.get("国际参与者与商务旅客比例", "公开资料未披露")))}</td></tr>'
                f'<tr><th>主要客源地</th><td>{html.escape(str(ev.get("主要客源国及客源城市", "公开资料未披露")))}</td></tr>'
                f'<tr><th>涉及机场影响</th><td>{html.escape(str(ev.get("涉及机场影响", "公开资料未披露")))}</td></tr>'
                f'<tr><th>航线影响分析</th><td>{html.escape(str(ev.get("中柬及其他国际航线影响", "公开资料未披露")))}</td></tr>'
                f'<tr><th>进出港高峰</th><td>{html.escape(str(ev.get("集中到达与离境高峰研判", "待进一步研判")))}</td></tr>'
                f'<tr><th>国航/深航经营影响</th><td>{html.escape(str(ev.get("对国航客座率销售收益及团队客源影响", "暂缺客观规模依据")))}</td></tr>'
                f'<tr><th>营销关注机会</th><td>{html.escape(str(ev.get("重点关注航线日期与营销机会", "待进一步核实")))}</td></tr>'
                f'<tr><th>依据与不确定性</th><td>{html.escape(str(ev.get("预测依据与不确定性说明", "公开信息有限")))}</td></tr>'
                f'</table></div>'
            )
        parts.append("".join(cards))
    elif not raw_event_news:
        parts.append('<p class="empty-tip">本采集周期内暂无新增重要会议、会展或大型活动报道。</p>')
    else:
        parts.append("<ul>")
        for n in raw_event_news:
            t = html.escape(n["标题"])
            l = html.escape(n["链接"], quote=True)
            s = html.escape(n["来源"])
            parts.append(f'<li><a href="{l}" target="_blank" rel="noopener">{t}</a><small>{s} · {html.escape(n["发布时间"])}</small></li>')
        parts.append("</ul>")

    return "".join(parts)


def render_policies_section_html(
    policies_analysis: list[dict[str, Any]],
    raw_policy_news: list[dict[str, Any]],
) -> str:
    parts = [
        '<h2>六、法律法规与政策监测（12大航空经营合规领域）</h2>',
        '<p class="section-note">覆盖民航监管、安全安保、出入境签证、海关货运、财税增值税、劳动社保、外商投资、外汇金融、数据安全、消费者票务、反洗钱与环保卫生12大领域。严禁将媒体报道或草案误作已正式生效法规。</p>',
    ]

    if policies_analysis:
        action_count = sum(1 for p in policies_analysis if p.get("是否需要营业部采取行动") == "是")
        flow_count = sum(1 for p in policies_analysis if p.get("是否需要调整现有业务流程") == "是")
        unverified_count = sum(1 for p in policies_analysis if p.get("政策状态") == "官方信息尚未核实")
        parts.append(
            f'<div class="policy-kpi">本期识别航空经营相关政策 <strong>{len(policies_analysis)}</strong> 条 ｜ '
            f'需营业部采取行动：<strong>{action_count}</strong> 条 ｜ '
            f'需调整业务流程：<strong>{flow_count}</strong> 条 ｜ '
            f'官方信息待核实：<strong>{unverified_count}</strong> 条</div>'
        )
        cards = []
        for idx, p in enumerate(policies_analysis, 1):
            status = p.get("政策状态", "官方信息尚未核实")
            official_link = html.escape(p.get("原始官方链接", ""), quote=True)
            news_link = html.escape(p.get("新闻来源链接", ""), quote=True)
            link_parts = []
            if official_link:
                link_parts.append(f'<a href="{official_link}" target="_blank" rel="noopener">原始官方链接</a>')
            if news_link and news_link != official_link:
                link_parts.append(f'<a href="{news_link}" target="_blank" rel="noopener">报道来源链接</a>')
            links_html = " ｜ ".join(link_parts) if link_parts else "暂无直连链接"

            cards.append(
                f'<div class="policy-card">'
                f'<div class="card-head">'
                f'<strong>{idx}. {html.escape(p["政策或法规名称"])}</strong>'
                f'<span class="tags">'
                f'<span class="tag" style="{_policy_status_style(status)}">{html.escape(status)}</span>'
                f'<span class="tag tag-nature">{html.escape(p["来源权威级别"])}</span>'
                f'</span></div>'
                f'<div class="meta-line">领域：{html.escape(p["涉及合规领域"])}'
                f'{(" / " + html.escape(p["次要合规领域"])) if p.get("次要合规领域") else ""}'
                f' ｜ 发布机构：{html.escape(p["发布机构"])} ｜ 发布：{html.escape(p["发布日期"])} ｜ 生效：{html.escape(p["生效日期"])}</div>'
                f'<table class="kv-table">'
                f'<tr><th>适用对象</th><td>{html.escape(p["适用对象"])}</td></tr>'
                f'<tr><th>政策核心内容</th><td>{html.escape(p["政策核心内容"])}</td></tr>'
                f'<tr><th>对航司/营业部影响</th><td>{html.escape(p["对航空公司及金边营业部的具体影响"])}</td></tr>'
                f'<tr><th>流程调整 / 需行动</th><td>需调整现有业务流程：<strong>{html.escape(p["是否需要调整现有业务流程"])}</strong> ｜ '
                f'需营业部采取行动：<strong>{html.escape(p["是否需要营业部采取行动"])}</strong>'
                f'{("；事项：" + html.escape(p["行动事项建议"])) if p.get("行动事项建议") else ""}</td></tr>'
                f'<tr><th>执行及跟踪状态</th><td>{html.escape(p["政策执行及跟踪状态"])}</td></tr>'
                f'<tr><th>核实说明与链接</th><td>{html.escape(p["核实说明"])} ｜ {links_html}</td></tr>'
                f'</table></div>'
            )
        parts.append("".join(cards))
    elif not raw_policy_news:
        parts.append('<p class="empty-tip">本采集周期内暂无新增与航空经营直接相关的法律法规或政策变化。</p>')
    else:
        parts.append("<ul>")
        for n in raw_policy_news:
            t = html.escape(n["标题"])
            l = html.escape(n["链接"], quote=True)
            s = html.escape(n["来源"])
            parts.append(f'<li><a href="{l}" target="_blank" rel="noopener">{t}</a><small>{s} · {html.escape(n["发布时间"])}</small></li>')
        parts.append("</ul>")

    return "".join(parts)


def render_report_html(
    date_str: str,
    update_time_str: str,
    count: int,
    analysis: str,
    items: list[dict[str, Any]],
    events_analysis: list[dict[str, Any]],
    policies_analysis: list[dict[str, Any]],
    upcoming_holidays: list[dict[str, Any]],
    archive_links_html: str = "",
    is_archive_page: bool = False,
    dual_ai_review: dict[str, Any] | None = None,
) -> str:
    core_categories = [
        ("一", "中文媒体头条"),
        ("二", "经济贸易旅游"),
        ("三", "民航行业动态"),
        ("四", "竞争对手监测"),
    ]

    html_items = []
    for num, category in core_categories:
        category_items = [n for n in items if n["分类"] == category]
        if not category_items:
            continue
        html_items.append(f"<h2>{num}、{html.escape(category)}</h2><ul>")
        for news in category_items:
            title = html.escape(news["标题"])
            source = html.escape(news["来源"])
            link = html.escape(news["链接"], quote=True)
            pub = html.escape(news["发布时间"])
            title_html = f'<a href="{link}" target="_blank" rel="noopener">{title}</a>' if link else title
            extra_sources = news.get("其他来源", [])
            extra_html = ""
            if extra_sources:
                extra_html = f"<small>合并其他报道：{len(extra_sources)} 条（" + "；".join(
                    html.escape(s.get("来源", "未知来源")) for s in extra_sources[:5]
                ) + ("等" if len(extra_sources) > 5 else "") + "）</small>"
            html_items.append(
                f"<li>{title_html}<small>　{source}　{pub}</small>{extra_html}</li>"
            )
        html_items.append("</ul>")

    raw_event_news = [n for n in items if n["分类"] == "重要会议会展及节庆活动"]
    raw_policy_news = [n for n in items if n["分类"] == "法律法规与政策监测"]

    events_html = render_events_section_html(events_analysis, upcoming_holidays, raw_event_news)
    policies_html = render_policies_section_html(policies_analysis, raw_policy_news)

    analysis_html = format_analysis_html(analysis)
    if is_archive_page:
        nav_link = '<p class="top-nav"><a href="../index.html">← 返回最新一期日报</a> ｜ <a href="../periodic/index.html">周报/月报归档</a></p>'
    else:
        nav_link = '<p class="top-nav"><a href="periodic/index.html">查看周报 / 月报归档 →</a></p>'

    review_badge = ""
    if isinstance(dual_ai_review, dict) and dual_ai_review.get("passed") is True:
        reviewer_model = html.escape(str(dual_ai_review.get("model", "")))
        review_badge = f' ｜ 交叉校验：<span class="tag tag-fact">双AI审核通过（{reviewer_model}）</span>'

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>柬埔寨每日动态（{date_str}）</title>
<style>
body{{font-family:Arial,'Microsoft YaHei',sans-serif;max-width:980px;margin:24px auto;padding:0 16px;color:#243044;line-height:1.7}}
h1{{color:#174a7e;margin-bottom:6px}}
h2{{border-left:4px solid #2878b8;padding-left:10px;margin-top:32px;color:#174a7e;font-size:19px}}
h3{{margin:6px 0 8px;color:#1e3a5f;font-size:15px}}
.top-nav a{{font-size:13px;color:#145da0}}
.section-note,.mini-note{{font-size:12.5px;color:#5a687a;margin:-4px 0 12px}}
.summary{{background:#f0f6fc;padding:18px;border-radius:8px;margin:18px 0;border:1px solid #d9e6f5}}
.policy-kpi{{background:#f8fafc;border:1px solid #e2e8f0;padding:10px 14px;border-radius:6px;margin-bottom:14px;font-size:13.5px}}
.sub-block{{background:#fbfdff;border:1px solid #e2e8f0;padding:14px;border-radius:8px;margin-bottom:16px}}
.event-card,.policy-card{{border:1px solid #dce3ec;border-radius:8px;padding:14px 16px;margin:14px 0;background:#fff}}
.card-head{{display:flex;justify-content:space-between;align-items:flex-start;gap:10px;flex-wrap:wrap;margin-bottom:6px}}
.tags{{display:flex;gap:6px;flex-wrap:wrap}}
.tag{{font-size:11.5px;padding:2px 8px;border-radius:4px;white-space:nowrap}}
.tag-fact{{background:#e6f4ea;color:#137333;border:1px solid #ceead6}}
.tag-nature{{background:#f1f5f9;color:#334155;border:1px solid #cbd5e1}}
.meta-line{{font-size:12.5px;color:#5a687a;margin-bottom:10px}}
table{{width:100%;border-collapse:collapse;font-size:13px}}
th,td{{border:1px solid #e2e8f0;padding:6px 10px;text-align:left;vertical-align:top}}
th{{background:#f4f7fb;color:#334155;font-weight:bold}}
.kv-table th{{width:140px;white-space:nowrap}}
.empty-tip{{color:#64748b;font-size:13.5px;background:#f8fafc;padding:12px;border-radius:6px}}
.archive{{background:#f8f9fa;padding:14px 18px;border-radius:8px;margin-top:32px;border:1px solid #e2e8f0}}
.archive a{{margin-right:14px;display:inline-block;margin-bottom:6px}}
li{{margin:10px 0}} small{{display:block;color:#687789}} a{{color:#145da0;text-decoration:none}}
footer{{margin-top:36px;color:#888;font-size:12px;border-top:1px solid #e5e7eb;padding-top:12px}}
@media(max-width:640px){{.kv-table th{{width:105px;white-space:normal}}}}
</style>
</head>
<body>
{nav_link}
<h1>柬埔寨每日动态</h1>
<p>报告日期：{date_str}｜更新时间：{update_time_str}（柬埔寨时间）｜总采集：{count} 条 ｜ 重点活动分析：{len(events_analysis)} 项 ｜ 法规政策：{len(policies_analysis)} 条{review_badge}</p>
<div class="summary"><strong>今日核心动态综述</strong><br><br>{analysis_html}</div>
{''.join(html_items) if html_items else '<p class="empty-tip">常规监测板块暂无符合条件的新增新闻。</p>'}
{events_html}
{policies_html}
{archive_links_html}
<footer>
    <div>报告日期：{date_str}｜生成时间：{update_time_str}（柬埔寨时间）</div>
    <div style="margin-top: 4px;">
        <span id="busuanzi_container_page_pv">本文阅读量：<span id="busuanzi_value_page_pv">-</span> 次</span>
        ｜
        <span id="busuanzi_container_site_uv">总访客数：<span id="busuanzi_value_site_uv">-</span> 人</span>
    </div>
    <div style="margin-top: 4px;">本页面由 MarketAgent 自动生成。新闻与法规以官方原文及权威来源为准，预测及合规提示仅供内部研判参考。</div>
</footer>
<script defer src="https://events.vercount.one/js"></script>
</body>
</html>"""


def _build_compact_snippets(items: list[dict[str, Any]], max_chars: int = 2400) -> str:
    """压缩核心新闻原文摘要，优先保留标题、发布日期、来源与时效状态。"""
    lines: list[str] = []
    used = 0
    for idx, n in enumerate(items, 1):
        line = (
            f"{idx}. [{n.get('分类', '')}] {n.get('标题', '')}"
            f" | 原题:{n.get('原标题', '')[:80]}"
            f" | 发布:{n.get('发布时间', '')}"
            f" | 来源:{n.get('来源', '')}"
        )
        if n.get("事件日期"):
            line += f" | 事件日:{n['事件日期']}"
        if n.get("政策状态初判"):
            line += f" | 政策初判:{n['政策状态初判']}"
        if n.get("官方直连"):
            line += " | 官方域名:是"
        if used + len(line) + 1 > max_chars:
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join(lines)


def _validate_reviewed_draft(
    original: dict[str, Any],
    candidate: Any,
) -> tuple[bool, str, dict[str, Any]]:
    """校验第二AI返回的JSON结构完整性，防止字段缺失、类型错乱或误删原有板块。"""
    if not isinstance(candidate, dict):
        return False, "返回结果不是JSON对象", original

    required_keys = ["date", "categories_order", "analysis", "news", "events_analysis", "policies_analysis"]
    for key in required_keys:
        if key not in candidate:
            return False, f"缺少必要字段：{key}", original

    if not isinstance(candidate.get("categories_order"), list) or len(candidate["categories_order"]) != 6:
        return False, "categories_order 结构异常（必须为6个固定监测板块）", original
    if not isinstance(candidate.get("analysis"), str) or not candidate["analysis"].strip():
        return False, "analysis 字段为空或类型错误", original
    if not isinstance(candidate.get("news"), list):
        return False, "news 字段不是数组", original
    if not isinstance(candidate.get("events_analysis"), list):
        return False, "events_analysis 字段不是数组", original
    if not isinstance(candidate.get("policies_analysis"), list):
        return False, "policies_analysis 字段不是数组", original

    # 防止第二AI意外清空常规新闻
    if original.get("news") and len(candidate["news"]) == 0:
        return False, "审核后 news 意外被清空，已拒绝覆盖", original

    merged = dict(original)
    merged["analysis"] = normalize_aviation_terms(clean_markdown_symbols(candidate["analysis"]))
    merged["news"] = candidate["news"]
    # 再次对第5、第6板块执行硬护栏及已结束活动过滤
    cleaned_events = []
    for ev in candidate["events_analysis"]:
        if isinstance(ev, dict):
            s_ev = sanitize_event_record(ev)
            if s_ev and not is_event_record_ended(s_ev, TODAY_DATE):
                cleaned_events.append(s_ev)
    merged["events_analysis"] = cleaned_events

    cleaned_policies = []
    for pol in candidate["policies_analysis"]:
        if isinstance(pol, dict):
            s_pol = enforce_policy_status_guard(pol)
            if s_pol:
                cleaned_policies.append(s_pol)
    merged["policies_analysis"] = cleaned_policies

    # 强制保留原有关键计数与固定字段
    merged["count"] = len(merged["news"])
    merged["section_counts"] = dict(Counter(n.get("分类", "未分类") for n in merged["news"] if isinstance(n, dict)))
    merged["categories_order"] = original["categories_order"]
    merged["date"] = original["date"]
    return True, "结构校验通过", merged


def _build_draft_for_review(draft_json: dict[str, Any], max_chars: int = 3400) -> str:
    """将初稿 JSON 裁剪至安全长度，避免超过 413/Token 限制。"""
    compact_news = [
        {
            "分类": n.get("分类", ""),
            "标题": str(n.get("标题", ""))[:100],
            "来源": str(n.get("来源", ""))[:40],
            "发布时间": str(n.get("发布时间", "")),
            "链接": str(n.get("链接", "")),
            "时效状态": str(n.get("时效状态", "")),
        }
        for n in (draft_json.get("news") or [])[:25]
        if isinstance(n, dict)
    ]
    compact_draft = {
        "date": draft_json.get("date", TODAY),
        "categories_order": draft_json.get("categories_order", CATEGORIES_ORDER),
        "analysis": str(draft_json.get("analysis", ""))[:1400],
        "news": compact_news,
        "events_analysis": (draft_json.get("events_analysis") or [])[:8],
        "policies_analysis": (draft_json.get("policies_analysis") or [])[:10],
    }
    text = json.dumps(compact_draft, ensure_ascii=False)
    if len(text) > max_chars:
        # 进一步精简 news 条数以严格满足总输入 6000 字符上限
        while len(text) > max_chars and len(compact_draft["news"]) > 5:
            compact_draft["news"] = compact_draft["news"][:-2]
            text = json.dumps(compact_draft, ensure_ascii=False)
        if len(text) > max_chars:
            compact_draft["analysis"] = compact_draft["analysis"][:900]
            compact_draft["events_analysis"] = compact_draft["events_analysis"][:4]
            compact_draft["policies_analysis"] = compact_draft["policies_analysis"][:5]
            text = json.dumps(compact_draft, ensure_ascii=False)
    return text[:max_chars]


def _make_degraded_review(reason: str, label: str = "单AI初稿（第二AI未通过校验/已降级）") -> dict[str, Any]:
    return {
        "passed": False,
        "status": "degraded_fallback",
        "label": label,
        "model": GITHUB_MODELS_MODEL,
        "endpoint": GITHUB_MODELS_BASE_URL,
        "reviewed_at": _reference_now_kh().isoformat(),
        "reason": _sanitize_secret_text(reason),
    }


def verify_with_github_models(
    draft_json: dict[str, Any],
    raw_snippets: list[dict[str, Any]] | str,
) -> dict[str, Any]:
    """
    第二道 AI 交叉校验：使用 OpenAI Python SDK 兼容接口调用 GitHub Models
    （或通过环境变量切换至现行可用的 OpenAI 兼容端点，如 Azure AI Foundry / OpenAI / DeepSeek）。

    严格保障：
    - 25秒默认超时；
    - 总输入控制在 6000 字符以内；
    - 任何异常（缺少Token / 401 / 403 / 404 / 410 / 413 / 429 / 超时 / JSON解析失败 / 结构校验失败）
      均安全降级返回主力AI原始初稿，绝不中断报告生成及推送；
    - 未经成功审核通过的初稿绝不标记为“双AI审核通过”。
    """
    fallback = dict(draft_json) if isinstance(draft_json, dict) else {}

    if not SECOND_AI_API_KEY:
        msg = "未检测到 GITHUB_TOKEN / SECOND_AI_API_KEY，跳过第二AI校验并降级使用主力AI初稿。"
        log(f"[警告] {msg}")
        fallback["dual_ai_review"] = _make_degraded_review(msg, "单AI初稿（缺少第二AI密钥）")
        return fallback

    try:
        if isinstance(raw_snippets, str):
            snippets_text = raw_snippets[:2400]
        else:
            snippets_text = _build_compact_snippets(raw_snippets or [], max_chars=2400)

        draft_text = _build_draft_for_review(fallback, max_chars=3200)
        user_content = (
            f"报告基准日期：{fallback.get('date', TODAY)}（柬埔寨时间）。\n"
            "【核心新闻原文摘要】\n"
            f"{snippets_text}\n\n"
            "【待审核初稿JSON】\n"
            f"{draft_text}"
        )
        # 最终硬截断保护，确保总请求不超过 6000 字符
        if len(user_content) > GITHUB_MODELS_MAX_INPUT_CHARS:
            user_content = user_content[:GITHUB_MODELS_MAX_INPUT_CHARS]

        system_prompt = (
            "你是资深柬埔寨航空市场与合规复核编辑，请对初稿JSON进行独立交叉审核。"
            "重点核查：\n"
            "1. 是否存在脱离原文摘要的AI幻觉、虚构数字或错误结论；\n"
            "2. 新闻发布日期、事件实际发生日期及未来活动计划日期是否准确，已结束活动不得作为未来活动预测；\n"
            "3. 柬埔寨航空公司（海航统一用简称“海航”）、机场（德崇国际机场等）、航线、航班与航空术语是否准确；\n"
            "4. 12大政策法规合规领域的专有名词、政策状态与经营影响分析是否准确；\n"
            "5. 是否存在重复新闻、过期新闻及错误归类；\n"
            "6. 中文表达是否准确、简洁、专业。\n"
            "输出铁律：有原文依据的内容保留；有明确证据的错误直接修正；无法核实的信息严禁编造或补充；"
            "必须保持原有 JSON 数据结构、字段名称与六大板块结构完全不变；"
            "只能输出纯中文 JSON 对象，禁止附加 Markdown 代码围栏或任何额外解释。"
        )

        from openai import OpenAI  # type: ignore

        client = OpenAI(
            base_url=GITHUB_MODELS_BASE_URL,
            api_key=SECOND_AI_API_KEY,
            timeout=float(GITHUB_MODELS_TIMEOUT),
            max_retries=0,
        )
        response = client.chat.completions.create(
            model=GITHUB_MODELS_MODEL,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            temperature=0.1,
        )

        choices = getattr(response, "choices", None) or []
        if not choices or not getattr(choices[0], "message", None):
            raise ValueError("第二AI返回内容为空（无 choices）")

        raw_content = str(getattr(choices[0].message, "content", "") or "").strip()
        if not raw_content:
            raise ValueError("第二AI返回文本为空")

        # 严禁 Markdown 围栏，但若外层包裹仍做安全解析校验
        if raw_content.startswith("```"):
            log("[警告] 第二AI输出包含Markdown代码围栏，尝试剥离后做严格JSON校验。")
        parsed = extract_json_from_llm(raw_content)
        if parsed is None:
            raise ValueError("第二AI返回内容无法解析为有效JSON")

        ok, check_msg, merged = _validate_reviewed_draft(fallback, parsed)
        if not ok:
            raise ValueError(f"第二AI返回JSON未通过结构校验：{check_msg}")

        merged["dual_ai_review"] = {
            "passed": True,
            "status": "verified_passed",
            "label": f"双AI审核通过（{GITHUB_MODELS_MODEL}）",
            "model": GITHUB_MODELS_MODEL,
            "endpoint": GITHUB_MODELS_BASE_URL,
            "reviewed_at": _reference_now_kh().isoformat(),
            "input_chars": len(user_content),
            "reason": "第二AI交叉校验通过且JSON结构校验正常",
        }
        log(f"第二AI交叉校验通过（模型：{GITHUB_MODELS_MODEL}，输入字符数：{len(user_content)}）。")
        return merged

    except Exception as exc:
        err_text = _sanitize_secret_text(exc)
        status_code = getattr(exc, "status_code", None)
        if status_code is None:
            m = re.search(r"\b(401|403|404|410|413|429|500|502|503|504)\b", err_text)
            status_code = int(m.group(1)) if m else None

        if status_code == 429:
            tag = "429限流"
        elif status_code == 413:
            tag = "413请求过大"
        elif status_code == 401:
            tag = "401鉴权失败"
        elif status_code == 403:
            tag = "403权限不足"
        elif status_code in {404, 410}:
            tag = f"{status_code}接口不可用/已退役"
        elif "timeout" in err_text.lower() or "timed out" in err_text.lower():
            tag = f"请求超时({GITHUB_MODELS_TIMEOUT}s)"
        elif isinstance(exc, ImportError):
            tag = "未安装openai依赖"
        elif "json" in err_text.lower() or "结构校验" in err_text:
            tag = "JSON解析或结构校验失败"
        else:
            tag = "调用异常"

        warn_msg = f"第二AI审核降级（{tag}）：{err_text[:240]}"
        log(f"[警告] {warn_msg} —— 已保留主力AI原始初稿，继续生成报告与推送。")
        fallback["dual_ai_review"] = _make_degraded_review(
            warn_msg, f"单AI初稿（第二AI审核降级：{tag}）"
        )
        return fallback


def save_reports(
    items: list[dict[str, Any]],
    analysis: str,
    events_analysis: list[dict[str, Any]],
    policies_analysis: list[dict[str, Any]],
    upcoming_holidays: list[dict[str, Any]],
    dual_ai_review: dict[str, Any] | None = None,
) -> None:
    run_stamp = NOW_KH.strftime("%Y-%m-%d_%H%M")
    daily_json_path = REPORTS_DIR / f"daily_{TODAY}.json"
    archive_json_path = REPORTS_DIR / f"daily_{run_stamp}.json"
    latest_path = REPORTS_DIR / "latest.json"

    section_counts = dict(Counter(n.get("分类", "未分类") for n in items))
    review_meta = dual_ai_review or _make_degraded_review("未执行第二AI校验", "单AI初稿（未执行第二AI校验）")

    payload = {
        "date": TODAY,
        "generated_at": NOW_KH.isoformat(),
        "timezone": "Asia/Phnom_Penh",
        "count": len(items),
        "section_counts": section_counts,
        "categories_order": CATEGORIES_ORDER,
        "event_scope_categories": EVENT_SCOPE_CATEGORIES,
        "policy_compliance_domains": POLICY_COMPLIANCE_DOMAINS,
        "policy_status_options": POLICY_STATUS_OPTIONS,
        "analysis": analysis,
        "monitoring_scope": [
            "重点航司：海航、东航、南航、厦航",
            "选择性监测：柬国航、柬埔寨航空、春秋航空、深航、越航、泰航、亚洲航空、韩国航司",
            "代理人及旅行社",
            "国航金边—北京航线；深航金边—深圳航线",
            "海航：海口—金边航线；竞品南航/东航/厦航及其他中国/日韩/东南亚航司",
            "金边至中国主要城市直飞",
            "韩国/新加坡/泰国/越南中转",
            "GDP、贸易、投资、汇率、关税、就业、旅游政策",
            "重要会议会展及节庆、大型活动监测（8大范围 + 航空客流影响预测）",
            "法律法规与政策监测（12大合规领域 + 7类法定状态严格区分）",
        ],
        "dual_ai_review": review_meta,
        "news": items,
        "events_analysis": events_analysis,
        "fixed_holiday_reminders": upcoming_holidays,
        "policies_analysis": policies_analysis,
    }
    serialized = json.dumps(payload, ensure_ascii=False, indent=2)
    daily_json_path.write_text(serialized, encoding="utf-8")
    archive_json_path.write_text(serialized, encoding="utf-8")
    latest_path.write_text(serialized, encoding="utf-8")

    archive_file = ARCHIVE_DIR / f"{TODAY}.html"
    archive_page = render_report_html(
        date_str=TODAY,
        update_time_str=NOW_KH.strftime("%H:%M"),
        count=len(items),
        analysis=analysis,
        items=items,
        events_analysis=events_analysis,
        policies_analysis=policies_analysis,
        upcoming_holidays=upcoming_holidays,
        is_archive_page=True,
        dual_ai_review=review_meta,
    )
    archive_file.write_text(archive_page, encoding="utf-8")

    archive_files = sorted(ARCHIVE_DIR.glob("*.html"), reverse=True)
    archive_links = ""
    if archive_files:
        links = [
            f'<a href="archive/{f.name}">{f.stem}</a>'
            for f in archive_files[:30]
        ]
        archive_links = (
            '<div class="archive"><strong>往期日报归档（点击查看历史推送）：</strong><br><br>'
            + "".join(links)
            + "</div>"
        )

    index_page = render_report_html(
        date_str=TODAY,
        update_time_str=NOW_KH.strftime("%H:%M"),
        count=len(items),
        analysis=analysis,
        items=items,
        events_analysis=events_analysis,
        policies_analysis=policies_analysis,
        upcoming_holidays=upcoming_holidays,
        archive_links_html=archive_links,
        is_archive_page=False,
        dual_ai_review=review_meta,
    )
    (DOCS_DIR / "index.html").write_text(index_page, encoding="utf-8")
    log("JSON及历史归档网页报告已全部生成。")


def build() -> None:
    history_items = load_historical_news(lookback_days=14)
    log(f"已加载近14天历史新闻记录共 {len(history_items)} 条用于跨日去重。")
    news = collect_news(history_items=history_items)
    news = translate_titles_to_zh(news)
    news = deduplicate_news(news)
    news = filter_historical_duplicates(news, history_items)

    # 翻译后再次做一次中文日期与时效核验，防止英文未识别但中文明确已结束的活动漏网
    cleaned_news: list[dict[str, Any]] = []
    for item in news:
        temporal = assess_temporal_validity(
            item.get("标题", ""),
            item.get("发布时间", ""),
            TODAY_DATE,
            item.get("分类", ""),
            item.get("原标题", ""),
        )
        item["发布日期"] = temporal["published_date"]
        item["时效状态"] = temporal["temporal_status"]
        item["可信度"] = temporal["credibility"]
        if temporal["temporal_note"]:
            item["时效核验说明"] = temporal["temporal_note"]
        if item.get("分类") == "重要会议会展及节庆活动" and (
            temporal["is_ended"] or temporal["date_mismatch"]
        ):
            log(f"  [时效守卫] 过滤已结束/旧闻活动：{item.get('标题', '')[:40]}")
            continue
        matched_ended, ended_reason = matches_known_ended_event(
            f"{item.get('标题', '')} {item.get('原标题', '')}", TODAY_DATE
        )
        if matched_ended:
            log(f"  [时效守卫] 过滤已知已结束活动新闻：{item.get('标题', '')[:45]}（{ended_reason}）")
            continue
        cleaned_news.append(item)
    news = cleaned_news

    upcoming_holidays = get_upcoming_fixed_holidays(TODAY_DATE, window_days=60)
    events_analysis = analyze_events_aviation_impact(news, upcoming_holidays)
    policies_analysis = analyze_policies_compliance(news)
    analysis = make_analysis(news, events_analysis, policies_analysis)

    # 第一步：组装主力AI六大板块 JSON 初稿
    draft_json = {
        "date": TODAY,
        "categories_order": CATEGORIES_ORDER,
        "analysis": analysis,
        "news": news,
        "events_analysis": events_analysis,
        "policies_analysis": policies_analysis,
        "fixed_holiday_reminders": upcoming_holidays,
    }

    # 第二步：调用 GitHub Models / OpenAI 兼容接口独立交叉校验（异常自动降级）
    reviewed = verify_with_github_models(draft_json, news)
    news = reviewed.get("news", news)
    events_analysis = reviewed.get("events_analysis", events_analysis)
    policies_analysis = reviewed.get("policies_analysis", policies_analysis)
    analysis = reviewed.get("analysis", analysis)
    dual_ai_review = reviewed.get("dual_ai_review")

    save_reports(
        news,
        analysis,
        events_analysis,
        policies_analysis,
        upcoming_holidays,
        dual_ai_review=dual_ai_review,
    )
    log("BUILD_SUCCESS")


def notify() -> None:
    if not all([WX_APPID, WX_APPSECRET, WX_TEMPLATE_ID]):
        raise RuntimeError(
            "缺少微信测试号配置参数，请检查 GitHub Secrets 中的"
            " WX_APPID/WX_APPSECRET/WX_TEMPLATE_ID。"
        )

    latest = REPORTS_DIR / "latest.json"
    if not latest.exists():
        raise FileNotFoundError(
            "找不到 reports/latest.json。请先运行 build 任务生成当日市场报告。"
        )
    report = json.loads(latest.read_text(encoding="utf-8"))
    report_date = str(report.get("date", ""))
    if report_date != TODAY:
        raise RuntimeError(
            f"latest.json报告日期为 {report_date}，不是今天"
            f" {TODAY}；为避免发送旧日报，已停止推送。"
        )

    count = int(report.get("count", 0) or 0)
    ev_cnt = len(report.get("events_analysis") or [])
    pol_cnt = len(report.get("policies_analysis") or [])
    pol_action_cnt = sum(
        1 for p in (report.get("policies_analysis") or [])
        if p.get("是否需要营业部采取行动") == "是"
    )

    if count == 0 and ev_cnt == 0 and pol_cnt == 0:
        msg_text = "今日暂未监测到新的柬埔寨民航与政经动态，点击可查看页面详情"
    else:
        extras = []
        if ev_cnt:
            extras.append(f"重点活动{ev_cnt}项")
        if pol_cnt:
            extra_pol = f"法规政策{pol_cnt}条"
            if pol_action_cnt:
                extra_pol += f"({pol_action_cnt}条需行动)"
            extras.append(extra_pol)
        suffix = f"（含{'、'.join(extras)}）" if extras else ""
        msg_text = f"今日已更新{count}条柬埔寨最新市场动态{suffix}，点击查看完整内容"

    wx_base = "https://api.weixin.qq.com"
    site_base = "https://wufujian92.github.io"
    target_url = f"{site_base}/MarketAgent/archive/{report_date}.html?v={int(NOW_KH.timestamp())}"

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

    log(f"检测到 {len(openids)} 位关注用户，开始逐一发送卡片...")

    success_count = 0
    for openid in openids:
        payload = {
            "touser": openid,
            "template_id": WX_TEMPLATE_ID,
            "url": target_url,
            "data": {
                "date": {"value": report_date},
                "content": {"value": msg_text},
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
        except Exception as e:
            log(f"  [异常] 推送给 {openid} 请求出错：{e}")
        time.sleep(0.2)

    if success_count == 0:
        raise RuntimeError("所有关注用户均推送失败，请检查上述日志。")
    log(f"微信测试号批量推送完成：成功 {success_count}/{len(openids)} 人，日期={report_date}，独立链接={target_url}")


def _normalise_title(title: str) -> str:
    value = (title or "").lower().strip()
    value = re.sub(r"\s*[-|｜]\s*[^-|｜]{1,30}$", "", value)
    value = re.sub(r"(最新消息|最新报道|独家|视频|图集|快讯|消息|报道)$", "", value)
    return re.sub(r"[\W_]+", "", value, flags=re.UNICODE)


def _event_fingerprint(title: str) -> str:
    t = (title or "").lower()
    airport_entity = any(x in t for x in ["德崇", "techo international airport", "techo airport"])
    award_terms = any(x in t for x in ["凡尔赛", "versailles", "全球最美机场", "world's most beautiful airport"])
    if airport_entity and award_terms:
        return "techo_versailles_award"
    if any(x in t for x in ["电诈窝点", "诈骗园区", "scam compounds", "cyber scam", "online scam"]):
        return "scam_crackdown"
    if any(x in t for x in ["机场启用", "机场开通", "airport opens", "airport opening"]):
        return "airport_opening"
    if ("海口" in t or "haikou" in t) and ("金边" in t or "phnom penh" in t) and any(
        x in t for x in ["复航", "开通", "恢复", "航线", "直飞", "resume", "launch", "flight", "route"]
    ):
        return "haikou_pnh_route"
    return ""


def _title_similarity(a: str, b: str) -> float:
    aa, bb = _normalise_title(a), _normalise_title(b)
    if not aa or not bb:
        return 0.0
    seq = SequenceMatcher(None, aa, bb).ratio()
    aset = {aa[i:i+2] for i in range(max(1, len(aa)-1))}
    bset = {bb[i:i+2] for i in range(max(1, len(bb)-1))}
    jac = len(aset & bset) / max(1, len(aset | bset))
    return max(seq, jac)


def deduplicate_news(news_list: list[dict[str, Any]], threshold: float = 0.62) -> list[dict[str, Any]]:
    unique_news: list[dict[str, Any]] = []
    url_seen: set[str] = set()
    for raw in news_list:
        item = dict(raw) if isinstance(raw, dict) else {"标题": str(raw)}
        title = item.get("标题", "").strip()
        if not title:
            continue
        url = (item.get("链接") or "").strip()
        canonical_url = canonicalize_url(url)
        if canonical_url and canonical_url in url_seen:
            continue

        duplicate = None
        fingerprint = _event_fingerprint(title)
        for existing in unique_news:
            old_fp = _event_fingerprint(existing.get("标题", ""))
            if (fingerprint and old_fp and fingerprint == old_fp) or (
                _title_similarity(title, existing.get("标题", "")) >= threshold
            ):
                duplicate = existing
                break

        if duplicate is not None:
            sources = duplicate.setdefault("其他来源", [])
            record = {
                "来源": item.get("来源", "未知来源"),
                "发布时间": item.get("发布时间", ""),
                "链接": url,
                "标题": title,
            }
            if record not in sources and (not url or not any(x.get("链接") == url for x in sources)):
                sources.append(record)
        else:
            item.setdefault("其他来源", [])
            unique_news.append(item)

        if canonical_url:
            url_seen.add(canonical_url)
    return unique_news


def main() -> int:
    global TODAY_DATE, TODAY
    if len(sys.argv) < 2 or sys.argv[1] not in {"build", "notify", "all"}:
        print("用法：python run_daily.py build | notify | all [--date YYYY-MM-DD]")
        return 2
    cmd = sys.argv[1]
    TODAY_DATE = parse_target_date(sys.argv[2:])
    TODAY = TODAY_DATE.strftime("%Y-%m-%d")

    try:
        if cmd == "build":
            build()
        elif cmd == "notify":
            notify()
        elif cmd == "all":
            build()
            notify()
        return 0
    except Exception as exc:
        log(f"[ERROR] {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
