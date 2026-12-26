"""个股与板块扩展；价格只取 ashare-data-lite。"""
from datetime import timedelta, datetime
from html import escape
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import re

import streamlit as st
from ashare_data import get_stock_history, get_stock_quotes, get_etf_quotes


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


@st.cache_data(ttl=600, show_spinner=False)
def flow_history(code):
    payload = read_json("https://push2his.eastmoney.com/api/qt/stock/fflow/daykline/get",
                        {"secid": secid(code), "klt": "101", "lmt": "110",
                         "fields1": "f1,f2,f3,f7",
                         "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63,f64,f65",
                         "ut": "b2884a393a59ad64002292a3e90d46a5"})
    rows = (payload.get("data") or {}).get("klines") or []
    result = []
    for line in rows:
        parts = line.split(",")
        if len(parts) >= 2:
            result.append((parts[0][:10], float(parts[1])))
    return result


@st.cache_data(ttl=600, show_spinner=False)
def boards(kind):
    payload = read_json("https://push2.eastmoney.com/api/qt/clist/get",
                        {"pn": 1, "pz": 600, "po": 1, "np": 1, "fltt": 2,
                         "fid": "f62", "fs": "m:90+t:" + ("2" if kind == "行业" else "3"),
                         "fields": "f12,f14,f62,f3"})
    diff = (payload.get("data") or {}).get("diff") or []
    if isinstance(diff, dict):
        diff = diff.values()
    return [{"code": x.get("f12"), "name": x.get("f14"), "flow": x.get("f62"),
             "change": x.get("f3")} for x in diff if x.get("f12") and x.get("f14")]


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
def board_stocks(code, ascending=False):
    payload = read_json("https://push2.eastmoney.com/api/qt/clist/get",
                        {"pn": 1, "pz": 5, "po": 0 if ascending else 1, "np": 1,
                         "fltt": 2, "fid": "f3", "fs": "b:" + code,
                         "fields": "f12,f14,f3"})
    diff = (payload.get("data") or {}).get("diff") or []
    if isinstance(diff, dict):
        diff = diff.values()
    return [{"code": x.get("f12"), "name": x.get("f14"), "change": x.get("f3")}
            for x in diff if x.get("f12")]


@st.cache_data(ttl=600, show_spinner=False)
def board_flow(code):
    payload = read_json("https://push2his.eastmoney.com/api/qt/stock/fflow/daykline/get",
                        {"secid": "90." + code, "klt": "101", "lmt": "110",
                         "fields1": "f1,f2,f3,f7",
                         "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63,f64,f65",
                         "ut": "b2884a393a59ad64002292a3e90d46a5"})
    rows = (payload.get("data") or {}).get("klines") or []
    return [(x.split(",")[0][:10], float(x.split(",")[1])) for x in rows
            if len(x.split(",")) >= 2]


def flow_summary(rows, count):
    if not rows:
        return "—"
    values = rows[-count:]
    return f"{sum(v for _, v in values) / 1e8:+.2f} 亿"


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


@st.cache_data(ttl=600, show_spinner=False)
def historical_sector_sample(codes, day):
    """限定样本数量和并发，避免免费公开接口被大量请求压垮。"""
    result = []
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = {pool.submit(board_flow, code): code for code in codes}
        for future in as_completed(futures):
            try:
                amount = next((v for d, v in future.result() if d == day), None)
                if amount is not None:
                    result.append((futures[future], amount))
            except Exception:
                pass
    return result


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
                   "主力净流入(亿)": f'{x["flow"]/1e8:+.2f}',
                   "涨跌幅": f'{x["change"]:+.2f}%' if isinstance(x.get("change"), (int, float)) else "—"}
                  for x in ordered], hide_index=True, use_container_width=True)


def render_flows(selected):
    st.caption("资金流入流出 · 东方财富主力资金口径。数值为净流入，负数表示净流出。")
    period = st.radio("行业资金区间", ["当日", "5日", "10日", "1个月", "3个月"],
                      horizontal=True)
    try:
        items = boards("行业")
    except Exception as exc:
        st.warning(f"行业资金流暂不可用：{exc}")
        return
    if not items:
        st.info("暂无行业资金流数据。")
        return
    selected_board = st.selectbox("查看行业", items, format_func=lambda x: x["name"] + " · " + x["code"],
                                  index=next((i for i, x in enumerate(items)
                                              if x["name"] == "半导体"), 0),
                                  key="flow_board")
    try:
        history = board_flow(selected_board["code"])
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
    latest_day = history[-1][0] if history else None
    if day and day != latest_day:
        sample = items[:12]
        codes = tuple(dict.fromkeys([x["code"] for x in sample] + [selected_board["code"]]))
        sample_flow = dict(historical_sector_sample(codes, day))
        shown = [{**x, "flow": sample_flow[x["code"]]} for x in items
                 if x["code"] in sample_flow]
        flow_tiles(shown, day + " · 行业历史样本")
        st.info("历史截面只覆盖当前排行靠前的12个行业及所选行业；公开接口不提供完整的历史行业成分股快照，因此不把今天的个股排行冒充为该日排行。")
    else:
        current = [{**x, "flow": float(x["flow"])} for x in items
                   if isinstance(x.get("flow"), (int, float))]
        flow_tiles(current, "最近交易日 · 全部行业")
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
            st.warning(f"行业成分股暂不可用：{exc}")
    if selected:
        with st.expander("自选个股资金流入流出"):
            result = []
            for code in selected:
                try:
                    flow = flow_history(code)
                    result.append({"代码": code, "数据日": flow[-1][0] if flow else "—",
                                   "当日": flow_summary(flow, 1), "近30日": flow_summary(flow, 30),
                                   "近90日": flow_summary(flow, 90)})
                except Exception:
                    result.append({"代码": code, "数据日": "—", "当日": "—",
                                   "近30日": "—", "近90日": "—"})
            st.dataframe(result, hide_index=True, use_container_width=True)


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
