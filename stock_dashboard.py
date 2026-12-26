"""个股与板块扩展；价格只取 ashare-data-lite。"""
from datetime import timedelta, datetime
from html import escape
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen
import json
import re

import streamlit as st
from ashare_data import get_stock_history, get_stock_quotes, get_etf_quotes


FLOW_DATA_VERSION = 2


def read_json(url, params):
    request = Request(url + "?" + urlencode(params), headers={
        "User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"})
    with urlopen(request, timeout=7) as response:
        return json.loads(response.read().decode("utf-8-sig"))


def secid(code):
    return ("1." if code.startswith(("6", "5", "9")) else "0.") + code


@st.cache_data(ttl=3600, show_spinner=False)
def stock_history(code, today, count=90):
    bars = get_stock_history(code, (today - timedelta(days=max(35, int(count * 1.7)))).isoformat(),
                             today.isoformat())
    return [(bar.timestamp.date().isoformat(), float(bar.close)) for bar in bars
            if bar.close and bar.close > 0 and bar.timestamp.date() <= today]


@st.cache_data(ttl=10, show_spinner=False)
def stock_quotes(codes):
    return {q.code: q for q in get_stock_quotes(codes)}


SECTOR_FLOW_URL = "https://market.ft.tech/gateway/api/v1/market/data/eastmoney-sector-flow"


def sector_flow_request(**params):
    """公开的东方财富板块日资金流镜像，金额单位为亿元。"""
    payload = read_json(SECTOR_FLOW_URL, params)
    if payload.get("code") != 200 or not isinstance(payload.get("data"), dict):
        raise ValueError("行业资金数据服务返回异常")
    return payload["data"]


@st.cache_data(ttl=600, show_spinner=False)
def latest_sector_day():
    records = sector_flow_request(board_type="industry", board_level=2,
                                  page=1, page_size=1).get("records") or []
    if not records or not re.fullmatch(r"\d{8}", str(records[0].get("trade_date", ""))):
        raise ValueError("未取得行业资金数据日期")
    return str(records[0]["trade_date"])


