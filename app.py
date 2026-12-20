"""运行：streamlit run app.py。云端和本地均使用北京时间。"""

from datetime import date, datetime, time, timedelta, timezone
from math import isfinite
import json
import re

import pandas as pd  # Streamlit 自带依赖，无需额外安装。
import streamlit as st
from ashare_data import get_etf_history, get_etf_quotes


ETFS = (
    ("512480", "半导体ETF国联安"),
    ("515880", "通信ETF国泰"),
    ("512010", "医药ETF易方达"),
    ("159992", "创新药ETF银华"),
    ("512170", "医疗ETF华宝"),
    ("159516", "半导体设备ETF国泰"),
)
SERIES = ["近1月", "近3月", "实时"]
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
            "name": f"{code} {name}", "type": "line", "showSymbol": False,
            "connectNulls": False, "smooth": False,
            "lineStyle": {"width": 2.5},
            "emphasis": {"focus": "series"},
            "data": [values.get(day) for day in dates],
        })
    return {
        "color": ["#F2A023", "#3977D5", "#299D8F", "#9865C7", "#DA6678", "#8C755E",
                  "#27A5C4", "#B59521", "#6657AC", "#728E39", "#CF663A", "#64748B"],
        "legend": {"type": "scroll", "top": 8, "left": "center", "itemGap": 20},
        "tooltip": {"trigger": "axis", "valueFormatter": "%.2f%%"},
        "grid": {"top": 90, "left": 65, "right": 25, "bottom": 50},
        "xAxis": {"type": "category", "data": dates, "boundaryGap": False,
                  "axisLabel": {"hideOverlap": True}, "axisTick": {"show": False}},
        "yAxis": {"type": "value", "name": "累计涨跌幅（%）",
                  "axisLabel": {"formatter": "{value}%"},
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


@st.cache_data(ttl=30, show_spinner=False)
def load_realtime(codes, today):
    results = dict.fromkeys(codes)
    prices = dict.fromkeys(codes)
    errors = []
    try:
        quotes = get_etf_quotes(list(codes)) or []
    except Exception as exc:
        return results, [f"{code} 实时：{exc}" for code in codes], prices, None
    by_code = {}
    for quote in quotes:
        if quote is not None:
            code = getattr(quote, "code", None)
            if not code:
                symbol = str(getattr(quote, "symbol", ""))
                code = symbol.removeprefix("sh").removeprefix("sz").split(".")[0]
            by_code[code] = quote
    for code in codes:
        try:
            quote = by_code.get(code)
            if quote is None or getattr(quote, "error", None):
                raise ValueError(getattr(quote, "error", None) or "未返回行情")
            last = positive_price(quote.last)
            if last is None:
                raise ValueError("当前价无效")
            prev = previous_close(quote, code, today)
            # 实时涨跌幅计算逻辑：基于当前价与昨收价，不使用预测或源端涨幅。
            results[code] = (last / prev - 1) * 100
            prices[code] = last
        except Exception as exc:
            errors.append(f"{code} 实时：{exc}")
    return results, errors, prices, market_now().strftime("%H:%M:%S")


@st.fragment(run_every=30)
def render_dashboard(etfs=ETFS):
    # 原生局部自动重跑，不使用 sleep 阻塞页面；每轮重新判断交易时段。
    # 非交易时段仍检查时钟，以便开盘自动恢复，但不会调用实时行情接口。
    if not etfs:
        st.info("尚未选择ETF。请在左上角展开侧边栏，添加或勾选需要对比的ETF。")
        return
    st.button("手动刷新")  # 点击即触发 Streamlit 重跑，不强制清除缓存。
    today = market_now().date()
    live_prices, fetched_at = None, None
    with st.spinner("正在获取ETF数据…"):
        history, errors = load_history(today, etfs)
        codes = tuple(code for code, _ in etfs)
        realtime = dict.fromkeys(codes)
        if is_trading_time(market_now()):
            realtime, quote_errors, live_prices, fetched_at = load_realtime(codes, today)
            errors = errors + quote_errors
    # 时间判断在缓存外；请求若跨过午休/收盘边界，也不展示缓存的盘后实时值。
    active = is_trading_time(market_now())
    if not active:
        realtime = dict.fromkeys(codes)
        live_prices = None
        st.caption("当前为非交易时段，实时列显示 —（午休、盘前、盘后及周末）。")
    else:
        st.caption(f"交易时段 · 每30秒自动刷新 · 行情获取时间：{fetched_at or '获取失败'}")
    st.caption(f"页面检查时间（北京）：{market_now():%Y-%m-%d %H:%M:%S}")
    rows = [
        {"ETF名称": name, "代码": code, "近1月": history[code]["近1月"],
         "近3月": history[code]["近3月"], "实时": realtime[code]}
        for code, name in etfs
    ]
    frame = pd.DataFrame(rows)
    st.subheader("业绩走势")
    period = st.radio("对比区间", ["近1月", "近3月"], index=1, horizontal=True)
    st.caption("以每只ETF历史区间首日收盘价为基准（0%），交易时段用最新价更新今天的累计收益点；缺失日期留空。")
    st.echarts_chart(trend_options(history, period, live_prices, today, etfs), height=460)
    table = frame.rename(columns={label: f"{label}(%)" for label in SERIES})
    for label in SERIES:
        table[f"{label}(%)"] = table[f"{label}(%)"].map(
            lambda value: "—" if pd.isna(value) else f"{value:.2f}"
        )
    st.dataframe(table, hide_index=True)
    if errors:
        st.warning("部分数据获取失败：\n\n" + "\n\n".join(errors))


def main():
    st.set_page_config(page_title="ETF自选对比", page_icon="📈", layout="wide")
    if "pending_visible" in st.session_state:
        st.session_state.etf_visible = st.session_state.pop("pending_visible")
    st.title("ETF自选对比")
    st.caption("实时涨跌幅基于当前价与昨收价计算，非预测值。节假日实时列可能为0，以实际行情为准。")
    st.caption("按北京时间判断交易时段。页面打开期间每30秒自动检查并更新行情；免费行情可能有延迟。历史区间收益缓存3600秒。")
    etfs = manage_etfs()
    render_dashboard(etfs)


if __name__ == "__main__":
    main()
