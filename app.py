"""运行：streamlit run app.py。云端和本地均使用北京时间。"""

from datetime import date, datetime, time, timedelta, timezone
from math import isfinite
import importlib
import json
import re
from html import escape
from pathlib import Path
from fund_metadata import directory, lookup
import stock_dashboard
import quant_dashboard
from stock_dashboard import render_research, stock_quotes

import pandas as pd  # Streamlit 自带依赖，无需额外安装。
import streamlit as st
from ashare_data import get_etf_history, get_etf_quotes, get_etf_catalog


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


@st.cache_resource
def trend_component():
    """本地组件在浏览器内处理指针，避免每次移动都触发行情请求。"""
    folder = Path(__file__).resolve().parent
    return st.components.v2.component(
        "etf_trend_crosshair",
        html='''<div class="trend-root">
          <div class="trend-plot">
            <svg class="trend-svg" role="img" aria-label="ETF累计涨跌幅走势"></svg>
            <button type="button" class="trend-fullscreen" aria-label="全屏" title="全屏">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                <path d="M9 4H4v5 M15 4h5v5 M4 15v5h5 M20 15v5h-5"/>
              </svg>
            </button>
          </div>
          <div class="trend-details" aria-live="off"></div>
        </div>''',
        css=(folder / "trend_chart.css").read_text(encoding="utf-8"),
        js=(folder / "trend_chart.js").read_text(encoding="utf-8"),
    )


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
        {"items": st.session_state.etf_items, "visible": st.session_state.etf_visible, "funds": st.session_state.get("etf_funds", {})},
        ensure_ascii=False, separators=(",", ":"),
    )


def fund_metadata():
    path = Path(__file__).with_name("etf_funds.json")
    base = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return {**st.session_state.get("extra_fund_metadata", {}), **base}


@st.cache_data(ttl=86400, show_spinner=False)
def load_catalog():
    try:
        catalog = get_etf_catalog()
        if not catalog:
            raise ValueError("目录为空")
        return catalog, None
    except Exception as exc:
        path = Path(__file__).with_name("etf_catalog.json")
        fallback = json.loads(path.read_text(encoding="utf-8")) if path.exists() else dict(ETFS)
        return fallback, f"在线ETF目录暂不可用，使用已保存目录：{exc}"


def fund_options(code):
    return fund_metadata().get(code, {}).get("funds", [])


def default_fund(code):
    options = fund_options(code)
    return next((x["code"] for x in options if x["name"].endswith("C")), options[0]["code"] if options else "")


def selected_fund(code):
    choice = st.session_state.get("etf_funds", {}).get(code, default_fund(code))
    return next((x for x in fund_options(code) if x["code"] == choice), None)


def watchlist_label(code, name):
    fund = selected_fund(code)
    return f"{name} {code}" + (f"（{fund['code']} {fund['name']}）" if fund else "")


