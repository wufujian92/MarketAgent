"""
柬埔寨航空法规智能监测系统 - 主控调度入口 (V1.0 + V2.0)
支持模式：
  --mode daily   : 每日巡检抓新、版本比对、AI合规解读、P0/P1高优微信即时预警
  --mode weekly  : 汇总近 7 天法规变动生成合规周报 HTML 存档（可与周报任务联动）
  --mode monthly : 汇总近 30 天法规变动生成合规月报 HTML 存档
  --mode all     : 执行每日巡检并生成最新合规专报（默认）
"""

import argparse
import os
from datetime import datetime, timedelta, timezone

from dotenv import load_dotenv

from reg_monitor.analyzer import RegulationAnalyzer
from reg_monitor.database import RegulationDB
from reg_monitor.fetcher import RegulationFetcher
from reg_monitor.reporter import (
    generate_regulatory_html_report,
    send_wx_regulatory_alert,
)


def main() -> None:
    load_dotenv()

    parser = argparse.ArgumentParser(description="Cambodia Aviation Regulatory Intelligence Monitor")
    parser.add_argument(
        "--mode",
        choices=["daily", "weekly", "monthly", "all"],
        default="all",
        help="运行模式：daily / weekly / monthly / all",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=10,
        help="每个信源最大抓取条目数",
    )
    args = parser.parse_args()

    db = RegulationDB()
    fetcher = RegulationFetcher()
    analyzer = RegulationAnalyzer()

    print(f"=== 启动柬埔寨航空法规智能监测系统 [模式: {args.mode}] ===")

    if args.mode in ("daily", "all"):
        raw_items, health_logs = fetcher.fetch_all(per_source_limit=args.limit)
        for h in health_logs:
            db.log_source_health(
                source_id=h["source_id"],
                source_name=h["source_name"],
                status=h["status"],
                http_code=h["http_code"],
                items_fetched=h["items_fetched"],
                error_msg=h["error_msg"],
            )

        new_or_updated = 0
        for item in raw_items:
            domain_id, domain_name, priority, score = analyzer.classify_and_score(item)
            item["domain_id"] = domain_id
            item["domain_name"] = domain_name
            item["priority"] = priority
            item["score"] = score

            change_type, reg_id, prev_text = db.upsert_regulation(item)
            if change_type in ("NEW", "UPDATED"):
                new_or_updated += 1
                print(f"[{change_type}][{priority}|{score}] {item['source_id']} - {item['title_orig'][:60]}")
                ai_out = analyzer.analyze_regulation(item, change_type=change_type, prev_text=prev_text)
                db.update_analysis(
                    reg_id=reg_id,
                    title_zh=ai_out["title_zh"],
                    summary_zh=ai_out["summary_zh"],
                    impact_analysis=ai_out["impact_analysis"],
                    action_items=ai_out["action_items"],
                    diff_summary=ai_out["diff_summary"],
                )

        print(f"本次巡检共处理 {len(raw_items)} 条候选，新增/修订 {new_or_updated} 条。")

    # 确定报告时间窗口
    days_map = {"daily": 1, "weekly": 7, "monthly": 30, "all": 7}
    lookback_days = days_map[args.mode]
    since_iso = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).strftime("%Y-%m-%dT%H:%M:%SZ")

    report_items = db.get_regulations_since(since_iso)
    latest_health = db.get_latest_source_health()

    title_map = {
        "daily": "柬埔寨航空与驻柬营业部法规每日合规简报",
        "weekly": "柬埔寨航空与驻柬营业部法规合规周报",
        "monthly": "柬埔寨航空与驻柬营业部法规合规月报",
        "all": "柬埔寨航空与驻柬营业部法规合规监测专报",
    }
    report_path = generate_regulatory_html_report(
        items=report_items,
        health_logs=latest_health,
        output_dir="docs/reg_reports",
        report_title=title_map[args.mode],
        period_label=f"最近 {lookback_days} 天动态汇总",
    )
    print(f"HTML 合规专报已生成: {report_path}")

    # 针对尚未推送的 P0/P1 高优先级法规触发微信即时预警
    if args.mode in ("daily", "all"):
        unalerted = db.get_unalerted_high_priority(priorities=("P0", "P1"))
        if unalerted:
            pages_base = (os.getenv("GITHUB_PAGES_URL") or "").rstrip("/")
            report_url = f"{pages_base}/reg_reports/latest.html" if pages_base else ""
            pushed = send_wx_regulatory_alert(unalerted, report_url=report_url)
            if pushed:
                db.mark_alerts_sent([int(x["id"]) for x in unalerted])
                print(f"已成功推送 {len(unalerted)} 条 P0/P1 高优法规微信预警。")
        else:
            print("暂无新增 P0/P1 高优先级未预警法规。")


if __name__ == "__main__":
    main()
