"""
柬埔寨航空法规智能监测系统 - 12大监管域分级评分、非法规噪音过滤与 AI 深度合规比对模块
"""

import json
import os
import re
from typing import Any, Dict, Optional, Tuple

import requests

from .config import DOMAIN_DEFINITIONS, PRIORITY_THRESHOLDS


# 明确的行政宣传/非法规噪音词（如抽奖、礼节性会见、运动会、招聘等）
NOISE_TERMS = [
    "lucky draw", "lottery", "វិក្កយបត្រនាំសំណាង", "ចាប់ឆ្នោត",
    "courtesy call", "paid a courtesy", "congratulates", "congratulatory",
    "sports tournament", "football match", "blood donation", "charity",
    "tree planting", "ribbon cutting", "inauguration ceremony", "workshop opening",
    "job vacancy", "recruitment", "tender notice", "procurement notice",
]

# 强法律/规章公文特征词
REGULATORY_SIGNAL_TERMS = [
    "law on", "royal decree", "sub-decree", "anukret", "prakas", "circular",
    "notification", "instruction", "directive", "decision no", "regulation",
    "policy", "guideline", "order no", "proclamation", "agreement", "mou",
    "amendment", "tax", "withholding", "vat", "customs", "tariff", "visa",
    "immigration", "e-arrival", "air operator", "traffic right", "aviation",
    "safety", "security", "labor", "labour", "minimum wage", "nssf", "work permit",
    "penalty", "fine", "compliance", "mandatory", "effective", "prohibited",
    "ច្បាប់", "ព្រះរាជក្រឹត្យ", "អនុក្រឹត្យ", "ប្រកាស", "សារាចរ", "សេចក្តីជូនដំណឹង", "សេចក្តីណែនាំ",
]


