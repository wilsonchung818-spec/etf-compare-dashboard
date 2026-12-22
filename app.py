"""运行：streamlit run app.py。云端和本地均使用北京时间。"""

from datetime import date, datetime, time, timedelta, timezone
from math import isfinite
import json
import re
from html import escape

import pandas as pd  # Streamlit 自带依赖，无需额外安装。
import streamlit as st
from ashare_data import get_etf_history, get_etf_quotes


ETFS = (
    ("159526", "机器人嘉实"),
    ("159583", "通信ETF富国"),
    ("588170", "半导体华夏"),
    ("159506", "创新药ETF富国"),
    ("518850", "华夏ETF黄金"),
    ("515450", "红利低波ETF"),
)

COLORS = ["#2878E8", "#08A6A6", "#9363D7", "#E3A22F", "#E76B86", "#637994",
          "#27A5C4", "#B59521", "#6657AC", "#728E39", "#CF663A", "#64748B"]
BEIJING = timezone(timedelta(hours=8))


def market_now():
    return datetime.now(BEIJING)


def validate_etf(code, name):
    code, name = code.strip(), name.strip()
    if not re.fullmatch(r"[0-9]{6}", code):
        raise ValueError("请输入6位数字ETF代码。")
    if not name or len(name) > 40:
        raise ValueError("请输入1至40个字符的ETF名称。")
    return code, name


def parse_watchlist(raw):
    """网址保存每个访问者自己的配置，不写入云端临时文件。"""
    if len(raw) > 10000:
        raise ValueError("自选配置过长。")
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise ValueError("自选配置格式错误。")
    items, seen = [], set()
    if len(data["items"]) > 50:
        raise ValueError("最多添加50只ETF。")
    for item in data["items"]:
        if not isinstance(item, list) or len(item) != 2 or not all(isinstance(x, str) for x in item):
            raise ValueError("ETF配置格式错误。")
        code, name = validate_etf(*item)
        if code in seen:
            raise ValueError(f"代码重复：{code}")
        items.append((code, name))
        seen.add(code)
    visible = data.get("visible", list(seen))
    if not isinstance(visible, list) or any(not isinstance(c, str) or c not in seen for c in visible):
        raise ValueError("显示列表包含未知代码。")
    return items, list(dict.fromkeys(visible))


def save_watchlist():
    st.query_params["watchlist"] = json.dumps(
        {"items": st.session_state.etf_items, "visible": st.session_state.etf_visible},
        ensure_ascii=False, separators=(",", ":"),
    )


def manage_etfs():
    if "etf_items" not in st.session_state:
        try:
            raw = st.query_params.get("watchlist")
            items, visible = parse_watchlist(raw) if raw is not None else (list(ETFS), [c for c, _ in ETFS])
        except (ValueError, TypeError) as exc:
            st.warning(f"无法读取网址中的自选配置：{exc}，已显示初始列表。")
            items, visible = list(ETFS), [c for c, _ in ETFS]
        st.session_state.etf_items = items
        st.session_state.etf_visible = visible
    with st.sidebar:
        st.header("我的ETF")
        st.caption("所有ETF均可改名、隐藏或移除，包括初始6只。")
        with st.form("add_etf"):
            code = st.text_input("ETF代码", max_chars=6, placeholder="6位数字", key="new_etf_code")
            name = st.text_input("ETF名称 / 自定义名称", max_chars=40, key="new_etf_name")
            submitted = st.form_submit_button("添加 / 更新名称", key="add_etf_submit")
        if submitted:
            try:
                code, name = validate_etf(code, name)
                items = dict(st.session_state.etf_items)
                if code not in items and len(items) >= 50:
                    raise ValueError("最多添加50只ETF。")
                items[code] = name
                st.session_state.etf_items = list(items.items())
                if code not in st.session_state.etf_visible:
                    st.session_state.etf_visible.append(code)
                save_watchlist()
                st.success(f"已保存 {code} {name}")
            except ValueError as exc:
                st.error(str(exc))
        labels = dict(st.session_state.etf_items)
        st.multiselect("需要显示的ETF", list(labels), key="etf_visible",
                       format_func=lambda value: f"{value} {labels[value]}", on_change=save_watchlist)
        if labels:
            remove = st.selectbox("移除ETF", list(labels),
                                  format_func=lambda value: f"{value} {labels[value]}")
            if st.button("移除", key="remove_etf"):
                st.session_state.etf_items = [(c, n) for c, n in st.session_state.etf_items if c != remove]
                # widget 本轮已创建，用回调前的下一轮应用新选中值。
                st.session_state.pending_visible = [c for c in st.session_state.etf_visible if c != remove]
                st.query_params["watchlist"] = json.dumps(
                    {"items": st.session_state.etf_items, "visible": st.session_state.pending_visible},
                    ensure_ascii=False, separators=(",", ":"))
                st.rerun()
        st.caption("修改会保存到当前网址。请收藏修改后的完整网址，手机或服务重启后用该网址恢复。")
    return tuple((c, n) for c, n in st.session_state.etf_items if c in st.session_state.etf_visible)


