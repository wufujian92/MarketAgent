"""
柬埔寨航空法规智能监测系统 - 多源信息抓取与 PDF 解析模块 (V1.0 + V2.0)
支持：
1. 官方网页列表抓取与链接提取（SSCA、CDC、MEF、GDT、GDCE、MLVT、MoH、NSSF 等）
2. 针对 GDT 等存在强 WAF 防护网站的自动降级兜底（RSS / 权威财经与律所解读源）
3. 法规附件 PDF 自动下载与本地文本提取（基于 pypdf）
4. 信源健康状态检测与日志上报
"""

import hashlib
import io
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import requests
from bs4 import BeautifulSoup

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None

from .config import (
    ALL_RELEVANT_KEYWORDS,
    GDT_FALLBACK_SOURCES,
    OFFICIAL_SOURCES,
    REQUEST_TIMEOUT,
    USER_AGENT,
)


WAF_SIGNATURES = [
    "attention required! | cloudflare",
    "just a moment...",
    "checking your browser before accessing",
    "incapsula incident id",
    "request unsuccessful. incapsula",
    "access denied",
    "403 forbidden",
    "web application firewall",
]


def _build_session() -> requests.Session:
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9,km;q=0.8,zh-CN;q=0.7",
            "Connection": "keep-alive",
        }
    )
    return session


def _make_reg_key(source_id: str, url: str, title: str) -> str:
    """生成稳定的法规唯一标识符"""
    clean_url = (url or "").strip().split("#")[0]
    base = clean_url if clean_url else f"{source_id}:{title.strip().lower()}"
    digest = hashlib.sha1(base.encode("utf-8")).hexdigest()[:16]
    return f"{source_id}_{digest}"


def _extract_doc_number(text: str) -> str:
    """尝试从标题或正文中提取柬埔寨常见公文编号（如 Prakas No. 123, Sub-Decree No. 45 等）"""
    if not text:
        return ""
    patterns = [
        r"(?:Sub-Decree|Anukret|Prakas|Circular|Notification|Instruction|Law|Decision)\s*(?:No\.?|Number)?\s*[:#-]?\s*([A-Za-z0-9./-]{2,25})",
        r"(?:លេខ)\s*[:：]?\s*([០-៩0-9./-]{2,20})",
    ]
    for pat in patterns:
        match = re.search(pat, text, flags=re.IGNORECASE)
        if match:
            return match.group(0).strip()
    return ""


def _is_waf_blocked(status_code: int, html_text: str) -> bool:
    """检测是否被 Cloudflare / Incapsula / 政府防火墙拦截"""
    if status_code in (403, 429, 503):
        return True
    lower_sample = (html_text or "")[:4000].lower()
    return any(sig in lower_sample for sig in WAF_SIGNATURES)


def _is_relevant_candidate(title: str, extra_text: str = "") -> bool:
    """判断抓取到的条目是否与航空、税务、劳工、海关、出入境或外资合规相关"""
    combined = f"{title} {extra_text}".lower()
    if len(title.strip()) < 6:
        return False
    return any(kw.lower() in combined for kw in ALL_RELEVANT_KEYWORDS)


