# -*- coding: utf-8 -*-
"""
柬埔寨航空业法律法规情报监测系统 - 配置与12大领域词库
"""

from __future__ import annotations

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
REG_PDF_DIR = DATA_DIR / "reg_pdfs"
REPORTS_DIR = BASE_DIR / "reports"
DOCS_DIR = BASE_DIR / "docs"
REG_DOCS_DIR = DOCS_DIR / "regulatory"
REG_FILES_DIR = REG_DOCS_DIR / "files"

for _d in (DATA_DIR, REG_PDF_DIR, REPORTS_DIR, DOCS_DIR, REG_DOCS_DIR, REG_FILES_DIR):
    _d.mkdir(parents=True, exist_ok=True)

DB_PATH = DATA_DIR / "regulations.db"
LEDGER_XLSX_PATH = REPORTS_DIR / "cambodia_aviation_regulations_ledger.xlsx"

# 12 个一级法规监测领域及三语关键词库（高棉语 / 英文 / 中文）
REGULATORY_DOMAINS: list[dict] = [
    {
        "id": 1,
        "name": "民航法律法规与行业监管",
        "weight": 25,
        "keywords": [
            "ssca", "civil aviation", "air operator", "aoc", "traffic rights",
            "flight approval", "slot", "airworthiness", "aviation safety",
            "ប្រកាស", "អាកាសចរណ៍ស៊ីវិល", "សុវត្ថិភាពអាកាសចរណ៍",
            "民航", "航空经营许可", "航权", "航班审批", "航班时刻", "航空安全", "适航", "运营规范", "民航收费",
        ],
    },
    {
        "id": 2,
        "name": "机场管理与地面服务",
        "weight": 22,
        "keywords": [
            "techo international airport", "kti", "sai", "kos", "pnh",
            "airport charge", "ground handling", "terminal", "cambodia airports", "caic",
            "អាកាសយានដ្ឋានអន្តរជាតិតេជោ", "សេវាកម្មដី",
            "德崇国际机场", "暹粒吴哥国际机场", "西哈努克国际机场", "机场收费", "地面服务", "机场运营", "航站楼",
        ],
    },
    {
        "id": 3,
        "name": "税务与财务法规",
        "weight": 20,
        "keywords": [
            "gdt", "general department of taxation", "vat", "withholding tax",
            "corporate income tax", "salary tax", "e-invoice", "tax incentive", "tax audit",
            "អគ្គនាយកដ្ឋានពន្ធដារ", "ពន្ធលើប្រាក់ចំណូល", "អាករលើតម្លៃបន្ថែម",
            "税务", "增值税", "企业所得税", "预提税", "个人所得税", "税务申报", "电子发票", "税收优惠", "税务稽查", "退税",
        ],
    },
    {
        "id": 4,
        "name": "劳动用工与社会保障",
        "weight": 18,
        "keywords": [
            "mlvt", "labour law", "labor law", "minimum wage", "work permit",
            "foreign employee", "nssf", "social security", "severance", "overtime",
            "ក្រសួងការងារ", "បេឡាជាតិសន្តិសុខសង្គម", "បណ្ណការងារ", "ប្រាក់ឈ្នួលអប្បបរមា",
            "劳动法", "最低工资", "工作许可", "劳动合同", "加班", "解雇补偿", "社保", "工伤保险",
        ],
    },
    {
        "id": 5,
        "name": "海关、进出口与航空货运",
        "weight": 20,
        "keywords": [
            "gdce", "customs", "air cargo", "freight", "customs clearance",
            "import", "export", "dangerous goods", "warehouse", "customs broker", "asycuda",
            "អគ្គនាយកដ្ឋានគយ", "ទំនិញតាមផ្លូវអាកាស", "នីតិវិធីគយ",
            "海关", "航空货运", "货物申报", "进出口", "清关", "危险品", "货物仓储", "海关代理",
        ],
    },
    {
        "id": 6,
        "name": "外汇、银行及跨境资金管理",
        "weight": 18,
        "keywords": [
            "nbc", "national bank of cambodia", "riel", "khr", "usd",
            "cross-border", "remittance", "foreign exchange", "aml", "bakong",
            "ធនាគារជាតិនៃកម្ពុជា", "ប្រាក់រៀល", "ប្តូរប្រាក់", "ប្រឆាំងការសម្អាតប្រាក់",
            "外汇", "瑞尔", "美元", "跨境汇款", "资金结算", "银行手续费", "反洗钱",
        ],
    },
    {
        "id": 7,
        "name": "消费者权益与航空销售",
        "weight": 16,
        "keywords": [
            "consumer protection", "e-commerce law", "ticket", "refund",
            "flight delay", "flight cancellation", "passenger complaint", "travel agent", "cata", "iata",
            "កិច្ចការពារអ្នកប្រើប្រាស់", "ពាណិជ្ជកម្មតាមប្រព័ន្ធអេឡិចត្រូនិក",
            "消费者保护", "电子商务法", "机票销售", "退票", "改签", "航班取消", "航班延误", "旅客投诉", "代理人",
        ],
    },
    {
        "id": 8,
        "name": "出入境、签证与边境管理",
        "weight": 22,
        "keywords": [
            "immigration", "visa", "e-visa", "e-arrival", "cambodia e-arrival",
            "visa free", "visa exemption", "deportation", "entry denied", "passenger manifest",
            "អន្តោប្រវេសន៍", "ទិដ្ឋាការ", "អេឡិចត្រូនិក",
            "出入境", "签证", "免签", "电子签证", "电子入境卡", "旅客资料", "拒绝入境", "遣返",
        ],
    },
    {
        "id": 9,
        "name": "航空安保与公共安全",
        "weight": 25,
        "keywords": [
            "icao", "aviation security", "avsec", "airport security", "lithium battery",
            "notam", "airspace", "no-fly", "public health", "quarantine",
            "សន្តិសុខអាកាសចរណ៍", "ដែនអាកាស", "សុខភាពសាធារណៈ",
            "航空安保", "机场安全", "锂电池", "空域限制", "禁飞", "公共卫生",
        ],
    },
    {
        "id": 10,
        "name": "商业经营、合同与外资管理",
        "weight": 15,
        "keywords": [
            "moc", "ministry of commerce", "cdc", "foreign enterprise", "branch office",
            "commercial registration", "lease", "commercial contract", "arbitration", "insurance",
            "ក្រសួងពាណិជ្ជកម្ម", "ក្រុមប្រឹក្សាអភិវឌ្ឍន៍កម្ពុជា", "ចុះបញ្ជីពាណិជ្ជកម្ម",
            "外资企业", "营业机构", "商业登记", "办公租赁", "商业合同", "商业纠纷", "保险",
        ],
    },
    {
        "id": 11,
        "name": "数据保护与网络安全",
        "weight": 16,
        "keywords": [
            "personal data", "data protection", "cybersecurity", "cybercrime",
            "cross-border data", "data breach", "privacy", "mptc",
            "ការការពារទិន្នន័យ", "សន្តិសុខសាយប័រ", "ក្រសួងប្រៃសណីយ៍",
            "个人信息", "数据保护", "网络安全", "数据跨境", "数据泄露", "网络攻击",
        ],
    },
    {
        "id": 12,
        "name": "国家政策、国际关系与突发事件",
        "weight": 18,
        "keywords": [
            "mfaic", "royal decree", "sub-decree", "anukret", "prakas", "china-cambodia",
            "asean open skies", "bilateral air", "border", "emergency", "state visit",
            "ព្រះរាជក្រឹត្យ", "អនុក្រឹត្យ", "សេចក្តីជូនដំណឹង", "អាស៊ាន",
            "政府政策", "中柬关系", "东盟航空", "国际航空协定", "边境局势", "突发事件",
        ],
    },
]

