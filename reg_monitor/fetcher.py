# -*- coding: utf-8 -*-
"""官方网页/附件抓取。优先过滤导航、培训活动和重复链接，正文不足时明确标记。"""
import re
import time
import urllib3
from datetime import datetime, timedelta
from urllib.parse import urljoin, urlparse, urlunparse, parse_qsl, urlencode
import requests
from bs4 import BeautifulSoup

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/128.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,km;q=0.8",
}
NAV_NOISE = {
    "home","about","about us","contact","privacy policy","terms of use","site map",
    "login","sign in","register","search","menu","read more","view all","download",
    "faq","gallery","video","e-tax portal","tax types briefly","taxpayers",
    "security & safety","customs procedures","sub-decree","circular","prakas",
    "royal decree","law","laws and regulations","news","events","publications",
    "services","statistics","careers",
}
EVENT_RE = re.compile(
    r"\b(training|workshop|seminar|webinar|lucky draw|lottery|prize|ceremony|"
    r"sports?|football|charity|courtesy call|delegation|congratulat)\b|"
    r"វគ្គបណ្តុះបណ្តាល|សិក្ខាសាលា|ចាប់រង្វាន់|ពិធី", re.I
)
DATE_PATTERNS = [
    r"(\d{4}-\d{1,2}-\d{1,2})", r"(\d{1,2}/\d{1,2}/\d{4})",
    r"(\d{1,2}-\d{1,2}-\d{4})",
    r"(\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{4})",
    r"((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+\d{4})",
]
MONTHS = {m.lower():i for i,m in enumerate(("Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"),1)}

def normalize_url(url):
    if not url: return ""
    p=urlparse(url.strip())
    q=[(k,v) for k,v in parse_qsl(p.query) if k.lower() not in {"utm_source","utm_medium","utm_campaign","fbclid","lang"}]
    return urlunparse((p.scheme.lower() or "https",p.netloc.lower(),re.sub(r"/+","/",p.path).rstrip("/") or "/", "",urlencode(sorted(q)),""))

def parse_date_string(text):
    for pat in DATE_PATTERNS:
        m=re.search(pat,text or "",re.I)
        if not m: continue
        raw=m.group(1).strip()
        for fmt in ("%Y-%m-%d","%d/%m/%Y","%m/%d/%Y","%d-%m-%Y"):
            try: return datetime.strptime(raw,fmt)
            except ValueError: pass
        m2=re.match(r"(\d{1,2})\s+([A-Za-z]{3})[a-z]*\s+(\d{4})",raw)
        if m2:
            try: return datetime(int(m2.group(3)),MONTHS[m2.group(2).lower()],int(m2.group(1)))
            except Exception: pass
        m3=re.match(r"([A-Za-z]{3})[a-z]*\s+(\d{1,2}),?\s+(\d{4})",raw)
        if m3:
            try: return datetime(int(m3.group(3)),MONTHS[m3.group(1).lower()],int(m3.group(2)))
            except Exception: pass
    return None

def classify_type(title,url,body=""):
    t=(title or "").strip()
    if t.lower() in NAV_NOISE or len(t)<8: return "WEB_NAV_PAGE"
    combined=f"{t} {body[:1200]}".lower()
    if EVENT_RE.search(combined): return "TRAINING_OR_EVENT"
    for pattern,kind in [
        (r"\broyal\s+decree\b|ព្រះរាជក្រឹត្យ","ROYAL_DECREE"),
        (r"\bsub-?decree\b|អនុក្រឹត្យ","SUB_DECREE"),
        (r"\bprakas\b|ប្រកាស","PRAKAS"),
        (r"\bcircular\b|សារាចរ","CIRCULAR"),
        (r"\b(notification|instruction|directive)\b|សេចក្តីជូនដំណឹង|សេចក្តីណែនាំ","NOTIFICATION"),
        (r"\blaw\s+on\b|ច្បាប់ស្តីពី","LAW"),
    ]:
        if re.search(pattern,combined,re.I): return kind
    if urlparse(url).path.lower().endswith(".pdf"): return "OFFICIAL_DOCUMENT"
    return "POLICY_NEWS"

def extract_doc_number(text):
    for pat in (r"(?:No\.?|Number|Ref\.?)\s*[:#]?\s*([0-9]{1,5}\s*[A-Za-z/.-]{1,25})",
                r"លេខ\s*[:：]?\s*([០-៩0-9]{1,5}\s*[^\s,，。]{1,25})"):
        m=re.search(pat,text or "",re.I)
        if m: return m.group(1).strip()
    return ""

