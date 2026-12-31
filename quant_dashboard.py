"""A 股量化驾驶舱：同花顺全市场扫描、规则选股与自动盯盘。"""
from datetime import datetime, timedelta, timezone
from html import escape
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import json
import os

import streamlit as st

CN = timezone(timedelta(hours=8))
API = "https://fuyao.aicubes.cn"
UI_VERSION = 3


def api_key():
    try:
        return os.getenv("HITHINK_FINANCE_API_KEY") or st.secrets.get("HITHINK_FINANCE_API_KEY", "")
    except Exception:
        return os.getenv("HITHINK_FINANCE_API_KEY", "")


def stamp(ms):
    return datetime.fromtimestamp(ms / 1000, CN).strftime("%Y-%m-%d %H:%M:%S") if ms else None


def number(value):
    try:
        return float(value) if value is not None else None
    except (ValueError, TypeError):
        return None


def indicators(bars):
    close = [b["close"] for b in bars if b.get("close") and b["close"] > 0]
    if not close:
        return {"涨跌序列": 0, "20日涨幅": None, "MA20": None, "RSI14": None, "量比5/20": None,
                "分数": None, "状态": "数据不足"}
    streak = 0
    for a, b in zip(reversed(close[:-1]), reversed(close[1:])):
        if b > a and streak >= 0:
            streak += 1
        elif b < a and streak <= 0:
            streak -= 1
        else:
            break
    ret20 = (close[-1] / close[-20] - 1) * 100 if len(close) >= 20 else None
    ma20 = sum(close[-20:]) / 20 if len(close) >= 20 else None
    delta = [b - a for a, b in zip(close[-15:-1], close[-14:])] if len(close) >= 15 else []
    gains = sum(max(x, 0) for x in delta)
    losses = sum(max(-x, 0) for x in delta)
    rsi = 100 * gains / (gains + losses) if gains + losses else (50 if delta else None)
    vols = [b["volume"] for b in bars if b.get("volume") is not None]
    ratio = ((sum(vols[-5:]) / 5) / (sum(vols[-20:]) / 20)
             if len(vols) >= 20 and sum(vols[-20:]) > 0 else None)
    # 公开可复核的简化评分；缺失指标不补零评分。
    score = (round(40 + (15 if close[-1] > ma20 else -10) +
                   (15 if ret20 > 0 else -10) +
                   (10 if ratio >= 1.2 else 0) +
                   (10 if 40 <= rsi <= 70 else -5) +
                   (10 if streak >= 3 else 0))
             if ma20 is not None and ret20 is not None and ratio is not None and rsi is not None else None)
    return {"涨跌序列": streak, "20日涨幅": ret20, "MA20": ma20, "RSI14": rsi,
            "量比5/20": ratio, "分数": max(0, min(100, score)) if score is not None else None,
            "状态": "上涨" if streak > 0 else "下跌" if streak < 0 else "震荡"}


def fmt(value, suffix="", digits=2):
    return f"{value:+.{digits}f}{suffix}" if value is not None else "—"


@st.cache_resource(show_spinner=False)
def market_engine(_key, fingerprint):
    from quant_engine import Engine
    return Engine(_key, indicators)


def render(catalog=None, saved_codes=None):
    from pathlib import Path
    import hashlib
    st.html("<style>" + Path(__file__).with_name("quant_ui.css").read_text(encoding="utf-8") + "</style>")
    tab = st.radio("驾驶舱视图", ["选股", "盯盘", "指标"], horizontal=True,
                   key="quant_tab", label_visibility="collapsed")
    key = api_key()
    if not key:
        st.html('<div class="quant-app"><div class="empty">请在 Streamlit Secrets 配置同花顺 HITHINK_FINANCE_API_KEY，以启动全市场自动扫描。</div></div>')
        return
    engine = market_engine(key, hashlib.sha256(key.encode()).hexdigest())
    live_panel(engine, tab)


@st.fragment(run_every=1)
def live_panel(engine, tab):
    import quant_ui
    from stock_dashboard import read_stock_backup
    engine.touch()
    state = engine.view()
    result = state['result']
    now = datetime.now(CN)
    if not result:
        message = state['error'] or state['stage']
        st.html('<div class="quant-app"><div class="freshness">源端数据时间：尚未取得有效数据</div><div class="empty">' +
                escape(message) + '<p>首次自动下载全市场日K并建库，完成后自动显示；无需选择股票。</p></div></div>')
        return
    backup = read_stock_backup()
    industries = {}
    sector_names = {x['code']: x['name'] for x in backup.get('industries', [])}
    for board, members in backup.get('members', {}).items():
        for member in members:
            industries[member['code']] = sector_names.get(board, '未分类')
    selected = result['monitor'] if tab == '盯盘' else result['display']
    source_time = stamp(state['quote_time']) or ('日K截止 ' + result['day'] + '（源端无盘中时分秒）')
    html = quant_ui.page(tab, selected, result['names'], result['metrics'], result['bars'],
                         state['quotes'], industries, source_time,
                         '同花顺 · 全市场规则扫描', '同花顺全市场日K', now,
                         scan=result['counts'])
    interval = state['interval']
    status = '盘中报价最快1秒检查，当前间隔 ' + str(interval) + ' 秒；日线扫描每5分钟检查更新。'
    error = state.get('error') or state.get('quote_error')
    if error:
        status += ' 保留最近有效结果：' + str(error)
    st.html(html + '<div class="quant-app"><footer>' + escape(status) + '</footer></div>')