# 官方监测信源 + GDT WAF 拦截后的替代补充监测源
MONITOR_SOURCES: list[dict] = [
    {
        "code": "SSCA",
        "name": "柬埔寨民航国务秘书处 (SSCA)",
        "url": "https://civilaviation.gov.kh",
        "source_type": "official",
        "default_lang": "EN/KH",
        "authority_score": 25,
    },
    {
        "code": "GDCE",
        "name": "柬埔寨海关总署 (GDCE)",
        "url": "https://customs.gov.kh",
        "source_type": "official",
        "default_lang": "KH/EN",
        "authority_score": 22,
    },
    {
        "code": "MLVT",
        "name": "柬埔寨劳工与职业培训部 (MLVT)",
        "url": "https://mlvt.gov.kh",
        "source_type": "official",
        "default_lang": "KH/EN",
        "authority_score": 22,
    },
    {
        "code": "NBC",
        "name": "柬埔寨国家银行 (NBC)",
        "url": "https://nbc.gov.kh",
        "source_type": "official",
        "default_lang": "KH/EN",
        "authority_score": 22,
    },
    {
        "code": "NTR",
        "name": "柬埔寨国家贸易信息库 (NTR)",
        "url": "https://cambodiantr.gov.kh",
        "source_type": "official",
        "default_lang": "KH/EN",
        "authority_score": 20,
    },
    {
        "code": "CDC",
        "name": "柬埔寨发展理事会 (CDC)",
        "url": "https://cdc.gov.kh",
        "source_type": "official",
        "default_lang": "EN/KH",
        "authority_score": 20,
    },
    {
        "code": "MFAIC",
        "name": "柬埔寨外交与国际合作部 (MFAIC)",
        "url": "https://mfaic.gov.kh",
        "source_type": "official",
        "default_lang": "EN/KH",
        "authority_score": 20,
    },
    {
        "code": "GDT",
        "name": "柬埔寨税务总局 (GDT)",
        "url": "https://tax.gov.kh",
        "source_type": "official",
        "default_lang": "KH/EN",
        "authority_score": 22,
        "waf_fallback_note": "GDT官网存在WAF访问限制，已自动启用NTR/CDC及四大税务快讯替代监测（标注待核实）",
    },
    # 替代补充监测源（RSS 检索官方公告转发及四大税务/法律快讯，严禁直接当作已生效法律）
    {
        "code": "ALT_GDT_RSS",
        "name": "GDT税务与财经政策替代监测 (Google News 权威源)",
        "url": "https://google.com",
        "source_type": "rss_supplement",
        "default_lang": "EN",
        "authority_score": 14,
    },
    {
        "code": "ALT_ADVISORY_RSS",
        "name": "专业机构法律税务快讯 (KPMG/PwC/Deloitte/DFDL)",
        "url": "https://google.com",
        "source_type": "advisory",
        "default_lang": "EN",
        "authority_score": 10,
    },
]