def positive_price(value):
    try:
        number = float(value)
        return number if isfinite(number) and number > 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def bar_date(bar):
    """ashare-data-lite 的 Bar.timestamp 是带时区的 datetime。"""
    stamp = getattr(bar, "timestamp", None)
    if isinstance(stamp, datetime):
        return stamp.date()
    if isinstance(stamp, date):
        return stamp
    if isinstance(stamp, str):
        try:
            return date.fromisoformat(stamp[:10])
        except ValueError:
            pass
    return None


def ordered_bars(bars, end):
    by_date = {}
    for bar in bars or []:
        day = bar_date(bar)
        if day is not None and day <= end:
            by_date[day] = bar
    return [by_date[day] for day in sorted(by_date)]


def fetch_window(code, today, count, initial_days):
    """不足时每次向前扩展10自然日；有上限，避免空数据无限请求。"""
    bars = []
    for extra in range(0, 101, 10):
        start = today - timedelta(days=initial_days + extra)
        bars = ordered_bars(
            get_etf_history(code, start.isoformat(), today.isoformat()), today
        )
        if len(bars) >= count:
            return bars[-count:]
    raise ValueError(f"日线不足{count}条（仅{len(bars)}条）")


def interval_return(bars):
    first = positive_price(bars[0].close)
    last = positive_price(bars[-1].close)
    if first is None or last is None:
        raise ValueError("区间收盘价无效")
    return (last / first - 1) * 100


@st.cache_data(ttl=3600, show_spinner=False)
def load_history(today, etfs):
    # today 参与缓存键：跨日首次访问重新计算，日内缓存有效期3600秒。
    results, errors = {}, []
    for code, _ in etfs:
        results[code] = {"日线": {}}
        for label, count, days in (("近1月", 20, 30), ("近3月", 60, 95)):
            try:
                bars = fetch_window(code, today, count, days)
                results[code][label] = interval_return(bars)
                results[code]["日线"][label] = [
                    (bar_date(bar).isoformat(), positive_price(bar.close))
                    for bar in bars
                ]
            except Exception as exc:
                results[code][label] = None
                errors.append(f"{code} {label}：{exc}")
    return results, errors


def trend_options(history, period, live_prices=None, today=None, etfs=ETFS):
    """每只ETF以区间首日收盘价为基准，逐日计算累计涨跌幅。"""
    dates = sorted({
        day for code, _ in etfs
        for day, _ in history[code]["日线"].get(period, [])
    })
    if live_prices is not None and today is not None:
        dates = sorted(set(dates) | {today.isoformat()})
    lines = []
    for code, name in etfs:
        points = history[code]["日线"].get(period, [])
        base = points[0][1] if points else None
        values = {
            day: (close / base - 1) * 100 if close and base else None
            for day, close in points
        }
        if live_prices is not None and today is not None:
            # 今天的点随报价更新，仍与历史首日比较；绝不把单日涨幅接到累计线上。
            last = live_prices.get(code)
            values[today.isoformat()] = (last / base - 1) * 100 if last and base else None
        lines.append({
            "name": name, "type": "line", "showSymbol": False,
            "connectNulls": False, "smooth": False,
            "lineStyle": {"width": 2.5},
            "emphasis": {"focus": "series"},
            "data": [values.get(day) for day in dates],
        })
    return {
        "animation": False,
        "color": COLORS,
        "legend": {"show": False},
        "tooltip": {"trigger": "axis", "confine": True, "valueFormatter": "%.2f%%"},
        "grid": {"top": 20, "left": 8, "right": 18, "bottom": 22, "containLabel": True},
        "xAxis": {"type": "category", "data": dates, "boundaryGap": False,
                  "axisLabel": {"hideOverlap": True, "fontSize": 10}, "axisTick": {"show": False}},
        "yAxis": {"type": "value", "name": "",
                  "axisLabel": {"formatter": "%.2f%%", "fontSize": 10},
                  "splitLine": {"lineStyle": {"type": "dashed", "color": "#E5E7EB"}}},
        "series": lines,
    }