class RegulatoryFetcher:
    def __init__(self,lookback_days=7,max_items_per_source=20):
        self.lookback_days=lookback_days
        self.max_items_per_source=max_items_per_source
        self.cutoff_date=datetime.now()-timedelta(days=lookback_days)
        self.session=requests.Session()
        self.session.headers.update(HEADERS)

    def _get(self,url,timeout=12,allow_insecure=False):
        try:
            r=self.session.get(url,timeout=timeout,verify=True)
            return r,None
        except requests.exceptions.SSLError as e:
            if allow_insecure:
                try: return self.session.get(url,timeout=timeout,verify=False),"SSL验证失败后降级访问"
                except Exception as e2: return None,str(e2)[:180]
            return None,f"SSL验证失败：{str(e)[:120]}"
        except Exception as e: return None,str(e)[:180]

    def _detail(self,url,allow_insecure=False):
        if urlparse(url).path.lower().endswith(".pdf"):
            return "",None,"PDF附件未解析"
        r,err=self._get(url,timeout=15,allow_insecure=allow_insecure)
        if not r or r.status_code!=200: return "",None,err or f"HTTP_{r.status_code if r else 'ERROR'}"
        html=r.text or ""
        if any(x in html for x in ("cf-browser-verification","Attention Required! | Cloudflare","Access Denied")):
            return "",None,"网页访问受限"
        soup=BeautifulSoup(html,"html.parser")
        for tag in soup(["script","style","nav","header","footer","aside","form"]): tag.decompose()
        node=soup.find("article") or soup.find("main") or soup.find("div",class_=re.compile("content|article|post|detail|entry|news-body",re.I)) or soup.body
        text=node.get_text("\n",strip=True) if node else ""
        text="\n".join(x.strip() for x in text.splitlines() if len(x.strip())>2)[:8000]
        return text,parse_date_string(text[:2000]),"正文已抓取" if len(text)>=120 else "正文内容不足"

    def fetch_source(self,source_cfg):
        sid=source_cfg.get("id") or source_cfg.get("source_id") or "UNKNOWN"
        name=source_cfg.get("name",sid); base=source_cfg.get("url","")
        insecure=bool(source_cfg.get("allow_insecure_ssl",False))
        print(f"[Fetcher] {sid}: {base}",flush=True)
        r,err=self._get(base,timeout=15,allow_insecure=insecure)
        if not r:
            return {"source_id":sid,"source_name":name,"status":"ERROR","http_code":0,"error_detail":err or "连接失败","raw_links_scanned":0,"items_fetched":0,"items":[]}
        if r.status_code in (403,429,503):
            return {"source_id":sid,"source_name":name,"status":"WAF_BLOCKED","http_code":r.status_code,"error_detail":f"HTTP_{r.status_code}，网站限制自动访问","raw_links_scanned":0,"items_fetched":0,"items":[]}
        soup=BeautifulSoup(r.text or "","html.parser")
        for tag in soup(["nav","header","footer","script","style"]): tag.decompose()
        anchors=soup.find_all("a",href=True); candidates=[]; seen=set()
        for a in anchors:
            href=a.get("href","").strip()
            if not href or href.startswith(("#","javascript:","mailto:","tel:")): continue
            url=urljoin(base,href); norm=normalize_url(url)
            if not norm or norm in seen or norm==normalize_url(base): continue
            title=re.sub(r"\s+"," ",a.get_text(" ",strip=True)).strip()
            if not title or title.lower() in NAV_NOISE or len(title)<8: continue
            if urlparse(url).netloc and urlparse(url).netloc.lower()!=urlparse(base).netloc.lower():
                # 保留官方域名及其子域名，排除外链社交/广告链接
                host=urlparse(url).netloc.lower(); root=urlparse(base).netloc.lower().replace("www.","")
                if not (host.replace("www.","")==root or host.endswith("."+root)): continue
            parent=a.parent.get_text(" ",strip=True) if a.parent else ""
            dt=parse_date_string(f"{title} {parent}")
            if dt and dt<self.cutoff_date: continue
            seen.add(norm); candidates.append((title,url,norm,dt))
        results=[]
        # 先对全部候选按标题/类型过滤，再取上限，避免导航链接挤占名额
        for title,url,norm,list_dt in candidates:
            if len(results)>=self.max_items_per_source: break
            body,body_dt,note=self._detail(url,allow_insecure=insecure)
            dt=body_dt or list_dt
            if dt and dt<self.cutoff_date: continue
            kind=classify_type(title,url,body)
            if kind=="WEB_NAV_PAGE": continue
            results.append({
                "source_id":sid,"source_name":name,"title":title,"url":url,"normalized_url":norm,
                "doc_type":kind,"doc_number":extract_doc_number(title+" "+body[:1000]),
                "publish_date":dt.strftime("%Y-%m-%d") if dt else "待核实",
                "date_verified":bool(dt),"raw_text":body,"content_complete":len(body)>=120,
                "fetch_note":note,
            })
            time.sleep(0.2)
        return {"source_id":sid,"source_name":name,"status":"OK" if results else "NO_VALID_ITEMS",
                "http_code":r.status_code,"error_detail":err or ("" if results else "未捕获符合条件的有效页面"),
                "raw_links_scanned":len(anchors),"items_fetched":len(results),"items":results}
