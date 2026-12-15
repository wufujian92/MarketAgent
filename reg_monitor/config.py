"""
柬埔寨航空法规智能监测系统 - 12大监管域、优先级阈值与多源信源配置 (V1.0 + V2.0)
"""

from typing import Any, Dict, List

REQUEST_TIMEOUT = 25
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/128.0.0.0 Safari/537.36"
)

# 风险优先级评分阈值
PRIORITY_THRESHOLDS: Dict[str, int] = {
    "P0": 85,  # 紧急高危：直接影响航权、AOC/外航运营许可、航空安保禁令、重大税制或出入境突发性管制
    "P1": 70,  # 重点关注：税务申报/预提税调整、劳工社保(NSSF)新规、海关清关、机场收费或签证政策变更
    "P2": 50,  # 常规跟踪：一般行业通告、双边经贸协定、常规行政流程优化
    "P3": 0,   # 低优先级：背景参考动态
}

# 12 大航空与驻柬外资企业核心监管域定义
DOMAIN_DEFINITIONS: Dict[str, Dict[str, Any]] = {
    "AIR_RIGHTS_OPS": {
        "name": "航权时刻与外航运营许可",
        "base_score": 78,
        "keywords": [
            "air service", "traffic right", "foreign air operator", "faoc", "aoc",
            "flight permit", "charter", "schedule", "slot", "bilateral", "ssca",
            "civil aviation", "air transport", "route", "landing permit", "overflight",
        ],
    },
    "SAFETY_SECURITY": {
        "name": "航空安全与安保适航",
        "base_score": 80,
        "keywords": [
            "aviation safety", "security", "icao", "dangerous goods", "dgr",
            "airworthiness", "incident", "accident", "ccar", "safety directive",
            "screening", "cargo security", "maintenance", "icao audit",
        ],
    },
    "AIRPORT_FEES": {
        "name": "机场运行与航务收费",
        "base_score": 72,
        "keywords": [
            "airport", "techo", "pnh", "sai", "siem reap", "kos", "sihanoukville",
            "passenger service charge", "psc", "landing fee", "navigation fee",
            "ground handling", "terminal", "cambodia airports", "caic", "cats",
        ],
    },
    "TAX_FISCAL": {
        "name": "税务申报与财政法规",
        "base_score": 74,
        "keywords": [
            "tax", "gdt", "withholding tax", "wht", "vat", "value added tax",
            "income tax", "minimum tax", "patent tax", "e-filing", "tax audit",
            "fiscal", "mef", "ministry of economy and finance", "double taxation",
        ],
    },
    "CUSTOMS_CARGO": {
        "name": "海关清关与航材货运",
        "base_score": 70,
        "keywords": [
            "customs", "gdce", "tariff", "duty", "import", "export", "clearance",
            "air cargo", "aircraft parts", "spare parts", "asycuda", "manifest",
            "bonded", "excise", "certificate of origin",
        ],
    },
    "LABOR_NSSF": {
        "name": "劳工用工与社保合规",
        "base_score": 68,
        "keywords": [
            "labor", "labour", "mlvt", "minimum wage", "nssf", "social security",
            "work permit", "foreign employee", "quota", "employment contract",
            "severance", "seniority", "pension", "health care scheme", "holiday",
        ],
    },
    "IMMIGRATION_VISA": {
        "name": "出入境边检与签证政策",
        "base_score": 75,
        "keywords": [
            "immigration", "visa", "e-visa", "e-arrival", "border", "passport",
            "deportation", "inadmissible", "inad", "entry requirement", "quarantine",
            "gdi", "general department of immigration", "crew visa",
        ],
    },
    "FOREIGN_INVESTMENT": {
        "name": "外商投资与公司注册",
        "base_score": 62,
        "keywords": [
            "cdc", "investment", "qip", "moc", "ministry of commerce",
            "company registration", "annual declaration", "branch office",
            "representative office", "commercial enterprise", "license",
        ],
    },
    "FX_BANKING": {
        "name": "外汇管制与跨境结算",
        "base_score": 68,
        "keywords": [
            "nbc", "national bank of cambodia", "foreign exchange", "remittance",
            "repatriation", "currency", "riel", "usd", "bakong", "cross-border",
            "payment", "bank", "financial institution",
        ],
    },
    "PUBLIC_HEALTH": {
        "name": "公共卫生与检疫防控",
        "base_score": 70,
        "keywords": [
            "ministry of health", "moh", "quarantine", "epidemic", "vaccine",
            "health declaration", "infectious", "sanitation", "aircraft disinsection",
        ],
    },
    "CONSUMER_DATA": {
        "name": "旅客权益与数据隐私",
        "base_score": 60,
        "keywords": [
            "consumer protection", "passenger rights", "refund", "delay",
            "data protection", "privacy", "cybersecurity", "personal data",
            "digital", "mptc", "telecommunication",
        ],
    },
    "GENERAL": {
        "name": "综合监管与政策动态",
        "base_score": 50,
        "keywords": [
            "royal decree", "sub-decree", "prakas", "circular", "notification",
            "regulation", "compliance", "ministry", "government",
        ],
    },
}

