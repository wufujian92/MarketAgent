# -*- coding: utf-8 -*-
"""
reg_monitor/analyzer.py - V2.0
Cambodia Aviation Regulatory Intelligence Monitor - Deduplication & Gemini Compliance Analyzer
"""

import json
import os
import re
from difflib import SequenceMatcher
import requests

AIRLINE_DOMAINS = [
    "航空安全与安保",
    "航权时刻与运营许可",
    "机场运行与收费",
    "税务与财政",
    "海关与货运",
    "劳动与人事",
    "公司运营与投资",
    "旅客权益与数据",
]

AIRLINE_KEYWORDS = [
    "airline", "aviation", "airport", "aircraft", "flight", "air operator",
    "air navigation", "cargo", "customs", "tax", "vat", "withholding tax",
    "work permit", "employment", "passenger", "ssca", "gdt", "gdce", "mlvt",
    "civil aviation", "dangerous goods", "ground handling", "overflight", "landing",
    "អាកាសចរណ៍", "អាកាសយានដ្ឋាន", "ពន្ធដារ", "គយ", "ការងារ",
]


def _title_similarity(a: str, b: str) -> float:
    na = re.sub(r"[^a-z0-9\u1780-\u17ff\u4e00-\u9fff]+", "", (a or "").lower())
    nb = re.sub(r"[^a-z0-9\u1780-\u17ff\u4e00-\u9fff]+", "", (b or "").lower())
    if not na or not nb:
        return 0.0
    return SequenceMatcher(None, na, nb).ratio()


def deduplicate_items(items: list, existing_keys: set = None) -> tuple:
    """
    Triple Deduplication:
    1. Normalized URL
    2. Official Document Number + Source ID
    3. Title Similarity >= 0.86
    Returns (unique_items, duplicate_count)
    """
    existing_keys = existing_keys or set()
    seen_urls = set()
    seen_doc_nos = set()
    kept = []
    dup_count = 0

    for item in items:
        norm_u = item.get("normalized_url") or item.get("url", "").strip().lower()
        doc_no = (item.get("doc_number") or "").strip().lower()
        src_id = (item.get("source_id") or "").strip().lower()
        title = item.get("title", "")

        if norm_u in seen_urls or norm_u in existing_keys:
            dup_count += 1
            continue

        if doc_no and f"{src_id}:{doc_no}" in seen_doc_nos:
            dup_count += 1
            continue

        is_similar = any(_title_similarity(title, k.get("title", "")) >= 0.86 for k in kept)
        if is_similar:
            dup_count += 1
            continue

        seen_urls.add(norm_u)
        if doc_no:
            seen_doc_nos.add(f"{src_id}:{doc_no}")
        kept.append(item)

    return kept, dup_count


