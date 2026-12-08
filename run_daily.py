from datetime import datetime
import os
import urllib.parse
from docx import Document
import feedparser
import pandas as pd
import requests

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE_DIR)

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

today = datetime.now().strftime('%Y-%m-%d')
os.makedirs('reports', exist_ok=True)


# 安全还原官方域名，防止复制时子域名丢失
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

print('1. 正在全网聚合柬埔寨政经、民航与竞品航司情报...')

RSS_FEEDS = [
    # 类别一：民航与机场动态（SSCA、德崇KTI、暹粒SAI、西港KOS、IATA、CATA、GDS 1A/1G/1S/1E）
    {
        'category': '民航与机场动态',
        'url': (
            GNEWS_BASE
            + urllib.parse.quote(
                '("SSCA" OR "Techo International Airport" OR "Siem Reap Angkor'
                ' International Airport" OR "Sihanoukville airport" OR "Cambodia'
                ' aviation" OR "CATA" OR "IATA" OR "Amadeus" OR "Travelport" OR'
                ' "Sabre" OR "TravelSky") Cambodia'
            )
            + '&hl=en-US&gl=US&ceid=US:en'
        ),
        'limit': 6,
    },
    # 类别二：竞争航司动态（东航、南航、厦航、春秋、柬国航、柬航、天空吴哥及中柬航线）
    {
        'category': '竞争航司动态',
        'url': (
            GNEWS_BASE
            + urllib.parse.quote(
                '("China Eastern" OR "China Southern" OR "XiamenAir" OR "Spring'
                ' Airlines" OR "Air Cambodia" OR "Cambodia Angkor Air" OR'
                ' "Cambodia Airways" OR "Sky Angkor") (Cambodia OR Phnom Penh'
                ' OR Siem Reap)'
            )
            + '&hl=en-US&gl=US&ceid=US:en'
        ),
        'limit': 5,
    },
    # 类别三：宏观经济与政策（英文官方及主流媒体：AKP、Khmer Times、Phnom Penh Post、Fresh News、财经/商务/旅游部）
    {
        'category': '宏观经济与政策',
        'url': (
            GNEWS_BASE
            + urllib.parse.quote(
                '(Cambodia tourism OR Cambodia economy OR "Ministry of'
                ' Tourism" OR "Ministry of Commerce" OR "Ministry of Economy'
                ' and Finance") (site:akp.gov.kh OR site:khmertimeskh.com OR'
                ' site:phnompenhpost.com OR site:freshnewsasia.com)'
            )
            + '&hl=en-US&gl=US&ceid=US:en'
        ),
        'limit': 5,
    },
    # 类别四：华文媒体核心报道（柬华日报、柬中时报、柬埔寨通等涉及经济与民航报道）
    {
        'category': '华文媒体政经民航',
        'url': (
            GNEWS_BASE
            + urllib.parse.quote(
                '(柬埔寨 民航 OR 德崇国际机场 OR 暹粒机场 OR 西港机场 OR 东航 OR'
                ' 南航 OR 厦航 OR 春秋航空 OR 柬埔寨航空 OR 旅游部 OR 财经部)(site:cc-times.com OR site:jianhuadaily.com OR'
                ' site:khmertimeschinese.com OR site:tnaot.cn OR site:m-chinese.freshnews.com.kh)'
            )
            + '&hl=zh-CN&gl=CN&ceid=CN:zh-Hans'
        ),
        'limit': 6,
    },
]

news_list = []
seen_titles = set()
headers = {
    'User-Agent': (
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
        ' (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36'
    )
}

for feed_cfg in RSS_FEEDS:
  try:
    r = requests.get(feed_cfg['url'], headers=headers, timeout=12)
    f = feedparser.parse(r.content)
    count = 0
    for e in f.entries:
      title = e.title.strip()
      if title not in seen_titles:
        seen_titles.add(title)
        source_name = (
            e.source.title
            if hasattr(e, 'source') and hasattr(e.source, 'title')
            else '公开媒体聚合'
        )
        pub_date = e.published if hasattr(e, 'published') else today
        news_list.append({
            '分类': feed_cfg['category'],
            '标题': title,
            '来源': source_name,
            '发布时间': pub_date,
            '链接': e.link,
        })
        count += 1
        if count >= feed_cfg['limit']:
          break
  except Exception as ex:
    print(f"   [提示] 抓取分类 [{feed_cfg['category']}] 时网络波动: {ex}")

if not news_list:
  print('   (当前网络未能连接到聚合源，加载本地备用测试数据)')
  news_list = [{
      '分类': '民航与机场动态',
      '标题': (
          'Techo International Airport (KTI) operational readiness update'
      ),
      '来源': 'SSCA Brief',
      '发布时间': today,
      '链接': 'https://example.com',
  }]

print(
    f'   成功采集并去重 {len(news_list)} 条核心情报，正在调用 Gemini AI'
    ' 生成深度研判报告...'
)

formatted_news = '\n'.join(
    [f"[{n['分类']}] {n['标题']} (来源:{n['来源']})" for n in news_list]
)
prompt = f"""你是资深的驻柬埔寨航空市场与宏观政经分析专家。请根据以下今日采集的 {len(news_list)} 条真实情报，用中文输出一份客观、精炼的《每日市场动态报告》（日期：{today}）。
要求结构清晰，仅包含以下三个部分，无需给出运营或销售建议：
一、民航与机场核心动态（重点关注SSCA政策、德崇KTI/暹粒SAI/西港KOS三大机场、CATA/IATA及GDS系统动态）
二、竞争航司运力与航线变化（重点关注东航、南航、厦航、春秋、柬国航、柬航、天空吴哥等动作）
三、柬埔寨宏观经济与旅游政策（财经部、商务部、旅游部及主流媒体关注点）

今日采集情报列表：
{formatted_news}
"""

