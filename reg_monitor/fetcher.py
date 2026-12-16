import os
import re
import time
import urllib3
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,km;q=0.8",
}

REGULATORY_SOURCES = [
    {
        "id": "SSCA",
        "name": "柬埔寨民航国务秘书处 (SSCA)",
        "domain": "航权时刻与外航运营许可",
        "urls": [
            "https://www.civilaviation.gov.kh/",
            "https://www.civilaviation.gov.kh/legislation-regulations-publication/",
        ],
    },
    {
        "id": "GDT",
        "name": "柬埔寨国家税务总局 (GDT)",
        "domain": "税务申报与财政法规",
        "urls": [
            "https://www.tax.gov.kh/en/all-categories",
            "https://www.tax.gov.kh/en",
        ],
    },
    {
        "id": "GDCE",
        "name": "柬埔寨海关总署 (GDCE)",
        "domain": "海关清关与航材货运",
        "urls": [
            "https://customs.gov.kh/en/laws-and-regulations",
            "https://customs.gov.kh/en/news",
        ],
    },
    {
        "id": "MEF",
        "name": "柬埔寨财经部 (MEF)",
        "domain": "税务申报与财政法规",
        "urls": [
            "https://mef.gov.kh/",
        ],
    },
    {
        "id": "MLVT",
        "name": "柬埔寨劳工与职业培训部 (MLVT)",
        "domain": "劳工用工与外籍雇员许可",
        "urls": [
            "https://www.mlvt.gov.kh/",
        ],
    },
    {
        "id": "MoC",
        "name": "柬埔寨商业部 (MoC)",
        "domain": "外商投资与公司注册",
        "urls": [
            "https://www.moc.gov.kh/",
        ],
    },
    {
        "id": "NBC",
        "name": "柬埔寨国家银行 (NBC)",
        "domain": "外汇管制与跨境结算",
        "urls": [
            "https://www.nbc.gov.kh/english/news_and_events/news.php",
        ],
    },
    {
        "id": "CDC",
        "name": "柬埔寨发展理事会 (CDC)",
        "domain": "外商投资与公司注册",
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
    return "未标注文号"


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
        return text[:2500]
    except Exception:
        return ""


def fetch_all_sources():
    items = []
    source_status = []
    seen_titles = set()
    seen_urls = set()

    for src in REGULATORY_SOURCES:
        src_items = []
        status = "OK"
        note = "-"
        http_code = 200
        last_url = src["urls"][0]
        base_domain = urlparse(src["urls"][0]).netloc.replace("www.", "")

        for page_url in src["urls"]:
            last_url = page_url
            try:
                resp = requests.get(page_url, headers=HEADERS, timeout=20, verify=False)
                http_code = resp.status_code
                if resp.status_code == 403:
                    status = "WAF_BLOCKED"
                    note = "触发防火墙拦截 (HTTP 403)"
                    continue
                if resp.status_code >= 400:
                    if status == "OK":
                        status = "ERROR"
                        note = f"HTTP {resp.status_code}"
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

                    detail_text = fetch_article_detail(full_url)
                    src_items.append({
                        "source_id": src["id"],
                        "source": src["name"],
                        "source_name": src["name"],
                        "domain": src["domain"],
                        "doc_number": extract_doc_number(title),
                        "title": title,
                        "url": full_url,
                        "raw_text": detail_text or title,
                        "content": detail_text or title,
                        "is_new": True,
                    })

                    if len(src_items) >= 6:
                        break
                time.sleep(0.5)
            except Exception as exc:
                if not src_items:
                    status = "ERROR"
                    http_code = 0
                    note = str(exc)[:180]

        if src_items:
            status = "OK"
            http_code = 200
            note = "-"

        items.extend(src_items)
        source_status.append({
            "source_id": src["id"],
            "id": src["id"],
            "source": src["name"],
            "source_name": src["name"],
            "name": src["name"],
            "url": last_url,
            "status": status,
            "http_code": http_code,
            "status_code": http_code,
            "count": len(src_items),
            "items_count": len(src_items),
            "fetched_count": len(src_items),
            "note": note,
            "message": note,
            "error_msg": "" if status == "OK" else note,
            "error": "" if status == "OK" else note,
        })

    return items, source_status


class RegulationFetcher:
    def __init__(self, *args, **kwargs):
        pass

    def fetch_all(self, *args, **kwargs):
        return fetch_all_sources()

    def run(self, *args, **kwargs):
        return fetch_all_sources()
