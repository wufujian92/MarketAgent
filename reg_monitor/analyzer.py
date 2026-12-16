import json
import os
import re
import time
import requests

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()

DOMAINS = [
    ("AVIATION_OPS", "航权时刻与外航运营许可"),
    ("AVIATION_SAFETY", "航空安全与安保适航"),
    ("AIRPORT_CHARGES", "机场运行与航务收费"),
    ("IMMIGRATION_VISA", "出入境边检与签证政策"),
    ("CUSTOMS_CARGO", "海关清关与航材货运"),
    ("TAX_FISCAL", "税务申报与财政法规"),
    ("FX_SETTLEMENT", "外汇管制与跨境结算"),
    ("LABOR_PERMIT", "劳工用工与外籍雇员许可"),
    ("PASSENGER_PRIVACY", "旅客权益与数据隐私"),
    ("INVEST_CORP", "外商投资与公司注册"),
    ("HEALTH_QUARANTINE", "公共卫生与检疫要求"),
    ("GENERAL_POLICY", "综合监管与政策动态"),
]

NOISE_PATTERNS = [
    r"lottery", r"lucky\s*draw", r"lucky\s*receipt", r"training\s*course",
    r"workshop", r"seminar", r"blood\s*donation", r"football", r"sport",
    r"courtesy\s*call", r"congratulat", r"condolence",
    r"វិក្កយបត្រនាំសំណាង", r"ចាប់ឆ្នោត", r"វគ្គបណ្តុះបណ្តាល", r"សិក្ខាសាលា",
    r"ជំនួបសម្តែងការគួរសម"
]

P0_KEYWORDS = [
    "air service", "traffic right", "slot", "flight permit", "airworthiness",
    "aviation security", "tax rate", "withholding tax", "vat", "value added tax",
    "visa", "immigration", "customs duty", "foreign exchange", "work permit",
    "quota", "penalty", "mandatory", "deadline", "停飞", "罚款", "税率", "航权", "劳工证"
]


def _get_available_models(api_key: str) -> list:
    preferred = [
        "gemini-2.5-flash",
        "gemini-2.5-pro",
        "gemini-2.0-flash",
        "gemini-2.0-flash-lite",
        "gemini-3-flash-preview",
        "gemini-flash-latest",
    ]
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}"
        resp = requests.get(url, timeout=15)
        if resp.status_code == 200:
            models = resp.json().get("models", [])
            supported = []
            for m in models:
                if "generateContent" in m.get("supportedGenerationMethods", []):
                    name = m.get("name", "").replace("models/", "")
                    if name and "gemini" in name:
                        supported.append(name)
            ordered = [m for m in preferred if m in supported]
            for m in supported:
                if m not in ordered and "embedding" not in m and "imagen" not in m and "veo" not in m:
                    ordered.append(m)
            if ordered:
                return ordered[:5]
    except Exception:
        pass
    return preferred


def _call_gemini(prompt: str, api_key: str = "") -> str:
    key = (api_key or GEMINI_API_KEY or os.getenv("GEMINI_API_KEY", "")).strip()
    if not key:
        raise RuntimeError("Missing GEMINI_API_KEY environment variable")

    models = _get_available_models(key)
    last_err = None

    for model in models:
        endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.2,
                "responseMimeType": "application/json",
            },
        }
        for attempt in range(3):
            try:
                resp = requests.post(endpoint, json=payload, timeout=60)
                if resp.status_code == 200:
                    data = resp.json()
                    candidates = data.get("candidates", [])
                    if candidates:
                        parts = candidates[0].get("content", {}).get("parts", [])
                        if parts and "text" in parts[0]:
                            return parts[0]["text"]
                last_err = f"{model} HTTP {resp.status_code}: {resp.text[:250]}"
                if resp.status_code in (429, 500, 502, 503):
                    time.sleep(2 ** attempt)
                    continue
                break
            except Exception as exc:
                last_err = str(exc)
                time.sleep(1)

    raise RuntimeError(f"Gemini API call failed: {last_err}")


def _parse_json_obj(raw_text: str) -> dict:
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:].strip()
    data = json.loads(cleaned)
    if isinstance(data, list) and data:
        return data[0]
    if isinstance(data, dict):
        return data
    raise ValueError("Unexpected JSON structure from Gemini")


