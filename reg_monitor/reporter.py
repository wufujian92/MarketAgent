"""
柬埔寨航空法规智能监测系统 - 微信高危预警推送 & 合规周报/月报生成器
1. 适配微信测试号（date / content 以及 keyword1 / keyword2 / remark 双模板变量），杜绝卡片空白
2. 卡片跳转链接固定指向 GitHub Pages 中文合规专报（reg_reports/latest.html）
3. 报告内集中展示：高优预警提示栏、完整中文译文、原始链接/PDF、驻柬航司影响评估及行动清单
"""

import html
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

import requests

TZ_CAMBODIA = timezone(timedelta(hours=7))


def _now_kh() -> datetime:
    return datetime.now(TZ_CAMBODIA)


def _get_wx_access_token(appid: str, secret: str) -> str:
    url = (
        f"https://api.weixin.qq.com/cgi-bin/token"
        f"?grant_type=client_credential&appid={appid}&secret={secret}"
    )
    resp = requests.get(url, timeout=20).json()
    return resp.get("access_token", "")


def resolve_report_public_url(explicit_url: str = "") -> str:
    """
    解析生成的中文合规专报公网访问地址（GitHub Pages），确保点开微信卡片直接进入中文报告而非高棉语官网。
    """
    if explicit_url and explicit_url.startswith("http"):
        return explicit_url.rstrip("/")

    env_pages = (os.getenv("GITHUB_PAGES_URL") or "").strip().rstrip("/")
    if env_pages.startswith("http"):
        if env_pages.endswith(".html"):
            return env_pages
        return f"{env_pages}/reg_reports/latest.html"

    # 自动根据 GitHub Actions 环境变量推断 GitHub Pages 地址
    repo = (os.getenv("GITHUB_REPOSITORY") or "").strip()  # 格式: owner/repo
    if "/" in repo:
        owner, repo_name = repo.split("/", 1)
        return f"https://{owner.lower()}.github.io/{repo_name}/reg_reports/latest.html"

    return ""


def send_wx_regulatory_alert(
    alerts: List[Dict[str, Any]],
    report_url: str = "",
) -> bool:
    """
    针对 P0/P1 高优先级新增或修订法规，通过微信测试号模板消息发送即时合规预警。
    同时传入 date/content 与 first/keyword1/keyword2/remark，确保卡片字段完整显示。
    """
    if not alerts:
        return True

    appid = (os.getenv("WX_APPID") or "").strip()
    secret = (os.getenv("WX_APPSECRET") or "").strip()
    openid_raw = (os.getenv("WX_OPENID") or "").strip()
    template_id = (os.getenv("WX_TEMPLATE_ID") or "").strip()

    if not all([appid, secret, openid_raw, template_id]):
        print("[WARN] 缺少微信环境变量 (WX_APPID/SECRET/OPENID/TEMPLATE_ID)，跳过微信预警推送。")
        return False

    token = _get_wx_access_token(appid, secret)
    if not token:
        print("[ERROR] 获取微信 access_token 失败。")
        return False

    now_str = _now_kh().strftime("%Y-%m-%d %H:%M")
    date_only = _now_kh().strftime("%Y-%m-%d")
    p0_count = sum(1 for a in alerts if a.get("priority") == "P0")
    p1_count = sum(1 for a in alerts if a.get("priority") == "P1")

    header_tag = f"【柬埔寨法律法规动态预警】P0:{p0_count}条 / P1:{p1_count}条"
    summary_lines = [header_tag]
    for idx, item in enumerate(alerts[:3], start=1):
        zh = item.get("title_zh") or item.get("title_orig") or ""
        prio = item.get("priority", "P1")
        dom = item.get("domain_name", "")
        summary_lines.append(f"{idx}.[{prio}|{dom}] {zh[:32]}")
    if len(alerts) > 3:
        summary_lines.append(f"...共 {len(alerts)} 条法规变动，点击详情查看中文译文与应对建议")
    else:
        summary_lines.append("👉 点击详情查看中文译文、影响评估及原文链接")

    content_body = "\n".join(summary_lines)
    target_url = resolve_report_public_url(report_url)
    print(f"[INFO] 微信预警卡片跳转目标地址: {target_url or '(未配置公网Pages地址)'}")

    openids = [oid.strip() for oid in openid_raw.split(",") if oid.strip()]
    send_api = f"https://api.weixin.qq.com/cgi-bin/message/template/send?access_token={token}"

    all_ok = True
    for oid in openids:
        payload = {
            "touser": oid,
            "template_id": template_id,
            "url": target_url,
            "data": {
                # 适配您的现有模板字段（日期：{{date.DATA}} / 内容：{{content.DATA}}）
                "date": {"value": f"{date_only}（柬埔寨法律法规动态）", "color": "#B91C1C"},
                "content": {"value": content_body, "color": "#111827"},
                # 兼容标准模板字段
                "first": {"value": header_tag, "color": "#B91C1C"},
                "keyword1": {"value": f"柬埔寨航空及驻柬法律法规动态 ({now_str})", "color": "#1E3A8A"},
                "keyword2": {"value": now_str, "color": "#374151"},
                "remark": {"value": content_body, "color": "#111827"},
            },
        }
        try:
            r = requests.post(send_api, json=payload, timeout=20).json()
            if r.get("errcode") != 0:
                print(f"[WARN] 微信推送返回异常 ({oid}): {r}")
                all_ok = False
        except Exception as exc:
            print(f"[ERROR] 微信推送请求异常 ({oid}): {exc}")
            all_ok = False

    return all_ok


