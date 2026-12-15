"""
柬埔寨航空法规智能监测系统 - 12大监管域分级评分与 AI 深度合规比对模块 (V1.0 + V2.0)
"""

import json
import os
import re
from typing import Any, Dict, Optional, Tuple

import requests

from .config import DOMAIN_DEFINITIONS, PRIORITY_THRESHOLDS


class RegulationAnalyzer:
    def __init__(self, api_key: Optional[str] = None, model: str = "gemini-2.5-flash"):
        self.api_key = (api_key or os.getenv("GEMINI_API_KEY") or "").strip()
        self.model = model

    def classify_and_score(self, item: Dict[str, Any]) -> Tuple[str, str, str, int]:
        """
        基于 12 大监管域关键词与公文效力级别进行规则匹配与初始风险打分。
        返回: (domain_id, domain_name, priority ['P0'|'P1'|'P2'|'P3'], score)
        """
        title = (item.get("title_orig") or "").lower()
        body = (item.get("raw_text") or "")[:4000].lower()
        combined = f"{title} {body}"

        best_domain_id = item.get("default_domain") or "GENERAL"
        best_domain_name = "综合监管与政策动态"
        best_hits = 0
        base_weight = 40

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

        # 效力级别与紧急度加权
        score = base_weight + min(best_hits * 6, 24)
        high_impact_terms = [
            "royal decree", "sub-decree", "anukret", "prakas", "mandatory",
            "effective immediately", "penalty", "fine", "suspension", "prohibited",
            "air operator", "foreign airline", "visa", "tax", "withholding",
            "minimum wage", "nssf", "customs", "passenger service charge",
        ]
        for term in high_impact_terms:
            if term in title:
                score += 8
            elif term in body:
                score += 3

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

    def _call_gemini(self, prompt: str) -> Optional[Dict[str, str]]:
        if not self.api_key:
            return None
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model}:generateContent?key={self.api_key}"
        )
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.2,
                "maxOutputTokens": 1200,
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
    ) -> Dict[str, str]:
        """
        调用 Gemini 生成中文译名、合规要点摘要、对驻柬航司营业部的业务影响评估及整改/应对清单。
        若为 UPDATED 修订版，则执行新旧版本条文差异对比。
        """
        title_orig = item.get("title_orig", "")
        source_name = item.get("source_name", "")
        domain_name = item.get("domain_name", "")
        raw_text = (item.get("raw_text") or title_orig)[:5000]

        diff_section = ""
        if change_type == "UPDATED" and prev_text:
            diff_section = f"""
【历史旧版原文片段】
{prev_text[:2500]}

请额外对比新版与旧版的核心差异（如税率、期限、罚款金额、适用范围或申报流程的变化），填入 diff_summary 字段。
"""

        prompt = f"""你是中国国际航空（Air China）金边营业部的航空法律与驻柬合规专家。
请分析以下柬埔寨监管动态，输出严格的 JSON 对象，包含以下 5 个字符串字段：
- "title_zh": 准确、专业的中文法规/公文标题
- "summary_zh": 100字以内的核心条款摘要（明确发文机构、生效时间及核心规定）
- "impact_analysis": 针对驻柬外资航空公司营业部（涉及航权时刻、民航安保、税务申报、外籍与本地员工劳工社保、旅客出入境、航材清关等）的具体业务与合规风险评估（120字以内）
- "action_items": 建议营业部采取的具体核查或应对行动清单（分点简述，100字以内）
- "diff_summary": 如果是法规修订（UPDATED），简述新旧条文核心变更点；如果是首次收录（NEW），填写"首次收录，无历史修订对比"

【信源机构】{source_name}
【所属监管域】{domain_name}
【变更状态】{change_type}
【原始标题】{title_orig}
【正文节选】
{raw_text}
{diff_section}
"""
        ai_res = self._call_gemini(prompt)
        if isinstance(ai_res, dict) and ai_res.get("title_zh"):
            return {
                "title_zh": str(ai_res.get("title_zh", title_orig))[:300],
                "summary_zh": str(ai_res.get("summary_zh", ""))[:800],
                "impact_analysis": str(ai_res.get("impact_analysis", ""))[:800],
                "action_items": str(ai_res.get("action_items", ""))[:800],
                "diff_summary": str(ai_res.get("diff_summary", ""))[:600],
            }

        # AI 不可用时的规则兜底输出，确保流程不中断
        fallback_diff = (
            "检测到官网原文内容发生变更，建议人工比对附件 PDF。"
            if change_type == "UPDATED"
            else "首次收录，暂无历史修订对比。"
        )
        return {
            "title_zh": title_orig,
            "summary_zh": f"来源：{source_name}（{domain_name}）。已捕获原文内容，点击原链接可查阅完整公文。",
            "impact_analysis": f"涉及【{domain_name}】监管领域，建议相关业务岗评估对驻柬营业部日常运营的适用性。",
            "action_items": "1. 查阅原始公文确认生效日期；2. 核对现行内部操作流程是否需要同步调整。",
            "diff_summary": fallback_diff,
        }
