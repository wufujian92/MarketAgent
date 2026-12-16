import hashlib
import re
import time
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

import requests
import urllib3
from bs4 import BeautifulSoup

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,km;q=0.8",
}

REGULATORY_SOURCES = [
    {
        "source_id": "SSCA",
        "source_name": "柬埔寨民航国务秘书处 (SSCA)",
        "domain_id": "AVIATION_OPS",
        "domain_name": "航权时刻与外航运营许可",
        "urls": [
            "https://www.civilaviation.gov.kh/",
            "https://www.civilaviation.gov.kh/legislation-regulations-publication/",
        ],
    },
    {
        "source_id": "GDT",
        "source_name": "柬埔寨国家税务总局 (GDT)",
        "domain_id": "TAX_FISCAL",
        "domain_name": "税务申报与财政法规",
        "urls": [
            "https://www.tax.gov.kh/en/all-categories",
            "https://www.tax.gov.kh/en",
        ],
    },
    {
        "source_id": "GDCE",
        "source_name": "柬埔寨海关总署 (GDCE)",
        "domain_id": "CUSTOMS_CARGO",
        "domain_name": "海关清关与航材货运",
        "urls": [
            "https://customs.gov.kh/en/laws-and-regulations",
            "https://customs.gov.kh/en/news",
        ],
    },
    {
        "source_id": "MEF",
        "source_name": "柬埔寨财经部 (MEF)",
        "domain_id": "TAX_FISCAL",
        "domain_name": "税务申报与财政法规",
        "urls": [
            "https://mef.gov.kh/",
        ],
    },
    {
        "source_id": "MLVT",
        "source_name": "柬埔寨劳工与职业培训部 (MLVT)",
        "domain_id": "LABOR_PERMIT",
        "domain_name": "劳工用工与外籍雇员许可",
        "urls": [
            "https://www.mlvt.gov.kh/",
        ],
    },
    {
        "source_id": "MoC",
        "source_name": "柬埔寨商业部 (MoC)",
        "domain_id": "INVEST_CORP",
        "domain_name": "外商投资与公司注册",
        "urls": [
            "https://www.moc.gov.kh/",
        ],
    },
    {
        "source_id": "NBC",
        "source_name": "柬埔寨国家银行 (NBC)",
        "domain_id": "FX_SETTLEMENT",
        "domain_name": "外汇管制与跨境结算",
        "urls": [
            "https://www.nbc.gov.kh/english/news_and_events/news.php",
        ],
    },
    {
        "source_id": "CDC",
        "source_name": "柬埔寨发展理事会 (CDC)",
        "domain_id": "INVEST_CORP",
        "domain_name": "外商投资与公司注册",
        "urls": [
            "https://cdc.gov.kh/",
        ],
    },
]

NAV_BLACKLIST_EXACT = {
    "home", "about", "about us", "contact", "contact us", "privacy policy",
    "terms of use", "faq", "faqs", "sitemap", "login", "register", "search",
    "read more", "view all", "more", "download", "laws & regulations",
    "legislation regulations & publication", "e-library & resources",
    "security & safety", "customs procedures", "asean tariff finder",
    "focal point of gdce", "personnel licenses", "taxpayers",
    "sub-decree", "circular", "tax types briefly", "gdt e-tax portal",
    "news", "events", "announcements", "notifications", "publications",
    "english", "khmer", "ភាសាខ្មែរ", "[email protected]"
}

NON_REGULATORY_KEYWORDS = [
    "lottery", "lucky draw", "lucky receipt", "training course", "workshop",
    "seminar", "blood donation", "sport", "football", "celebration",
    "congratulation", "condolence", "courtesy call", "welcome",
    "វិក្កយបត្រនាំសំណាង", "ចាប់ឆ្នោត", "វគ្គបណ្តុះបណ្តាល", "សិក្ខាសាលា",
    "ជំនួបសម្តែងការគួរសម"
]


def is_valid_regulatory_title(title: str, url: str) -> bool:
    if not title or not url:
        return False
    clean_title = re.sub(r"\s+", " ", title).strip()
    lower_title = clean_title.lower()
    lower_url = url.lower()

    if "@" in clean_title or lower_url.startswith(("mailto:", "tel:", "javascript:", "#")):
        return False

    if lower_title in NAV_BLACKLIST_EXACT:
        return False

    if len(clean_title) < 12 and not lower_url.endswith(".pdf"):
        return False

    if len(clean_title.split()) <= 2 and not lower_url.endswith(".pdf") and not any("\u1780" <= ch <= "\u17ff" for ch in clean_title):
        return False

    for kw in NON_REGULATORY_KEYWORDS:
        if kw in lower_title:
            return False

    parsed = urlparse(url)
    path = parsed.path.rstrip("/")
    if path in ("", "/en", "/km", "/english", "/contact", "/contact-us", "/about", "/privacy-policy"):
        return False

    return True


