# -*- coding: utf-8 -*-
"""
MarketAgent - Cambodia daily aviation & market report
Commands:
  python run_daily.py build   # collect news, analyze, create HTML/JSON
  python run_daily.py notify  # send daily report via WeChat test account
  python run_daily.py all     # build and immediately notify
"""

from __future__ import annotations

import html
import json
import os
import re
import sys
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import requests

BASE_DIR = Path(__file__).resolve().parent
os.chdir(BASE_DIR)

REPORTS_DIR = BASE_DIR / "reports"
DOCS_DIR = BASE_DIR / "docs"
ARCHIVE_DIR = DOCS_DIR / "archive"
REPORTS_DIR.mkdir(exist_ok=True)
DOCS_DIR.mkdir(exist_ok=True)
ARCHIVE_DIR.mkdir(exist_ok=True)

KH_TZ = timezone(timedelta(hours=7))
NOW_KH = datetime.now(KH_TZ)
TODAY = NOW_KH.strftime("%Y-%m-%d")

GEMINI_KEY = os.getenv("GEMINI_API_KEY", "").strip()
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

INVALID_TITLE_PATTERNS = [
    r"^[a-zA-Z0-9_\-\.\(\)\s]+$",
    r"^[\u4e00-\u9fff]{1,3}\d+\s*(\(\d+\))?$",
    r"^(图片|附件|未命名|测试|无标题|image|photo|attachment)",
    r"^暹粒吴哥机场$",
    r"^金边国际机场$",
    r"^德崇国际机场$",
]

# 屏蔽民航资源网/百科等静态资料页（如机场介绍页而非新闻稿）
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
    "柬埔寨", "金边", "暹粒", "西港", "西哈努克", "德崇", "吴哥",
    "柬航", "柬国航", "天空吴哥", "澜湄", "中柬", "柬中", "柬华", "高棉",
    "中柬航线", "柬中航线",
]

# 民航行业动态核心词（包含机场吞吐量、客流、出入境、代理风险、航司等）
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

# 经济贸易旅游补充词（如美国对柬政策、双边经贸、游客数据等）
ECON_TOURISM_KEYWORDS = [
    "economy", "trade", "investment", "tariff", "sanction", "policy", "us ",
    "united states", "tourism", "tourist", "arrivals", "visitors", "immigration",
    "ministry of tourism", "ministry of commerce",
    "经贸", "贸易", "投资", "关税", "制裁", "美国", "对柬", "政策", "旅游",
    "游客", "国际游客", "入境人数", "接待游客", "出入境", "旅游部", "文旅",
]


def log(message: str) -> None:
    print(message, flush=True)


def canonicalize_url(url: str) -> str:
    """标准化新闻链接，去除追踪参数以便历史跨日比对"""
    clean = (url or "").strip()
    if not clean:
        return ""
    return re.sub(r"([?&])(utm_[^=&]+|ocid|ved|usg|hl|gl|ceid)=[^&]*", "", clean).rstrip("?&")


def load_historical_news(lookback_days: int = 14) -> list[dict[str, str]]:
    """
    读取历史日报JSON（排除今日同一天多次调试生成的文件），
    用于过滤往期已经推送/抓取过的重复新闻。
    """
    history_items: list[dict[str, str]] = []
    cutoff_date = (NOW_KH - timedelta(days=lookback_days)).strftime("%Y-%m-%d")

    for json_file in sorted(REPORTS_DIR.glob("daily_*.json"), reverse=True):
        name = json_file.name
        # 跳过今天生成的日报文件，避免同一天重跑 build 时把当天新闻误判为历史新闻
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
    """检查当前新闻（含原始英文标题或翻译后中文标题）是否已在历史日报中出现过"""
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
    items: list[dict[str, str]],
    history_items: list[dict[str, str]],
    threshold: float = 0.62,
) -> list[dict[str, str]]:
    """过滤掉历史日报中已经出现过的新闻条目"""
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

    filtered: list[dict[str, str]] = []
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


