# -*- coding: utf-8 -*-
"""
MarketAgent - Cambodia daily aviation & market report
Commands:
  python run_daily.py build   # collect news, analyze, create Excel/Word/HTML/JSON
  python run_daily.py notify  # send daily report via WeChat test account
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
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import requests

BASE_DIR = Path(__file__).resolve().parent
os.chdir(BASE_DIR)

REPORTS_DIR = BASE_DIR / "reports"
DOCS_DIR = BASE_DIR / "docs"
REPORTS_DIR.mkdir(exist_ok=True)
DOCS_DIR.mkdir(exist_ok=True)

KH_TZ = timezone(timedelta(hours=7))
NOW_KH = datetime.now(KH_TZ)
TODAY = NOW_KH.strftime("%Y-%m-%d")

GEMINI_KEY = os.getenv("GEMINI_API_KEY", "").strip()
WX_APPID = os.getenv("WX_APPID", "").strip()
WX_APPSECRET = os.getenv("WX_APPSECRET", "").strip()
WX_OPENID = os.getenv("WX_OPENID", "").strip()
WX_TEMPLATE_ID = os.getenv("WX_TEMPLATE_ID", "").strip()

GNEWS_BASE = "https://news.google.com/rss/search?q="

# 优先使用高可用稳定模型，并对 503 临时拥堵自动重试
GEMINI_MODELS = [
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-3-flash-preview",
    "gemini-4-hydrogen",
]

# 过滤图片附件、无关体育赛事、纯英文无关地区新闻等噪音
INVALID_TITLE_PATTERNS = [
    r"^[a-zA-Z0-9_\-\.\(\)\s]+$",
    r"^[\u4e00-\u9fff]{1,3}\d+\s*(\(\d+\))?$",
    r"^(图片|附件|未命名|测试|无标题|image|photo|attachment)",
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

# 新闻必须包含至少一个柬埔寨/中柬航线核心关联词，彻底杜绝美国高中篮球、欧洲旅游等无关噪音
RELEVANCE_KEYWORDS = [
    "cambodia", "phnom penh", "siem reap", "sihanoukville", "techo",
    "angkor", "ssca", "air cambodia", "cambodia airways", "sky angkor",
    "lanmei", "khmer", "pnh", "sai", "kos", "kti",
    "柬埔寨", "金边", "暹粒", "西港", "西哈努克", "德崇", "吴哥",
    "柬航", "柬国航", "天空吴哥", "澜湄", "中柬", "柬中", "柬华",
]


def log(message: str) -> None:
    print(message, flush=True)


def is_valid_and_relevant(title: str, source: str = "") -> bool:
    clean = title.strip()
    if len(clean) < 6:
        return False
    for pattern in INVALID_TITLE_PATTERNS:
        if re.match(pattern, clean, re.IGNORECASE):
            return False

    lower_text = f"{clean} {source}".lower()
    for noise in NOISE_KEYWORDS:
        if noise in lower_text:
            return False

    return any(kw in lower_text for kw in RELEVANCE_KEYWORDS)


def entry_datetime(entry: Any) -> datetime | None:
    """Return RSS publication time as timezone-aware datetime."""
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


def is_recent_news(entry: Any, max_hours: int = 24) -> bool:
    """Strictly keep news within the last 24 hours."""
    published = entry_datetime(entry)
    if published is None:
        return False
    age_hours = (NOW_KH - published).total_seconds() / 3600
    return -1 <= age_hours <= max_hours


def has_chinese(text: str) -> bool:
    return bool(re.search(r"[\u4e00-\u9fff]", text or ""))


def gemini_generate(prompt: str, timeout: int = 45) -> str:
    if not GEMINI_KEY:
        raise RuntimeError("环境变量 GEMINI_API_KEY 为空，请检查 GitHub Secrets 配置")

    last_err = ""
    for model in GEMINI_MODELS:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/"
            f"models/{model}:generateContent"
        )
        # 对每个模型最多尝试 2 次（应对 503 临时拥堵）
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
        "请把以下英文新闻标题准确翻译为简练中文，保留航空公司名称、机场代码（如PNH/SAI/KOS/KTI）、"
        "政府或协会简称（如SSCA/CATA/IATA）。严格按“序号: 中文标题”逐行返回，不要添加任何解释或多余符号：\n"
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
        {
            "category": "柬华中文媒体头条",
            "url": build_feed_url(
                '("柬华日报" OR "柬中时报" OR "柬中時報" OR "柬埔寨通" OR "高棉日报") '
                '(Cambodia OR 柬埔寨) when:1d',
                "zh-CN",
            ),
            "limit": 10,
        },
        {
            "category": "民航与机场动态",
            "url": build_feed_url(
                '("Cambodia" OR "Phnom Penh" OR "Siem Reap" OR "Sihanoukville" OR '
                '"Techo International Airport" OR "Siem Reap Angkor" OR "SSCA" OR '
                '柬埔寨 OR 金边 OR 暹粒 OR 西港 OR 德崇国际机场) '
                '(airport OR aviation OR flight OR airline OR route OR cargo OR '
                'passenger OR IATA OR 民航 OR 机场 OR 航线 OR 航班 OR 复航 OR 增班 OR 客运 OR 货运) when:1d'
            ),
            "limit": 12,
        },
        {
            "category": "航司、代理人与旅行社动态",
            "url": build_feed_url(
                '("Air Cambodia" OR "Cambodia Angkor Air" OR "Cambodia Airways" OR '
                '"Sky Angkor" OR "Lanmei Airlines" OR "China Eastern" OR "China Southern" '
                'OR "XiamenAir" OR "Spring Airlines" OR "CATA" OR "travel agent" OR '
                '"travel agency" OR "tour operator" OR "charter flight" OR '
                '柬埔寨航空 OR 柬埔寨国家航空 OR 东航 OR 南航 OR 厦航 OR 春秋航空 OR 旅行社 OR 包机) '
                '("Cambodia" OR "Phnom Penh" OR "Siem Reap" OR "Sihanoukville" OR 柬埔寨 OR 金边 OR 暹粒) when:1d'
            ),
            "limit": 12,
        },
        {
            "category": "国内涉柬旅游与中柬动态",
            "url": build_feed_url(
                '("柬埔寨" OR "金边" OR "暹粒" OR "吴哥窟") '
                '("旅行社" OR "旅游团" OR "老年游" OR "银发游" OR "组团" OR "出境游" OR '
                '"包机" OR "直飞" OR "免签" OR "落地签" OR "游客" OR "文旅" OR "航班") when:1d',
                "zh-CN",
            ),
            "limit": 10,
        },
        {
            "category": "经济环境与政策",
            "url": build_feed_url(
                '(Cambodia tourism OR Cambodia economy OR "Ministry of Tourism" '
                'OR "Ministry of Commerce" OR "Ministry of Economy and Finance" '
                'OR 柬埔寨旅游 OR 柬埔寨经济) '
                '(site:akp.gov.kh OR site:khmertimeskh.com OR '
                'site:phnompenhpost.com OR site:tourism.gov.kh OR '
                'site:freshnewsasia.com OR site:cc-times.com OR site:jianhuadaily.com) when:1d'
            ),
            "limit": 10,
        },
    ]


def collect_news() -> list[dict[str, str]]:
    import feedparser

    log(f"开始采集柬埔寨及区域市场动态（严格限定24小时内）：{TODAY}")
    headers = {"User-Agent": "Mozilla/5.0 MarketAgent/1.0"}
    collected: list[dict[str, str]] = []
    seen: set[str] = set()

    for cfg in get_feed_configs():
        try:
            response = requests.get(
                cfg["url"], headers=headers, timeout=(10, 25)
            )
            response.raise_for_status()
            feed = feedparser.parse(response.content)
            count = 0

            for entry in feed.entries:
                if not is_recent_news(entry, max_hours=24):
                    continue
                raw_title = str(getattr(entry, "title", "")).strip()
                if not raw_title:
                    continue
                clean_title = raw_title.rsplit(" - ", 1)[0].strip()

                source = getattr(entry, "source", None)
                source_name = getattr(source, "title", "") if source else ""

                if not is_valid_and_relevant(clean_title, source_name):
                    log(f"  [过滤无效或无关新闻] {clean_title}")
                    continue

                dedupe_key = re.sub(r"\W+", "", clean_title.lower())
                if not dedupe_key or dedupe_key in seen:
                    continue
                seen.add(dedupe_key)

                published = entry_datetime(entry)
                link = str(getattr(entry, "link", "")).strip()
                collected.append(
                    {
                        "分类": cfg["category"],
                        "标题": clean_title,
                        "来源": source_name or "Google News",
                        "发布时间": published.strftime("%Y-%m-%d %H:%M") if published else "",
                        "链接": link,
                    }
                )
                count += 1
                if count >= cfg["limit"]:
                    break

            log(f"  {cfg['category']}：采集 {count} 条")
        except Exception as exc:
            log(f"[警告] {cfg['category']}采集失败：{exc}")

    log(f"采集完成，共获得 {len(collected)} 条24小时内高相关去重新闻。")
    return collected


def make_analysis(items: list[dict[str, str]]) -> str:
    if not items:
        return "截至本次采集，过去24小时内暂未检索到新增市场动态。"
    if not GEMINI_KEY:
        return "未配置 GEMINI_API_KEY，以下为新闻原始列表，暂无AI综述。"

    news_text = "\n".join(
        f"{i}. [{n['分类']}] {n['标题']}；来源：{n['来源']}；"
        f"发布时间：{n['发布时间']}；链接：{n['链接']}"
        for i, n in enumerate(items, 1)
    )
    prompt = f"""
