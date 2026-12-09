from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import json
import os
import re
import sys
import urllib.parse
from docx import Document
import feedparser
import pandas as pd
import requests

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE_DIR)

# 读取本地 .env 或 GitHub Secrets
env = {}
if os.path.exists('.env'):
  for line in open('.env', encoding='utf-8'):
    line = line.strip()
    if '=' in line and not line.startswith('#'):
      k, v = line.split('=', 1)
      env[k.strip()] = v.strip()

GEMINI_KEY = os.getenv('GEMINI_API_KEY') or env.get('GEMINI_API_KEY', '')
WX_APPID = os.getenv('WX_APPID') or env.get('WX_APPID', '')
WX_APPSECRET = os.getenv('WX_APPSECRET') or env.get('WX_APPSECRET', '')
WX_OPENID = os.getenv('WX_OPENID') or env.get('WX_OPENID', '')
WX_TEMPLATE_ID = os.getenv('WX_TEMPLATE_ID') or env.get('WX_TEMPLATE_ID', '')

# 统一使用柬埔寨金边时间 (UTC+7)
KH_TZ = timezone(timedelta(hours=7))
now_kh = datetime.now(KH_TZ)
today = now_kh.strftime('%Y-%m-%d')

os.makedirs('reports', exist_ok=True)
os.makedirs('docs', exist_ok=True)


def _u(codes):
  return ''.join(chr(c) for c in codes)


GNEWS_BASE = (
    _u([
        104,
        116,
        116,
        112,
        115,
        58,
        47,
        47,
        110,
        101,
        119,
        115,
        46,
        103,
        111,
        111,
        103,
        108,
        101,
        46,
        99,
        111,
        109,
    ])
    + '/rss/search?q='
)
GEMINI_HOST = _u([
    104,
    116,
    116,
    112,
    115,
    58,
    47,
    47,
    103,
    101,
    110,
    101,
    114,
    97,
    116,
    105,
    118,
    101,
    108,
    97,
    110,
    103,
    117,
    97,
    103,
    101,
    46,
    103,
    111,
    111,
    103,
    108,
    101,
    97,
    112,
    105,
    115,
    46,
    99,
    111,
    109,
])
WX_BASE = _u([
    104,
    116,
    116,
    112,
    115,
    58,
    47,
    47,
    97,
    112,
    105,
    46,
    119,
    101,
    105,
    120,
    105,
    110,
    46,
    113,
    113,
    46,
    99,
    111,
    109,
])
SITE_URL = (
    _u([
        104,
        116,
        116,
        112,
        115,
        58,
        47,
        47,
        119,
        117,
        102,
        117,
        106,
        105,
        97,
        110,
        57,
        50,
        46,
        103,
        105,
        116,
        104,
        117,
        98,
        46,
        105,
        111,
    ])
    + '/MarketAgent/'
)


def is_recent_news(entry):
  """严格过滤：只保留过去30小时内的最新当天新闻，剔除过期旧闻"""
  if not hasattr(entry, 'published'):
    return True
  try:
    pub_dt = parsedate_to_datetime(entry.published)
    if pub_dt.tzinfo is None:
      pub_dt = pub_dt.replace(tzinfo=timezone.utc)
    diff_hours = (now_kh - pub_dt.astimezone(KH_TZ)).total_seconds() / 3600.0
    return -2 <= diff_hours <= 30
  except Exception:
    return True


def has_chinese(text):
  return bool(re.search(r'[\u4e00-\u9fff]', text))