def classify_news(title: str, default_category: str) -> str:
    """根据标题内容自动纠正归类；竞争监测专栏保留独立分类。"""
    lower = title.lower()
    if default_category == "竞争对手监测":
        return default_category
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

    if category == "民航行业动态":
        if not any(kw in lower_text for kw in INDUSTRY_REQUIRED_KEYWORDS):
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


def is_recent_news(entry: Any, max_hours: int = 48) -> bool:
    published = entry_datetime(entry)
    if published is None:
        return False
    age_hours = (NOW_KH - published).total_seconds() / 3600
    return -1 <= age_hours <= max_hours


def has_chinese(text: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", text or ""))


def clean_markdown_symbols(text: str) -> str:
    """保留AI正文中的Markdown加粗与分条格式，仅清理多余标题符号及每条建议前的冗余前缀。"""
    lines = []
    for line in (text or "").splitlines():
        line = re.sub(r"^#{1,6}\s*", "", line).rstrip()
        line = re.sub(r"^(\s*\d+[\.、]\s*)(?:\*\*)?建议[：:]\s*(?:\*\*)?", r"\1", line)
        lines.append(line)
    return "\n".join(lines).strip()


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


def translate_titles_to_zh(items: list[dict[str, str]]) -> list[dict[str, str]]:
    indexes = [i for i, item in enumerate(items) if not has_chinese(item["标题"])]
    if not indexes:
        return items
    if not GEMINI_KEY:
        log("[警告] 未配置 GEMINI_API_KEY，跳过英文标题翻译。")
        return items

    lines = "\n".join(f"{i}: {items[i]['标题']}" for i in indexes)
    prompt = (
        "请把以下英文新闻标题准确翻译为简练中文，保留航空公司名称、机型代码（如C909）、"
        "机场代码（如PNH/SAI/KOS/KTI）、政府或协会简称（如SSCA/CATA/IATA）。"
        "严格按“序号: 中文标题”逐行返回，不要添加任何解释或多余符号：\n"
        + lines
    )
    try:
        reply = gemini_generate(prompt)
        translated_count = 0
        for line in reply.splitlines():
            match = re.match(r"^\s*(\d+)\s*[:：]\s*(.+?)\s*$", line)
            if match:
                idx = int(match.group(1))
                if 0 <= idx < len(items):
                    items[idx]["标题"] = match.group(2)
                    translated_count += 1
        log(f"英文新闻标题翻译处理完成，成功翻译 {translated_count}/{len(indexes)} 条。")
    except Exception as exc:
        log(f"[警告] 标题翻译失败，保留原文：{exc}")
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
            "url": build_feed_url(
                '(site:cc-times.com OR site:jianhuadaily.com OR site:tnaot.cn OR site:58cam.com OR site:cambodiabusinesswatch.com) '
                '(柬埔寨 OR 金边 OR 暹粒 OR 西港 OR 西哈努克港 OR 西哈努克市 OR 吴哥窟 OR 马德望 OR 七星海 OR 太子集团 OR 电诈) when:3d',
                "zh-CN",
            ),
            "limit": 8,
        },

        # ================= 2. 经济贸易旅游（海外主流 + 国内央媒 + 游客统计 + 美国对柬政策） =================
        {
            "category": "经济贸易旅游",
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
            "url": build_feed_url(
                '(site:news.cn OR site:chinanews.com.cn OR site:people.com.cn OR '
                'site:thepaper.cn OR site:jiemian.com OR site:yicai.com) '
                '("柬埔寨" OR "金边" OR "暹粒" OR "西港" OR "西哈努克" OR "吴哥" OR "中柬") when:3d',
                "zh-CN",
            ),
            "limit": 10,
        },

        # ================= 3. 民航行业动态（吞吐量统计 + 德崇机场 + 航司 + IATA代理风险 + 包机） =================
        {
            "category": "民航行业动态",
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
            "url": build_feed_url(
                '("柬埔寨" OR "金边" OR "暹粒" OR "吴哥" OR "西港") '
                '("IATA" OR "CATA" OR "代理人" OR "票务" OR "旅行社" OR "包机" OR '
                '"老年游" OR "银发游" OR "首发团" OR "出境游" OR "违约") when:3d',
                "zh-CN",
            ),
            "limit": 10,
        },

        # ================= 4. 竞争对手监测 =================
        {
            "category": "竞争对手监测",
            "url": build_feed_url(
                '("Cambodia" OR "Phnom Penh" OR "Techo" OR "KTI" OR "PNH" OR 柬埔寨 OR 金边 OR 德崇) '
                '("Air Cambodia" OR "Cambodia Airways" OR "柬埔寨航空" OR "柬国航" OR '
                '"China Eastern" OR "东航" OR "China Southern" OR "南航" OR '
                '"Shenzhen Airlines" OR "深航" OR "Vietnam Airlines" OR "越南航空" OR '
                '"Thai Airways" OR "泰国航空" OR AirAsia OR "亚洲航空" OR '
                '"Korean Air" OR "大韩航空" OR Asiana OR "韩亚航空") '
                '(route OR flight OR frequency OR schedule OR fare OR ticket OR price OR capacity OR '
                '航线 OR 航班 OR 班次 OR 时刻 OR 票价 OR 运力 OR 增班 OR 复航) when:7d',
                "en-US",
            ),
            "limit": 25,
        },
        {
            "category": "竞争对手监测",
            "url": build_feed_url(
                '("金边" OR "柬埔寨" OR "德崇" OR "KTI" OR "PNH") '
                '("北京" OR "深圳" OR "广州" OR "昆明" OR "海口" OR "上海" OR "成都" OR '
                '"新加坡" OR "曼谷" OR "河内" OR "胡志明" OR "首尔" OR "釜山") '
                '("航班" OR "航线" OR "机票" OR "票价" OR "增班" OR "减班" OR "旅行社" OR '
                '"代理人" OR "包机" OR "团队") when:7d',
                "zh-CN",
            ),
            "limit": 20,
        },
        {
            "category": "竞争对手监测",
            "url": build_feed_url(
                '("Cambodia" OR "Phnom Penh" OR "Siem Reap" OR "KTI" OR "PNH" OR 柬埔寨 OR 金边) '
                '("travel agency" OR "tour operator" OR "IATA agent" OR "ticket agent" OR '
                '旅行社 OR 代理人 OR 票务 OR 包机 OR 团队游 OR 组团) '
                '(airline OR flight OR fare OR ticket OR route OR 航司 OR 航班 OR 票价) when:7d',
                "en-US",
            ),
            "limit": 15,
        },

        # ================= 5. 宏观经济与政策专项监测 =================
        {
            "category": "经济贸易旅游",
            "url": build_feed_url(
                '("Cambodia" OR "柬埔寨") '
                '(GDP OR economy OR trade OR export OR import OR investment OR FDI OR tariff OR '
                'exchange rate OR riel OR employment OR wage OR tourism policy OR visa OR '
                '经济增长 OR 贸易 OR 出口 OR 投资 OR 关税 OR 汇率 OR 就业 OR 工资 OR 旅游政策 OR 免签) '
                'when:7d',
                "en-US",
            ),
            "limit": 18,
        },
    ]