def manage_etfs():
    catalog, catalog_error = load_catalog()
    metadata = fund_metadata()
    public_names = directory()
    catalog = {c: public_names.get(c,n) for c,n in catalog.items()}
    catalog = {**dict(ETFS), **catalog, **{c: data["name"] for c, data in metadata.items()}}
    if "etf_items" not in st.session_state:
        try:
            raw = st.query_params.get("watchlist")
            items, visible = parse_watchlist(raw) if raw is not None else (list(ETFS), [c for c, _ in ETFS])
        except (ValueError, TypeError):
            raw = None
            items, visible = list(ETFS), [c for c, _ in ETFS]
        st.session_state.etf_items = items
        st.session_state.etf_visible = visible
        st.session_state.etf_visible_draft = list(visible)
        raw_funds = json.loads(raw).get("funds", {}) if raw else {}
        if not isinstance(raw_funds, dict):
            raw_funds = {}
        st.session_state.etf_funds = {c: raw_funds.get(c, default_fund(c)) for c, _ in items
                                    if isinstance(raw_funds.get(c, default_fund(c)), str)}
    st.session_state.setdefault("etf_funds", {})
    extra = st.session_state.setdefault("extra_fund_metadata", {})
    for c, n in st.session_state.etf_items:
        if c not in metadata and c not in extra:
            data, error = lookup(c)
            extra[c] = data or {"name": n, "funds": []}
    metadata = fund_metadata()
    for c, _ in st.session_state.etf_items:
        valid = [f['code'] for f in fund_options(c)]
        if st.session_state.etf_funds.get(c) not in valid:
            st.session_state.etf_funds[c] = default_fund(c)
    catalog.update({c: data['name'] for c, data in metadata.items()})
    # 已有收藏仍兼容，已核实名称统一更新，基金选择独立于ETF行情代码。
    st.session_state.etf_items = [(c, catalog.get(c, n)) for c,n in st.session_state.etf_items]
    catalog.update(dict(st.session_state.etf_items))
    with st.sidebar:
        st.header("我的ETF")
        code = st.selectbox("ETF股票代码及名称", list(catalog),
                            format_func=lambda c: f"{c} {catalog[c]}",
                            index=list(catalog).index(ETFS[0][0]), filter_mode="fuzzy",
                            placeholder="输入部分代码或名称搜索", key="etf_search")
        if code not in metadata:
            with st.spinner("正在核对联接基金…"):
                data, error = lookup(code)
            extra[code] = data or {"name": catalog[code], "funds": []}
            if data:
                catalog[code] = data['name']
            if error:
                st.caption(error)
        options = fund_options(code)
        saved_fund = st.session_state.etf_funds.get(code, default_fund(code))
        fund_codes = [x['code'] for x in options]
        fund_names = {x['code']: x['name'] for x in options}
        chosen = st.selectbox("基金代码及名称", fund_codes,
                              index=fund_codes.index(saved_fund) if saved_fund in fund_codes else (0 if fund_codes else None),
                              format_func=lambda f: f"{f} {fund_names[f]}",
                              placeholder="暂无已核实的联接基金", disabled=not options,
                              key=f"fund_choice_{code}")
        if not options:
            st.caption("暂无可确认的联接关系，仍可添加ETF。")
        if st.button("添加 / 更新ETF", key="add_etf_submit"):
            items = dict(st.session_state.etf_items)
            if code not in items and len(items) >= 50:
                st.error("最多添加50只ETF。")
            else:
                items[code] = catalog[code]
                st.session_state.etf_items = list(items.items())
                st.session_state.etf_funds[code] = chosen or ""
                draft = st.session_state.setdefault("etf_visible_draft", list(st.session_state.etf_visible))
                if code not in draft:
                    draft.append(code)
        labels = dict(st.session_state.etf_items)
        st.multiselect("需要显示的ETF", list(labels), key="etf_visible_draft",
                       format_func=lambda c: watchlist_label(c, labels[c]))
        if st.button("确认显示名单", key="confirm_etf_visible", type="primary"):
            st.session_state.etf_visible = list(st.session_state.etf_visible_draft)
            save_watchlist()
            st.rerun()
        st.caption("勾选或移除后点击确认。同一浏览器会记住选择；跨设备可收藏完整网址。")
        if catalog_error:
            st.caption(catalog_error)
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
        for label, count, days in (("近10天", 10, 20), ("近1月", 20, 30), ("近3月", 60, 95)):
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
        lines.append({"name": name, "color": COLORS[len(lines) % len(COLORS)],
                      "values": [values.get(day) for day in dates]})
    return {
        "dates": dates,
        "series": lines,
    }


