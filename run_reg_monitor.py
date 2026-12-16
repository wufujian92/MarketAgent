# -*- coding: utf-8 -*-
"""主程序：按监测周期抓取、去重、分析并生成HTML/Word/Excel。"""
import os, json, argparse
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import requests
from reg_monitor.fetcher import RegulatoryFetcher
from reg_monitor.analyzer import RegulatoryAnalyzer, deduplicate_items
from reg_monitor.reporter import compute_report_stats, generate_html_report, generate_word_report, generate_excel_ledger

SOURCES = [
 {"id":"SSCA","name":"柬埔寨民航国务秘书处","url":"https://www.civilaviation.gov.kh/","allow_insecure_ssl":True},
 {"id":"GDT","name":"柬埔寨国家税务总局","url":"https://www.tax.gov.kh/en"},
 {"id":"GDCE","name":"柬埔寨海关总署","url":"https://www.customs.gov.kh/"},
 {"id":"MEF","name":"柬埔寨财经部","url":"https://mef.gov.kh/"},
 {"id":"MLVT","name":"柬埔寨劳工与职业培训部","url":"https://www.mlvt.gov.kh/"},
 {"id":"MoC","name":"柬埔寨商业部","url":"https://www.moc.gov.kh/"},
 {"id":"NBC","name":"柬埔寨国家银行","url":"https://www.nbc.gov.kh/"},
 {"id":"CDC","name":"柬埔寨发展理事会","url":"https://cdc.gov.kh/"},
]
HISTORY_FILE="reg_reports/history_keys.json"

def load_history_keys():
    try:
        with open(HISTORY_FILE,"r",encoding="utf-8") as f: return set(json.load(f))
    except (OSError,ValueError): return set()

def save_history_keys(keys):
    os.makedirs(os.path.dirname(HISTORY_FILE),exist_ok=True)
    with open(HISTORY_FILE,"w",encoding="utf-8") as f: json.dump(sorted(keys)[-3000:],f,ensure_ascii=False,indent=2)

def send_wechat_alert(period,stats,items):
    appid=os.getenv("WX_APPID","").strip(); secret=os.getenv("WX_APPSECRET","").strip()
    openid=os.getenv("WX_OPENID","").strip(); template=os.getenv("WX_TEMPLATE_ID","").strip()
    default_url = "https://wufujian92.github.io/MarketAgent/reg_reports/latest.html"
    url = os.getenv("REG_REPORT_URL", "").strip() or default_url

    if not url.startswith("https://"):
        raise ValueError(f"报告跳转链接无效：{url}")

    if not all((appid,secret,openid,template)):
        print("[WeChat] 推送凭据未配置，跳过推送。",flush=True); return
    try:
        r=requests.get("https://api.weixin.qq.com/cgi-bin/token",params={"grant_type":"client_credential","appid":appid,"secret":secret},timeout=15)
        data=r.json(); token=data.get("access_token")
        if not token: print(f"[WeChat] 获取token失败：{data}",flush=True); return
        top=items[0].get("cn_title","本期无新增动态") if items else "本期未发现符合条件的新动态"
        payload={"touser":openid,"template_id":template,"url":url,"data":{
            "first":{"value":f"柬埔寨航空业法规与政策动态（{period}）"},
            "keyword1":{"value":f"有效法规{stats['formal_regulations_count']}条 | P0 {stats['p0_count']}条 | P1 {stats['p1_count']}条"},
            "keyword2":{"value":top[:45]},
            "remark":{"value":"点击查看中文摘要、业务影响及官方原文链接。"}}}
        res=requests.post("https://api.weixin.qq.com/cgi-bin/message/template/send",params={"access_token":token},json=payload,timeout=15).json()
        print(f"[WeChat] 推送结果：{res}",flush=True)
    except Exception as exc: print(f"[WeChat] 推送异常：{exc}",flush=True)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--mode",choices=["daily","weekly","monthly"],default="weekly")
    parser.add_argument("--days",type=int,default=7)
    parser.add_argument("--limit",type=int,default=20)
    args=parser.parse_args()
    days=args.days if args.days>0 else {"daily":1,"weekly":7,"monthly":30}[args.mode]
    now=datetime.now(ZoneInfo("Asia/Phnom_Penh"))
    start=now-timedelta(days=days)
    period=f"{start:%Y-%m-%d} 至 {now:%Y-%m-%d}"
    tag=now.strftime("%Y%m%d")
    print(f"=== 柬埔寨航空业法规监测 | {args.mode} | {period} ===",flush=True)
    fetcher=RegulatoryFetcher(lookback_days=days,max_items_per_source=args.limit)
    analyzer=RegulatoryAnalyzer(); history=load_history_keys()
    logs=[]; raw=[]; scanned=0
    for src in SOURCES:
        result=fetcher.fetch_source(src); logs.append(result)
        scanned+=result.get("raw_links_scanned",0); raw.extend(result.get("items",[]))
    unique,dups=deduplicate_items(raw,history)
    print(f"[Pipeline] 捕获{len(raw)}条，去重{dups}条，待分析{len(unique)}条",flush=True)
    analyzed=[]
    for item in unique:
        result={**item,**analyzer.analyze_item(item)}
        # 仅过滤明确无关的普通新闻；正式文件即使待核实也保留，便于人工查看。
        if not result.get("is_airline_relevant") and result.get("priority")=="P3" and result.get("doc_type")=="POLICY_NEWS":
            continue
        analyzed.append(result)
        if item.get("normalized_url"): history.add(item["normalized_url"])
    order={"P0":0,"P1":1,"P2":2,"P3":3}
    analyzed.sort(key=lambda x:(order.get(x.get("priority","P3"),9),x.get("publish_date","")))
    stats=compute_report_stats(logs,scanned,dups,analyzed)
    os.makedirs("reg_reports",exist_ok=True)
    html_latest="reg_reports/latest.html"
    html_dated=f"reg_reports/Cambodia_Regulatory_{tag}.html"
    docx=f"reg_reports/Cambodia_Regulatory_{tag}.docx"
    xlsx=f"reg_reports/Cambodia_Regulatory_Ledger_{tag}.xlsx"
    generate_html_report(html_latest,period,stats,logs,analyzed)
    generate_html_report(html_dated,period,stats,logs,analyzed)
    generate_word_report(docx,period,stats,logs,analyzed)
    generate_excel_ledger(xlsx,period,analyzed)
    save_history_keys(history)
    if args.mode in ("weekly","monthly"): send_wechat_alert(period,stats,analyzed)
    print(f"完成：HTML={html_latest} | Word={docx} | Excel={xlsx}",flush=True)

if __name__=="__main__": main()