@st.cache_data(ttl=600, show_spinner=False)
def sector_snapshot(day):
    items = []
    page = 1
    while True:
        result = sector_flow_request(board_type="industry", board_level=2, trade_date=day,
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


@st.cache_data(ttl=600, show_spinner=False)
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


@st.cache_data(ttl=86400, show_spinner=False)
def stock_catalog():
    """股票名称和行业仅用于搜索；价格仍由 ashare-data-lite 取得。"""
    items = []
    for page in (1, 2):
        payload = read_json("https://push2.eastmoney.com/api/qt/clist/get",
                            {"pn": page, "pz": 3500, "po": 1, "np": 1, "fltt": 2,
                             "fid": "f3", "fs": "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23",
                             "fields": "f12,f14,f100"})
        diff = (payload.get("data") or {}).get("diff") or []
        if isinstance(diff, dict):
            diff = diff.values()
        items.extend({"code": str(x.get("f12", "")), "name": str(x.get("f14", "")),
                      "industry": str(x.get("f100") or "未分类")}
                     for x in diff if re.fullmatch(r"\d{6}", str(x.get("f12", ""))))
        if len(items) >= (payload.get("data") or {}).get("total", 0):
            break
    return {x["code"]: x for x in items}


@st.cache_data(ttl=300, show_spinner=False)
def board_constituents(code):
    """板块成员由公开目录给出；股票涨跌幅仍由 ashare-data-lite 行情计算。"""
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
    return members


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


def render_stock_compare(now, chart_component, colors):
    st.caption("按行业 · 股票名称 · 代码选择；可多选，也可输入部分名称或代码搜索。")
    try:
        catalog = stock_catalog()
    except Exception:
        catalog = {}
        st.caption("股票目录暂不可用，仍可在下方直接输入6位代码。")
    codes = st.session_state.setdefault("stock_codes", [])
    choices = st.multiselect(
        "批量选择个股", list(catalog),
        format_func=lambda c: f'{catalog[c]["industry"]} · {catalog[c]["name"]} · {c}',
        placeholder="输入行业、名称或代码查找，多选",
        key="stock_picks")
    raw = st.text_input("补充输入代码或名称", placeholder="例如：半导体、贵州茅台、600519, 000001")
    found = list(choices)
    terms = [x for x in re.split(r"[\s,，;；]+", raw.strip()) if x]
    unresolved = []
    for term in terms:
        matches = [c for c, item in catalog.items()
                   if term in c or term.casefold() in item["name"].casefold()]
        if matches:
            option = st.selectbox("匹配：" + term, matches[:30],
                                  format_func=lambda c: f'{catalog[c]["industry"]} · {catalog[c]["name"]} · {c}',
                                  key="stock_match_" + term)
            found.append(option)
        elif re.fullmatch(r"\d{6}", term):
            found.append(term)
        else:
            unresolved.append(term)
    if unresolved:
        st.caption("未匹配：" + "、".join(unresolved))
    if st.button("加入对比", key="stock_add", disabled=not found):
        new_codes = [c for c in found if c not in codes]
        st.session_state.stock_codes = list(dict.fromkeys(codes + found))[:20]
        st.session_state.stock_visible = list(dict.fromkeys(
            st.session_state.get("stock_visible", codes) + new_codes))[:20]
        st.rerun()
    codes = st.session_state.stock_codes
    selected = st.multiselect("需要显示的个股", codes, default=codes,
                              format_func=lambda c: f'{catalog.get(c, {}).get("name", c)} {c}',
                              key="stock_visible")
    if not selected:
        st.info("添加并勾选个股后显示对比。")
        return [], {}
    period_counts = {"当日": 1, "5日": 5, "10日": 10, "1个月": 20,
                     "3个月": 60, "6个月": 120, "1年": 240,
                     "3年": 720, "5年": 1200}
    period = st.radio("个股对比区间", list(period_counts), horizontal=True)
    try:
        quotes = stock_quotes(tuple(selected))
    except Exception as exc:
        quotes = {}
        st.warning(f"个股实时报价暂不可用：{exc}")
    if period == "当日":
        st.caption("当日显示最新价相对昨收的涨跌幅；免费数据源不提供可靠的盘中逐分钟走势。")
        rows = []
        for code in selected:
            q = quotes.get(code)
            pct = (q.last / q.prev_close - 1) * 100 if q and q.last and q.prev_close else None
            rows.append({"代码": code, "名称": q.name or code if q else code,
                         "当日涨跌幅": f"{pct:+.2f}%" if pct is not None else "—",
                         "行情时间": q.timestamp.strftime("%m-%d %H:%M:%S") if q and q.timestamp else "—"})
        st.dataframe(rows, hide_index=True, use_container_width=True)
    else:
        count = period_counts[period]
        histories = {}
        for code in selected:
            try:
                histories[code] = stock_history(code, now.date(), count)
            except Exception as exc:
                histories[code] = []
                st.warning(f"{code} 日线暂不可用：{exc}")
        days = sorted({d for code in selected for d, _ in histories[code][-count:]})
        series, summary = [], []
        for i, code in enumerate(selected):
            points = histories[code][-count:]
            base = points[0][1] if len(points) >= count else None
            values = {d: (v / base - 1) * 100 for d, v in points} if base else {}
            q = quotes.get(code)
            name = q.name or code if q else code
            series.append({"name": f"{code} {name}", "color": colors[i % len(colors)],
                           "values": [values.get(d) for d in days]})
            summary.append({"代码": code, "名称": name,
                            "区间涨跌幅": f"{values[points[-1][0]]:+.2f}%" if base else "—"})
        chart_component(data={"dates": days, "series": series,
                              "identity": "stocks_" + period + "_".join(selected)},
                        key="stock_trend_" + period + "_".join(selected))
        st.dataframe(summary, hide_index=True, use_container_width=True)
    return selected, quotes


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
    treemap = [{
        "name": x["name"], "value": max(abs(x["flow"]) / 1e8, .05),
        "itemStyle": {"color": "#d94a62" if x["flow"] >= 0 else "#168f7b"},
        "label": {"formatter": x["name"] + "\n" + f'{x["flow"]/1e8:+.2f}亿'},
    } for x in ordered]
    st.caption(title + " · 主力净流入（亿元）；红色流入，绿色流出；面积按净额绝对值。")
    st.echarts_chart({"animation": False, "tooltip": {"show": False},
                     "series": [{"type": "treemap", "data": treemap,
                                 "roam": False, "nodeClick": False,
                                 "label": {"show": True, "fontSize": 11},
                                 "breadcrumb": {"show": False}}]},
                    height=370, key="flow_tiles_" + title)
    st.dataframe([{"行业": x["name"], "代码": x["code"],
                   "主力净流入(亿)": f'{x["flow"]/1e8:+.2f}'}
                  for x in ordered], hide_index=True, use_container_width=True)


def render_flows():
    st.caption("资金流入流出 · 东方财富板块日资金流公开镜像。正数为净流入，负数为净流出；以标注的数据日期为准。")
    period = st.radio("行业资金区间", ["当日", "5日", "10日", "1个月", "3个月"],
                      horizontal=True)
    try:
        latest_day = latest_sector_day()
        items = sector_snapshot(latest_day)
    except Exception as exc:
        st.warning("行业资金数据服务暂时不可用，请稍后刷新。")
        return
    if not items:
        st.info("最近交易日暂无行业资金流数据。")
        return
    st.caption("数据日期：" + datetime.strptime(latest_day, "%Y%m%d").date().isoformat())
    selected_board = st.selectbox("查看行业", items, format_func=lambda x: x["name"] + " · " + x["code"],
                                  index=next((i for i, x in enumerate(items)
                                              if x["name"] == "半导体"), 0),
                                  key="flow_board")
    try:
        history = sector_history(selected_board["code"])
    except Exception:
        history = []
    counts = {"当日": 1, "5日": 5, "10日": 10, "1个月": 20, "3个月": 60}
    rows = history[-counts[period]:]
    if rows:
        st.subheader(selected_board["name"] + " · 每日资金变化")
        chart = st.echarts_chart(flow_chart(rows, selected_board["name"]), height=320,
                                key="industry_flow_" + selected_board["code"] + period,
                                on_select="rerun")
        indices = [i for group in chart.selection.selected
                   for i in group["data_indices"] if 0 <= i < len(rows)]
        day = rows[indices[-1]][0] if indices else rows[-1][0]
        st.caption(f"选中 {day} · 单日主力净流入 {next(v for d,v in rows if d == day)/1e8:+.2f} 亿")
    else:
        day = None
        st.info("该行业历史逐日资金流暂不可用；下方仍显示最新行业快照。")
    if day and day.replace("-", "") != latest_day:
        try:
            flow_tiles(sector_snapshot(day.replace("-", "")), day + " · 全部行业")
        except Exception:
            st.info("所选交易日的行业截面暂不可用。")
        st.info("历史行业成分股快照暂不可用，因此不展示今天的个股排行。")
    else:
        flow_tiles(items, "最近交易日 · 全部行业")
        try:
            leaders = board_stocks(selected_board["code"], False)
            laggards = board_stocks(selected_board["code"], True)
            stocks = [x for x in leaders + laggards if isinstance(x.get("change"), (int, float))]
            st.subheader(selected_board["name"] + " · 涨幅前5 / 跌幅前5")
            st.echarts_chart({"animation": False, "tooltip": {"formatter": "{b}: {c}%"},
                             "series": [{"type": "treemap", "roam": False, "nodeClick": False,
                                         "breadcrumb": {"show": False},
                                         "data": [{"name": x["name"], "value": max(abs(x["change"]), .2),
                                                   "itemStyle": {"color": "#d94a62" if x["change"] >= 0 else "#168f7b"},
                                                   "label": {"formatter": x["name"] + "\n" + f'{x["change"]:+.2f}%'}}
                                                  for x in stocks]}]},
                            height=270, key="industry_stock_tiles")
            st.caption("成分股为当前行业名单与最新涨跌幅，非历史截面。")
        except Exception as exc:
            st.info("行业成分股榜单暂不可用，行业资金流数据仍可正常查看。")


def render_research(selected, stock_quotes_map, etfs, now):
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
