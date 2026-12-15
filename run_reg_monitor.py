"""
柬埔寨航空法规智能监测系统 - 主控调度入口
流程：抓取多源动态 -> 过滤非法规噪音（如抽奖/宣传新闻） -> AI翻译与合规影响评估 -> 生成中文HTML专报 -> 推送带专报链接的微信预警卡片
"""

import argparse
from datetime import datetime, timedelta, timezone

from dotenv import load_dotenv

from reg_monitor.analyzer import RegulationAnalyzer
from reg_monitor.database import RegulationDB
from reg_monitor.fetcher import RegulationFetcher
from reg_monitor.reporter import (
    generate_regulatory_html_report,
    resolve_report_public_url,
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

    print(f"=== 启动柬埔寨法律法规动态智能监测系统 [模式: {args.mode}] ===")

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
        skipped_noise = 0
        for item in raw_items:
            # 1. 规则前置过滤：剔除发票抽奖、礼节性会见等非法规动态
            is_reg, reason = analyzer.is_actual_regulation(item)
            if not is_reg:
                skipped_noise += 1
                print(f"[SKIP-NOISE] {item['source_id']} - {item['title_orig'][:45]} ({reason})")
                continue

            domain_id, domain_name, priority, score = analyzer.classify_and_score(item)
            item["domain_id"] = domain_id
            item["domain_name"] = domain_name
            item["priority"] = priority
            item["score"] = score

            # 2. 先调用 AI 做二次法规甄别与中文翻译分析（避免非法规入库触发误报警）
            ai_out = analyzer.analyze_regulation(item, change_type="NEW", prev_text=None)
            if not ai_out.get("is_regulatory", True):
                skipped_noise += 1
                print(f"[SKIP-AI-NOISE] {item['source_id']} - {item['title_orig'][:45]} (AI判定非法律法规)")
                continue

            item["title_zh"] = ai_out["title_zh"]
            item["summary_zh"] = ai_out["summary_zh"]
            item["impact_analysis"] = ai_out["impact_analysis"]
            item["action_items"] = ai_out["action_items"]
            item["diff_summary"] = ai_out["diff_summary"]

            change_type, reg_id, prev_text = db.upsert_regulation(item)
            if change_type == "UPDATED" and prev_text:
                # 若为旧法规修订，补充新旧版本差异对比
                ai_diff = analyzer.analyze_regulation(item, change_type="UPDATED", prev_text=prev_text)
                db.update_analysis(
                    reg_id=reg_id,
                    title_zh=ai_diff["title_zh"],
                    summary_zh=ai_diff["summary_zh"],
                    impact_analysis=ai_diff["impact_analysis"],
                    action_items=ai_diff["action_items"],
                    diff_summary=ai_diff["diff_summary"],
                )

            if change_type in ("NEW", "UPDATED"):
                new_or_updated += 1
                print(f"[{change_type}][{priority}|{score}] {item['source_id']} - {item['title_zh'][:45]}")

        print(f"本次巡检共抓取 {len(raw_items)} 条，过滤无关宣传新闻 {skipped_noise} 条，有效入库/更新 {new_or_updated} 条。")

    # 3. 先生成中文 HTML 合规专报，确保微信卡片点击后有最新报告可读
    days_map = {"daily": 1, "weekly": 7, "monthly": 30, "all": 7}
    lookback_days = days_map[args.mode]
    since_iso = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).strftime("%Y-%m-%dT%H:%M:%SZ")

    report_items = db.get_regulations_since(since_iso)
    latest_health = db.get_latest_source_health()

    title_map = {
        "daily": "柬埔寨法律法规动态与驻柬航司每日合规简报",
        "weekly": "柬埔寨法律法规动态与驻柬航司合规周报",
        "monthly": "柬埔寨法律法规动态与驻柬航司合规月报",
        "all": "柬埔寨法律法规动态与驻柬航司合规专报",
    }
    report_path = generate_regulatory_html_report(
        items=report_items,
        health_logs=latest_health,
        output_dir="docs/reg_reports",
        report_title=title_map[args.mode],
        period_label=f"最近 {lookback_days} 天动态汇总",
    )
    print(f"中文 HTML 合规专报已生成: {report_path}")

    # 4. 针对尚未推送的 P0/P1 高优先级法规推送微信卡片（卡片直链最新中文专报）
    if args.mode in ("daily", "all"):
        unalerted = db.get_unalerted_high_priority(priorities=("P0", "P1"))
        if unalerted:
            public_report_url = resolve_report_public_url()
            pushed = send_wx_regulatory_alert(unalerted, report_url=public_report_url)
            if pushed:
                db.mark_alerts_sent([int(x["id"]) for x in unalerted])
                print(f"已成功推送 {len(unalerted)} 条 P0/P1 高优法规微信预警。")
        else:
            print("暂无新增 P0/P1 高优先级未预警法规。")


if __name__ == "__main__":
    main()
