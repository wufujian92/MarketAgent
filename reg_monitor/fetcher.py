# -*- coding: utf-8 -*-
"""
reg_monitor/fetcher.py - V2.0
Cambodia Aviation Regulatory Intelligence Monitor - Web & PDF Fetcher
"""

import re
import ssl
import time
import urllib3
from datetime import datetime, timedelta
from urllib.parse import urljoin, urlparse, urlunparse, parse_qsl, urlencode

import requests
from bs4 import BeautifulSoup

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,km;q=0.8",
}

NAV_NOISE_PATTERNS = [
    r"^home$", r"^about(\s+us)?$", r"^contact(\s+us)?$", r"^privacy\s+policy$",
    r"^terms\s+of\s+use$", r"^site\s*map$", r"^login$", r"^sign\s*in$", r"^register$",
    r"^search$", r"^menu$", r"^read\s+more$", r"^view\s+all$", r"^more\s+details?$",
    r"^download$", r"^faq$", r"^career", r"^gallery$", r"^video", r"^e-?tax\s+portal$",
    r"^tax\s+types?\s+briefly$", r"^taxpayers?$", r"^security\s*&\s*safety$",
    r"^customs\s+procedures?$", r"^sub-?decree$", r"^circular$", r"^prakas$",
    r"^royal\s+decree$", r"^law$", r"^laws?\s+and\s+regulations?$", r"^news$",
    r"^events?$", r"^publications?$", r"^services?$", r"^statistics?$",
]

TRAINING_EVENT_PATTERNS = [
    r"\btraining\b", r"\bworkshop\b", r"\bseminar\b", r"\bwebinar\b",
    r"\blucky\s+draw\b", r"\blottery\b", r"\bprize\b", r"\bceremony\b",
    r"\bsports?\b", r"\bfootball\b", r"\bcharity\b", r"\bcourtesy\s+call\b",
    r"\bmeeting\s+with\b", r"\bdelegation\b", r"\bcongratulat",
    r"វគ្គបណ្តុះបណ្តាល", r"សិក្ខាសាលា", r"ចាប់រង្វាន់",
]

DATE_PATTERNS = [
    r"(\d{4}-\d{1,2}-\d{1,2})",
    r"(\d{1,2}/\d{1,2}/\d{4})",
    r"(\d{1,2}-\d{1,2}-\d{4})",
    r"(\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{4})",
    r"((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+\d{4})",
]

MONTH_MAP = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12
}


def normalize_url(url: str) -> str:
    if not url:
        return ""
    parsed = urlparse(url.strip())
    scheme = parsed.scheme.lower() or "https"
    netloc = parsed.netloc.lower()
    path = re.sub(r"/+", "/", parsed.path).rstrip("/") or "/"
    drop_params = {"utm_source", "utm_medium", "utm_campaign", "fbclid", "lang"}
    qs = [(k, v) for k, v in parse_qsl(parsed.query) if k.lower() not in drop_params]
    query = urlencode(sorted(qs))
    return urlunparse((scheme, netloc, path, "", query, ""))


def parse_date_string(text: str):
    if not text:
        return None
    for pat in DATE_PATTERNS:
        m = re.search(pat, text, re.IGNORECASE)
        if not m:
            continue
        raw = m.group(1).strip()
        for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y"):
            try:
                return datetime.strptime(raw, fmt)
            except ValueError:
                pass
        m2 = re.match(r"(\d{1,2})\s+([A-Za-z]{3})[a-z]*\s+(\d{4})", raw)
        if m2:
            d, mon, y = int(m2.group(1)), MONTH_MAP.get(m2.group(2).lower()), int(m2.group(3))
            if mon:
                try:
                    return datetime(y, mon, d)
                except ValueError:
                    pass
        m3 = re.match(r"([A-Za-z]{3})[a-z]*\s+(\d{1,2}),?\s+(\d{4})", raw)
        if m3:
            mon, d, y = MONTH_MAP.get(m3.group(1).lower()), int(m3.group(2)), int(m3.group(3))
            if mon:
                try:
                    return datetime(y, mon, d)
                except ValueError:
                    pass
    return None


