"""个股与板块扩展；价格只取 ashare-data-lite。"""
from datetime import timedelta, datetime
from html import escape
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen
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
def stock_history(code, today):
    bars = get_stock_history(code, (today - timedelta(days=180)).isoformat(),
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
                        {"pn": 1, "pz": 50, "po": 1, "np": 1, "fltt": 2,
                         "fid": "f62", "fs": "m:90+t:" + ("2" if kind == "行业" else "3"),
                         "fields": "f12,f14,f62,f3"})
    diff = (payload.get("data") or {}).get("diff") or []
    if isinstance(diff, dict):
        diff = diff.values()
    return [{"code": x.get("f12"), "name": x.get("f14"), "flow": x.get("f62"),
             "change": x.get("f3")} for x in diff if x.get("f12") and x.get("f14")]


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
    st.caption("输入 6 位A股代码，逗号或空格分隔；可一次添加多只。区间按交易日计算。")
    raw = st.text_input("批量添加个股", placeholder="例如：600519, 000001, 300750")
    codes = st.session_state.setdefault("stock_codes", [])
    if st.button("添加个股", key="stock_add") and raw.strip():
        found = re.findall(r"(?<!\d)\d{6}(?!\d)", raw)
        if not found or re.sub(r"[\s,，;；]+", "", raw) != "".join(found):
            st.warning("请输入用逗号或空格分隔的6位A股代码。")
        else:
            st.session_state.stock_codes = list(dict.fromkeys(codes + found))[:20]
            codes = st.session_state.stock_codes
    selected = st.multiselect("需要显示的个股", codes, default=codes, key="stock_visible")
    if not selected:
        st.info("添加并勾选个股后显示对比。")
        return [], {}
    try:
        quotes = stock_quotes(tuple(selected))
    except Exception as exc:
        quotes = {}
        st.warning(f"个股实时报价暂不可用：{exc}")
    histories = {}
    for code in selected:
        try:
            histories[code] = stock_history(code, now.date())
        except Exception as exc:
            histories[code] = []
            st.warning(f"{code} 日线暂不可用：{exc}")
    period = st.radio("个股对比区间", ["当日", "近30日", "近90日"], horizontal=True)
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
        count = 30 if period == "近30日" else 90
        days = sorted({d for code in selected for d, _ in histories[code][-count:]})
        series, summary = [], []
        for i, code in enumerate(selected):
            points = histories[code][-count:]
            base = points[0][1] if points else None
            values = {d: (v / base - 1) * 100 for d, v in points} if base else {}
            q = quotes.get(code)
            name = q.name or code if q else code
            series.append({"name": f"{code} {name}", "color": colors[i % len(colors)],
                           "values": [values.get(d) for d in days]})
            summary.append({"代码": code, "名称": name,
                            "区间涨跌幅": f"{values[points[-1][0]]:+.2f}%" if points else "—"})
        chart_component(data={"dates": days, "series": series,
                              "identity": "stocks_" + period + "_".join(selected)},
                        key="stock_trend_" + period + "_".join(selected))
        st.dataframe(summary, hide_index=True, use_container_width=True)
    return selected, quotes


def render_flows(selected):
    st.caption("主力净流入为东方财富口径；近30/90日为最近30/90个交易日逐日净额之和，单位亿元。")
    if selected:
        rows = []
        for code in selected:
            try:
                flow = flow_history(code)
                rows.append({"个股代码": code, "数据日": flow[-1][0] if flow else "—",
                             "当日": flow_summary(flow, 1), "近30日": flow_summary(flow, 30),
                             "近90日": flow_summary(flow, 90)})
            except Exception:
                rows.append({"个股代码": code, "数据日": "—", "当日": "—",
                             "近30日": "—", "近90日": "—"})
        st.dataframe(rows, hide_index=True, use_container_width=True)
    for kind in ("行业", "概念"):
        st.subheader(kind + "板块")
        try:
            items = boards(kind)
            choice = st.selectbox("选择" + kind + "板块", items,
                                  format_func=lambda x: x["name"] + " " + x["code"],
                                  key="board_" + kind)
            if choice:
                try:
                    flow = board_flow(choice["code"])
                except Exception:
                    flow = []
                st.dataframe([{"板块": choice["name"], "数据日": flow[-1][0] if flow else "—",
                               "当日": flow_summary(flow, 1), "近30日": flow_summary(flow, 30),
                               "近90日": flow_summary(flow, 90)}],
                             hide_index=True, use_container_width=True)
                if not flow:
                    st.caption("该板块历史资金流暂不可用；当日排行仍可在下方查看。")
            top = [{"板块": x["name"], "代码": x["code"],
                    "当日主力净流入": f'{float(x["flow"])/1e8:+.2f} 亿' if isinstance(x["flow"], (int,float)) else "—"}
                   for x in items[:10]]
            st.dataframe(top, hide_index=True, use_container_width=True)
        except Exception as exc:
            st.warning(f"{kind}板块资金流暂不可用：{exc}")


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