# 公开可调整的五维风险评分标准（满分 100 分）
# 总分 >= 80 -> 红色 P0；60-79 -> 橙色 P1；35-59 -> 黄色 P2；< 35 -> 蓝色 P3
RISK_SCORING_RULES = {
    "thresholds": {
        "P0": 80,
        "P1": 60,
        "P2": 35,
        "P3": 0,
    },
    "dimensions": {
        "legal_authority": "法律效力与正式程度（0-25分：皇家法令/法令25分，部级Prakas20分，官方通知15分，草案10分，机构解读/新闻8分）",
        "airline_applicability": "对外国航司适用程度（0-25分：直接规范外航运营/航权/机场/客货运25分，适用于在柬注册分支机构18分，通用商业规则12分，仅限本土企业5分）",
        "office_impact": "对金边营业部业务影响（0-20分：直接影响航班运行/票务销售/税务/社保核心流程18-20分，一般行政影响10-15分，轻微影响0-8分）",
        "financial_exposure": "潜在经济与合规损失（0-15分：涉及大额税费/罚金/滞纳金或停航风险12-15分，中等成本调整6-11分，无直接财务影响0-5分）",
        "urgency": "执行时间紧迫程度（0-15分：立即生效或15日内截止申报13-15分，30-60日内生效8-12分，长期或未定0-7分）",
    },
}