def market_status_html(status, snapshots, now):
    # 只运行本站固定脚本。时钟与行情时间分开，不让本地时钟冒充源端报价时间。
    markup = ('<div class="market-status"><span class="status-pill">' + status +
              '</span><span>行情时间（北京） ' + quote_time_label(snapshots) +
              '</span><span class="beijing-clock">北京时间 <time id="beijing-now">' +
              now.strftime('%Y-%m-%d %H:%M:%S') + '</time></span></div>')
    script = """<script>(() => {
      clearInterval(window.etfClockTimer);
      const origin = SERVER_TIME, started = performance.now();
      const format = new Intl.DateTimeFormat('sv-SE', {timeZone:'Asia/Shanghai',
        year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false});
      const tick = () => {
        const node = document.getElementById('beijing-now');
        if (!node) { clearInterval(window.etfClockTimer); return; }
        node.textContent = format.format(new Date(origin + performance.now() - started));
      };
      tick(); window.etfClockTimer = setInterval(tick, 1000);
    })();</script>""".replace('SERVER_TIME', str(int(now.timestamp() * 1000)))
    return markup + script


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


def table_html(etfs, history, snapshots, period="近10天"):
    def cell(value, selected=False):
        selected_class = ' selected-period' if selected else ''
        if value is None:
            return f'<td class="{selected_class.strip()}">暂无数据</td>'
        color = 'up' if value > 0 else 'down' if value < 0 else ''
        return f'<td class="{color}{selected_class}">{value:+.2f}%</td>'
    rows = []
    for i, (code, name) in enumerate(etfs):
        snap = snapshots.get(code)
        stamp = datetime.fromisoformat(snap['stamp']).strftime('%m-%d %H:%M:%S') if snap else '获取失败'
        fund = selected_fund(code)
        fund_line = ('（基金：' + fund['code'] + ' ' + escape(fund['name']) + '）') if fund else '（基金：暂无已核实对应关系）'
        rows.append('<tr><th><span class="fund-dot" style="background:' + COLORS[i % len(COLORS)] + '"></span>' + escape(name) + ' ' + code + '<small class="fund-detail">' + fund_line + '</small></th>' +
                    cell(history[code].get('近10天'), period == '近10天') +
                    cell(history[code].get('近1月'), period == '近1月') +
                    cell(history[code].get('近3月'), period == '近3月') +
                    cell(snap['pct'] if snap else None).replace('</td>',
                    '<small>' + stamp + (' · 日线' if snap and snap['source'] == '日线' else '') + '</small></td>') + '</tr>')
    headers = ''.join(f'<th class="{"selected-period" if label == period else ""}">{label}</th>'
                      for label in ('近10天', '近1月', '近3月'))
    return '<table class="etf-table"><thead><tr><th>ETF</th>' + headers + '<th>最新涨幅</th></tr></thead><tbody>' + ''.join(rows) + '</tbody></table>'


@st.cache_data(ttl=60, show_spinner=False)
def load_closed_quotes(codes, today):
    return load_realtime(codes, today)