def generate_regulatory_html_report(
    items: List[Dict[str, Any]],
    health_logs: List[Dict[str, Any]],
    output_dir: str = "docs/reg_reports",
    report_title: str = "柬埔寨法律法规动态与驻柬航司合规专报",
    period_label: str = "",
) -> str:
    """
    生成移动端友好的 HTML 中文合规监测专报（含预警提示栏、译文、影响评估、行动清单及原文链接）。
    """
    os.makedirs(output_dir, exist_ok=True)
    now_kh = _now_kh()
    date_slug = now_kh.strftime("%Y-%m-%d")
    generated_at = now_kh.strftime("%Y-%m-%d %H:%M (UTC+7)")
    if not period_label:
        period_label = f"截至 {date_slug}"

    p0_items = [x for x in items if x.get("priority") == "P0"]
    p1_items = [x for x in items if x.get("priority") == "P1"]
    p2_cnt = sum(1 for x in items if x.get("priority") in ("P2", "P3"))

    # 顶部高优预警提示横幅
    high_alerts = p0_items + p1_items
    if high_alerts:
        alert_lis = []
        for idx, a in enumerate(high_alerts[:5], start=1):
            a_prio = html.escape(a.get("priority", "P1"))
            a_title = html.escape(a.get("title_zh") or a.get("title_orig") or "")
            a_act = html.escape(a.get("action_items") or "")
            alert_lis.append(
                f"<li><strong>[{a_prio}] {a_title}</strong><br><span class='alert-act'>应对提示：{a_act}</span></li>"
            )
        alert_banner_html = f"""
        <div class="alert-banner">
            <div class="alert-banner-title">🚨 高优先级合规预警提示（共 {len(high_alerts)} 条需重点核查）</div>
            <ul>{"".join(alert_lis)}</ul>
        </div>
        """
    else:
        alert_banner_html = """
        <div class="safe-banner">
            ✅ <strong>合规预警提示：</strong>本周期暂未监测到 P0/P1 级别高危法规变动，以下为常规跟踪动态。
        </div>
        """

    cards_html: List[str] = []
    for item in items:
        prio = html.escape(item.get("priority", "P2"))
        badge_cls = "badge-p0" if prio == "P0" else ("badge-p1" if prio == "P1" else "badge-p2")
        dom = html.escape(item.get("domain_name") or "综合监管")
        src = html.escape(item.get("source_name") or "")
        doc_no = html.escape(item.get("doc_number") or "未标注文号")
        ver = int(item.get("current_version", 1))
        status_tag = f"修订 v{ver}" if ver > 1 else "新增收录"
        title_zh = html.escape(item.get("title_zh") or item.get("title_orig") or "")
        title_orig = html.escape(item.get("title_orig") or "")
        summary_zh = html.escape(item.get("summary_zh") or "暂无摘要")
        impact = html.escape(item.get("impact_analysis") or "待进一步评估")
        actions = html.escape(item.get("action_items") or "持续关注后续实施细则")
        diff_sum = html.escape(item.get("diff_summary") or "")
        url = html.escape(item.get("url") or "#")
        pdf_url = html.escape(item.get("pdf_url") or "")

        diff_block = ""
        if ver > 1 and diff_sum:
            diff_block = f'<div class="diff-box"><strong>🔄 新旧版本条文比对：</strong>{diff_sum}</div>'

        pdf_link = f' &nbsp;|&nbsp; <a href="{pdf_url}" target="_blank">📄 下载原始PDF附件</a>' if pdf_url else ""

        cards_html.append(
            f"""
            <div class="reg-card">
                <div class="card-meta">
                    <span class="badge {badge_cls}">{prio}</span>
                    <span class="tag-domain">{dom}</span>
                    <span class="tag-status">{status_tag}</span>
                    <span class="meta-right">{src} · {doc_no}</span>
                </div>
                <h3 class="reg-title">{title_zh}</h3>
                <div class="orig-title">外文原标题：{title_orig}</div>
                {diff_block}
                <div class="field-row"><strong>🇨🇳 中文译述与核心条款：</strong>{summary_zh}</div>
                <div class="field-row"><strong>✈️ 驻柬航司影响评估：</strong>{impact}</div>
                <div class="field-row action-box"><strong>✅ 建议应对清单：</strong>{actions}</div>
                <div class="card-footer">
                    <a href="{url}" target="_blank">🔗 查看官方原文网页</a>{pdf_link}
                </div>
            </div>
            """
        )

    if not cards_html:
        cards_html.append(
            '<div class="empty-box">本监测周期内暂无新增有效法律法规动态（已自动过滤非法规类宣传新闻）。</div>'
        )

    health_rows: List[str] = []
    for h in health_logs:
        st = h.get("status", "UNKNOWN")
        st_cls = "st-ok" if st == "OK" else "st-warn"
        health_rows.append(
            f"<tr><td>{html.escape(h.get('source_name', ''))}</td>"
            f"<td><span class='{st_cls}'>{html.escape(st)}</span></td>"
            f"<td>{int(h.get('items_fetched', 0))}</td>"
            f"<td>{html.escape(h.get('error_msg') or '-')}</td></tr>"
        )

    page_html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{html.escape(report_title)} - {date_slug}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "PingFang SC", "Microsoft YaHei", sans-serif; background: #f3f4f6; color: #1f2937; margin: 0; padding: 14px; line-height: 1.65; }}
  .container {{ max-width: 920px; margin: 0 auto; }}
  .header {{ background: linear-gradient(135deg, #1e3a8a, #991b1b); color: #fff; padding: 20px 22px; border-radius: 12px; margin-bottom: 16px; }}
  .header h1 {{ margin: 0 0 6px 0; font-size: 19px; }}
  .header .sub {{ font-size: 12px; opacity: 0.92; }}
  .alert-banner {{ background: #fef2f2; border: 1.5px solid #dc2626; border-radius: 10px; padding: 14px 16px; margin-bottom: 16px; }}
  .alert-banner-title {{ color: #991b1b; font-weight: 700; font-size: 15px; margin-bottom: 8px; }}
  .alert-banner ul {{ margin: 0; padding-left: 18px; font-size: 13px; color: #7f1d1d; }}
  .alert-banner li {{ margin-bottom: 6px; }}
  .alert-act {{ color: #374151; }}
  .safe-banner {{ background: #ecfdf5; border: 1px solid #10b981; color: #065f46; border-radius: 10px; padding: 12px 16px; font-size: 13px; margin-bottom: 16px; }}
  .kpi-grid {{ display: flex; gap: 8px; margin-bottom: 16px; flex-wrap: wrap; }}
  .kpi {{ flex: 1; min-width: 110px; background: #fff; padding: 10px 12px; border-radius: 10px; box-shadow: 0 1px 3px rgba(0,0,0,0.06); text-align: center; }}
  .kpi .num {{ font-size: 20px; font-weight: 700; color: #1e3a8a; }}
  .kpi .lbl {{ font-size: 12px; color: #6b7280; }}
  .reg-card {{ background: #fff; border-radius: 10px; padding: 16px; margin-bottom: 14px; box-shadow: 0 1px 4px rgba(0,0,0,0.07); border-left: 4px solid #1e3a8a; }}
  .card-meta {{ display: flex; flex-wrap: wrap; gap: 6px; align-items: center; font-size: 12px; margin-bottom: 8px; }}
  .badge {{ padding: 2px 8px; border-radius: 4px; color: #fff; font-weight: 700; }}
  .badge-p0 {{ background: #dc2626; }}
  .badge-p1 {{ background: #d97706; }}
  .badge-p2 {{ background: #2563eb; }}
  .tag-domain {{ background: #eff6ff; color: #1d4ed8; padding: 2px 8px; border-radius: 4px; font-weight: 600; }}
  .tag-status {{ background: #f3f4f6; color: #374151; padding: 2px 8px; border-radius: 4px; }}
  .meta-right {{ color: #6b7280; margin-left: auto; }}
  .reg-title {{ margin: 4px 0; font-size: 16px; color: #111827; }}
  .orig-title {{ font-size: 12px; color: #6b7280; margin-bottom: 10px; word-break: break-word; }}
  .diff-box {{ background: #fef3c7; border: 1px solid #f59e0b; padding: 8px 12px; border-radius: 6px; font-size: 13px; margin-bottom: 10px; }}
  .field-row {{ font-size: 14px; margin-bottom: 8px; }}
  .action-box {{ background: #f0fdf4; padding: 8px 12px; border-radius: 6px; border: 1px solid #bbf7d0; }}
  .card-footer {{ margin-top: 10px; padding-top: 8px; border-top: 1px dashed #e5e7eb; font-size: 13px; }}
  .card-footer a {{ color: #1d4ed8; text-decoration: none; font-weight: 600; }}
  .health-card {{ background: #fff; border-radius: 10px; padding: 14px; margin-top: 20px; box-shadow: 0 1px 3px rgba(0,0,0,0.06); overflow-x: auto; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12px; }}
  th, td {{ text-align: left; padding: 8px; border-bottom: 1px solid #e5e7eb; }}
  .st-ok {{ color: #059669; font-weight: 600; }}
  .st-warn {{ color: #d97706; font-weight: 600; }}
  .empty-box {{ background: #fff; padding: 24px; border-radius: 10px; text-align: center; color: #6b7280; }}
</style>
</head>
<body>
<div class="container">
  <div class="header">
    <h1>🛡️ {html.escape(report_title)}</h1>
    <div class="sub">监测周期：{html.escape(period_label)} &nbsp;|&nbsp; 生成时间：{generated_at} &nbsp;|&nbsp; 国航金边营业部合规监测</div>
  </div>
  {alert_banner_html}
  <div class="kpi-grid">
    <div class="kpi"><div class="num">{len(items)}</div><div class="lbl">有效法规动态</div></div>
    <div class="kpi"><div class="num" style="color:#dc2626;">{len(p0_items)}</div><div class="lbl">P0 紧急预警</div></div>
    <div class="kpi"><div class="num" style="color:#d97706;">{len(p1_items)}</div><div class="lbl">P1 重点关注</div></div>
    <div class="kpi"><div class="num" style="color:#2563eb;">{p2_cnt}</div><div class="lbl">P2/P3 常规跟踪</div></div>
  </div>
  {"".join(cards_html)}
  <div class="health-card">
    <h3 style="margin-top:0;font-size:14px;">📡 监管信源连通性巡检快照</h3>
    <table>
      <thead><tr><th>监管信源</th><th>状态</th><th>捕获条数</th><th>备注/兜底说明</th></tr></thead>
      <tbody>{"".join(health_rows)}</tbody>
    </table>
  </div>
</div>
</body>
</html>
"""

    latest_path = os.path.join(output_dir, "latest.html")
    dated_filename = f"reg_report_{date_slug}.html"
    dated_path = os.path.join(output_dir, dated_filename)

    with open(latest_path, "w", encoding="utf-8") as f:
        f.write(page_html)
    with open(dated_path, "w", encoding="utf-8") as f:
        f.write(page_html)

    archive_files = sorted(
        [fn for fn in os.listdir(output_dir) if fn.startswith("reg_report_") and fn.endswith(".html")],
        reverse=True,
    )
    links_li = "\n".join(
        f'<li><a href="{html.escape(fn)}">{html.escape(fn)}</a></li>' for fn in archive_files
    )
    index_html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>柬埔寨法律法规动态档案库</title>
<style>body{{font-family:sans-serif;max-width:720px;margin:24px auto;padding:0 16px;line-height:1.8;}} a{{color:#1d4ed8;text-decoration:none;}}</style>
</head>
<body>
<h2>📚 柬埔寨法律法规动态与驻柬航司合规历史档案</h2>
<p><a href="latest.html">👉 查看最新一期中文合规专报 (latest.html)</a></p>
<ul>{links_li}</ul>
</body>
</html>
"""
    with open(os.path.join(output_dir, "index.html"), "w", encoding="utf-8") as f:
        f.write(index_html)

    return dated_path
