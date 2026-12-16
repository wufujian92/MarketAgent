import os
import json
import time
import requests

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()

VALID_DOMAINS = [
    "航权时刻与外航运营许可",
    "航空安全与安保适航",
    "机场运行与航务收费",
    "出入境边检与签证政策",
    "海关清关与航材货运",
    "税务申报与财政法规",
    "外汇管制与跨境结算",
    "劳工用工与外籍雇员许可",
    "旅客权益与数据隐私",
    "外商投资与公司注册",
    "公共卫生与检疫要求",
    "综合监管与政策动态",
]


def _call_gemini(prompt: str, api_key: str = "") -> str:
    key = (api_key or GEMINI_API_KEY or os.getenv("GEMINI_API_KEY", "")).strip()
    if not key:
        raise RuntimeError("Missing GEMINI_API_KEY environment variable")

    models = ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash"]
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
                last_err = f"{model} HTTP {resp.status_code}: {resp.text[:200]}"
                if resp.status_code in (429, 500, 502, 503):
                    time.sleep(2 ** attempt)
                    continue
                break
            except Exception as exc:
                last_err = str(exc)
                time.sleep(1)

    raise RuntimeError(f"Gemini API call failed: {last_err}")


def _extract_json_array(raw_text: str):
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:].strip()
    return json.loads(cleaned)