@st.cache_data(ttl=3600, show_spinner=False)
def previous_daily_close(code, today):
    bars = fetch_window(code, today, 5, 15)
    # 昨收价获取逻辑：按日期剔除今天的临时日线。
    # 若最后一条是今天，取前一条；若最后一条早于今天，就取最后一条。
    previous = [bar for bar in bars if bar_date(bar) < today]
    if not previous:
        raise ValueError("无法确定昨收价")
    price = positive_price(previous[-1].close)
    if price is None:
        raise ValueError("昨收价无效")
    return price


def previous_close(quote, code, today):
    # 昨收价获取逻辑：优先采用行情自带的有效 pre_close / prev_close。
    for field in ("pre_close", "prev_close"):
        price = positive_price(getattr(quote, field, None))
        if price is not None:
            return price
    return previous_daily_close(code, today)


def is_trading_time(now):
    clock = now.time()
    return now.weekday() < 5 and (
        time(9, 30) <= clock <= time(11, 30)
        or time(13, 0) <= clock <= time(15, 0)
    )


@st.cache_data(ttl=3, show_spinner=False)
def load_realtime(codes, today):
    """全天读取最近报价；按报价自身日期找昨收，周末也不会错误算成0。"""
    values, errors = {}, []
    try:
        quotes = get_etf_quotes(list(codes)) or []
    except Exception as exc:
        quotes = []
        errors.append(f"行情请求失败：{exc}")
    by_code = {q.code: q for q in quotes if q is not None}
    now = market_now()
    for code in codes:
        try:
            q = by_code.get(code)
            stamp = getattr(q, "timestamp", None)
            if isinstance(stamp, datetime):
                stamp = stamp.astimezone(BEIJING) if stamp.tzinfo else stamp.replace(tzinfo=BEIJING)
            else:
                raise ValueError("报价缺少交易时间")
            if stamp > now or stamp.weekday() >= 5 or stamp.time() < time(9, 30):
                raise ValueError("报价尚非有效交易报价")
            last = positive_price(q.last)
            if last is None or getattr(q, "error", None):
                raise ValueError("报价不可用")
            # 昨收价获取逻辑：优先报价自带字段，缺失则找报价日期之前的日线。
            prev = previous_close(q, code, stamp.date())
            # 实时涨跌幅计算逻辑：最新成交价 / 对应交易日昨收 - 1。
            values[code] = {"pct": (last / prev - 1) * 100, "price": last,
                            "stamp": stamp.isoformat(), "source": "行情"}
        except Exception as exc:
            errors.append(f"{code}：{exc}")
    return values, errors


def historical_snapshot(points, now):
    # 无报价时使用最近已完成交易日，不能把盘中临时日线冒充收盘。
    completed = [(day, close) for day, close in points if close and
                 (day < now.date().isoformat() or
                  (day == now.date().isoformat() and now.time() >= time(15))) ]
    if len(completed) < 2:
        return None
    (prev_day, prev), (day, last) = completed[-2:]
    return {"pct": (last / prev - 1) * 100, "price": last,
            "stamp": day + "T15:00:00+08:00", "source": "日线"}


def choose_snapshot(quote, saved, history, now):
    candidates = [x for x in (quote, saved, historical_snapshot(history, now)) if x]
    # 相同时间优先真实报价，其次会话保留值。
    return max(candidates, key=lambda x: x["stamp"]) if candidates else None