class RegulatoryAnalyzer:
    def __init__(self):
        self.api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        self.model = "gemini-2.5-flash"

    def _rule_based_fallback(self, item: dict) -> dict:
        doc_type = item.get("doc_type", "POLICY_NEWS")
        title = item.get("title", "")
        raw_text = item.get("raw_text", "")
        content_complete = item.get("content_complete", False)
        combined = f"{title} {raw_text}".lower()

        matched_kw = [kw for kw in AIRLINE_KEYWORDS if kw in combined]
        is_relevant = len(matched_kw) > 0 or item.get("source_id") in ("SSCA", "GDT", "GDCE", "MLVT")

        if doc_type == "TRAINING_OR_EVENT":
            priority = "P3"
        elif any(w in combined for w in ["air operator", "aviation safety", "dangerous goods", "flight permit", "deadline"]):
            priority = "P0"
        elif doc_type in ("LAW", "ROYAL_DECREE", "SUB_DECREE", "PRAKAS") and is_relevant:
            priority = "P1"
        elif doc_type in ("CIRCULAR", "NOTIFICATION", "OFFICIAL_DOCUMENT"):
            priority = "P2"
        else:
            priority = "P3"

        if not content_complete:
            summary = "【正文未获取，待人工核实】仅捕获标题或PDF外部链接，未提取到完整公文正文，严禁推测具体条款，请点击原始链接核查原文。"
        else:
            summary = f"【自动初筛摘要（未配置AI密钥）】已捕获正文（{len(raw_text)}字符），命中关键词：{', '.join(matched_kw[:5]) or '常规监管动态'}。"

        return {
            "cn_title": f"[待译核实] {title[:80]}",
            "doc_category_cn": self._map_doc_type_cn(doc_type),
            "doc_number": item.get("doc_number") or "待核实",
            "publish_date": item.get("publish_date") or "待核实",
            "effective_date": "待核实",
            "priority": priority,
            "domain": "税务与财政" if "tax" in combined else ("海关与货运" if "customs" in combined else "公司运营与投资"),
            "is_airline_relevant": is_relevant,
            "core_summary": summary,
            "ca_impact": "需由对应业务岗位（财务/航务/货运/人事）打开原链接核对具体适用条款后评估。",
            "action_required": "人工核实原文并确认是否涉及中国国际航空金边营业部合规义务。",
            "verification_status": "已获取正文" if content_complete else "正文未获取，待人工核实",
        }

    @staticmethod
    def _map_doc_type_cn(doc_type: str) -> str:
        mapping = {
            "LAW": "法律 (Law)",
            "ROYAL_DECREE": "王令 (Royal Decree)",
            "SUB_DECREE": "次级法令 (Sub-Decree)",
            "PRAKAS": "部长令 (Prakas)",
            "CIRCULAR": "通告/通知 (Circular)",
            "NOTIFICATION": "官方通告 (Notification)",
            "OFFICIAL_DOCUMENT": "官方PDF文件",
            "TRAINING_OR_EVENT": "培训/活动通知",
            "POLICY_NEWS": "监管动态/新闻",
        }
        return mapping.get(doc_type, "监管动态")

    def analyze_item(self, item: dict) -> dict:
        if not self.api_key:
            return self._rule_based_fallback(item)

        content_complete = item.get("content_complete", False)
        raw_text = (item.get("raw_text") or "")[:3500]
        title = item.get("title", "")
        source_name = item.get("source_name", "")
        doc_type = item.get("doc_type", "")

        prompt = f"""你是中国国际航空（Air China）金边营业部的资深航空法律与合规情报专家。
请严格根据以下抓取的柬埔寨官方信息进行合规分析，并输出纯JSON（不要Markdown代码块）。

【核心铁律 - 必须严格遵守】
1. 严禁编造：如果【正文内容】为空或显示“正文未获取”，必须在 core_summary 中明确写明“正文未获取，待人工核实”，绝不允许根据标题猜测或编造法律条款！
2. 严格分级（P0-P3）：
   - P0（立即处理）：航空运营许可/航权时刻强制变更、航空安全/安保紧急指令、即将到期的重大税务/海关强制申报期限。
   - P1（重点关注）：实质性税收政策调整（VAT/WHT/CIT/PIT）、海关清关/航材进出口新规、外籍员工工作证/劳动法规实质变化。
   - P2（一般跟踪）：行业政策征求意见、一般性监管通知、程序性指引。
   - P3（信息参考）：培训通知（Training/Workshop）、会议活动、礼节性新闻（绝不能把培训通知评为P0/P1！）。
3. 业务归属领域（必须从以下8项中选1项）：{", ".join(AIRLINE_DOMAINS)}

【输入数据】
- 发布机构：{source_name}
- 初步类型：{doc_type}
- 原始标题：{title}
- 初步日期：{item.get("publish_date", "待核实")}
- 正文是否完整：{"是" if content_complete else "否（正文未获取）"}
- 正文内容：{raw_text if raw_text else "（无正文内容，仅捕获标题或外部PDF链接）"}

请返回严格符合以下字段的JSON对象：
{{
  "cn_title": "准确的中文文件名称",
  "doc_category_cn": "法律/王令/次级法令/部长令/通告/培训通知/监管新闻 之一",
  "doc_number": "提取的文号，无则填 待核实",
  "publish_date": "YYYY-MM-DD，无则填 待核实",
  "effective_date": "生效日期，无则填 待核实",
  "priority": "P0 或 P1 或 P2 或 P3",
  "domain": "8大监测领域之一",
  "is_airline_relevant": true 或 false,
  "core_summary": "完整中文译述与核心条款（回答：文件是什么、发布了什么新规定、哪些条款变化、适用对象；若无正文必须写明：正文未获取，待人工核实）",
  "ca_impact": "对中国国际航空金边营业部的具体业务影响分析",
  "action_required": "给营业部对应岗位的具体合规行动建议",
  "verification_status": "已获取正文 或 正文未获取，待人工核实"
}}"""

        endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent?key={self.api_key}"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
        }

        try:
            resp = requests.post(endpoint, json=payload, timeout=18)
            if resp.status_code == 200:
                data = resp.json()
                text_out = data["candidates"][0]["content"]["parts"][0]["text"]
                parsed = json.loads(text_out)
                if item.get("doc_type") == "TRAINING_OR_EVENT" and parsed.get("priority") in ("P0", "P1"):
                    parsed["priority"] = "P3"
                if not content_complete and "正文未获取" not in parsed.get("core_summary", ""):
                    parsed["core_summary"] = "【正文未获取，待人工核实】" + parsed.get("core_summary", "")
                    parsed["verification_status"] = "正文未获取，待人工核实"
                return parsed
        except Exception as e:
            print(f"[Analyzer] Gemini fallback for '{title[:40]}': {e}", flush=True)

        return self._rule_based_fallback(item)