def collect_news(history_items: list[dict[str, str]] | None = None) -> list[dict[str, str]]:
    import feedparser

    log(f"开始采集柬埔寨及区域市场动态（覆盖48小时内防漏筛，自动过滤往期已报道）：{TODAY}")
    headers = {"User-Agent": "Mozilla/5.0 MarketAgent/1.0"}
    collected: list[dict[str, str]] = []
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
        try:
            response = requests.get(
                cfg["url"], headers=headers, timeout=(10, 25)
            )
            response.raise_for_status()
            feed = feedparser.parse(response.content)
            count = 0

            for entry in feed.entries:
                if not is_recent_news(entry, max_hours=48):
                    continue
                raw_title = str(getattr(entry, "title", "")).strip()
                if not raw_title:
                    continue
                clean_title = raw_title.rsplit(" - ", 1)[0].strip()
                if len(clean_title) > 120:
                    continue
                source = getattr(entry, "source", None)
                source_name = getattr(source, "title", "") if source else ""
                link = str(getattr(entry, "link", "")).strip()

                final_category = classify_news(clean_title, cfg["category"])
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
                collected.append(
                    {
                        "分类": final_category,
                        "标题": clean_title,
                        "来源": source_name or "Google News",
                        "发布时间": published.strftime("%Y-%m-%d %H:%M") if published else "",
                        "链接": link,
                    }
                )
                count += 1
                if count >= cfg["limit"]:
                    break

            log(f"  {cfg['category']}：本批次采集 {count} 条")
        except Exception as exc:
            log(f"[警告] {cfg['category']}采集失败：{exc}")

    collected.sort(key=lambda x: x["发布时间"], reverse=True)
    before = len(collected)
    collected = deduplicate_news(collected)
    log(
        f"采集完成：跳过往期已抓 {skipped_history} 条，当日原始候选 {before} 条，事件去重后 {len(collected)} 条。"
    )
    return collected