def table_html(etfs, history, snapshots):
    def cell(value):
        if value is None:
            return '<td>暂无数据</td>'
        color = 'up' if value > 0 else 'down' if value < 0 else ''
        return f'<td class="{color}">{value:+.2f}%</td>'
    rows = []
    for i, (code, name) in enumerate(etfs):
        snap = snapshots.get(code)
        stamp = datetime.fromisoformat(snap['stamp']).strftime('%m-%d %H:%M:%S') if snap else '获取失败'
        rows.append('<tr><th><span class="fund-dot" style="background:' + COLORS[i % len(COLORS)] + '"></span>' + escape(name) + '<small>' + code + '</small></th>' +
                    cell(history[code]['近1月']) + cell(history[code]['近3月']) +
                    cell(snap['pct'] if snap else None).replace('</td>',
                    '<small>' + stamp + (' · 日线' if snap and snap['source'] == '日线' else '') + '</small></td>') + '</tr>')
    return '<table class="etf-table"><thead><tr><th>ETF</th><th>近1月</th><th>近3月</th><th>最新涨幅</th></tr></thead><tbody>' + ''.join(rows) + '</tbody></table>'


@st.cache_data(ttl=60, show_spinner=False)
def load_closed_quotes(codes, today):
    return load_realtime(codes, today)


def quote_time_label(snapshots):
    stamps = [datetime.fromisoformat(x['stamp']) for x in snapshots.values() if x]
    if not stamps:
        return "等待行情"
    oldest, newest = min(stamps), max(stamps)
    if oldest == newest:
        return oldest.strftime("%m-%d %H:%M:%S")
    return oldest.strftime("%m-%d %H:%M:%S") + " ～ " + newest.strftime("%m-%d %H:%M:%S")


@st.fragment(run_every=3)
def render_dashboard(etfs=ETFS):
    if not etfs:
        st.info("请展开左上角侧边栏，添加或勾选ETF。")
        return
    now = market_now()
    active = is_trading_time(now)
    history, errors = load_history(now.date(), etfs)
    codes = tuple(c for c, _ in etfs)
    quotes, quote_errors = (load_realtime if active else load_closed_quotes)(codes, now.date())
    saved = st.session_state.setdefault("last_quotes", {})
    snapshots = {}
    for code, _ in etfs:
        snapshots[code] = choose_snapshot(quotes.get(code), saved.get(code),
                                          history[code]['日线'].get('近3月', []), now)
        if snapshots[code]:
            saved[code] = snapshots[code]
    status = "交易中 · 3秒刷新" if active else "休市 · 保留最近行情"
    st.html('<div class="market-status"><span class="status-pill">' + status +
            '</span><span>行情时间（北京） ' + quote_time_label(snapshots) + '</span></div>')
    with st.container(border=True, key="performance"):
        st.html('<div class="section-heading">业绩走势<span>区间累计涨跌幅</span></div>')
        legend = ''.join('<span><i style="background:' + COLORS[i % len(COLORS)] +
                         '"></i>' + escape(n) + '</span>' for i, (c,n) in enumerate(etfs))
        st.html('<div class="fund-legend">' + legend + '</div>')
        chart = st.empty()
        period = st.radio("对比区间", ["近1月", "近3月"], index=0, horizontal=True,
                          label_visibility="collapsed", key="period")
        live = {c: x['price'] for c, x in snapshots.items() if x and
                x['stamp'][:10] == now.date().isoformat()}
        with chart.container():
            st.echarts_chart(trend_options(history, period, live or None, now.date(), etfs), height=285)
    with st.container(border=True, key="returns"):
        st.html('<div class="section-heading">区间表现<span>涨跌幅 · %</span></div>')
        st.html(table_html(etfs, history, snapshots))
    st.caption("按昨收计算最新涨幅 · 免费行情存在延迟，刷新频率不代表行情零延迟。")
    if st.button("刷新行情", key="refresh_quotes"):
        load_realtime.clear()
        load_closed_quotes.clear()
        st.rerun(scope="fragment")
    missing = [c for c, x in snapshots.items() if not x]
    if missing:
        errors += ["暂无可用行情：" + "、".join(missing)] + quote_errors
    stale = [c for c, x in snapshots.items() if x and c not in quotes]
    if stale:
        st.caption("报价暂不可用，保留最近数据：" + "、".join(stale))
    if errors:
        st.warning("；".join(errors))