def translate_titles_to_zh(items):
  """自动将英文新闻标题批量翻译为地道中文"""
  en_indices = [i for i, item in enumerate(items) if not has_chinese(item['标题'])]
  if not en_indices or not GEMINI_KEY:
    return items

  en_lines = '\n'.join([f'{idx}: {items[idx]["标题"]}' for idx in en_indices])
  prompt = (
      '请将以下英文新闻标题准确翻译为简练的中文新闻标题（保留航空公司、机场代码及政府部门专有名词的规范译法）。\n'
      '严格按原序号返回，格式为 `序号: 中文标题`，不要输出任何多余解释：\n'
      + en_lines
  )
  try:
    api_url = f'{GEMINI_HOST}/v1beta/models/gemini-2.5-flash:generateContent?key={GEMINI_KEY}'
    res = requests.post(
        api_url,
        json={'contents': [{'parts': [{'text': prompt}]}]},
        timeout=25,
    )
    if res.status_code == 200:
      reply = res.json()['candidates'][0]['content']['parts'][0]['text']
      for line in reply.strip().splitlines():
        if ':' in line or '：' in line:
          sep = ':' if ':' in line else '：'
          k, v = line.split(sep, 1)
          k = k.strip()
          if k.isdigit() and int(k) < len(items):
            items[int(k)]['标题'] = v.strip()
      print('   已自动将英文标题翻译为中文！')
  except Exception as e:
    print(f'   [提示] 英文标题翻译跳过: {e}')
  return items