def classify_preliminary_type(title: str, url: str, body: str = "") -> str:
    t = (title or "").strip()
    u = (url or "").lower()
    combined = f"{t} {body[:500]}".lower()

    for pat in NAV_NOISE_PATTERNS:
        if re.match(pat, t, re.IGNORECASE):
            return "WEB_NAV_PAGE"

    if len(t) < 6 and not u.endswith(".pdf"):
        return "WEB_NAV_PAGE"

    if any(re.search(p, combined, re.IGNORECASE) for p in TRAINING_EVENT_PATTERNS):
        return "TRAINING_OR_EVENT"

    if re.search(r"\broyal\s+decree\b|ព្រះរាជក្រឹត្យ", combined):
        return "ROYAL_DECREE"
    if re.search(r"\bsub-?decree\b|អនុក្រឹត្យ", combined):
        return "SUB_DECREE"
    if re.search(r"\bprakas\b|ប្រកាស", combined):
        return "PRAKAS"
    if re.search(r"\bcircular\b|សារាចរ", combined):
        return "CIRCULAR"
    if re.search(r"\bnotification\b|\binstruction\b|\bdirective\b|សេចក្តីជូនដំណឹង|សេចក្តីណែនាំ", combined):
        return "NOTIFICATION"
    if re.search(r"\blaw\s+on\b|ច្បាប់ស្តីពី", combined):
        return "LAW"
    if u.endswith(".pdf"):
        return "OFFICIAL_DOCUMENT"

    return "POLICY_NEWS"


def extract_doc_number(text: str) -> str:
    if not text:
        return ""
    patterns = [
        r"(?:No\.?|Number|Ref\.?)\s*[:#]?\s*([0-9]{1,5}\s*[A-Za-z/.-]{1,25})",
        r"លេខ\s*[:：]?\s*([០-៩0-9]{1,5}\s*[^\s,，。]{1,25})",
    ]
    for pat in patterns:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            return m.group(1).strip()
    return ""


