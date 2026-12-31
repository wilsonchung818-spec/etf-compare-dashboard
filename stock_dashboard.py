"""个股与板块扩展；价格只取 ashare-data-lite。"""
from datetime import timedelta, datetime, timezone
from html import escape
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import re
import time

import streamlit as st
from ashare_data import get_stock_history, get_stock_quotes, get_etf_quotes


FLOW_DATA_VERSION = 6
BEIJING = timezone(timedelta(hours=8))
FLOW_BACKUP = Path(__file__).with_name("flow_fallback.json")
STOCK_BACKUP = Path(__file__).with_name("stock_directory_fallback.json")


def read_json(url, params):
    request = Request(url + "?" + urlencode(params), headers={
        "User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"})
    for attempt in range(3):
        try:
            with urlopen(request, timeout=8) as response:
                return json.loads(response.read().decode("utf-8-sig"))
        except (OSError, ValueError):
            if attempt == 2:
                raise
            time.sleep(0.3 * (attempt + 1))


def read_flow_backup():
    try:
        backup = json.loads(FLOW_BACKUP.read_text(encoding="utf-8"))
        if (re.fullmatch(r"\d{8}", backup.get("day", "")) and
                isinstance(backup.get("items"), list) and backup["items"]):
            return backup
    except (OSError, ValueError, TypeError):
        pass
    return None


