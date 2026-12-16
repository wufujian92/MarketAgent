# -*- coding: utf-8 -*-
"""
run_reg_monitor.py - V2.0
Main entry point for Cambodia Aviation Regulatory Intelligence Monitor (Weekly Latest Edition)
"""

import os
import json
from datetime import datetime, timedelta
import requests

from reg_monitor.fetcher import RegulatoryFetcher
from reg_monitor.analyzer import RegulatoryAnalyzer, deduplicate_items
from reg_monitor.reporter import (
    compute_report_stats,
    generate_html_report,
    generate_word_report,
    generate_excel_ledger,
)

SOURCES = [
    {"id": "SSCA", "name": "柬埔寨民航国务秘书处 (SSCA)", "url": "https://www.civilaviation.gov.kh/", "allow_insecure_ssl": True},
    {"id": "GDT", "name": "柬埔寨国家税务总局 (GDT)", "url": "https://www.tax.gov.kh/en", "allow_insecure_ssl": False},
    {"id": "GDCE", "name": "柬埔寨海关总署 (GDCE)", "url": "https://www.customs.gov.kh/", "allow_insecure_ssl": False},
    {"id": "MEF", "name": "柬埔寨财经部 (MEF)", "url": "https://mef.gov.kh/", "allow_insecure_ssl": False},
    {"id": "MLVT", "name": "柬埔寨劳工与职业培训部 (MLVT)", "url": "https://www.mlvt.gov.kh/", "allow_insecure_ssl": False},
    {"id": "MoC", "name": "柬埔寨商业部 (MoC)", "url": "https://www.moc.gov.kh/", "allow_insecure_ssl": False},
    {"id": "NBC", "name": "柬埔寨国家银行 (NBC)", "url": "https://www.nbc.gov.kh/", "allow_insecure_ssl": False},
    {"id": "CDC", "name": "柬埔寨发展理事会 (CDC)", "url": "https://cdc.gov.kh/", "allow_insecure_ssl": False},
]

HISTORY_FILE = "reg_reports/history_keys.json"


def load_history_keys() -> set:
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                return set(json.load(f))
        except Exception:
            return set()
    return set()


def save_history_keys(keys: set):
    os.makedirs(os.path.dirname(HISTORY_FILE), exist_ok=True)
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(list(keys))[-2000:], f, ensure_ascii=False, indent=2)


def send_wechat_alert(period_str: str, stats: dict, items: list):
    appid = os.environ.get("WX_APPID", "").strip()
    secret = os.environ.get("WX_APPSECRET", "").strip()
    openid = os.environ.get("WX_OPENID", "").strip()
    template_id = os.environ.get("WX_TEMPLATE_ID", "").strip()
    report_url = os.environ.get("REG_REPORT_URL", "https://wufujian92.github.io/MarketAgent/reg_reports/latest.html").strip()

    if not all([appid, secret, openid, template_id]):
        print("[WeChat] Missing WeChat credentials, skipping push.", flush=True)
        return

    try:
        token_resp = requests.get(
            f"https://api.weixin.qq.com/cgi-bin/token?grant_type=client_credential&appid={appid}&secret={secret}",
            timeout=10,
        ).json()
        access_token = token_resp.get("access_token")
        if not access_token:
            print(f"[WeChat] Token failed: {token_resp}", flush=True)
            return

        top_title = items[0]["cn_title"][:35] if items else "本周暂未发现新增强制性法规"
        payload = {
            "touser": openid,
            "template_id": template_id,
            "url": report_url,
            "data": {
                "first": {"value": f"柬埔寨航空合规周报 ({period_str})"},
                "keyword1": {"value": f"有效法规{stats['formal_regulations_count']}条 | P0预警{stats['p0_count']}条 | P1关注{stats['p1_count']}条"},
                "keyword2": {"value": top_title},
                "remark": {"value": "点击查看完整中文合规研判报告（已过滤导航页与重复通知）"},
            },
        }
        res = requests.post(
            f"https://api.weixin.qq.com/cgi-bin/message/template/send?access_token={access_token}",
            json=payload,
            timeout=10,
        ).json()
        print(f"[WeChat] Push result: {res}", flush=True)
    except Exception as e:
        print(f"[WeChat] Push error: {e}", flush=True)


def main():
    today = datetime.now()
    week_start = today - timedelta(days=7)
    period_str = f"{week_start.strftime('%Y-%m-%d')} 至 {today.strftime('%Y-%m-%d')}"
    date_tag = today.strftime("%Y%m%d")

    print(f"=== 启动柬埔寨航空合规监测 V2.0 | 监测周期: {period_str} ===", flush=True)

    fetcher = RegulatoryFetcher(lookback_days=7, max_items_per_source=8)
    analyzer = RegulatoryAnalyzer()
    history_keys = load_history_keys()

    source_logs = []
    raw_items = []
    total_scanned = 0

    for src in SOURCES:
        res = fetcher.fetch_source(src)
        source_logs.append(res)
        total_scanned += res.get("raw_links_scanned", 0)
        raw_items.extend(res.get("items", []))

    unique_items, dup_count = deduplicate_items(raw_items, existing_keys=history_keys)
    print(f"[Pipeline] 原始候选: {len(raw_items)} | 去重剔除: {dup_count} | 待AI研判: {len(unique_items)}", flush=True)

    analyzed_items = []
    for item in unique_items:
        analysis = analyzer.analyze_item(item)
        merged = {**item, **analysis}
        # 剔除与航司完全无关且非正式法规的杂项新闻
        if not merged.get("is_airline_relevant") and merged.get("priority") == "P3" and merged.get("doc_type") == "POLICY_NEWS":
            continue
        analyzed_items.append(merged)
        history_keys.add(item["normalized_url"])

    prio_order = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
    analyzed_items.sort(key=lambda x: prio_order.get(x.get("priority", "P3"), 9))

    stats = compute_report_stats(source_logs, total_scanned, dup_count, analyzed_items)

    html_latest = "reg_reports/latest.html"
    html_dated = f"reg_reports/Cambodia_Compliance_Weekly_{date_tag}.html"
    docx_dated = f"reg_reports/Cambodia_Compliance_Weekly_{date_tag}.docx"
    xlsx_dated = f"reg_reports/Cambodia_Compliance_Ledger_{date_tag}.xlsx"

    generate_html_report(html_latest, period_str, stats, source_logs, analyzed_items)
    generate_html_report(html_dated, period_str, stats, source_logs, analyzed_items)
    generate_word_report(docx_dated, period_str, stats, source_logs, analyzed_items)
    generate_excel_ledger(xlsx_dated, period_str, analyzed_items)

    save_history_keys(history_keys)
    send_wechat_alert(period_str, stats, analyzed_items)

    print("=== 报告生成完毕 ===", flush=True)
    print(f"HTML: {html_latest}", flush=True)
    print(f"Word: {docx_dated}", flush=True)
    print(f"Excel: {xlsx_dated}", flush=True)


if __name__ == "__main__":
    main()
