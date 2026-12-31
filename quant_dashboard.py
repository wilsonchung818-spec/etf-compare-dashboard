"""A 股量化驾驶舱：公开同花顺快照/日 K，行情失败时回退 ashare-data-lite。"""
from datetime import datetime, timedelta, timezone
from html import escape
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import json
import os

import streamlit as st
from ashare_data import get_stock_history, get_stock_quotes

CN = timezone(timedelta(hours=8))
API = "https://fuyao.aicubes.cn"
DEFAULT = ("002638", "300417", "300768", "000333", "600519", "000001")
UI_VERSION = 2


def api_key():
    try:
        return os.getenv("HITHINK_FINANCE_API_KEY") or st.secrets.get("HITHINK_FINANCE_API_KEY", "")
    except Exception:
        return os.getenv("HITHINK_FINANCE_API_KEY", "")


def thscode(code):
    return code + (".SH" if code.startswith(("6", "9")) else
                   ".BJ" if code.startswith(("4", "8")) else ".SZ")


def api_get(path, params):
    key = api_key()
    if not key:
        raise RuntimeError("未配置同花顺 API Key")
    req = Request(API + path + "?" + urlencode(params),
                  headers={"X-api-key": key, "Accept": "application/json"})
    with urlopen(req, timeout=12) as response:
        body = json.load(response)
    if body.get("code") != 0:
        raise RuntimeError("接口返回 " + str(body.get("code")) + "：" + str(body.get("message", "")))
    return body.get("data") or {}


def stamp(ms):
    return datetime.fromtimestamp(ms / 1000, CN).strftime("%Y-%m-%d %H:%M:%S") if ms else None


def number(value):
    try:
        return float(value) if value is not None else None
    except (ValueError, TypeError):
        return None


@st.cache_data(ttl=15, show_spinner=False)
def quotes(codes):
    """只对自选池批量询价；不将本池统计冒充全市场数据。"""
    if not codes:
        return {}, "—", "无标的"
    try:
        data = api_get("/api/a-share/prices/snapshot",
                       {"thscodes": ",".join(thscode(c) for c in codes)})
        rows = {x["ticker"]: {"price": number(x.get("last_price")),
                               "pct": number(x.get("price_change_ratio_pct")),
                               "volume": number(x.get("volume")),
                               "turnover": number(x.get("turnover"))}
                for x in data.get("item", []) if x.get("ticker")}
        if not rows:
            raise ValueError("空行情")
        return rows, stamp(data.get("timestamp")) or "未提供", "同花顺快照"
    except Exception:
        data = {}
        times = []
        for q in get_stock_quotes(list(codes)) or []:
            if q is None:
                continue
            prev = number(getattr(q, "prev_close", None))
            last = number(getattr(q, "last", None))
            ts = getattr(q, "timestamp", None)
            if isinstance(ts, datetime):
                times.append((ts.replace(tzinfo=CN) if ts.tzinfo is None else ts.astimezone(CN)))
            data[q.code] = {"price": last, "pct": (last / prev - 1) * 100 if last and prev else None,
                            "volume": number(getattr(q, "volume", None)),
                            "turnover": number(getattr(q, "turnover", None))}
        if not data:
            return {}, "—", "行情不可用"
        return data, max(times).strftime("%Y-%m-%d %H:%M:%S") if times else "未提供", "ashare-data-lite 回退"


@st.cache_data(ttl=3600, show_spinner=False)
def history(codes, day):
    start = datetime.now(CN) - timedelta(days=110)
    if api_key():
        try:
            rows = {}
            for offset in range(0, len(codes), 10):
                part = codes[offset:offset + 10]
                data = api_get("/api/a-share/prices/historical-batch", {
                    "thscodes": ",".join(thscode(c) for c in part), "interval": "1d",
                    "start": int(start.timestamp() * 1000), "end": int(datetime.now(CN).timestamp() * 1000),
                    "adjust": "none"})
                for group in data.get("item", []):
                    code = str(group.get("thscode", ""))[:6]
                    rows[code] = [{"day": stamp(b.get("date_ms"))[:10],
                                   "close": number(b.get("close_price")),
                                   "volume": number(b.get("volume")),
                                   "turnover": number(b.get("turnover"))}
                                  for b in group.get("item", []) if b.get("date_ms")]
            if rows:
                return rows, "同花顺日 K"
        except Exception:
            pass
    rows = {}
    for code in codes:
        try:
            bars = get_stock_history(code, start.date().isoformat(), day)
            rows[code] = [{"day": b.timestamp.date().isoformat(), "close": number(b.close),
                           "volume": number(getattr(b, "volume", None)),
                           "turnover": number(getattr(b, "turnover", None))} for b in bars]
        except Exception:
            rows[code] = []
    return rows, "ashare-data-lite 日 K 回退"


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


def render(catalog, saved_codes):
    from pathlib import Path
    import quant_ui
    st.html("<style>" + Path(__file__).with_name("quant_ui.css").read_text(encoding="utf-8") + "</style>")
    all_codes = list(dict.fromkeys(tuple(saved_codes) + DEFAULT + tuple(catalog)))
    choices = {c: catalog.get(c, c) for c in all_codes}
    with st.expander("配置股票池与数据源", expanded=False):
        selected = st.multiselect("驾驶舱股票池", all_codes, default=all_codes[:6],
                                  format_func=lambda c: f"{choices[c]} {c}", key="quant_pool")
        st.caption("统计范围为当前所选股票池；未接入的数据在原卡片位置注明。")
        if not api_key():
            st.caption("同花顺 Key 未配置，当前使用 ashare-data-lite 回退；在 Streamlit Secrets 配置 HITHINK_FINANCE_API_KEY。")
    tab = st.radio("驾驶舱视图", ["选股", "盯盘", "指标"], horizontal=True,
                   key="quant_tab", label_visibility="collapsed")
    if not selected:
        st.html('<div class="quant-app">请选择驾驶舱股票池。</div>')
        return
    bars, hist_source = history(tuple(selected), datetime.now(CN).date().isoformat())
    from stock_dashboard import read_stock_backup
    backup = read_stock_backup()
    industries = {}
    sector_names = {x["code"]: x["name"] for x in backup.get("industries", [])}
    for board, members in backup.get("members", {}).items():
        for member in members:
            industries[member["code"]] = sector_names.get(board, "未分类")
    live_panel(selected, choices, bars, tab, hist_source, industries)


@st.fragment(run_every=15)
def live_panel(selected, names, bars, tab, hist_source, industries):
    import quant_ui
    now = datetime.now(CN)
    try:
        current, data_time, source = quotes(tuple(selected))
    except Exception:
        current, data_time, source = {}, "—", "行情不可用"
    metrics = {c: indicators(bars.get(c, [])) for c in selected}
    st.html(quant_ui.page(tab, selected, names, metrics, bars, current, industries,
                          data_time, source, hist_source, now))
