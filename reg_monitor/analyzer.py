# -*- coding: utf-8 -*-
"""柬埔寨法规监测分析器：中文标题校验、事件降级、相关性判断与差异化行动建议。"""
import json
import os
import re
from difflib import SequenceMatcher
import requests

AIRLINE_DOMAINS = [
    "航空安全与安保", "航权时刻与运营许可", "机场运行与收费", "税务与财政",
    "海关与货运", "劳动与人事", "公司运营与投资", "旅客权益与数据",
]
EVENT_PATTERNS = [
    r"\btraining\b", r"\bworkshop\b", r"\bseminar\b", r"\bwebinar\b",
    r"\blucky\s+draw\b", r"\blottery\b", r"\bprize\b", r"\bceremony\b",
    r"\bconference\b", r"\bmeeting\b", r"\bdelegation\b", r"\bcourtesy\s+call\b",
    r"វគ្គបណ្តុះបណ្តាល", r"សិក្ខាសាលា", r"ចាប់រង្វាន់", r"ពិធី",
]
NAV_TITLES = {
    "taxpayers", "home", "about", "about us", "contact", "news", "events",
    "publications", "services", "statistics", "login", "search", "menu",
    "read more", "view all", "tax types briefly", "e-tax portal",
}
DOMAIN_RULES = [
    ("税务与财政", ("tax", "vat", "withholding", "income tax", "gdt", "mef", "ពន្ធ")),
    ("海关与货运", ("customs", "gdce", "cargo", "freight", "import", "export", "គយ")),
    ("劳动与人事", ("labor", "labour", "mlvt", "nssf", "work permit", "employment", "ការងារ")),
    ("航空安全与安保", ("aviation safety", "security", "dangerous goods", "airworthiness", "icao", "អាកាសចរណ៍")),
    ("航权时刻与运营许可", ("air operator", "flight permit", "traffic right", "slot", "overflight", "route")),
    ("机场运行与收费", ("airport", "landing fee", "navigation fee", "ground handling", "terminal")),
    ("外汇与跨境结算", ("exchange", "remittance", "bank", "payment", "nbc")),
    ("旅客权益与数据", ("passenger rights", "consumer", "privacy", "personal data", "refund", "cybersecurity")),
]
FORMAL_TYPES = {"LAW", "ROYAL_DECREE", "SUB_DECREE", "PRAKAS", "CIRCULAR", "NOTIFICATION", "OFFICIAL_DOCUMENT"}

def _norm(s):
    return re.sub(r"[^a-z0-9\u1780-\u17ff\u4e00-\u9fff]+", "", (s or "").lower())

def _title_similarity(a, b):
    a, b = _norm(a), _norm(b)
    return SequenceMatcher(None, a, b).ratio() if a and b else 0.0

def deduplicate_items(items, existing_keys=None):
    existing_keys = existing_keys or set()
    seen, doc_seen, kept = set(), set(), []
    for item in items:
        url = item.get("normalized_url") or item.get("url", "").strip().lower()
        doc = (item.get("doc_number") or "").strip().lower()
        src = (item.get("source_id") or "").strip().lower()
        title = item.get("title", "")
        if (url and (url in seen or url in existing_keys)) or (doc and f"{src}:{doc}" in doc_seen):
            continue
        if any(_title_similarity(title, x.get("title", "")) >= 0.91 for x in kept):
            continue
        if url:
            seen.add(url)
        if doc:
            doc_seen.add(f"{src}:{doc}")
        kept.append(item)
    return kept, len(items) - len(kept)