def make_analysis(items: list[dict[str, str]]) -> str:
    if not items:
        return "截至本次采集，暂无符合条件的新增市场动态。"
    if not GEMINI_KEY:
        return "未配置 GEMINI_API_KEY，暂无AI综述；请查看新闻列表。"

    items = deduplicate_news(items, threshold=0.55)
    news_text = "\n".join(
        f"{i}. [{n['分类']}] {n['标题']}；来源：{n['来源']}；发布时间：{n['发布时间']}；链接：{n['链接']}"
        for i, n in enumerate(items, 1)
    )

    prompt = f"""
你是中国国际航空驻金边营业部的市场分析人员。请为金边营业部撰写内部市场日报AI综述。
报告日期：{TODAY}（柬埔寨时间）。

【输出硬性要求】
1. 只输出以下五个部分，不要添加“中国国际航空驻金边营业部市场日报”、报告日期、导语或重复标题；网页会自动显示报告标题和日期；不要输出任何票价监测内容。
2. 全文控制在1000个汉字以内，优先短句、分条展示；每条先写结论，关键航司、航线、风险和动作使用**加粗**。
3. 不写空话、套话、“公开信息无法核实……”等无业务价值的缺口罗列；没有有效信息的维度直接略写或写“本日无明确新增”。
4. 严格区分新闻事实、数据事实和判断；不得编造航班、班次、票价、客座率、份额或客户信息。
5. 航司与航线表达规范：统一写**国航金边—北京航线**、**深航金边—深圳航线**（或国航北京航线、深航深圳航线），严禁写成“CA KTI—PEK”、“ZH KTI—SZX”等三字码拼接形式；不得把深圳航线写成国航航线。
6. **海口—金边航线由海南航空执飞**，按已明确的航司信息分析，不得写成“航司名称未披露”或猜测为南航。德崇国际机场直接写**德崇国际机场**或**德崇机场**，不要频繁使用三字码KTI代替机场名称（严禁写TIA）。
7. 行动建议必须由本日新闻触发，不得擅自设置“立即执行/本周推进/持续监测”等时间命令，不得给用户下指令。第五部分每条直接按“1. 2. 3. 4.”正常编号书写具体、可选择的业务动作，严禁在每条开头写“建议：”二字。
8. 严格区分“新闻发布日期”与“事件实际发生日期”。若新闻属于会议、出访、赛事等活动结束后的回顾通稿（例如代表团已于前几日结束访问或活动已闭幕），严禁提出“锁定本次代表团回程机票”等已过期的行动建议，应转为针对后续潜在商务往来或常态化合作的跟进建议。

**一、柬埔寨宏观经济与政策**
最多2—3条，提炼GDP、贸易、投资、汇率、关税、就业、旅游政策中与客运/货运直接相关的变化。

**二、柬埔寨民航与机场**
最多2—3条，关注德崇国际机场及柬埔寨其他机场、航线开通/增班、机场客流和监管变化。

**三、航司、代理人与渠道竞争**
按实际新闻识别柬埔寨航空/柬国航、东航、南航、深航、越航、泰航、亚洲航空及韩国航司。重点比较国航金边—北京航线、深航金边—深圳航线、中国主要城市直飞，以及经首尔/新加坡/曼谷等中转的替代产品。海口—金边航线按海南航空分析。没有证据的航司不写“排班稳定”等推断。

**四、对国航及深航经营影响**
分条写：
- **客运**：客源流向、商务/旅游/探亲结构变化。
- **收益**：新增运力或市场动态带来的收益与价格压力。
- **竞争**：分别说明对**国航金边—北京航线**和**深航金边—深圳航线**的影响；必要时分析其他中国直飞及日韩/东南亚中转替代。
- **货运**：只写有新闻依据的货源、出口及政策影响。
- **机会与风险**：各提炼最重要的一点，不要重复前文。

**五、国航/深航行动建议**
根据上述事实提出2—4条具体建议，使用“1. 2. 3. 4.”正常编号，不要在每条前面加“建议：”。明确对象/航线/渠道/产品及可核查或调整的事项，分别考虑国航北京线、深航深圳线、代理人/OTA渠道、重点企业/旅行社和货运代理；没有事实支撑的建议不写。

【新闻】
{news_text}
"""
    try:
        result = gemini_generate(prompt, timeout=75)
        return clean_markdown_symbols(result) if result else "AI未生成综述，请查看新闻列表。"
    except Exception as exc:
        safe_err = re.sub(r"(key=)[^&\s\"']+", r"\1***", str(exc))
        if GEMINI_KEY:
            safe_err = safe_err.replace(GEMINI_KEY, "***")
        log(f"[警告] Gemini分析失败：{safe_err}")
        return "AI综述暂不可用，请查看新闻列表。"