analysis = ''
try:
  api_url = f'{GEMINI_HOST}/v1beta/models/gemini-2.5-flash:generateContent?key={GEMINI_KEY}'
  res = requests.post(
      api_url,
      json={'contents': [{'parts': [{'text': prompt}]}]},
      timeout=30,
  )
  if res.status_code == 200:
    analysis = res.json()['candidates'][0]['content']['parts'][0]['text']
    print('   Gemini AI 深度市场分析生成成功！')
  else:
    print(f'   (AI接口返回状态 {res.status_code}: {res.text[:150]})')
except Exception as e:
  print(f'   (AI接口调用异常: {e})')

if not analysis:
  analysis = (
      f'【每日市场动态 {today}】\n今日共采集到 {len(news_list)}'
      ' 条最新市场情报，但 AI'
      ' 接口暂未返回结果（请检查网络或Key额度），详细情报清单已整理至 Word 与'
      ' Excel 附件中。'
  )

print('2. 正在生成分类 Excel 与 Word 报告文件...')
excel_path = f'reports/每日市场动态_{today}.xlsx'
pd.DataFrame(news_list).to_excel(excel_path, index=False)

doc = Document()
doc.add_heading(f'每日市场动态报告 ({today})', 0)
doc.add_paragraph(analysis)
doc.add_heading(f'附录：今日采集原始情报清单（共 {len(news_list)} 条）', level=1)

for cat in [
    '民航与机场动态',
    '竞争航司动态',
    '宏观经济与政策',
    '华文媒体政经民航',
]:
  cat_items = [n for n in news_list if n['分类'] == cat]
  if cat_items:
    doc.add_heading(cat, level=2)
    for n in cat_items:
      doc.add_paragraph(f"• {n['标题']} —— [{n['来源']}]")

word_path = f'reports/每日市场动态_{today}.docx'
doc.save(word_path)
print(f'   已生成完整报告: {excel_path} 和 {word_path}')
os.makedirs('docs', exist_ok=True)
html_items = ''
for cat in [
    '民航与机场动态',
    '竞争航司动态',
    '宏观经济与政策',
    '华文媒体政经民航',
]:
  cat_items = [n for n in news_list if n['分类'] == cat]
  if cat_items:
    html_items += f'<h2>{cat}</h2><ul>'
    for n in cat_items:
      html_items += (
          f"<li><a href='{n['链接']}' target='_blank'>{n['标题']}</a>"
          f" <span class='src'>[{n['来源']}]</span></li>"
      )
    html_items += '</ul>'

html_content = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>每日市场动态 ({today})</title>
<style>
  body {{ font-family: -apple-system, sans-serif; padding: 16px; line-height: 1.6; color: #222; background: #f7f8fa; }}
  .card {{ background: #fff; padding: 18px; border-radius: 10px; box-shadow: 0 2px 8px rgba(0,0,0,0.05); }}
  h1 {{ font-size: 20px; color: #1a56db; border-bottom: 2px solid #e5e7eb; padding-bottom: 8px; }}
  h2 {{ font-size: 16px; color: #0f172a; margin-top: 20px; background: #eff6ff; padding: 6px 10px; border-left: 4px solid #1a56db; }}
  ul {{ padding-left: 18px; }}
  li {{ margin-bottom: 10px; font-size: 15px; }}
  a {{ color: #1e40af; text-decoration: none; }}
  .src {{ color: #6b7280; font-size: 12px; }}
</style>
</head>
<body>
<div class="card">
  <h1>柬埔寨民航与政经每日动态 ({today})</h1>
  <p style="color:#666;font-size:13px;">共采集 {len(news_list)} 条最新核心情报（点击标题可直达原文）</p>
  {html_items}
</div>
</body>
</html>"""

with open('docs/index.html', 'w', encoding='utf-8') as f:
  f.write(html_content)


print('3. 正在推送摘要到微信测试号...')
if not all([WX_APPID, WX_APPSECRET, WX_OPENID, WX_TEMPLATE_ID]):
  print(
      '   [跳过] 缺少微信测试号配置参数，请检查 .env 文件中的 WX_APPID /'
      ' WX_APPSECRET / WX_OPENID / WX_TEMPLATE_ID'
  )
else:
  try:
    token_url = f'{WX_BASE}/cgi-bin/token?grant_type=client_credential&appid={WX_APPID}&secret={WX_APPSECRET}'
    token_res = requests.get(token_url, timeout=10).json()
    access_token = token_res.get('access_token')

    if not access_token:
      print('   获取 access_token 失败:', token_res)
    else:
      send_url = (
          f'{WX_BASE}/cgi-bin/message/template/send?access_token={access_token}'
      )
      clean_analysis = (
          analysis.replace('#', '')
          .replace('*', '')
          .replace('\n', ' ')
          .replace('\r', '')
          .strip()
      )
      short_content = (
          clean_analysis[:170] + '...(详见本地报告)'
          if len(clean_analysis) > 170
          else clean_analysis
      )

      payload = {
    'touser': WX_OPENID,
    'template_id': WX_TEMPLATE_ID,
    'url': 'https://wufujian92.github.io/MarketAgent/',  # 加上这一行，点击卡片直接打开完整报告！
    'data': {
        'date': {'value': today},
        'content': {
            'value': (
                f'已更新 {len(news_list)} 条民航与政经核心情报，点击本卡片查看完整长文'
            )
        },
    },
}
      push_res = requests.post(send_url, json=payload, timeout=15).json()
      if push_res.get('errcode') == 0:
        print('   微信测试号推送成功！')
      else:
        print('   微信测试号推送失败:', push_res)
  except Exception as e:
    print('   微信推送异常:', e)