# 用于初筛高相关性条目的关键词全集
ALL_RELEVANT_KEYWORDS: List[str] = sorted(
    {
        kw
        for cfg in DOMAIN_DEFINITIONS.values()
        for kw in cfg.get("keywords", [])
    }
)

# 柬埔寨官方监管信源列表
OFFICIAL_SOURCES: List[Dict[str, Any]] = [
    {
        "id": "SSCA",
        "name": "柬埔寨民航国务秘书处 (SSCA)",
        "url": "https://www.civilaviation.gov.kh/",
        "default_domain": "AIR_RIGHTS_OPS",
        "strict_keyword_filter": False,
        "enabled": True,
    },
    {
        "id": "MEF",
        "name": "柬埔寨财经部 (MEF)",
        "url": "https://mef.gov.kh/",
        "default_domain": "TAX_FISCAL",
        "strict_keyword_filter": True,
        "enabled": True,
    },
    {
        "id": "GDT",
        "name": "柬埔寨国家税务总局 (GDT)",
        "url": "https://www.tax.gov.kh/en",
        "default_domain": "TAX_FISCAL",
        "strict_keyword_filter": True,
        "enabled": True,
    },
    {
        "id": "GDCE",
        "name": "柬埔寨海关总署 (GDCE)",
        "url": "https://customs.gov.kh/en",
        "default_domain": "CUSTOMS_CARGO",
        "strict_keyword_filter": True,
        "enabled": True,
    },
    {
        "id": "MLVT",
        "name": "柬埔寨劳工与职业培训部 (MLVT)",
        "url": "https://www.mlvt.gov.kh/",
        "default_domain": "LABOR_NSSF",
        "strict_keyword_filter": True,
        "enabled": True,
    },
    {
        "id": "CDC",
        "name": "柬埔寨发展理事会 (CDC)",
        "url": "https://cdc.gov.kh/",
        "default_domain": "FOREIGN_INVESTMENT",
        "strict_keyword_filter": True,
        "enabled": True,
    },
    {
        "id": "MOC",
        "name": "柬埔寨商业部 (MoC)",
        "url": "https://www.moc.gov.kh/",
        "default_domain": "FOREIGN_INVESTMENT",
        "strict_keyword_filter": True,
        "enabled": True,
    },
    {
        "id": "NBC",
        "name": "柬埔寨国家银行 (NBC)",
        "url": "https://www.nbc.gov.kh/english/",
        "default_domain": "FX_BANKING",
        "strict_keyword_filter": True,
        "enabled": True,
    },
]

# 当 GDT 等高防护官网触发 WAF 拦截时的自动兜底监控通道
GDT_FALLBACK_SOURCES: List[Dict[str, Any]] = [
    {
        "id": "GDT_FB_KT",
        "name": "高棉时报财经税务解读 (GDT兜底)",
        "url": "https://www.khmertimeskh.com/category/business/feed/",
        "default_domain": "TAX_FISCAL",
        "enabled": True,
    },
    {
        "id": "GDT_FB_DFDL",
        "name": "DFDL 柬埔寨税务与法律动态 (GDT兜底)",
        "url": "https://www.dfdl.com/feed/",
        "default_domain": "TAX_FISCAL",
        "enabled": True,
    },
]