def collect_and_build():
  print(f'1. 正在采集柬埔寨当日最新动态 ({today})...')
  # 严格加上 when:1d 仅抓当天新闻；优先《柬华日报》《柬中时报》及官方民航政经源
  RSS_FEEDS = [
      {
          'category': '中文媒体头条',
          'url': (
              GNEWS_BASE
              + urllib.parse.quote(
                  '("柬华日报" OR "柬中时报" OR "柬中時報" OR "柬埔寨通")(site:cc-times.com OR site:jianhuadaily.com OR'
                ' site:khmertimeschinese.com OR site:tnaot.cn OR site:m-chinese.freshnews.com.kh)'
                  ' 柬埔寨 when:1d'
              )
              + '&hl=zh-CN&gl=CN&ceid=CN:zh-Hans'
          ),
          'limit': 10,
      },
      {
          'category': '民航与机场动态',
          'url': (
              GNEWS_BASE
              + urllib.parse.quote(
                  '("SSCA" OR "Techo International Airport" OR "Siem Reap'
                  ' Angkor International Airport" OR "Sihanoukville airport"'
                  ' OR "Cambodia aviation" OR "IATA" OR "CATA" OR "Amadeus" OR'
                  ' "Sabre" OR "Travel Agency" or "Ticket Agency" OR "Travelport" OR "TravelSky" OR 柬埔寨 民航 OR 德崇国际机场 OR 暹粒机场 OR 西港机场 OR 东航 OR 南航 OR 厦航 OR 春秋航空 OR 柬埔寨航空 OR 柬埔寨国家航空 OR 旅游部 OR 财经部) (site:civilaviation.gov.kh
 OR site:techoairport.com.kh)Cambodia when:1d'
              )
              + '&hl=en-US&gl=US&ceid=US:en'
          ),
          'limit': 6,
      },
      {
          'category': '竞争航司动态',
          'url': (
              GNEWS_BASE
              + urllib.parse.quote(
                  '("China Eastern" OR "China Southern" OR "XiamenAir" OR'
                  ' "Spring Airlines" OR "Air Cambodia" OR "Cambodia Angkor'
                  ' Air" OR "Cambodia Airways" OR "Sky Angkor") (Cambodia OR'
                  ' Phnom Penh OR Siem Reap) when:1d'
              )
              + '&hl=en-US&gl=US&ceid=US:en'
          ),
          'limit': 6,
      },
      {
          'category': '经济环境与旅游',
          'url': (
              GNEWS_BASE
              + urllib.parse.quote(
                  '(Cambodia tourism OR Cambodia economy OR "Ministry of'
                  ' Tourism" OR "Ministry of Commerce" OR "Ministry of Economy'
                  ' and Finance") (site:akp.gov.kh OR site:khmertimeskh.com OR'
                  ' site:phnompenhpost.com OR site:tourism.gov.kh OR site:freshnewsasia.com) when:1d'
              )
              + '&hl=en-US&gl=US&ceid=US:en'
          ),
          'limit': 6,
      },
  ]

  news_list = []
  seen_titles = set()
  headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'}

  for feed_cfg in RSS_FEEDS:
    try:
      r = requests.get(feed_cfg['url'], headers=headers, timeout=12)
      f = feedparser.parse(r.content)
      count = 0
      for e in f.entries:
        if not is_recent_news(e):
          continue
        # 去掉媒体后缀冗余（如 " - Khmer Times"）保持标题干净
        raw_title = e.title.strip()
        clean_title = raw_title.rsplit(' - ', 1)[0].strip()
        if clean_title not in seen_titles:
          seen_titles.add(clean_title)
          source_name = (
              e.source.title
              if hasattr(e, 'source') and hasattr(e.source, 'title')
              else '公开媒体'
          )
          pub_time = (
              e.published[:16] if hasattr(e, 'published') else today
          )
          news_list.append({
              '分类': feed_cfg['category'],
              '标题': clean_title,
              '来源': source_name,
              '发布时间': pub_time,
              '链接': e.link,
          })
          count += 1
          if count >= feed_cfg['limit']:
            break
    except Exception as ex:
      print(f"   [提示] 抓取 [{feed_cfg['category']}] 异常: {ex}")

  # 宁缺毋滥：有几条算几条，绝不硬凑旧闻
  print(f'   今日共筛出 {len(news_list)} 条真实当天新闻。')

  if news_list:
    news_list = translate_titles_to_zh(news_list)

  # 生成 AI 摘要（若有当天新闻）
  analysis = ''
  if news_list and GEMINI_KEY:
    formatted_news = '\n'.join(
        [f"[{n['分类']}] {n['标题']} ({n['来源']})" for n in news_list]
    )
    prompt = f"""你是驻柬埔寨航空与政经观察员。请根据以下今日（{today}）采集的 {len(news_list)} 条真实当天新闻，用中文输出一份简明客观的《柬埔寨每日动态》要点综述（仅陈述客观动态，分点列出，不需运营建议）：
{formatted_news}"""
    try:
      api_url = f'{GEMINI_HOST}/v1beta/models/gemini-2.5-flash:generateContent?key={GEMINI_KEY}'
      res = requests.post(
          api_url,
          json={'contents': [{'parts': [{'text': prompt}]}]},
          timeout=30,
      )
      if res.status_code == 200:
        analysis = res.json()['candidates'][0]['content']['parts'][0]['text']
        print('   AI 要点综述生成成功！')
    except Exception as e:
      print(f'   [提示] AI 综述跳过: {e}')

  # 保存 Excel 与 Word（仅当有新闻时生成附件）
  if news_list:
    pd.DataFrame(news_list).to_excel(
        f'reports/柬埔寨每日动态_{today}.xlsx', index=False
    )
    doc = Document()
    doc.add_heading(f'柬埔寨每日动态 ({today})', 0)
    if analysis:
      doc.add_paragraph(analysis)
    for cat in [
        '中文媒体头条',
        '民航与机场动态',
        '竞争航司动态',
        '经济环境与旅游',
    ]:
      cat_items = [n for n in news_list if n['分类'] == cat]
      if cat_items:
        doc.add_heading(cat, level=1)
        for n in cat_items:
          doc.add_paragraph(f"• {n['标题']} —— [{n['来源']}]")
    doc.save(f'reports/柬埔寨每日动态_{today}.docx')

  # 生成手机端完整网页 docs/index.html（标题严格为“柬埔寨每日动态”）
  html_body = ''
  if not news_list:
    html_body = (
        '<div style="padding:30px 10px;text-align:center;color:#666;">'
        '今日暂未监测到新的民航或重大政经动态。</div>'
    )
  else:
    if analysis:
      formatted_ai = analysis.replace('\n', '<br>')
      html_body += (
          '<div style="background:#f0f7ff;padding:14px;border-radius:8px;'
          'margin-bottom:18px;font-size:14px;color:#1e3a8a;">'
          f'<strong>今日核心动态综述：</strong><br>{formatted_ai}</div>'
      )

    for cat in [
        '中文媒体头条',
        '民航与机场动态',
        '竞争航司动态',
        '经济环境与旅游',
    ]:
      cat_items = [n for n in news_list if n['分类'] == cat]
      if cat_items:
        html_body += f'<h2>{cat}</h2><ul>'
        for n in cat_items:
          html_body += (
              f"<li><a href='{n['链接']}' target='_blank'>{n['标题']}</a>"
              f" <span class='src'>[{n['来源']}]</span></li>"
          )
        html_body += '</ul>'