def quote_time_label(snapshots):
    stamps = [datetime.fromisoformat(x['stamp']) for x in snapshots.values() if x]
    if not stamps:
        return "等待行情"
    oldest, newest = min(stamps), max(stamps)
    if oldest == newest:
        return oldest.strftime("%Y-%m-%d %H:%M:%S")
    return oldest.strftime("%Y-%m-%d %H:%M:%S") + " ～ " + newest.strftime("%Y-%m-%d %H:%M:%S")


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
    st.html(market_status_html(status, snapshots, market_now()), unsafe_allow_javascript=True)
    with st.container(border=True, key="performance"):
        st.html('<div class="section-heading">业绩走势<span>区间累计涨跌幅</span></div>')
        chart = st.container()
        period = st.radio("对比区间", ["近10天", "近1月", "近3月"], index=0, horizontal=True,
                          label_visibility="collapsed", key="period")
        live = {c: x['price'] for c, x in snapshots.items() if x and
                x['stamp'][:10] == now.date().isoformat()}
        with chart.container():
            options = trend_options(history, period, live or None, now.date(), etfs)
            # 指针和日期明细在浏览器内同步，刷新行情时保留所选日期。
            trend_component()(
                data={**options, "identity": period + "_" + "_".join(codes)},
                key="trend_" + period + "_" + "_".join(codes),
            )
    with st.container(border=True, key="returns"):
        st.html('<div class="section-heading">区间表现<span>涨跌幅 · %</span></div>')
        st.html(table_html(etfs, history, snapshots, period))
    st.caption("涨幅为场内ETF表现，非联接基金净值收益。行情可能延迟。")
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
    st.set_page_config(page_title="股票基金决策分析", page_icon="📈", layout="wide", initial_sidebar_state="collapsed")
    st.html("""<script>(() => {
      try {
        const key = 'etf-dashboard-watchlist-v1';
        const url = new URL(window.location.href);
        const current = url.searchParams.get('watchlist');
        if (current !== null) { localStorage.setItem(key, current); return; }
        const saved = localStorage.getItem(key);
        if (saved) { url.searchParams.set('watchlist', saved); window.location.replace(url.toString()); }
      } catch (_) { /* 浏览器禁用本地存储时仍可使用完整网址保存。 */ }
    })();</script>""", unsafe_allow_javascript=True)
    st.html("""<style>
    html,body,[data-testid="stAppViewContainer"],[data-testid="stMain"] {overflow-x:hidden;max-width:100%;}
    [data-testid="stAppViewContainer"] {background:#f4f6fa;}
    [data-testid="stMainBlockContainer"] {max-width:1000px;padding:4rem 1.2rem 1rem;}
    [data-testid="stMainBlockContainer"] [data-testid="stVerticalBlock"] {gap:.55rem;}
    .st-key-performance,.st-key-returns {background:#fff;border-radius:18px!important;border:1px solid #e8edf5!important;box-shadow:0 3px 14px #24395206;padding:16px!important;}
    .app-heading {font-size:26px;font-weight:750;letter-spacing:-.6px;color:#172a46;margin:0;}
    .app-heading span {font-size:11px;letter-spacing:1.5px;color:#8796aa;margin-left:12px;font-weight:500;}
    .section-heading {font-size:16px;font-weight:700;color:#233852;display:flex;align-items:center;justify-content:space-between;}
    .section-heading span {font-size:11px;font-weight:400;color:#8a96a8;}
    .market-status {display:flex;align-items:center;flex-wrap:wrap;gap:6px 12px;color:#7b899d;font-size:10px;padding:0 0 3px;}
    .status-pill {background:#e8f3f1;color:#238879;border-radius:20px;padding:4px 9px;font-weight:600;}
    .beijing-clock {margin-left:auto;font-variant-numeric:tabular-nums;white-space:nowrap;}
    .chart-details {background:#f6f8fc;border:1px solid #e8edf5;border-radius:10px;padding:9px 11px;color:#50627b;}
    .chart-detail-date {display:flex;justify-content:space-between;flex-wrap:wrap;gap:4px;font-size:11px;margin-bottom:7px;font-variant-numeric:tabular-nums;}
    .chart-detail-date span {font-size:10px;color:#8a96a8;}
    .chart-detail-grid {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:7px 18px;}
    .chart-detail-row {display:grid;grid-template-columns:7px minmax(0,1fr) max-content;gap:5px;align-items:start;font-size:11px;line-height:1.5;}
    .chart-detail-row i {width:7px;height:7px;border-radius:50%;margin-top:5px;}
    .chart-detail-row span {overflow-wrap:anywhere;}
    .chart-detail-row strong {font-weight:500;font-variant-numeric:tabular-nums;white-space:nowrap;}
    .st-key-performance [data-testid="stVerticalBlock"] {gap:.3rem!important;}
    .fund-dot {display:inline-block;width:5px;height:5px;border-radius:50%;margin:0 5px 2px 0;}
    .etf-table {width:100%;table-layout:fixed;border-collapse:collapse;font-size:14px;font-variant-numeric:tabular-nums;color:#233852;}
    .etf-table th,.etf-table td {padding:10px 4px;text-align:right;border-bottom:1px solid #f0f3f7;overflow-wrap:anywhere;}
    .etf-table th:first-child {width:38%;text-align:left;font-weight:600;}
    .etf-table tbody tr:last-child>* {border-bottom:0;}
    .etf-table thead {color:#8b97a8;font-size:11px;}
    .etf-table thead th {font-weight:500;}
    .etf-table .selected-period {background:#f0f6ff;}
    .etf-table small {display:block;font-size:9px;color:#939eae;font-weight:normal;margin-top:3px;}
    .etf-table .fund-detail {line-height:1.5;overflow-wrap:anywhere;}
    .etf-table .up {color:#df4560;font-weight:650;} .etf-table .down {color:#059a87;font-weight:650;}
    .st-key-performance [role="radiogroup"] {gap:6px;}
    .st-key-performance [role="radiogroup"] label {padding:6px 16px;border-radius:18px;background:#f4f6fa;margin:0;}
    .st-key-performance [role="radiogroup"] label:has(input:checked) {background:#e9f2ff;color:#2878e8;}
    .st-key-performance [role="radiogroup"] label>div:first-child {display:none;}
    [data-testid="stCaptionContainer"] p {font-size:10px;line-height:1.4;}
    @media(max-width:600px) {
      [data-testid="stMainBlockContainer"] {padding:4rem .65rem .8rem;}
      [role="radiogroup"] {flex-wrap:wrap!important;gap:5px 10px!important;}
      [data-testid="stDataFrame"] {max-width:100%;overflow:hidden;}
      .st-key-performance,.st-key-returns {padding:12px 9px!important;border-radius:14px!important;}
      .app-heading {font-size:23px;} .app-heading span {font-size:9px;}
      .section-heading {font-size:14px;}
      .chart-detail-grid {grid-template-columns:1fr;gap:5px;}
      .chart-details {padding:8px;} .chart-detail-row {font-size:10px;}
      .etf-table {font-size:10px;} .etf-table th:first-child {width:35%;}
      .etf-table th,.etf-table td {padding:9px 2px;}
      .etf-table small {font-size:8px;} .etf-table thead {font-size:10px;}
      .market-status {font-size:9px;}
    }
    </style>""")
    if "pending_visible" in st.session_state:
        st.session_state.etf_visible = st.session_state.pop("pending_visible")
    st.html('<div class="app-heading">股票基金决策分析</div>')
    page = st.radio("分析页面", ["ETF对比", "个股对比", "A股量化驾驶舱", "资金流入流出", "基本面与新闻"],
                    horizontal=True, label_visibility="collapsed")
    etfs = manage_etfs() if page in ("ETF对比", "基本面与新闻") else []
    if page == "ETF对比":
        render_dashboard(etfs)
    elif page == "个股对比":
        if getattr(stock_dashboard, "FLOW_DATA_VERSION", 0) != 6:
            importlib.reload(stock_dashboard)
        stock_dashboard.render_stock_compare(market_now(), trend_component(), COLORS)
    elif page == "A股量化驾驶舱":
        if getattr(quant_dashboard, "UI_VERSION", 0) != 11:
            importlib.reload(quant_dashboard)
        names = {c: x["name"] for c, x in stock_dashboard.read_stock_backup().get("stocks", {}).items()}
        quant_dashboard.render(names, st.session_state.get("stock_codes", []))
    elif page == "资金流入流出":
        if getattr(stock_dashboard, "FLOW_DATA_VERSION", 0) != 6:
            importlib.reload(stock_dashboard)
        if getattr(stock_dashboard, "FLOW_DATA_VERSION", 0) == 6:
            stock_dashboard.render_flows()
        else:
            st.info("资金流模块正在更新，请稍后刷新。")
    else:
        codes = st.session_state.get("stock_codes", [])
        try:
            quotes = stock_quotes(tuple(codes)) if codes else {}
        except Exception:
            quotes = {}
        render_research(codes, quotes, etfs, market_now())


if __name__ == "__main__":
    main()