class RegulationAnalyzer:
    def __init__(self, api_key: str = "", *args, **kwargs):
        self.api_key = (api_key or GEMINI_API_KEY).strip()

    def is_actual_regulation(self, item: dict) -> tuple:
        title = (item.get("title_orig") or item.get("title") or "").strip()
        if not title:
            return False, "标题为空"
        lower_title = title.lower()
        for pat in NOISE_PATTERNS:
            if re.search(pat, lower_title, re.IGNORECASE):
                return False, f"命中非法规噪音关键词: {pat}"
        return True, "通过前置规则检查"

    def classify_and_score(self, item: dict) -> tuple:
        domain_id = item.get("domain_id", "GENERAL_POLICY")
        domain_name = item.get("domain_name", "综合监管与政策动态")
        text = f"{item.get('title_orig', '')} {item.get('raw_text', '')}".lower()

        if any(k in text for k in P0_KEYWORDS):
            return domain_id, domain_name, "P1", 75
        if any(k in text for k in ("prakas", "sub-decree", "notification", "circular", "instruction", "ប្រកាស", "អនុក្រឹត្យ", "សេចក្តីជូនដំណឹង")):
            return domain_id, domain_name, "P1", 65
        return domain_id, domain_name, "P2", 45

    def analyze_regulation(self, item: dict, change_type: str = "NEW", prev_text: str = None) -> dict:
        title_orig = item.get("title_orig") or item.get("title") or ""
        raw_text = (item.get("raw_text") or "")[:2000]
        source_name = item.get("source_name") or ""
        domain_name = item.get("domain_name") or "综合监管与政策动态"

        diff_instruction = ""
        if change_type == "UPDATED" and prev_text:
            diff_instruction = f"\n【旧版本原文参考】\n{prev_text[:1000]}\n请对比新旧版本，在 diff_summary 字段中说明核心修订变化。"

        prompt = f"""
你是中国国际航空（Air China）金边营业部的航空合规与法律分析专家。
请分析以下柬埔寨官方发布内容，判断其是否为正式法律法规/监管政策，并输出中文合规评估。

【信源部门】：{source_name}
【初步分类】：{domain_name}
【原文标题】：{title_orig}
【原文内容】：{raw_text}
{diff_instruction}

【严格甄别标准】
1. 若内容属于发票抽奖（Lucky Receipt）、常规培训班招生（Training Course）、研讨会报名、礼节性会见、体育慈善活动或纯网站导航目录，必须将 "is_regulatory" 设为 false。
2. 只有正式法令（Sub-Decree）、部级规章（Prakas）、官方通告（Notification）、指令（Instruction）、通函（Circular）或实质性政策/税率/民航/海关/劳工/外汇监管变更，才将 "is_regulatory" 设为 true。

请严格输出如下 JSON 对象（不要包含 Markdown 标记）：
{{
  "is_regulatory": true,
  "priority": "P0 或 P1 或 P2（严禁泛滥标P0，仅直接强制影响航权、适航安全、税率申报、边检签证、海关查验、外汇或外籍劳工证且违规受罚的硬性新规才标P0）",
  "title_zh": "准确流畅的中文公文标题",
  "summary_zh": "100-180字中文译述与核心条款提炼，必须基于原文真实内容，严禁套话",
  "impact_analysis": "针对驻柬航司营业部（航务、地面、财务税务、客货运、人事合规）的具体影响评估",
  "action_items": "1. 具体应对建议一；2. 具体应对建议二",
  "diff_summary": "若为修订版则概括新旧差异，首次收录则填：首次收录，暂无历史版本对比。"
}}
"""

        try:
            raw_resp = _call_gemini(prompt, api_key=self.api_key)
            ai = _parse_json_obj(raw_resp)
            is_reg = bool(ai.get("is_regulatory", True))
            ai_priority = ai.get("priority", "")
            if ai_priority in ("P0", "P1", "P2"):
                item["priority"] = ai_priority

            actions = ai.get("action_items", "")
            if isinstance(actions, list):
                actions = " ".join(f"{i+1}. {x}" for i, x in enumerate(actions))

            return {
                "is_regulatory": is_reg,
                "title_zh": ai.get("title_zh") or title_orig,
                "summary_zh": ai.get("summary_zh") or title_orig,
                "impact_analysis": ai.get("impact_analysis") or "建议相关业务部门结合原文评估适用性。",
                "action_items": actions or "1. 查阅原始公文确认生效时间；2. 核对现行内部操作流程。",
                "diff_summary": ai.get("diff_summary") or "首次收录，暂无历史版本对比。",
            }
        except Exception as exc:
            print(f"[WARNING] Gemini analyze_regulation failed: {exc}")
            item["priority"] = "P2"
            return {
                "is_regulatory": True,
                "title_zh": title_orig,
                "summary_zh": f"【AI接口异常，降级展示原文】{title_orig}（错误：{str(exc)[:100]}）",
                "impact_analysis": "请核查 GitHub Secrets 中的 GEMINI_API_KEY 配置与配额状态。",
                "action_items": "1. 核查 GEMINI_API_KEY 有效性；2. 点击原链接查阅官方公文。",
                "diff_summary": "首次收录（AI接口降级）。",
            }