def analyze_items(items: list, api_key: str = "") -> list:
    if not items:
        return []

    batch_input = []
    for idx, item in enumerate(items):
        batch_input.append({
            "index": idx,
            "source": item.get("source") or item.get("source_name", ""),
            "default_domain": item.get("domain", "综合监管与政策动态"),
            "title": item.get("title", ""),
            "content_snippet": (item.get("raw_text") or item.get("content") or "")[:1200],
        })

    prompt = f"""
你是中国国际航空（Air China）金边营业部的航空合规与法律分析专家。
请审查以下从柬埔寨政府部门网站抓取的条目列表，完成严格筛选、中文翻译与驻柬航司合规评估。

【严格过滤规则】
1. 必须剔除（将 is_relevant 设为 false）：
   - 网站栏目导航词、联系方式、隐私声明、电子门户首页链接；
   - 税务抽奖活动（如 Lucky Receipt 发票抽奖）、慈善捐赠、礼节性会见、体育赛事、节日庆典；
   - 常规培训班招生通知（Training Course）、研讨会报名通知（不涉及强制性法规修订的）；
   - 与外资企业或航空运营完全无关的纯内政新闻。
2. 仅保留（将 is_relevant 设为 true）：
   - 正式法令（Sub-Decree）、部级规章（Prakas）、通告（Notification）、指令（Instruction）、通函（Circular）或实质性政策/税率/海关/民航/劳工/外汇监管变更。

【风险等级严格标准（严禁泛滥标为 P0）】
- P0（紧急预警）：仅限已经生效或即将生效、直接影响外航航权时刻、航空安全适航、税率/申报规则变更、出入境签证/边检强制新规、海关查验新规、外汇管制或外籍员工劳工证强制合规要求，且不遵守将导致罚款或停飞的硬性法规。
- P1（重点关注）：与航司运营、财务税务、劳动用工或跨境结算间接相关，需要业务部门评估适配的政策调整或指引。
- P2（常规跟踪）：一般性监管动态、宏观经济或行业常规公告，仅需存档知悉。

【输出格式要求】
请返回一个 JSON 数组，每个元素对应输入的一条记录，包含以下字段：
- "index": 整数，与输入 index 一致
- "is_relevant": 布尔值（true 或 false）
- "priority": 字符串，只能是 "P0"、"P1" 或 "P2"
- "domain": 字符串，从以下12个领域中选择最贴切的一个：{json.dumps(VALID_DOMAINS, ensure_ascii=False)}
- "doc_number": 字符串，提取文号（如 Prakas No. 123），无则填 "未标注文号"
- "chinese_title": 字符串，准确流畅的中文标题
- "summary": 字符串，100-180字中文译述与核心条款提炼（必须基于原文真实内容翻译提炼，严禁输出模板套话）
- "impact": 字符串，针对驻柬航司营业部（财务税务、地面运行、航务、客货运、人事合规）的具体影响评估
- "action_items": 字符串列表，2-3条具体可执行的合规应对建议

待分析数据：
{json.dumps(batch_input, ensure_ascii=False)}
"""

    results = []
    try:
        raw_response = _call_gemini(prompt, api_key=api_key)
        parsed_list = _extract_json_array(raw_response)
        parsed_map = {entry["index"]: entry for entry in parsed_list if isinstance(entry, dict) and "index" in entry}

        for idx, item in enumerate(items):
            ai = parsed_map.get(idx)
            if not ai:
                continue
            if not ai.get("is_relevant", False):
                continue

            priority = ai.get("priority", "P2")
            if priority not in ("P0", "P1", "P2"):
                priority = "P2"

            domain = ai.get("domain", item.get("domain", "综合监管与政策动态"))
            if domain not in VALID_DOMAINS:
                domain = item.get("domain", "综合监管与政策动态")

            actions = ai.get("action_items") or []
            if isinstance(actions, list):
                action_text = " ".join(f"{i+1}. {a}" for i, a in enumerate(actions))
            else:
                action_text = str(actions)

            title_cn = ai.get("chinese_title") or item.get("title", "")
            doc_num = ai.get("doc_number") or item.get("doc_number", "未标注文号")
            summary = ai.get("summary", "")
            impact = ai.get("impact", "")

            enriched = dict(item)
            enriched.update({
                "priority": priority,
                "severity": priority,
                "domain": domain,
                "category": domain,
                "doc_number": doc_num,
                "title_cn": title_cn,
                "chinese_title": title_cn,
                "summary": summary,
                "summary_cn": summary,
                "impact": impact,
                "airline_impact": impact,
                "action": action_text,
                "action_items": action_text,
            })
            results.append(enriched)

    except Exception as exc:
        print(f"[WARNING] Gemini regulatory analysis failed: {exc}")
        for item in items:
            fallback = dict(item)
            err_msg = f"【AI接口异常，已降级展示原文标题】{item.get('title', '')}（错误详情：{str(exc)[:100]}）"
            fallback.update({
                "priority": "P2",
                "severity": "P2",
                "title_cn": item.get("title", ""),
                "chinese_title": item.get("title", ""),
                "summary": err_msg,
                "summary_cn": err_msg,
                "impact": "请检查 GitHub Secrets 中的 GEMINI_API_KEY 配置与配额状态后重新运行工作流。",
                "airline_impact": "请检查 GitHub Secrets 中的 GEMINI_API_KEY 配置与配额状态后重新运行工作流。",
                "action": "1. 核查 GEMINI_API_KEY 有效性；2. 点击原链接查阅官方公文。",
                "action_items": "1. 核查 GEMINI_API_KEY 有效性；2. 点击原链接查阅官方公文。",
            })
            results.append(fallback)

    priority_order = {"P0": 0, "P1": 1, "P2": 2}
    results.sort(key=lambda x: priority_order.get(x.get("priority", "P2"), 9))
    return results


class RegulationAnalyzer:
    def __init__(self, api_key: str = "", *args, **kwargs):
        self.api_key = (api_key or GEMINI_API_KEY).strip()

    def analyze(self, items: list, *args, **kwargs) -> list:
        return analyze_items(items, api_key=self.api_key)

    def analyze_items(self, items: list, *args, **kwargs) -> list:
        return analyze_items(items, api_key=self.api_key)

    def analyze_batch(self, items: list, *args, **kwargs) -> list:
        return analyze_items(items, api_key=self.api_key)

    def analyze_item(self, item: dict, *args, **kwargs) -> dict:
        res = analyze_items([item], api_key=self.api_key)
        return res[0] if res else None