class RegulatoryFetcher:
    def __init__(self, lookback_days: int = 7, max_items_per_source: int = 8):
        self.lookback_days = lookback_days
        self.max_items_per_source = max_items_per_source
        self.cutoff_date = datetime.now() - timedelta(days=lookback_days)
        self.session = requests.Session()
        self.session.headers.update(HEADERS)

    def _safe_get(self, url: str, timeout: int = 8, allow_insecure_fallback: bool = False):
        try:
            resp = self.session.get(url, timeout=timeout, verify=True)
            return resp, None
        except requests.exceptions.SSLError as ssl_err:
            if allow_insecure_fallback:
                try:
                    resp = self.session.get(url, timeout=timeout, verify=False)
                    return resp, "SSL_FALLBACK_USED"
                except Exception as e2:
                    return None, f"SSL_AND_RETRY_FAILED: {e2}"
            return None, f"SSL_VERIFY_FAILED: {ssl_err}"
        except requests.exceptions.Timeout:
            return None, "TIMEOUT"
        except Exception as e:
            return None, str(e)[:120]

    def _extract_detail_text(self, url: str, allow_insecure: bool = False):
        if url.lower().endswith(".pdf"):
            return "", None, "PDF_BINARY_LINK"

        resp, warn = self._safe_get(url, timeout=8, allow_insecure_fallback=allow_insecure)
        if not resp or resp.status_code != 200:
            return "", None, warn or f"HTTP_{resp.status_code if resp else 'ERR'}"

        html = resp.text or ""
        if "cf-browser-verification" in html or "Attention Required! | Cloudflare" in html:
            return "", None, "WAF_BLOCKED"

        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style", "nav", "header", "footer", "aside", "form"]):
            tag.decompose()

        content_node = (
            soup.find("article")
            or soup.find("div", class_=re.compile(r"content|article|post|detail|entry|news-body", re.I))
            or soup.body
        )
        raw_text = content_node.get_text("\n", strip=True) if content_node else ""
        lines = [ln.strip() for ln in raw_text.splitlines() if len(ln.strip()) > 2]
        clean_text = "\n".join(lines)[:4500]
        pub_dt = parse_date_string(clean_text[:1200])
        return clean_text, pub_dt, "OK"

    def fetch_source(self, source_cfg: dict) -> dict:
        source_id = source_cfg.get("id") or source_cfg.get("source_id") or "UNKNOWN"
        source_name = source_cfg.get("name", source_id)
        base_url = source_cfg.get("url", "")
        allow_insecure = bool(source_cfg.get("allow_insecure_ssl", False)) or ("ssca.gov.kh" in base_url.lower())

        print(f"[Fetcher] Scanning {source_id} ({base_url}) ...", flush=True)
        resp, err = self._safe_get(base_url, timeout=10, allow_insecure_fallback=allow_insecure)

        if not resp:
            status = "WAF_BLOCKED" if (err and "403" in err) else "ERROR"
            return {
                "source_id": source_id,
                "source_name": source_name,
                "status": status,
                "http_code": 0,
                "error_detail": err or "CONNECTION_FAILED",
                "raw_links_scanned": 0,
                "items_fetched": 0,
                "items": [],
            }

        if resp.status_code in (403, 429, 503):
            return {
                "source_id": source_id,
                "source_name": source_name,
                "status": "WAF_BLOCKED",
                "http_code": resp.status_code,
                "error_detail": f"HTTP_{resp.status_code}",
                "raw_links_scanned": 0,
                "items_fetched": 0,
                "items": [],
            }

        html = resp.text or ""
        if "Attention Required! | Cloudflare" in html or "Access Denied" in html[:800]:
            return {
                "source_id": source_id,
                "source_name": source_name,
                "status": "WAF_BLOCKED",
                "http_code": resp.status_code,
                "error_detail": "WAF_CHALLENGE_PAGE",
                "raw_links_scanned": 0,
                "items_fetched": 0,
                "items": [],
            }

        soup = BeautifulSoup(html, "html.parser")
        for nav_tag in soup(["nav", "header", "footer"]):
            nav_tag.decompose()

        candidates = []
        seen_urls = set()
        raw_links = soup.find_all("a", href=True)

        for a in raw_links:
            href = a.get("href", "").strip()
            if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
                continue

            full_url = urljoin(base_url, href)
            norm_u = normalize_url(full_url)
            if norm_u in seen_urls or norm_u == normalize_url(base_url):
                continue

            title = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
            if not title or len(title) < 8:
                continue

            prelim_type = classify_preliminary_type(title, full_url)
            if prelim_type == "WEB_NAV_PAGE":
                continue

            parent_text = a.parent.get_text(" ", strip=True) if a.parent else ""
            list_date = parse_date_string(f"{title} {parent_text}")
            if list_date and list_date < self.cutoff_date:
                continue

            seen_urls.add(norm_u)
            candidates.append({
                "title": title,
                "url": full_url,
                "normalized_url": norm_u,
                "prelim_type": prelim_type,
                "list_date": list_date,
            })

        valid_items = []
        for cand in candidates[: self.max_items_per_source]:
            body_text, detail_dt, detail_status = self._extract_detail_text(
                cand["url"], allow_insecure=allow_insecure
            )
            pub_dt = detail_dt or cand["list_date"]
            if pub_dt and pub_dt < self.cutoff_date:
                continue

            final_type = classify_preliminary_type(cand["title"], cand["url"], body_text)
            if final_type == "WEB_NAV_PAGE":
                continue

            doc_no = extract_doc_number(f"{cand['title']} {body_text[:600]}")
            content_complete = len(body_text) >= 120 or cand["url"].lower().endswith(".pdf")

            valid_items.append({
                "source_id": source_id,
                "source_name": source_name,
                "title": cand["title"],
                "url": cand["url"],
                "normalized_url": cand["normalized_url"],
                "doc_type": final_type,
                "doc_number": doc_no,
                "publish_date": pub_dt.strftime("%Y-%m-%d") if pub_dt else "待核实",
                "date_verified": bool(pub_dt),
                "raw_text": body_text,
                "content_complete": content_complete,
                "fetch_note": err or detail_status,
            })
            time.sleep(0.3)

        status = "OK" if len(valid_items) > 0 else "EMPTY_OR_NO_WEEKLY_UPDATE"
        return {
            "source_id": source_id,
            "source_name": source_name,
            "status": status,
            "http_code": resp.status_code,
            "error_detail": err or ("NO_NEW_REGULATIONS_THIS_WEEK" if not valid_items else ""),
            "raw_links_scanned": len(raw_links),
            "items_fetched": len(valid_items),
            "items": valid_items,
        }