你是中国航空公司驻柬埔寨市场分析人员。请根据以下过去24小时内的新闻，撰写《柬埔寨航空与市场动态日报》。
报告日期：{TODAY}（柬埔寨时间）。
要求：
1. 只依据所给新闻，不得编造事实、数据、航班或政策。
2. 中文输出，约400—700字。
3. 分为“柬埔寨宏观经济与政策”“柬埔寨民航与机场”“航司、代理人与国内赴柬旅游动态”“对金边航线市场的影响”四部分。
4. 对新闻事实与分析判断明确区分；信息不足时注明“需进一步核实”。
5. 重点关注金边（PNH/KTI）、暹粒（SAI）、西哈努克港（KOS）机场，以及中柬航线、组团游（含老年游/包机）、客货运及渠道代理动态。
新闻列表：
{news_text}
"""
    try:
        result = gemini_generate(prompt, timeout=60)
        return result or "AI未生成综述，请查看新闻列表。"
    except Exception as exc:
        safe_err = re.sub(r"(key=)[^&\s\"']+", r"\1***", str(exc))
        if GEMINI_KEY:
            safe_err = safe_err.replace(GEMINI_KEY, "***")
        log(f"[警告] Gemini分析失败：{safe_err}")
        return f"AI综述暂不可用（原因：{safe_err[:140]}），以下为今日采集的分类新闻动态列表。"


def save_reports(items: list[dict[str, str]], analysis: str) -> None:
    import pandas as pd
    from docx import Document

    categories = [
        "柬华中文媒体头条",
        "民航与机场动态",
        "航司、代理人与旅行社动态",
        "国内涉柬旅游与中柬动态",
        "经济环境与政策",
    ]

    json_path = REPORTS_DIR / f"daily_{TODAY}.json"
    latest_path = REPORTS_DIR / "latest.json"
    payload = {
        "date": TODAY,
        "generated_at": NOW_KH.isoformat(),
        "timezone": "Asia/Phnom_Penh",
        "count": len(items),
        "analysis": analysis,
        "news": items,
    }
    serialized = json.dumps(payload, ensure_ascii=False, indent=2)
    json_path.write_text(serialized, encoding="utf-8")
    latest_path.write_text(serialized, encoding="utf-8")

    if items:
        xlsx_path = REPORTS_DIR / f"柬埔寨每日动态_{TODAY}.xlsx"
        pd.DataFrame(items).to_excel(xlsx_path, index=False)

    doc = Document()
    doc.add_heading(f"柬埔寨航空与市场动态日报（{TODAY}）", 0)
    doc.add_paragraph(f"生成时间：{NOW_KH.strftime('%Y-%m-%d %H:%M')}（柬埔寨时间）")
    doc.add_heading("一、市场动态综述", level=1)
    doc.add_paragraph(analysis)
    for category in categories:
        category_items = [n for n in items if n["分类"] == category]
        if category_items:
            doc.add_heading(category, level=1)
            for news in category_items:
                p = doc.add_paragraph()
                p.add_run(news["标题"]).bold = True
                p.add_run(f"（{news['来源']}，{news['发布时间']}）")
                if news["链接"]:
                    p.add_run(f"\n{news['链接']}")
    docx_path = REPORTS_DIR / f"柬埔寨每日动态_{TODAY}.docx"
    doc.save(docx_path)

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
            html_items.append(
                f"<li>{title_html}<small>　{source}　{pub}</small></li>"
            )
        html_items.append("</ul>")

    analysis_html = html.escape(analysis).replace("\n", "<br>")
    page = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>柬埔寨每日动态</title>
<style>
body{{font-family:Arial,'Microsoft YaHei',sans-serif;max-width:900px;margin:24px auto;padding:0 16px;color:#243044;line-height:1.7}}
h1{{color:#174a7e}} h2{{border-left:4px solid #2878b8;padding-left:10px;margin-top:28px}}
.summary{{background:#f0f6fc;padding:16px;border-radius:8px;margin:18px 0}}
li{{margin:12px 0}} small{{display:block;color:#687789}} a{{color:#145da0;text-decoration:none}}
footer{{margin-top:36px;color:#888;font-size:12px}}
</style>
</head>
<body>
<h1>柬埔寨每日动态</h1>
<p>报告日期：{TODAY}｜更新时间：{NOW_KH.strftime('%H:%M')}（柬埔寨时间）｜24小时内新闻数量：{len(items)}</p>
<div class="summary"><strong>今日核心动态综述</strong><br>{analysis_html}</div>
{''.join(html_items) if html_items else '<p>过去24小时内暂未监测到新增新闻。</p>'}
<footer>本页面由 MarketAgent 自动生成。新闻内容以原始来源为准，分析仅供内部市场研判参考。</footer>
</body>
</html>"""
    (DOCS_DIR / "index.html").write_text(page, encoding="utf-8")
    log("Excel、Word、JSON及网页报告已生成。")