def read_stock_backup():
    try:
        return json.loads(STOCK_BACKUP.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_flow_backup(day, items):
    try:
        old = read_flow_backup() or {}
        histories = old.get("histories", {}) if isinstance(old.get("histories"), dict) else {}
        FLOW_BACKUP.write_text(json.dumps({"day": day, "items": items,
                                            "histories": histories,
                                            "changes": old.get("changes", {}) if old.get("day") == day else {}},
                                           ensure_ascii=False),
                               encoding="utf-8")
    except OSError:
        pass


def write_flow_history(code, rows):
    try:
        old = read_flow_backup()
        if old:
            old.setdefault("histories", {})[code] = rows
            FLOW_BACKUP.write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def write_flow_changes(day, changes):
    try:
        old = read_flow_backup()
        if old and old["day"] == day and changes:
            old["changes"] = changes
            FLOW_BACKUP.write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def secid(code):
    return ("1." if code.startswith(("6", "5", "9")) else "0.") + code


@st.cache_data(ttl=3600, show_spinner=False)
def stock_history(code, today, count=90):
    bars = get_stock_history(code, (today - timedelta(days=max(35, int(count * 1.7)))).isoformat(),
                             today.isoformat())
    return [(bar.timestamp.date().isoformat(), float(bar.close)) for bar in bars
            if bar.close and bar.close > 0 and bar.timestamp.date() <= today]


@st.cache_data(ttl=3, show_spinner=False)
def stock_quotes(codes):
    return {q.code: q for q in get_stock_quotes(codes)}


SECTOR_FLOW_URL = "https://market.ft.tech/gateway/api/v1/market/data/eastmoney-sector-flow"


def sector_flow_request(**params):
    """公开的东方财富板块日资金流镜像，金额单位为亿元。"""
    payload = read_json(SECTOR_FLOW_URL, params)
    if payload.get("code") != 200 or not isinstance(payload.get("data"), dict):
        raise ValueError("行业资金数据服务返回异常")
    return payload["data"]


@st.cache_data(ttl=60, show_spinner=False)
def latest_sector_day():
    records = sector_flow_request(board_type="industry", board_level=2,
                                  page=1, page_size=1).get("records") or []
    if not records or not re.fullmatch(r"\d{8}", str(records[0].get("trade_date", ""))):
        raise ValueError("未取得行业资金数据日期")
    return str(records[0]["trade_date"])


@st.cache_data(ttl=60, show_spinner=False)
def sector_snapshot(day, level=2):
    items = []
    page = 1
    while True:
        result = sector_flow_request(board_type="industry", board_level=level, trade_date=day,
                                     page=page, page_size=500)
        records = result.get("records") or []
        for row in records:
            try:
                items.append({"code": str(row["board_code"]), "name": str(row["board_name"]),
                              "flow": float(row["main_net"]) * 1e8, "change": None})
            except (KeyError, TypeError, ValueError):
                continue
        if page * 500 >= int(result.get("total") or 0) or not records:
            break
        page += 1
    return items


@st.cache_data(ttl=60, show_spinner=False)
def sector_history(code):
    records = sector_flow_request(board_code=code, page=1, page_size=90).get("records") or []
    rows = []
    for row in records:
        try:
            day = datetime.strptime(str(row["trade_date"]), "%Y%m%d").date().isoformat()
            rows.append((day, float(row["main_net"]) * 1e8))
        except (KeyError, TypeError, ValueError):
            continue
    return sorted(rows)


@st.cache_data(ttl=60, show_spinner=False)
def sector_changes(day):
    """同一交易日板块日线涨跌幅；缺失时不拿资金净占比冒充涨跌幅。"""
    changes = {}
    for page in range(1, 10):
        payload = read_json(
            "https://market.ft.tech/gateway/api/v1/market/data/eastmoney-all-board-daily-ohlc",
            {"start_date": day, "end_date": day, "page": page, "page_size": 200})
        if payload.get("code") != 200:
            raise ValueError("板块涨跌幅服务返回异常")
        data = payload.get("data") or {}
        for row in data.get("records") or []:
            try:
                if str(row.get("date", "")).replace("-", "") == day:
                    changes[str(row["board_code"])] = float(row["change_rate"])
            except (TypeError, ValueError, KeyError):
                continue
        if page * 200 >= int(data.get("total") or 0):
            break
    return changes


@st.cache_data(ttl=86400, show_spinner=False)
def stock_catalog():
    """全市场代码和名称用于模糊搜索；行情只取 ashare-data-lite。"""
    def fetch(page):
        payload = read_json("https://market.ft.tech/gateway/api/v1/market/data/stock-list",
                            {"page": page, "page_size": 500})
        if payload.get("code") != 200:
            raise ValueError("股票目录服务返回异常")
        return payload.get("data") or {}
    try:
        first = fetch(1)
        pages = min(14, (int(first.get("total") or 0) + 499) // 500)
        results = [first]
        if pages > 1:
            with ThreadPoolExecutor(max_workers=4) as pool:
                results.extend(pool.map(fetch, range(2, pages + 1)))
        items = [{"code": str(x.get("stock_code", ""))[:6],
                  "name": str(x.get("stock_name", ""))}
                 for data in results for x in data.get("records") or []
                 if re.fullmatch(r"\d{6}\.(SH|SZ|BJ)", str(x.get("stock_code", "")))]
        if not items:
            raise ValueError("股票目录为空")
        return {x["code"]: x for x in items}
    except Exception:
        return read_stock_backup().get("stocks", {})


@st.cache_data(ttl=300, show_spinner=False)
def board_constituents(code):
    """板块成员由公开目录给出；股票涨跌幅仍由 ashare-data-lite 行情计算。"""
    try:
        members = []
        page = 1
        while True:
            payload = read_json(
                "https://market.ft.tech/gateway/api/v1/market/data/eastmoney-board-constituents",
                {"board_code": code, "page": page, "page_size": 500})
            if payload.get("code") != 200:
                raise ValueError("行业成分股服务返回异常")
            data = payload.get("data") or {}
            records = data.get("records") or []
            members.extend({"code": str(x["stock_code"]), "name": str(x["stock_name"])}
                           for x in records if x.get("stock_code") and x.get("stock_name"))
            if page * 500 >= int(data.get("total") or 0) or not records:
                break
            page += 1
        if not members:
            raise ValueError("行业成员为空")
        return members
    except Exception:
        return read_stock_backup().get("members", {}).get(code, [])


def board_stocks(code, ascending=False):
    members = board_constituents(code)
    quotes = stock_quotes(tuple(x["code"] for x in members)) if members else {}
    ranked = []
    for member in members:
        quote = quotes.get(member["code"])
        if quote and quote.last and quote.prev_close:
            ranked.append({**member, "change": (quote.last / quote.prev_close - 1) * 100})
    return sorted(ranked, key=lambda x: x["change"], reverse=not ascending)[:5]


def news_search(keyword, since):
    query = {"uid": "", "keyword": keyword, "type": ["cmsArticleWebOld"],
             "client": "web", "clientType": "web", "clientVersion": "curr",
             "param": {"cmsArticleWebOld": {"searchScope": "default", "sort": "default",
                                            "pageIndex": 1, "pageSize": 20,
                                            "preTag": "", "postTag": ""}}}
    request = Request("https://search-api-web.eastmoney.com/search/jsonp?" +
                      urlencode({"cb": "jQuery", "param": json.dumps(query, ensure_ascii=False)}),
                      headers={"User-Agent": "Mozilla/5.0",
                               "Referer": "https://so.eastmoney.com/"})
    with urlopen(request, timeout=7) as response:
        raw = response.read().decode("utf-8-sig")
    match = re.fullmatch(r"jQuery\((.*)\)\s*;?", raw, re.S)
    if not match:
        return []
    items = (json.loads(match.group(1)).get("result") or {}).get("cmsArticleWebOld") or []
    result = []
    for item in items:
        date = str(item.get("date", ""))[:10]
        link = item.get("url", "")
        if date >= since and urlparse(link).scheme == "https":
            result.append({"date": date, "title": re.sub("<[^>]*>", "", item.get("title", "")),
                           "url": link, "source": item.get("mediaName", "东方财富")})
    return result[:10]


@st.cache_data(ttl=600, show_spinner=False)
def cached_news(keyword, since):
    return news_search(keyword, since)


def stock_quote_stamp(quote):
    stamp = getattr(quote, "timestamp", None)
    if not isinstance(stamp, datetime):
        return None
    return stamp.replace(tzinfo=BEIJING) if stamp.tzinfo is None else stamp.astimezone(BEIJING)


def market_open(now):
    return now.weekday() < 5 and ("09:30" <= now.strftime("%H:%M") <= "11:30" or
                                  "13:00" <= now.strftime("%H:%M") <= "15:00")


@st.fragment(run_every=3)
def render_stock_live(selected, names, period_returns=None):
    now = datetime.now(BEIJING)
    try:
        quotes = stock_quotes(tuple(selected))
    except Exception:
        quotes = {}
        st.caption("个股报价暂不可用，保留已加载的区间走势。")
    stamps = [s for q in quotes.values() if (s := stock_quote_stamp(q))]
    window = (min(stamps).strftime("%Y-%m-%d %H:%M:%S") + " ～ " +
              max(stamps).strftime("%Y-%m-%d %H:%M:%S")) if stamps else "暂无"
    status = "盘中每3秒检查" if market_open(now) else "休市，保留最近报价"
    source = "最新报价时间" if period_returns is not None else "数据时间"
    detail = " · 区间数值按日线计算" if period_returns is not None else ""
    st.caption(f"{source}（北京）{window}　北京时间 {now:%m-%d %H:%M:%S} · {status}{detail}")
    rows = []
    for position, code in enumerate(selected):
        quote = quotes.get(code)
        stamp = stock_quote_stamp(quote) if quote else None
        if period_returns is None:
            pct = ((quote.last / quote.prev_close - 1) * 100
                   if quote and quote.last and quote.prev_close else None)
            data_time = stamp.strftime("%Y-%m-%d %H:%M:%S") if stamp else "—"
        else:
            pct, data_time = period_returns.get(code, (None, "—"))
        time_label = "数据截止日" if period_returns is not None else "行情时间(北京)"
        row = {"代码": code, "名称": names.get(code) or (quote.name or code if quote else code),
               "区间累计涨跌幅": f"{pct:+.2f}%" if pct is not None else "—",
               time_label: data_time}
        rows.append((pct, position, row))
    rows.sort(key=lambda item: (item[0] is None,
                                -item[0] if item[0] is not None else 0,
                                item[1]))
    st.dataframe([row for _, _, row in rows], hide_index=True, width="stretch")


def render_stock_compare(now, chart_component, colors):
    st.caption("数据时效（北京）：个股报价的源端时间见下方表格；日线区间见数据截止日。")
    try:
        catalog = stock_catalog()
    except Exception:
        catalog = {}
        st.caption("全市场搜索暂不可用，仍可按行业选择或直接输入6位代码。")
    try:
        industry_day = latest_sector_day()
        industries = sector_snapshot(industry_day, 1)
        if not industries:
            raise ValueError("行业目录为空")
    except Exception:
        industries = read_stock_backup().get("industries", [])
    industry_by_code = {x["code"]: x["name"] for x in industries}
    board_code = st.session_state.get("stock_picker_board", "")
    members = {}
    if board_code:
        try:
            members = {x["code"]: x["name"] for x in board_constituents(board_code)}
        except Exception:
            st.caption("该行业的股票目录暂不可用，请使用名称或代码搜索。")
    lookup = {**catalog, **{c: {"name": n} for c, n in members.items()}}
    sector_options = ["sector:" + c for c in industry_by_code]
    member_codes = sorted(members, key=lambda c: (members[c], c))
    other_codes = sorted((c for c in lookup if c not in members),
                         key=lambda c: (lookup[c]["name"], c))
    options = sector_options + ["stock:" + c for c in member_codes + other_codes]
    def picker_label(option):
        kind, code = option.split(":", 1)
        if kind == "sector":
            return "行业 · " + industry_by_code[code]
        name = lookup[code]["name"]
        return ("    " if code in members else "") + code + " " + name
    generation = st.session_state.get("stock_picker_generation", 0)
    pick = st.selectbox("选择股票代码", options, index=None, format_func=picker_label,
                        placeholder="先选行业，或搜索股票名称/代码",
                        key=f"stock_picker_{generation}")
    if pick:
        kind, code = pick.split(":", 1)
        st.session_state.stock_picker_generation = generation + 1
        if kind == "sector":
            st.session_state.stock_picker_board = code
        else:
            codes = st.session_state.setdefault("stock_codes", [])
            if code not in codes:
                st.session_state.stock_codes = (codes + [code])[:20]
            visible = st.session_state.get("stock_visible", codes)
            if code not in visible:
                st.session_state.stock_visible = visible + [code]
            st.session_state.setdefault("stock_labels", {})[code] = lookup[code]["name"]
        st.rerun()
    if board_code:
        st.caption("当前行业：" + industry_by_code.get(board_code, board_code) + " · 也可直接搜索全市场股票")
    codes = st.session_state.setdefault("stock_codes", [])
    codes = st.session_state.stock_codes
    labels = st.session_state.get("stock_labels", {})
    names = {}
    for code in codes:
        saved = labels.get(code)
        listed = catalog.get(code, {}).get("name")
        names[code] = saved if saved and saved != code else (listed or code)
    unknown = [code for code in codes if names[code] == code]
    if unknown:
        try:
            for code, quote in stock_quotes(tuple(unknown)).items():
                if quote and quote.name:
                    names[code] = quote.name
        except Exception:
            pass
    selected = st.multiselect("需要显示的个股", codes, default=codes,
                              format_func=lambda c: f'{names[c]} {c}',
                              key="stock_visible")
    if not selected:
        st.info("添加并勾选个股后显示对比。")
        return [], {}
    period_counts = {"当日": 1, "5日": 5, "10日": 10, "1个月": 20,
                     "3个月": 60, "6个月": 120, "1年": 240,
                     "3年": 720, "5年": 1200}
    period = st.radio("个股对比区间", list(period_counts), horizontal=True)
    if period == "当日":
        render_stock_live(selected, names)
        return selected, {}
    count = period_counts[period]
    histories = {}
    for code in selected:
        try:
            histories[code] = stock_history(code, now.date(), count)
        except Exception:
            histories[code] = []
            st.caption(f"{code} 日线暂不可用。")
    days = sorted({d for code in selected for d, _ in histories[code][-count:]})
    series = []
    period_returns = {}
    for i, code in enumerate(selected):
        points = histories[code][-count:]
        base = points[0][1] if len(points) >= count else None
        values = {d: (v / base - 1) * 100 for d, v in points} if base else {}
        period_returns[code] = ((values[points[-1][0]], points[-1][0])
                                if values else (None, "—"))
        name = names[code]
        series.append({"name": f"{name} {code}", "color": colors[i % len(colors)],
                       "values": [values.get(d) for d in days]})
    render_stock_live(selected, names, period_returns)
    chart_component(data={"dates": days, "series": series,
                          "identity": "stocks_" + period + "_".join(selected)},
                    key="stock_trend_" + period + "_".join(selected))
    return selected, {}


def flow_chart(rows, board_name):
    dates = [d for d, _ in rows]
    daily = [round(v / 1e8, 2) for _, v in rows]
    cumulative, total = [], 0.0
    for value in daily:
        total += value
        cumulative.append(round(total, 2))
    return {
        "animation": False, "grid": {"left": 8, "right": 35, "top": 25, "bottom": 45,
                                       "containLabel": True},
        "tooltip": {"trigger": "axis", "confine": True},
        "legend": {"data": ["每日净流入", "累计净流入"], "bottom": 0},
        "xAxis": {"type": "category", "data": dates, "axisLabel": {"hideOverlap": True}},
        "yAxis": [{"type": "value", "name": "每日·亿",
                   "splitLine": {"lineStyle": {"type": "dashed", "color": "#e5e9f0"}}},
                  {"type": "value", "name": "累计·亿", "splitLine": {"show": False}}],
        "series": [
            {"name": "每日净流入", "type": "bar", "selectedMode": "single",
             "itemStyle": {"color": "#d94a62"},
             "data": [{"value": value, "itemStyle": {"color": "#d94a62" if value >= 0 else "#119b85"}}
                      for value in daily]},
            {"name": "累计净流入", "type": "line", "yAxisIndex": 1,
             "showSymbol": False, "lineStyle": {"width": 2.5, "color": "#2878e8"},
             "data": cumulative},
        ],
    }


def flow_tiles(items, title):
    if not items:
        st.info(title + "暂无资金流数据。")
        return
    ordered = sorted(items, key=lambda x: x["flow"], reverse=True)
    top = [x for x in ordered if x["flow"] > 0][:20]
    bottom = [x for x in reversed(ordered) if x["flow"] < 0][:20]
    def tiles(rows, css_class):
        return "".join(
            f'<div class="flow-tile {css_class}"><strong>{escape(x["name"])}</strong>'
            f'<span>{x["flow"]/1e8:+.2f}亿</span>'
            f'<small>{x["change"]:+.2f}%</small></div>'
            if isinstance(x.get("change"), (int, float)) else
            f'<div class="flow-tile {css_class}"><strong>{escape(x["name"])}</strong>'
            f'<span>{x["flow"]/1e8:+.2f}亿</span><small>涨跌幅 —</small></div>'
            for x in rows)
    st.caption(title + " · 流入前20 / 流出前20；下表保留全部行业。")
    st.html('''<style>
      .flow-groups{display:grid;grid-template-columns:1fr 1fr;gap:12px;max-width:100%;}
      .flow-group{min-width:0}.flow-group h4{font-size:13px;margin:0 0 7px;color:#30445e}
      .flow-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:6px}
      .flow-tile{min-width:0;min-height:68px;border-radius:9px;padding:9px;
        display:flex;flex-direction:column;gap:3px;overflow-wrap:anywhere;line-height:1.2}
      .flow-tile strong{font-size:12px;font-weight:600}.flow-tile span{font-size:14px;font-weight:700}
      .flow-tile small{font-size:11px}.flow-in{background:#fff0f1;color:#b72c49}
      .flow-out{background:#e8f6f2;color:#087e70}
      @media(max-width:650px){.flow-groups{grid-template-columns:1fr;gap:13px}
        .flow-tile{min-height:60px}.flow-tile strong{font-size:11px}}
      </style><div class="flow-groups">'''+
      '<section class="flow-group"><h4>流入前20</h4><div class="flow-grid">'+tiles(top,"flow-in")+'</div></section>'+
      '<section class="flow-group"><h4>流出前20</h4><div class="flow-grid">'+tiles(bottom,"flow-out")+'</div></section></div>')
    st.dataframe([{"行业": x["name"], "代码": x["code"],
                   "主力净流入(亿)": f'{x["flow"]/1e8:+.2f}',
                   "涨跌幅": f'{x["change"]:+.2f}%' if isinstance(x.get("change"), (int, float)) else "—"}
                  for x in ordered], hide_index=True, width="stretch")


def stock_tiles(stocks):
    cards = "".join(
        f'<div class="flow-tile {"flow-in" if x["change"] >= 0 else "flow-out"}">'
        f'<strong>{escape(x["name"])}</strong><span>{x["change"]:+.2f}%</span></div>'
        for x in stocks)
    st.html('<div class="flow-grid stock-flow-grid">'+cards+'</div>'+
            '<style>.stock-flow-grid{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:6px}'
            '@media(max-width:650px){.stock-flow-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}</style>')


@st.fragment(run_every=60)
def render_flows():
    st.caption("数据时效：行业资金流仅提供交易日期，源端未提供时分秒；下方显示数据日期与北京时间检查时刻。")
    st.caption("资金流入流出 · 东方财富板块日资金流公开镜像。正数为净流入，负数为净流出。")
    period = st.radio("行业资金区间", ["当日", "5日", "10日", "1个月", "3个月"],
                      horizontal=True)
    fallback = False
    try:
        latest_day = latest_sector_day()
        items = sector_snapshot(latest_day)
        if not items:
            raise ValueError("行业列表为空")
        write_flow_backup(latest_day, items)
    except Exception:
        backup = read_flow_backup()
        if not backup:
            st.warning("行业资金数据源暂时不可用，且尚无有效快照。请稍后刷新。")
            return
        latest_day, items, fallback = backup["day"], backup["items"], True
    if not items:
        st.info("最近交易日暂无行业资金流数据。")
        return
    if fallback:
        st.warning("数据源暂不可用：以下为最近保存的历史快照，不代表当前行情。")
    st.caption("资金流数据日（北京）：" +
               datetime.strptime(latest_day, "%Y%m%d").date().isoformat() +
               f" · 源站未提供盘中时分秒 · 页面检查（北京）{datetime.now(BEIJING):%m-%d %H:%M:%S}")
    selected_board = st.selectbox("查看行业", items, format_func=lambda x: x["name"] + " · " + x["code"],
                                  index=next((i for i, x in enumerate(items)
                                              if x["name"] == "半导体"), 0),
                                  key="flow_board")
    try:
        history = sector_history(selected_board["code"])
        if history:
            write_flow_history(selected_board["code"], history)
    except Exception:
        history = (read_flow_backup() or {}).get("histories", {}).get(selected_board["code"], [])
    counts = {"当日": 1, "5日": 5, "10日": 10, "1个月": 20, "3个月": 60}
    rows = history[-counts[period]:]
    if rows:
        st.html('<div class="flow-heading">'+escape(selected_board["name"])+
                ' · 每日资金变化</div><style>.flow-heading{font-size:15px;font-weight:650;'
                'color:#273e5d;margin:7px 0 3px}@media(max-width:650px)'
                '{.flow-heading{font-size:13px}}</style>')
        chart = st.echarts_chart(flow_chart(rows, selected_board["name"]), height=320,
                                key="industry_flow_" + selected_board["code"] + period,
                                on_select="rerun")
        selection = getattr(chart, "selection", None)
        indices = [i for group in (getattr(selection, "selected", None) or [])
                   for i in group.get("data_indices", []) if isinstance(i, int) and 0 <= i < len(rows)]
        day = rows[indices[-1]][0] if indices else rows[-1][0]
        st.caption(f"选中 {day} · 单日主力净流入 {next(v for d,v in rows if d == day)/1e8:+.2f} 亿")
    else:
        day = None
        st.info("该行业历史逐日资金流暂不可用；下方仍显示最新行业快照。")
    if day and day.replace("-", "") != latest_day:
        try:
            dated = sector_snapshot(day.replace("-", ""))
            try:
                changes = sector_changes(day.replace("-", ""))
            except Exception:
                changes = {}
            flow_tiles([{**x, "change": changes.get(x["code"])} for x in dated],
                       day + " · 全部行业")
        except Exception:
            st.info("所选交易日的行业截面暂不可用。")
        st.info("历史行业成分股快照暂不可用，因此不展示今天的个股排行。")
    else:
        try:
            changes = sector_changes(latest_day)
            write_flow_changes(latest_day, changes)
        except Exception:
            changes = {}
        if not changes:
            backup = read_flow_backup() or {}
            changes = backup.get("changes", {}) if backup.get("day") == latest_day else {}
        flow_tiles([{**x, "change": changes.get(x["code"])} for x in items],
                   "最近交易日 · 全部行业")
        try:
            leaders = board_stocks(selected_board["code"], False)
            laggards = board_stocks(selected_board["code"], True)
            stocks = [x for x in leaders + laggards if isinstance(x.get("change"), (int, float))]
            st.html('<div class="flow-heading">'+escape(selected_board["name"])+
                    ' · 涨幅前5 / 跌幅前5</div>')
            stock_tiles(stocks)
            st.caption("成分股为当前行业名单与最新涨跌幅，非历史截面。")
        except Exception as exc:
            st.info("行业成分股榜单暂不可用，行业资金流数据仍可正常查看。")


def render_research(selected, stock_quotes_map, etfs, now):
    st.caption(f"数据检查时间（北京）{now:%Y-%m-%d %H:%M:%S} · 财务数据以各自报告期为准，新闻以发布时间为准。")
    st.caption("基本面先展示可取得的估值快照。新闻为公开检索结果；“当日 / 近10日”按发布日期筛选。")
    try:
        etf_quotes = {q.code: q for q in get_etf_quotes([c for c, _ in etfs])} if etfs else {}
    except Exception:
        etf_quotes = {}
    assets = [(c, (stock_quotes_map.get(c).name or c) if stock_quotes_map.get(c) else c,
               stock_quotes_map.get(c), "个股") for c in selected]
    assets += [(c, n, etf_quotes.get(c), "ETF") for c, n in etfs]
    if not assets:
        st.info("先选择个股或ETF。")
        return
    rows = []
    for code, name, q, kind in assets:
        rows.append({"类型": kind, "代码": code, "名称": name,
                     "市盈率": f"{q.pe:.2f}" if q and q.pe is not None else "—",
                     "市净率": f"{q.pb:.2f}" if q and q.pb is not None else "—",
                     "总市值(亿)": f"{q.market_cap/1e8:.2f}" if q and q.market_cap is not None else "—",
                     "数据时间": q.timestamp.strftime("%m-%d %H:%M") if q and q.timestamp else "—"})
    st.dataframe(rows, hide_index=True, use_container_width=True)
    chosen = st.selectbox("资讯对象", assets, format_func=lambda x: x[3] + " " + x[0] + " " + x[1])
    window = st.radio("资讯时间", ["当日", "近10日"], horizontal=True)
    since = (now.date() - timedelta(days=9 if window == "近10日" else 0)).isoformat()
    try:
        news = cached_news(chosen[1], since)
        if news:
            for item in news:
                st.markdown(f'[{escape(item["title"])}]({item["url"]})  ·  {item["date"]} · {escape(item["source"])}')
        else:
            st.info("该时间范围暂无可核实的相关新闻。")
    except Exception as exc:
        st.warning(f"新闻检索暂不可用：{exc}")