class RegulationAnalyzer:
    def __init__(self, api_key: Optional[str] = None, model: str = "gemini-2.5-flash"):
        self.api_key = (api_key or os.getenv("GEMINI_API_KEY") or "").strip()
        self.model = model

    def is_actual_regulation(self, item: Dict[str, Any]) -> Tuple[bool, str]:
        """
        前置过滤：识别并剔除抽奖、礼节性新闻、纯宣传活动等非法律法规条目。
        返回: (是否为有效法规/政策动态, 过滤原因说明)
        """
        title = (item.get("title_orig") or "").lower()
        body = (item.get("raw_text") or "")[:3000].lower()
        combined = f"{title} {body}"

        for noise in NOISE_TERMS:
            if noise in combined:
                return False, f"命中非法规噪音词: {noise}"

        has_signal = any(sig in combined for sig in REGULATORY_SIGNAL_TERMS)
        if not has_signal:
            return False, "缺乏法规/规章/政策指令特征词"

        return True, "通过法规特征校验"

    def classify_and_score(self, item: Dict[str, Any]) -> Tuple[str, str, str, int]:
        """
        基于 12 大监管域关键词与公文效力级别进行规则匹配与风险打分。
        返回: (domain_id, domain_name, priority ['P0'|'P1'|'P2'|'P3'], score)
        """
        title = (item.get("title_orig") or "").lower()
        body = (item.get("raw_text") or "")[:4000].lower()
        combined = f"{title} {body}"

        best_domain_id = item.get("default_domain") or "GENERAL"
        best_domain_name = "综合监管与政策动态"
        best_hits = 0
        base_weight = 45

        for d_id, d_cfg in DOMAIN_DEFINITIONS.items():
            keywords = d_cfg.get("keywords", [])
            hits = sum(1 for kw in keywords if kw.lower() in combined)
            if hits > best_hits:
                best_hits = hits
                best_domain_id = d_id
                best_domain_name = d_cfg.get("name", d_id)
                base_weight = int(d_cfg.get("base_score", 50))
            elif d_id == best_domain_id and best_hits == 0:
                best_domain_name = d_cfg.get("name", d_id)
                base_weight = int(d_cfg.get("base_score", 50))

        # 基础分保守起算，避免普通网页信息直接虚高触发 P1
        score = min(base_weight, 62) + min(best_hits * 5, 20)

        formal_doc_terms = [
            "royal decree", "sub-decree", "anukret", "prakas", "circular",
            "instruction", "notification", "mandatory", "effective immediately",
            "penalty", "fine", "suspension", "prohibited", "air operator",
            "foreign airline", "withholding tax", "minimum wage", "nssf",
            "passenger service charge", "e-arrival", "visa",
        ]
        for term in formal_doc_terms:
            if term in title:
                score += 7
            elif term in body:
                score += 2

        score = min(max(score, 10), 100)

        if score >= PRIORITY_THRESHOLDS.get("P0", 85):
            priority = "P0"
        elif score >= PRIORITY_THRESHOLDS.get("P1", 70):
            priority = "P1"
        elif score >= PRIORITY_THRESHOLDS.get("P2", 50):
            priority = "P2"
        else:
            priority = "P3"

        return best_domain_id, best_domain_name, priority, score

    def _call_gemini(self, prompt: str) -> Optional[Dict[str, Any]]:
        if not self.api_key:
            return None
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model}:generateContent?key={self.api_key}"
        )
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.15,
                "maxOutputTokens": 1400,
                "responseMimeType": "application/json",
            },
        }
        try:
            resp = requests.post(url, json=payload, timeout=55)
            if resp.status_code != 200:
                return None
            data = resp.json()
            text = (
                data.get("candidates", [{}])[0]
                .get("content", {})
                .get("parts", [{}])[0]
                .get("text", "")
            )
            if not text:
                return None
            clean_json = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
            return json.loads(clean_json)
        except Exception:
            return None

    def analyze_regulation(
        self,
        item: Dict[str, Any],
        change_type: str,
        prev_text: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        调用 Gemini 进行二次真实性甄别（排除抽奖/花边新闻）+ 中文译文生成 + 驻柬航司影响评估。
        """
        title_orig = item.get("title_orig", "")
        source_name = item.get("source_name", "")
        domain_name = item.get("domain_name", "")
        raw_text = (item.get("raw_text") or title_orig)[:5500]

        diff_section = ""
        if change_type == "UPDATED" and prev_text:
            diff_section = f"""
【历史旧版原文片段】
{prev_text[:2500]}

请额外对比新版与旧版的核心差异（如税率、期限、罚款金额、适用范围或申报流程的变化），填入 diff_summary 字段。
"""

        prompt = f"""你是中国国际航空（Air China）金边营业部的航空法律与驻柬合规专家。
请审查以下从柬埔寨官方渠道抓取的内容，输出严格的 JSON 对象，包含以下 6 个字段：
1. "is_regulatory": 布尔值（true 或 false）。只有当内容属于【法律法规、王令、次法令、部颁规章(Prakas)、官方通告/指令、税务/海关/劳工/社保/出入境/民航监管政策】时才设为 true；如果是抽奖活动、礼节性会见、运动会、纯粹宣传花边新闻，必须设为 false！
2. "title_zh": 准确、专业的中文法规/公文译名（若原文为高棉语或英语，请完整翻译为规范中文）
3. "summary_zh": 120字以内的核心条款中文译述（明确发文机构、文号/日期、核心规定要求）
4. "impact_analysis": 针对驻柬外资航空公司营业部（涉及航权时刻、民航安保、税务申报、外籍与本地员工劳工社保、旅客出入境、航材清关等）的具体业务与合规风险评估（120字以内）
5. "action_items": 建议营业部采取的具体核查或应对行动清单（分点简述，100字以内）
6. "diff_summary": 如果是法规修订（UPDATED），简述新旧条文核心变更点；如果是首次收录（NEW），填写"首次收录，无历史修订对比"

【信源机构】{source_name}
【所属监管域】{domain_name}
【变更状态】{change_type}
【原始标题】{title_orig}
【正文节选（可能含高棉语/英语）】
{raw_text}
{diff_section}
"""
        ai_res = self._call_gemini(prompt)
        if isinstance(ai_res, dict) and "is_regulatory" in ai_res:
            return {
                "is_regulatory": bool(ai_res.get("is_regulatory", True)),
                "title_zh": str(ai_res.get("title_zh", title_orig))[:300],
                "summary_zh": str(ai_res.get("summary_zh", ""))[:800],
                "impact_analysis": str(ai_res.get("impact_analysis", ""))[:800],
                "action_items": str(ai_res.get("action_items", ""))[:800],
                "diff_summary": str(ai_res.get("diff_summary", ""))[:600],
            }

        fallback_diff = (
            "检测到官网原文内容发生变更，建议人工比对附件 PDF。"
            if change_type == "UPDATED"
            else "首次收录，暂无历史修订对比。"
        )
        return {
            "is_regulatory": True,
            "title_zh": title_orig,
            "summary_zh": f"来源：{source_name}（{domain_name}）。已捕获原文内容，点击报告内原文链接可查阅完整公文。",
            "impact_analysis": f"涉及【{domain_name}】监管领域，建议相关业务岗评估对驻柬营业部日常运营的适用性。",
            "action_items": "1. 查阅原始公文确认生效日期；2. 核对现行内部操作流程是否需要同步调整。",
            "diff_summary": fallback_diff,
        }