def build() -> None:
    news = collect_news()
    news = translate_titles_to_zh(news)
    analysis = make_analysis(news)
    save_reports(news, analysis)
    log("BUILD_SUCCESS")


def notify() -> None:
    if not all([WX_APPID, WX_APPSECRET, WX_OPENID, WX_TEMPLATE_ID]):
        raise RuntimeError(
            "缺少微信测试号配置参数，请检查 GitHub Secrets 中的"
            " WX_APPID/WX_APPSECRET/WX_OPENID/WX_TEMPLATE_ID。"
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
        msg_text = "过去24小时暂未监测到新的柬埔寨民航与政经动态，点击可查看页面详情"
    else:
        msg_text = f"今日已更新{count}条柬埔寨24小时内最新动态，点击本卡片查看完整内容"

    wx_base = "".join(
        chr(c)
        for c in [
            104, 116, 116, 112, 115, 58, 47, 47, 97, 112, 105, 46,
            119, 101, 105, 120, 105, 110, 46, 113, 113, 46, 99, 111, 109,
        ]
    )
    site_url = (
        "".join(
            chr(c)
            for c in [
                104, 116, 116, 112, 115, 58, 47, 47, 119, 117, 102, 117,
                106, 105, 97, 110, 57, 50, 46, 103, 105, 116, 104, 117,
                98, 46, 105, 111,
            ]
        )
        + "/MarketAgent/"
    )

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

    target_url = f"{site_url}?v={int(NOW_KH.timestamp())}"
    payload = {
        "touser": WX_OPENID,
        "template_id": WX_TEMPLATE_ID,
        "url": target_url,
        "data": {
            "date": {"value": report_date},
            "content": {"value": msg_text},
        },
    }
    push_res = requests.post(
        f"{wx_base}/cgi-bin/message/template/send",
        params={"access_token": access_token},
        json=payload,
        timeout=20,
    ).json()
    if push_res.get("errcode") != 0:
        raise RuntimeError(f"微信测试号推送失败：{push_res}")
    log(f"微信测试号推送成功：日期={report_date}，新闻={count}条。")


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in {"build", "notify"}:
        print("用法：python run_daily.py build 或 python run_daily.py notify")
        return 2
    try:
        if sys.argv[1] == "build":
            build()
        else:
            notify()
        return 0
    except Exception as exc:
        log(f"[ERROR] {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
