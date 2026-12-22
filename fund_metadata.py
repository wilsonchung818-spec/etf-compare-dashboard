"""公开基金身份资料；此模块不获取或使用任何价格、净值行情。"""
import json
import re
from html import unescape
from pathlib import Path
from urllib.request import Request, urlopen
import streamlit as st


def read_public(url):
    with urlopen(Request(url, headers={'User-Agent': 'Mozilla/5.0'}), timeout=8) as response:
        return response.read().decode('utf-8-sig')


@st.cache_data(ttl=86400, show_spinner=False)
def directory():
    try:
        text = read_public('https://fund.eastmoney.com/js/fundcode_search.js')
        rows = json.loads(text[text.index('['):text.rindex(']')+1])
        return {r[0]: r[2] for r in rows if re.fullmatch(r'\d{6}', r[0])}
    except Exception:
        return json.loads(Path(__file__).with_name('fund_directory.json').read_text(encoding='utf-8'))


def normalize(name):
    for old, new in [('交易型开放式指数证券投资基金','ETF'),('交易型开放式证券投资基金','ETF'),
                     ('发起式',''),('发起',''),('联接基金',''),('联接','')]:
        name = name.replace(old, new)
    return re.sub(r'\s+', '', name)


@st.cache_data(ttl=86400, show_spinner=False)
def full_name(code):
    if not re.fullmatch(r'\d{6}', code):
        raise ValueError('基金代码无效')
    text = read_public(f'https://fundf10.eastmoney.com/jbgk_{code}.html')
    match = re.search(r'<th>基金全称</th>\s*<td[^>]*>(.*?)</td>', text, re.S)
    if not match:
        raise ValueError('未能读取基金身份资料')
    return unescape(re.sub('<[^>]+>', '', match[1])).strip()


@st.cache_data(ttl=86400, show_spinner=False)
def lookup(code):
    """名称仅筛选候选，再核对法定全称中的同一目标ETF。不得以模糊匹配确认联接关系。"""
    try:
        target = full_name(code)
        canonical = normalize(target)
        candidates = [(c,n) for c,n in directory().items()
                      if 'ETF' in n and '联接' in n and
                      normalize(re.sub(r'[ACEIRT]$', '', n)) == canonical]
        funds = []
        for c,n in candidates[:20]:
            try:
                legal = full_name(c)
                if '联接基金' in legal and normalize(legal) == canonical:
                    funds.append({'code':c,'name':n})
            except Exception:
                continue
        return {'name': canonical, 'funds':funds,
                'source':f'https://fundf10.eastmoney.com/jbgk_{code}.html'}, None
    except Exception as exc:
        return {}, f'基金身份资料暂不可用：{exc}'