def main():
    st.set_page_config(page_title="ETF自选对比", page_icon="📈", layout="wide", initial_sidebar_state="collapsed")
    st.html("""<style>
    html,body,[data-testid="stAppViewContainer"],[data-testid="stMain"] {overflow-x:hidden;max-width:100%;}
    [data-testid="stAppViewContainer"] {background:#f4f6fa;}
    [data-testid="stMainBlockContainer"] {max-width:1000px;padding:2.5rem 1.2rem 1rem;}
    [data-testid="stMainBlockContainer"] [data-testid="stVerticalBlock"] {gap:.55rem;}
    .st-key-performance,.st-key-returns {background:#fff;border-radius:18px!important;border:1px solid #e8edf5!important;box-shadow:0 3px 14px #24395206;padding:16px!important;}
    .app-heading {font-size:26px;font-weight:750;letter-spacing:-.6px;color:#172a46;margin:0;}
    .app-heading span {font-size:11px;letter-spacing:1.5px;color:#8796aa;margin-left:12px;font-weight:500;}
    .section-heading {font-size:18px;font-weight:700;color:#233852;display:flex;align-items:center;justify-content:space-between;}
    .section-heading span {font-size:11px;font-weight:400;color:#8a96a8;}
    .market-status {display:flex;align-items:center;flex-wrap:wrap;gap:6px 12px;color:#7b899d;font-size:10px;padding:0 0 3px;}
    .status-pill {background:#e8f3f1;color:#238879;border-radius:20px;padding:4px 9px;font-weight:600;}
    .fund-legend {display:flex;flex-wrap:wrap;gap:7px 14px;font-size:11px;color:#67788d;padding-top:4px;}
    .fund-legend span {display:flex;align-items:center;gap:5px;overflow-wrap:anywhere;}
    .fund-legend i {width:12px;height:3px;border-radius:3px;flex-shrink:0;}
    .fund-dot {display:inline-block;width:5px;height:5px;border-radius:50%;margin:0 5px 2px 0;}
    .etf-table {width:100%;table-layout:fixed;border-collapse:collapse;font-size:14px;font-variant-numeric:tabular-nums;color:#233852;}
    .etf-table th,.etf-table td {padding:10px 4px;text-align:right;border-bottom:1px solid #f0f3f7;overflow-wrap:anywhere;}
    .etf-table th:first-child {width:31%;text-align:left;font-weight:600;}
    .etf-table tbody tr:last-child>* {border-bottom:0;}
    .etf-table thead {color:#8b97a8;font-size:11px;}
    .etf-table thead th {font-weight:500;}
    .etf-table small {display:block;font-size:9px;color:#939eae;font-weight:normal;margin-top:3px;}
    .etf-table .up {color:#df4560;font-weight:650;} .etf-table .down {color:#059a87;font-weight:650;}
    .st-key-performance [role="radiogroup"] {gap:6px;}
    .st-key-performance [role="radiogroup"] label {padding:6px 16px;border-radius:18px;background:#f4f6fa;margin:0;}
    .st-key-performance [role="radiogroup"] label:has(input:checked) {background:#e9f2ff;color:#2878e8;}
    .st-key-performance [role="radiogroup"] label>div:first-child {display:none;}
    [data-testid="stCaptionContainer"] p {font-size:10px;line-height:1.4;}
    @media(max-width:600px) {
      [data-testid="stMainBlockContainer"] {padding:2.4rem .65rem .8rem;}
      .st-key-performance,.st-key-returns {padding:12px 9px!important;border-radius:14px!important;}
      .app-heading {font-size:23px;} .app-heading span {font-size:9px;}
      .section-heading {font-size:16px;} .fund-legend {font-size:10px;gap:6px 10px;}
      .etf-table {font-size:11px;} .etf-table th,.etf-table td {padding:9px 2px;}
      .etf-table small {font-size:8px;} .etf-table thead {font-size:10px;}
      .market-status {font-size:9px;}
    }
    </style>""")
    if "pending_visible" in st.session_state:
        st.session_state.etf_visible = st.session_state.pop("pending_visible")
    st.html('<div class="app-heading">ETF自选对比<span>MARKET WATCH</span></div>')
    etfs = manage_etfs()
    render_dashboard(etfs)


if __name__ == "__main__":
    main()