def format_analysis_html(analysis: str) -> str:
    """将 **一、...** 转换为 HTML 加粗标签，其余安全转义"""
    escaped = html.escape(analysis)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)
    return escaped.replace("\n", "<br>")


def render_report_html(
    date_str: str,
    update_time_str: str,
    count: int,
    analysis: str,
    items: list[dict[str, str]],
    archive_links_html: str = "",
    is_archive_page: bool = False,
) -> str:
    categories = [
        "中文媒体头条",
        "经济贸易旅游",
        "民航行业动态",
        "竞争对手监测",
    ]

    html_items = []
    for category in categories:
        category_items = [n for n in items if n["分类"] == category]
        if not category_items:
            continue
        html_items.append(f"<h2>{html.escape(category)}</h2><ul>")
        for news in category_items:
            title = html.escape(news["标题"])
            source = html.escape(news["来源"])
            link = html.escape(news["链接"], quote=True)
            pub = html.escape(news["发布时间"])
            if link:
                title_html = f'<a href="{link}" target="_blank" rel="noopener">{title}</a>'
            else:
                title_html = title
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

    analysis_html = format_analysis_html(analysis)
    back_link = (
        '<p><a href="../index.html">← 返回最新一期日报</a></p>'
        if is_archive_page
        else ""
    )

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>柬埔寨每日动态（{date_str}）</title>
<style>
body{{font-family:Arial,'Microsoft YaHei',sans-serif;max-width:900px;margin:24px auto;padding:0 16px;color:#243044;line-height:1.75}}
h1{{color:#174a7e}} h2{{border-left:4px solid #2878b8;padding-left:10px;margin-top:28px}}
.summary{{background:#f0f6fc;padding:18px;border-radius:8px;margin:18px 0}}
.archive{{background:#f8f9fa;padding:14px 18px;border-radius:8px;margin-top:32px;border:1px solid #e2e8f0}}
.archive a{{margin-right:14px;display:inline-block;margin-bottom:6px}}
li{{margin:12px 0}} small{{display:block;color:#687789}} a{{color:#145da0;text-decoration:none}}
footer{{margin-top:36px;color:#888;font-size:12px}}
</style>
</head>
<body>
{back_link}
<h1>柬埔寨每日动态</h1>
<p>报告日期：{date_str}｜更新时间：{update_time_str}（柬埔寨时间）｜新闻数量：{count}</p>
<div class="summary"><strong>今日核心动态综述</strong><br><br>{analysis_html}</div>
{''.join(html_items) if html_items else '<p>暂未监测到符合条件的新增新闻。</p>'}
{archive_links_html}
<footer>
    <div>报告日期：{date_str}｜生成时间：{update_time_str}（柬埔寨时间）</div>
    <div style="margin-top: 4px;">
        <span id="busuanzi_container_page_pv">本文阅读量：<span id="busuanzi_value_page_pv">-</span> 次</span>
        ｜
        <span id="busuanzi_container_site_uv">总访客数：<span id="busuanzi_value_site_uv">-</span> 人</span>
    </div>
    <div style="margin-top: 4px;">本页面由 MarketAgent 自动生成。新闻内容以原始来源为准，分析仅供内部市场研判参考。</div>
</footer>
<script defer src="https://events.vercount.one/js"></script>
</body>
</html>"""


def save_reports(items: list[dict[str, str]], analysis: str) -> None:
    run_stamp = NOW_KH.strftime("%Y-%m-%d_%H%M")
    daily_json_path = REPORTS_DIR / f"daily_{TODAY}.json"
    archive_json_path = REPORTS_DIR / f"daily_{run_stamp}.json"
    latest_path = REPORTS_DIR / "latest.json"

    payload = {
        "date": TODAY,
        "generated_at": NOW_KH.isoformat(),
        "timezone": "Asia/Phnom_Penh",
        "count": len(items),
        "analysis": analysis,
        "monitoring_scope": [
            "柬埔寨航空/柬国航", "东航", "南航", "深航", "越航", "泰航",
            "亚洲航空", "韩国航司", "代理人及旅行社",
            "国航金边—北京航线；深航金边—深圳航线",
            "海南航空：海口—金边航线；竞品南航/东航/厦航及其他中国/日韩/东南亚航司",
            "金边至中国主要城市直飞",
            "韩国/新加坡/泰国/越南中转",
            "GDP、贸易、投资、汇率、关税、就业、旅游政策"
        ],
        "news": items,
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
        is_archive_page=True,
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
        archive_links_html=archive_links,
        is_archive_page=False,
    )
    (DOCS_DIR / "index.html").write_text(index_page, encoding="utf-8")
    log("JSON及历史归档网页报告已全部生成。")


def build() -> None:
    history_items = load_historical_news(lookback_days=14)
    log(f"已加载近14天历史新闻记录共 {len(history_items)} 条用于跨日去重。")
    news = collect_news(history_items=history_items)
    news = translate_titles_to_zh(news)
    news = deduplicate_news(news)
    # 英文标题翻译为中文后再次与历史中文标题交叉比对，拦截跨语言重复报道
    news = filter_historical_duplicates(news, history_items)
    analysis = make_analysis(news)
    save_reports(news, analysis)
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
    if count == 0:
        msg_text = "今日暂未监测到新的柬埔寨民航与政经动态，点击可查看页面详情"
    else:
        msg_text = f"今日已更新{count}条柬埔寨最新市场动态，点击本卡片查看完整内容"

    wx_base = "".join(
        chr(c)
        for c in [
            104, 116, 116, 112, 115, 58, 47, 47, 97, 112, 105, 46,
            119, 101, 105, 120, 105, 110, 46, 113, 113, 46, 99, 111, 109,
        ]
    )
    site_base = "".join(
        chr(c)
        for c in [
            104, 116, 116, 112, 115, 58, 47, 47, 119, 117, 102, 117,
            106, 105, 97, 110, 57, 50, 46, 103, 105, 116, 104, 117,
            98, 46, 105, 111,
        ]
    )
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
    """针对跨语言、不同措辞但属于同一事件的标题建立事件指纹。"""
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


def deduplicate_news(news_list, threshold=0.62):
    """
    按URL、标准化标题、标题相似度及事件指纹去重。
    同一事件保留一条主新闻，并在“其他来源”中保留重复报道来源。
    """
    unique_news = []
    url_seen = set()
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
    if len(sys.argv) != 2 or sys.argv[1] not in {"build", "notify", "all"}:
        print("用法：python run_daily.py build | notify | all")
        return 2
    try:
        cmd = sys.argv[1]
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