class RegulationFetcher:
    def __init__(self, timeout: int = REQUEST_TIMEOUT, max_pdf_pages: int = 12):
        self.timeout = timeout
        self.max_pdf_pages = max_pdf_pages
        self.session = _build_session()

    def extract_pdf_text(self, pdf_url: str) -> str:
        """下载并提取 PDF 前 N 页纯文本，用于深度合规比对"""
        if not pdf_url or PdfReader is None:
            return ""
        try:
            resp = self.session.get(pdf_url, timeout=self.timeout)
            if resp.status_code != 200:
                return ""
            content_type = resp.headers.get("Content-Type", "").lower()
            if "pdf" not in content_type and not pdf_url.lower().endswith(".pdf"):
                return ""
            reader = PdfReader(io.BytesIO(resp.content))
            chunks: List[str] = []
            for page in reader.pages[: self.max_pdf_pages]:
                txt = page.extract_text() or ""
                if txt.strip():
                    chunks.append(txt.strip())
            full_text = "\n".join(chunks)
            return full_text[:15000]
        except Exception:
            return ""

    def fetch_article_detail(self, url: str) -> Tuple[str, str]:
        """
        抓取法规详情页正文及内嵌 PDF 链接。
        返回: (正文文本, pdf_url)
        """
        if not url:
            return ("", "")
        if url.lower().endswith(".pdf"):
            pdf_text = self.extract_pdf_text(url)
            return (pdf_text, url)

        try:
            resp = self.session.get(url, timeout=self.timeout)
            if resp.status_code != 200 or _is_waf_blocked(resp.status_code, resp.text):
                return ("", "")

            soup = BeautifulSoup(resp.text, "html.parser")
            pdf_url = ""
            for a_tag in soup.find_all("a", href=True):
                href = a_tag["href"].strip()
                if ".pdf" in href.lower():
                    pdf_url = urllib.parse.urljoin(url, href)
                    break

            for tag in soup(["script", "style", "nav", "header", "footer", "aside"]):
                tag.decompose()

            main_container = (
                soup.find("article")
                or soup.find("main")
                or soup.find("div", class_=re.compile(r"(content|entry|post|article|detail)", re.I))
                or soup.body
            )
            body_text = main_container.get_text(" ", strip=True) if main_container else ""
            body_text = re.sub(r"\s+", " ", body_text).strip()[:8000]

            if pdf_url:
                pdf_text = self.extract_pdf_text(pdf_url)
                if pdf_text:
                    combined = f"{body_text}\n\n[PDF附件正文]\n{pdf_text}".strip()
                    return (combined[:15000], pdf_url)

            return (body_text, pdf_url)
        except Exception:
            return ("", "")

    def fetch_html_source(self, source: Dict[str, Any], limit: int = 15) -> Dict[str, Any]:
        """抓取单个 HTML 官网列表页面"""
        source_id = source["id"]
        source_name = source["name"]
        base_url = source["url"]
        strict_filter = bool(source.get("strict_keyword_filter", False))

        try:
            resp = self.session.get(base_url, timeout=self.timeout)
            http_code = resp.status_code
            if _is_waf_blocked(http_code, resp.text):
                return {
                    "source_id": source_id,
                    "source_name": source_name,
                    "status": "WAF_BLOCKED",
                    "http_code": http_code,
                    "items": [],
                    "error_msg": f"触发防火墙拦截 (HTTP {http_code})",
                }

            soup = BeautifulSoup(resp.text, "html.parser")
            seen_urls = set()
            candidates: List[Dict[str, Any]] = []

            for a_tag in soup.find_all("a", href=True):
                title = re.sub(r"\s+", " ", a_tag.get_text(" ", strip=True)).strip()
                href = a_tag["href"].strip()
                if not title or len(title) < 8 or href.startswith(("javascript:", "mailto:", "#")):
                    continue

                full_url = urllib.parse.urljoin(base_url, href)
                if full_url in seen_urls or full_url.rstrip("/") == base_url.rstrip("/"):
                    continue

                if strict_filter and not _is_relevant_candidate(title):
                    continue

                seen_urls.add(full_url)
                candidates.append(
                    {
                        "reg_key": _make_reg_key(source_id, full_url, title),
                        "doc_number": _extract_doc_number(title),
                        "title_orig": title[:300],
                        "source_id": source_id,
                        "source_name": source_name,
                        "default_domain": source.get("default_domain", "GENERAL"),
                        "url": full_url,
                        "pdf_url": full_url if full_url.lower().endswith(".pdf") else "",
                        "published_date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                    }
                )
                if len(candidates) >= limit:
                    break

            for item in candidates:
                detail_text, pdf_url = self.fetch_article_detail(item["url"])
                if pdf_url and not item["pdf_url"]:
                    item["pdf_url"] = pdf_url
                item["raw_text"] = detail_text if detail_text else item["title_orig"]
                if not item["doc_number"]:
                    item["doc_number"] = _extract_doc_number(item["raw_text"][:1000])
                time.sleep(0.4)

            return {
                "source_id": source_id,
                "source_name": source_name,
                "status": "OK",
                "http_code": http_code,
                "items": candidates,
                "error_msg": "",
            }
        except Exception as exc:
            return {
                "source_id": source_id,
                "source_name": source_name,
                "status": "ERROR",
                "http_code": 0,
                "items": [],
                "error_msg": str(exc)[:300],
            }

    def fetch_rss_source(self, source: Dict[str, Any], limit: int = 15) -> Dict[str, Any]:
        """抓取 RSS 兜底信源（用于 GDT 税务局防火墙拦截时的实时替代监控）"""
        source_id = source["id"]
        source_name = source["name"]
        rss_url = source["url"]

        try:
            resp = self.session.get(rss_url, timeout=self.timeout)
            http_code = resp.status_code
            if http_code != 200:
                return {
                    "source_id": source_id,
                    "source_name": source_name,
                    "status": "ERROR",
                    "http_code": http_code,
                    "items": [],
                    "error_msg": f"RSS 请求失败 (HTTP {http_code})",
                }

            root = ET.fromstring(resp.content)
            items: List[Dict[str, Any]] = []
            for entry in root.findall(".//item")[: limit * 2]:
                title_el = entry.find("title")
                link_el = entry.find("link")
                desc_el = entry.find("description")
                pub_el = entry.find("pubDate")

                title = (title_el.text or "").strip() if title_el is not None else ""
                link = (link_el.text or "").strip() if link_el is not None else ""
                desc = BeautifulSoup((desc_el.text or ""), "html.parser").get_text(" ", strip=True) if desc_el is not None else ""
                pub_date = (pub_el.text or "").strip() if pub_el is not None else ""

                if not title or not link:
                    continue
                if not _is_relevant_candidate(title, desc):
                    continue

                items.append(
                    {
                        "reg_key": _make_reg_key(source_id, link, title),
                        "doc_number": _extract_doc_number(f"{title} {desc}"),
                        "title_orig": title[:300],
                        "source_id": source_id,
                        "source_name": source_name,
                        "default_domain": source.get("default_domain", "TAX_CUSTOMS"),
                        "url": link,
                        "pdf_url": "",
                        "published_date": pub_date[:25] if pub_date else datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                        "raw_text": f"{title}\n{desc}".strip()[:6000],
                    }
                )
                if len(items) >= limit:
                    break

            return {
                "source_id": source_id,
                "source_name": source_name,
                "status": "OK",
                "http_code": http_code,
                "items": items,
                "error_msg": "",
            }
        except Exception as exc:
            return {
                "source_id": source_id,
                "source_name": source_name,
                "status": "ERROR",
                "http_code": 0,
                "items": [],
                "error_msg": str(exc)[:300],
            }

    def fetch_all(self, per_source_limit: int = 10) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """
        执行全量信源采集，并在 GDT 等受限站点触发 WAF 时自动激活兜底 RSS 通道。
        返回: (所有采集到的候选法规列表, 各信源健康日志列表)
        """
        all_items: List[Dict[str, Any]] = []
        health_logs: List[Dict[str, Any]] = []
        gdt_blocked = False

        for src in OFFICIAL_SOURCES:
            if not src.get("enabled", True):
                continue
            res = self.fetch_html_source(src, limit=per_source_limit)
            health_logs.append(
                {
                    "source_id": res["source_id"],
                    "source_name": res["source_name"],
                    "status": res["status"],
                    "http_code": res["http_code"],
                    "items_fetched": len(res["items"]),
                    "error_msg": res["error_msg"],
                }
            )
            all_items.extend(res["items"])

            if src["id"] == "GDT" and res["status"] != "OK":
                gdt_blocked = True

        # 若 GDT 官网被 WAF 拦截或返回 0 条结果，自动启用兜底 RSS 监控通道
        gdt_items_count = sum(1 for it in all_items if it["source_id"] == "GDT")
        if gdt_blocked or gdt_items_count == 0:
            for fb_src in GDT_FALLBACK_SOURCES:
                if not fb_src.get("enabled", True):
                    continue
                fb_res = self.fetch_rss_source(fb_src, limit=per_source_limit)
                health_logs.append(
                    {
                        "source_id": fb_res["source_id"],
                        "source_name": fb_res["source_name"],
                        "status": fb_res["status"],
                        "http_code": fb_res["http_code"],
                        "items_fetched": len(fb_res["items"]),
                        "error_msg": fb_res["error_msg"],
                    }
                )
                all_items.extend(fb_res["items"])

        return all_items, health_logs

