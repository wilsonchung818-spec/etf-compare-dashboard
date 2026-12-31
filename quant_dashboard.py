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


def dark_table(rows):
    if not rows:
        st.html('<div class="q-empty">当前股票池暂无符合条件的标的</div>')
        return
    cols = list(rows[0])
    template = f"minmax(110px,2fr) repeat({len(cols)-1},minmax(65px,1fr))"
    head = ''.join('<span>' + escape(str(c)) + '</span>' for c in cols)
    body = ''.join('<div class="q-row" style="grid-template-columns:' + template + '">' +
                   ''.join('<span data-label="' + escape(str(k), quote=True) + '">' +
                           escape(str(v if v is not None else '—')) + '</span>'
                           for k, v in row.items()) + '</div>' for row in rows)
    st.html('<div class="q-table"><div class="q-row q-th" style="grid-template-columns:' +
            template + '">' + head + '</div>' + body + '</div>')


def render(catalog, saved_codes):
    st.html("""<style>
      .q-wrap{background:#0b111d;color:#e8f0ff;padding:15px;border-radius:16px;}
      .q-head{font-weight:750;font-size:22px;margin-bottom:4px}.q-sub{color:#93a7c4;font-size:11px}
      .q-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:9px;margin:12px 0}
      .q-card{background:#111a29;border:1px solid #253146;border-radius:12px;padding:12px;min-width:0}
      .q-card small{color:#93a7c4}.q-card strong{display:block;font-size:23px;margin-top:7px}
      .q-table{background:#0b111d;color:#e8f0ff;border:1px solid #253146;border-radius:13px;padding:5px 12px;margin:5px 0 12px}
      .q-row{display:grid;gap:7px;border-bottom:1px solid #253146;padding:10px 2px;font-size:12px;align-items:center}
      .q-row:last-child{border:0}.q-th{color:#93a7c4;font-size:11px}.q-empty{color:#93a7c4;background:#111a29;padding:14px;border-radius:10px}
      @media(max-width:650px){.q-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.q-head{font-size:17px}.q-card strong{font-size:18px}}
      @media(max-width:650px){.q-th{display:none}.q-row:not(.q-th){display:grid;grid-template-columns:repeat(2,minmax(0,1fr))!important}
        .q-row span{min-width:0;overflow-wrap:anywhere}.q-row span:before{content:attr(data-label) ' ';display:block;color:#93a7c4;font-size:9px}}
    </style><div class="q-wrap"><div class="q-head">A股量化驾驶舱 · 选股 / 盯盘 / 指标</div>
    <div class="q-sub">公开行情与日 K 驱动 · 统计范围为下方自选池</div></div>""")
    all_codes = list(dict.fromkeys(tuple(saved_codes) + DEFAULT))
    if not api_key():
        st.warning("同花顺 API Key 尚未配置到 Streamlit Secrets；当前使用 ashare-data-lite 行情回退。")
    choices = {c: catalog.get(c, c) for c in all_codes}
    selected = st.multiselect("驾驶舱股票池", all_codes, default=all_codes[:6],
                              format_func=lambda c: f"{choices[c]} {c}", key="quant_pool")
    if not selected:
        st.info("选择股票后显示驾驶舱。")
        return
    bars, hist_source = history(tuple(selected), datetime.now(CN).date().isoformat())
    st.caption("日 K 来源：" + hist_source + "；指标按最近完整日线计算，非盘中 tick。")
    tab = st.radio("驾驶舱视图", ["选股", "盯盘", "指标"], horizontal=True, key="quant_tab")
    live_panel(selected, choices, bars, tab)


@st.fragment(run_every=15)
def live_panel(selected, names, bars, tab):
    now = datetime.now(CN)
    try:
        current, data_time, source = quotes(tuple(selected))
    except Exception:
        current, data_time, source = {}, "—", "行情不可用"
    st.caption(f"数据时效（北京）：{data_time} · {source}；当前检查时间 {now:%Y-%m-%d %H:%M:%S}")
    metrics = {c: indicators(bars.get(c, [])) for c in selected}
    up = sum(1 for c in selected if (current.get(c, {}).get("pct") or 0) > 0)
    down = sum(1 for c in selected if (current.get(c, {}).get("pct") or 0) < 0)
    strong = sum(1 for x in metrics.values() if x["分数"] is not None and x["分数"] >= 70)
    st.html('<div class="q-grid">' +
            f'<div class="q-card"><small>监测标的</small><strong>{len(selected)}</strong></div>' +
            f'<div class="q-card"><small>上涨 / 下跌</small><strong>{up} / {down}</strong></div>' +
            f'<div class="q-card"><small>评分 ≥ 70</small><strong>{strong}</strong></div></div>')
    if tab == "选股":
        st.markdown("##### 连续下跌 · 观察反转")
        falling = sorted((c for c in selected if metrics[c]["涨跌序列"] <= -3),
                         key=lambda c: metrics[c]["涨跌序列"])
        dark_table([{"股票": names[c] + " " + c, "连续下跌": -metrics[c]["涨跌序列"],
                       "20日涨幅": fmt(metrics[c]["20日涨幅"], "%"),
                       "评分": metrics[c]["分数"]} for c in falling])
        st.markdown("##### 连续上涨 · 趋势延续")
        rising = sorted((c for c in selected if metrics[c]["涨跌序列"] >= 3),
                        key=lambda c: metrics[c]["涨跌序列"], reverse=True)
        dark_table([{"股票": names[c] + " " + c, "连续上涨": metrics[c]["涨跌序列"],
                       "20日涨幅": fmt(metrics[c]["20日涨幅"], "%"),
                       "评分": metrics[c]["分数"]} for c in rising])
        st.markdown("##### 综合评分 · 当前股票池")
        ranked = sorted(selected, key=lambda c: metrics[c]["分数"] if metrics[c]["分数"] is not None else -1,
                        reverse=True)
        dark_table([{"股票": names[c] + " " + c, "分数": metrics[c]["分数"],
                    "状态": metrics[c]["状态"]} for c in ranked])
    elif tab == "盯盘":
        st.markdown("##### 自选池快照")
        dark_table([{"股票": names[c] + " " + c,
                       "现价": current.get(c, {}).get("price"),
                       "今日涨跌幅": fmt(current.get(c, {}).get("pct"), "%"),
                       "20日涨幅": fmt(metrics[c]["20日涨幅"], "%"),
                       "状态": metrics[c]["状态"]} for c in selected])
        st.caption("公开 REST 不提供分钟 K、tick 或盘中主力资金；此处仅显示源端最新快照。")
    else:
        st.markdown("##### 五维指标 · 当前股票池")
        dark_table([{"股票": names[c] + " " + c,
                       "趋势 MA20": fmt(metrics[c]["MA20"]),
                       "量比5/20": fmt(metrics[c]["量比5/20"]),
                       "RSI14": fmt(metrics[c]["RSI14"]),
                       "20日涨幅": fmt(metrics[c]["20日涨幅"], "%"),
                       "连续涨跌": metrics[c]["涨跌序列"],
                       "评分": metrics[c]["分数"]} for c in selected])
        st.caption("评分仅为透明的研究排序：MA20、20日涨幅、量比、RSI、连续上涨；缺失任一核心指标时不评分，不构成交易指令。")