def extract_doc_number(title: str) -> str:
    patterns = [
        r"(Prakas\s*No\.?\s*[\w\-/\.]+)",
        r"(Sub-Decree\s*No\.?\s*[\w\-/\.]+)",
        r"(Notification\s*No\.?\s*[\w\-/\.]+)",
        r"(Circular\s*No\.?\s*[\w\-/\.]+)",
        r"(Instruction\s*No\.?\s*[\w\-/\.]+)",
        r"(No\.?\s*\d+[\w\-/\.]+)",
    ]
    for pat in patterns:
        m = re.search(pat, title, re.IGNORECASE)
        if m:
            return m.group(1).strip()
    return ""


def detect_lang(text: str) -> str:
    if any("\u1780" <= ch <= "\u17ff" for ch in text):
        return "km"
    if any("\u4e00" <= ch <= "\u9fff" for ch in text):
        return "zh"
    return "en"


def fetch_article_detail(url: str) -> str:
    if url.lower().endswith(".pdf"):
        return f"PDF 官方公文附件：{url}"
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15, verify=False)
        if resp.status_code != 200:
            return ""
        soup = BeautifulSoup(resp.text, "html.parser")
        for tag in soup(["script", "style", "nav", "header", "footer", "aside"]):
            tag.decompose()
        main_node = soup.find("article") or soup.find("main") or soup.body
        if not main_node:
            return ""
        text = re.sub(r"\s+", " ", main_node.get_text(" ", strip=True))
        return text[:3000]
    except Exception:
        return ""


class RegulationFetcher:
    def __init__(self, *args, **kwargs):
        pass

    def fetch_all(self, per_source_limit: int = 10, *args, **kwargs):
        items = []
        health_logs = []
        seen_titles = set()
        seen_urls = set()
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        for src in REGULATORY_SOURCES:
            src_items = []
            status = "OK"
            http_code = 200
            error_msg = ""
            base_domain = urlparse(src["urls"][0]).netloc.replace("www.", "")

            for page_url in src["urls"]:
                try:
                    resp = requests.get(page_url, headers=HEADERS, timeout=20, verify=False)
                    http_code = resp.status_code
                    if resp.status_code == 403:
                        status = "WAF_BLOCKED"
                        error_msg = "触发防火墙拦截 (HTTP 403)"
                        continue
                    if resp.status_code >= 400:
                        if status == "OK":
                            status = "ERROR"
                            error_msg = f"HTTP {resp.status_code}"
                        continue

                    soup = BeautifulSoup(resp.text, "html.parser")
                    for a in soup.find_all("a", href=True):
                        raw_href = a["href"].strip()
                        full_url = urljoin(page_url, raw_href)
                        link_domain = urlparse(full_url).netloc.replace("www.", "")

                        if base_domain not in link_domain:
                            continue

                        title = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
                        if not is_valid_regulatory_title(title, full_url):
                            continue

                        norm_title = re.sub(r"[^a-zA-Z0-9\u1780-\u17ff]", "", title.lower())
                        if not norm_title or norm_title in seen_titles or full_url in seen_urls:
                            continue

                        seen_titles.add(norm_title)
                        seen_urls.add(full_url)

                        detail_text = fetch_article_detail(full_url) or title
                        content_hash = hashlib.sha256(f"{title}|{detail_text}".encode("utf-8")).hexdigest()
                        doc_num = extract_doc_number(title)
                        key_seed = f"{src['source_id']}:{doc_num or full_url}"
                        reg_key = hashlib.sha256(key_seed.encode("utf-8")).hexdigest()[:24]

                        src_items.append({
                            "reg_key": reg_key,
                            "source_id": src["source_id"],
                            "source_name": src["source_name"],
                            "domain_id": src["domain_id"],
                            "domain_name": src["domain_name"],
                            "doc_number": doc_num,
                            "title_orig": title,
                            "title": title,
                            "url": full_url,
                            "published_at": now_iso,
                            "lang": detect_lang(title),
                            "raw_text": detail_text,
                            "content_hash": content_hash,
                        })

                        if len(src_items) >= per_source_limit:
                            break
                    time.sleep(0.4)
                except Exception as exc:
                    if not src_items:
                        status = "ERROR"
                        http_code = 0
                        error_msg = str(exc)[:200]

            if src_items:
                status = "OK"
                http_code = 200
                error_msg = ""

            items.extend(src_items)
            health_logs.append({
                "source_id": src["source_id"],
                "source_name": src["source_name"],
                "status": status,
                "http_code": http_code,
                "items_fetched": len(src_items),
                "error_msg": error_msg,
            })

        return items, health_logs