class RegulatoryAnalyzer:
    def __init__(self):
        self.api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        self.model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")

    @staticmethod
    def _is_event(item):
        text = f"{item.get('title','')} {item.get('raw_text','')[:1200]}".lower()
        return item.get("doc_type") == "TRAINING_OR_EVENT" or any(re.search(p, text, re.I) for p in EVENT_PATTERNS)

    @staticmethod
    def _domain(item):
        text = f"{item.get('title','')} {item.get('raw_text','')[:1800]}".lower()
        for domain, kws in DOMAIN_RULES:
            if any(k in text for k in kws):
                return domain
        return "综合监管与政策动态"

    @staticmethod
    def _chinese_title(item, ai_title=""):
        """AI标题只有在确认为中文时才采用；否则用规则生成可读中文标题。"""
        candidate = (ai_title or "").strip()
        has_khmer = bool(re.search(r"[\u1780-\u17ff]", candidate))
        latin_words = re.findall(r"[A-Za-z]{3,}", candidate)
        if candidate and not has_khmer and len(latin_words) <= 1 and re.search(r"[\u4e00-\u9fff]", candidate):
            return candidate[:100]
        text = f"{item.get('title','')} {item.get('raw_text','')[:500]}".lower()
        source = item.get("source_name", "柬埔寨监管机构")
        doc_type = item.get("doc_type", "POLICY_NEWS")
        domain = RegulatoryAnalyzer._domain(item)
        if RegulatoryAnalyzer._is_event(item):
            if any(k in text for k in ("lucky draw", "lottery", "ចាប់រង្វាន់")):
                subject = "税务发票抽奖活动"
            elif any(k in text for k in ("training", "វគ្គបណ្តុះបណ្តាល")):
                subject = "业务培训活动"
            else:
                subject = "行业交流活动"
            return f"{source}关于{subject}的活动信息"
        type_map = {
            "LAW": "法律", "ROYAL_DECREE": "王令", "SUB_DECREE": "次级法令",
            "PRAKAS": "部长令", "CIRCULAR": "通告", "NOTIFICATION": "通知",
            "OFFICIAL_DOCUMENT": "官方文件", "POLICY_NEWS": "政策动态",
        }
        subject_map = {
            "税务与财政": "税务申报与财政管理", "海关与货运": "海关监管与货运管理",
            "劳动与人事": "劳动用工与社会保障", "航空安全与安保": "航空安全与安保",
            "航权时刻与运营许可": "航空运营许可与航权管理", "机场运行与收费": "机场运行与收费",
            "旅客权益与数据": "旅客权益与数据保护", "外汇与跨境结算": "外汇与跨境结算",
            "综合监管与政策动态": "相关监管事项",
        }
        return f"{source}{type_map.get(doc_type, '监管动态')}：{subject_map.get(domain, '相关监管事项')}"

    @staticmethod
    def _action(item, priority, domain, event, complete):
        if event:
            return "本条属于培训、宣传或一般活动信息，不构成已识别的强制性合规变更；仅在主题与营业部岗位相关且有参训需求时转行政/财务岗评估，默认不安排整改。"
        if not complete:
            return "当前未取得可核验的正文或附件。请先打开官方原文/下载附件，确认文件性质、适用对象、发布日期及生效日期；在核实前不据此变更操作流程。"
        actions = {
            "税务与财政": "转财务岗核对税种、申报主体、申报周期、税率/计算口径及执行日期；仅在条款确实适用于本营业部时更新税务日历和申报操作清单。",
            "海关与货运": "转货运及地面操作岗位核对适用货物、申报资料、清关责任方和实施日期；确认影响现有货运流程后再修订操作指引。",
            "劳动与人事": "转人事/行政岗核对适用员工类别、许可或社保义务、办理时限及过渡安排；确认适用后更新人员台账和办理提醒。",
            "航空安全与安保": "立即转航务/安全负责人核对指令适用范围、强制执行要求和生效时间；如涉及运行限制，按公司安全管理程序升级报告。",
            "航权时刻与运营许可": "转航务/销售负责人核对航权、航班计划、许可条件及申报期限；确认适用后同步调整运行和销售安排。",
            "机场运行与收费": "转机场协调及财务岗位核对收费项目、计费标准、适用机场和执行日期；与机场/地服账单核对后更新预算及结算参数。",
            "旅客权益与数据": "转客运/客服及信息岗位核对适用旅客场景、告知/留存义务和执行日期；确认影响后更新服务话术及数据处理流程。",
            "外汇与跨境结算": "转财务岗核对适用交易、币种、申报/结算要求及生效日期；确认涉及现有收付款后再调整结算操作。",
        }
        return actions.get(domain, "由对应业务负责人核对文件适用对象、强制性要求和实施日期；确认与营业部现行业务直接相关后，再提出具体流程调整。")

    def _fallback(self, item):
        event = self._is_event(item)
        domain = self._domain(item)
        complete = bool(item.get("content_complete") and len(item.get("raw_text", "")) >= 120)
        doc_type = item.get("doc_type", "POLICY_NEWS")
        text = f"{item.get('title','')} {item.get('raw_text','')}".lower()
        relevant = domain != "综合监管与政策动态" or item.get("source_id") == "SSCA"
        if event:
            priority = "P3"
        elif not relevant:
            priority = "P3"
        elif any(x in text for x in ("immediate effect", "effective immediately", "safety directive", "flight suspension", "air operator certificate")):
            priority = "P0"
        elif doc_type in {"LAW", "ROYAL_DECREE", "SUB_DECREE", "PRAKAS"}:
            priority = "P1"
        elif doc_type in {"CIRCULAR", "NOTIFICATION", "OFFICIAL_DOCUMENT"}:
            priority = "P2"
        else:
            priority = "P3"
        if not complete:
            summary = "未取得足以核验的正文内容。当前仅能确认官方页面出现相关标题/链接，不能据此认定存在新义务或推断具体条款。"
            verify = "正文未获取，待人工核实"
        else:
            raw = re.sub(r"\s+", " ", item.get("raw_text", "")).strip()
            summary = f"已抓取正文片段（约{len(raw)}字符），但尚未完成逐条法律条款核验。请以官方原文为准。"
            verify = "已获取正文，待条款核验"
        return {
            "cn_title": self._chinese_title(item), "doc_category_cn": self._map_doc_type_cn(doc_type),
            "doc_number": item.get("doc_number") or "待核实",
            "publish_date": item.get("publish_date") or "待核实", "effective_date": "待核实",
            "priority": priority, "domain": domain, "is_airline_relevant": relevant,
            "core_summary": summary, "ca_impact": "目前不能仅凭页面标题确认对驻柬航空公司业务产生直接影响；须结合文件适用对象及营业部实际业务核验。",
            "action_required": self._action(item, priority, domain, event, complete),
            "verification_status": verify, "is_event": event,
        }

    @staticmethod
    def _map_doc_type_cn(doc_type):
        return {
            "LAW": "法律", "ROYAL_DECREE": "王令", "SUB_DECREE": "次级法令",
            "PRAKAS": "部长令", "CIRCULAR": "通告", "NOTIFICATION": "官方通知",
            "OFFICIAL_DOCUMENT": "官方文件", "TRAINING_OR_EVENT": "培训/活动信息",
            "POLICY_NEWS": "政策动态",
        }.get(doc_type, "政策动态")

    def analyze_item(self, item):
        fallback = self._fallback(item)
        # 活动信息不调用AI定级，避免培训/抽奖/会议被误判为P0/P1。
        if fallback["is_event"] or not self.api_key:
            return fallback
        raw_text = (item.get("raw_text") or "")[:5000]
        if len(raw_text) < 120:
            return fallback
        prompt = f"""你是柬埔寨法规情报分析员。只依据下列官方页面正文，不得推测。
返回JSON字段：cn_title,doc_category_cn,doc_number,publish_date,effective_date,priority,domain,is_airline_relevant,core_summary,ca_impact,action_required,verification_status。
规则：
1) cn_title必须是简体中文；不得输出英文或高棉文原题。不能可靠翻译时写“{fallback['cn_title']}”。
2) 培训、抽奖、会议、庆典、宣传活动一律P3，不得列为法规或合规预警。
3) 正文没有明确写明的生效日期、文号必须写“待核实”，不得推断。
4) 只有存在明确强制义务且适用于航空公司/在柬经营企业时才可评P0/P1；普通培训、导航页、一般新闻P3。
5) core_summary必须概括实际正文条款；不得用“已捕获原文内容”代替摘要。
6) action_required必须结合本条具体主题给出一个动作，不得重复通用口号；无实质影响写明“暂不需要调整流程”。
发布机构：{item.get('source_name')}
标题：{item.get('title')}
文件类型：{item.get('doc_type')}
页面正文：{raw_text}
本地初判领域：{fallback['domain']}
"""
        endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent?key={self.api_key}"
        payload = {"contents":[{"parts":[{"text":prompt}]}],
                   "generationConfig":{"temperature":0.1,"responseMimeType":"application/json"}}
        try:
            r = requests.post(endpoint, json=payload, timeout=25)
            r.raise_for_status()
            out = r.json()["candidates"][0]["content"]["parts"][0]["text"]
            out = re.sub(r"^```(?:json)?\s*|\s*```$", "", out.strip(), flags=re.I)
            ai = json.loads(out)
            result = {**fallback, **ai}
            result["cn_title"] = self._chinese_title(item, ai.get("cn_title", ""))
            if result.get("effective_date") in ("", None, "未注明", "未提及"):
                result["effective_date"] = "待核实"
            if result.get("priority") not in ("P0", "P1", "P2", "P3"):
                result["priority"] = fallback["priority"]
            if result.get("domain") not in AIRLINE_DOMAINS:
                result["domain"] = fallback["domain"]
            result["is_event"] = False
            return result
        except Exception as exc:
            print(f"[Analyzer] AI分析失败，使用规则结果：{exc}", flush=True)
            return fallback
