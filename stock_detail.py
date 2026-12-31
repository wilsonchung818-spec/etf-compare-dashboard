"""分钟分时与日K详情：东财/腾讯公开数据；缺失均价不补造。"""
from datetime import datetime, timezone, timedelta
from urllib.request import Request, urlopen
from urllib.parse import urlencode
import json
import re
import math
import streamlit as st

CN = timezone(timedelta(hours=8))


def symbol(code):
    return ('sh' if code.startswith('6') else 'bj' if code.startswith(('4','8','9')) else 'sz') + code


def read(url, params=None, encoding='utf-8'):
    req = Request(url + ('?' + urlencode(params) if params else ''),
                  headers={'User-Agent': 'Mozilla/5.0', 'Referer': 'https://gu.qq.com/'})
    with urlopen(req, timeout=5) as response:
        return response.read().decode(encoding, errors='replace')


def num(x):
    try:
        value = float(x)
        return value if math.isfinite(value) else None
    except (TypeError, ValueError):
        return None


def parse_quotes(raw):
    rows, times = {}, []
    for match in re.finditer(r'v_(?:sh|sz|bj)(\d{6})="([^"\n]*)"', raw):
        f = match[2].split('~')
        if len(f) < 38 or not re.fullmatch(r'\d{14}', f[30]):
            continue
        last, prev = num(f[3]), num(f[4])
        if last is None or prev is None or prev <= 0 or last <= 0:
            continue
        ts = datetime.strptime(f[30], '%Y%m%d%H%M%S').replace(tzinfo=CN)
        rows[match[1]] = {'price': last, 'pct': (last/prev-1)*100,
                         'volume': num(f[6]), 'prev': prev, 'stamp': ts.isoformat()}
        times.append(ts.timestamp()*1000)
    return rows, max(times) if times else None


def public_quotes(codes):
    return parse_quotes(read('https://qt.gtimg.cn/q=' + ','.join(symbol(c) for c in codes), encoding='gb18030'))


def parse_tencent(data, code, five=False):
    obj = data['data'][symbol(code)]
    blocks = obj.get('data', []) if five else [obj.get('data') or {}]
    points = []
    for block in sorted(blocks, key=lambda x: x.get('date','')):
        day = str(block.get('date',''))
        if not re.fullmatch(r'\d{8}',day):
            continue
        day = f'{day[:4]}-{day[4:6]}-{day[6:]}'
        last_vol = 0
        for raw in block.get('data') or []:
            parts = raw.split()
            if len(parts) < 3:
                continue
            clock, price, volume = parts[0], num(parts[1]), num(parts[2])
            if not price or volume is None or not re.fullmatch(r'\d{4}',clock):
                continue
            if not ('0930'<=clock<='1130' or '1300'<=clock<='1500'):
                continue
            amount = num(parts[3]) if len(parts)>3 else None
            # 腾讯沪深A股累计量以手计，1手=100股；无成交额就不画均价。
            average = amount/(volume*100) if amount is not None and volume > 0 else None
            points.append({'time': day+' '+clock[:2]+':'+clock[2:], 'price': price,
                           'average': average, 'volume': max(0,volume-last_vol)})
            last_vol = volume
    quote = (obj.get('qt') or {}).get(symbol(code), [])
    prev = num(quote[4]) if len(quote)>4 and not five else None
    return {'points': points, 'prev': prev, 'source': '腾讯财经公开分时', 'resolution': '1分钟'}


@st.cache_data(ttl=3, show_spinner=False)
def minutes(code, five=False):
    if not five:
        try:
            data = json.loads(read('https://push2his.eastmoney.com/api/qt/stock/trends2/get', {
                'secid': ('1.' if code.startswith('6') else '0.')+code,
                'fields1':'f1,f2,f3,f4,f5,f6,f7,f8,f9,f10,f11',
                'fields2':'f51,f52,f53,f54,f55,f56,f57,f58','ndays':1,'iscr':0}))['data']
            points=[]
            for raw in data.get('trends') or []:
                f=raw.split(',')
                if len(f)>=8 and num(f[2]) and re.fullmatch(r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}',f[0]):
                    points.append({'time':f[0], 'price':num(f[2]), 'average':num(f[7]), 'volume':num(f[5])})
            if points:
                return {'points':points,'prev':num(data.get('preClose')),
                        'source':'东方财富公开分时','resolution':'1分钟'}
        except Exception:
            pass
    path='day/query' if five else 'minute/query'
    result = parse_tencent(json.loads(read('https://web.ifzq.gtimg.cn/appstock/app/'+path, {'code':symbol(code)})), code, five)
    if not result['points']:
        raise ValueError('未取得有效分钟数据')
    return result


@st.cache_data(ttl=60, show_spinner=False)
def daily(code):
    data=json.loads(read('https://web.ifzq.gtimg.cn/appstock/app/fqkline/get',
                         {'param':symbol(code)+',day,,,100,'}))['data'][symbol(code)]
    rows=[]
    for f in data.get('day') or []:
        if len(f)>=6 and all(num(x) is not None for x in f[1:6]):
            rows.append({'time':f[0], 'open':float(f[1]), 'close':float(f[2]),
                         'high':float(f[3]), 'low':float(f[4]), 'volume':float(f[5])})
    if not rows:
        raise ValueError('未取得日K')
    return rows


def option(payload, candle=False):
    rows=payload if candle else payload['points']
    series=[]
    if candle:
        series.append({'name':'日K','type':'candlestick',
                       'data':[[r['open'],r['close'],r['low'],r['high']] for r in rows],
                       'itemStyle':{'color':'#ff646b','color0':'#55e5d0','borderColor':'#ff646b','borderColor0':'#55e5d0'}})
    else:
        for field,name,color in [('price','成交价格','#e7f1ff'),('average','成交均价','#ffcb24')]:
            series.append({'name':name,'type':'line','data':[r[field] for r in rows],
                           'showSymbol':False,'connectNulls':False,
                           'lineStyle':{'width':1.8,'color':color},'itemStyle':{'color':color},
                           'emphasis':{'disabled':True}})
    series.append({'name':'成交量（手）','type':'bar','xAxisIndex':1,'yAxisIndex':1,
                   'data':[r['volume'] for r in rows],'itemStyle':{'color':'#397eaa'}})
    times=[r['time'] for r in rows]
    result={'animation':False,'backgroundColor':'#0b111d',
            'textStyle':{'color':'#90a2bc'},'legend':{'data':[s['name'] for s in series[:2 if not candle else 1]],'top':4,'textStyle':{'color':'#90a2bc'}},
            'tooltip':{'trigger':'axis','confine':True,'axisPointer':{'type':'cross'}},
            'axisPointer':{'link':[{'xAxisIndex':'all'}]},
            'grid':[{'left':62,'right':18,'top':36,'height':'61%'},
                    {'left':62,'right':18,'top':'77%','height':'14%'}],
            'xAxis':[{'type':'category','data':times,'axisLabel':{'hideOverlap':True,'fontSize':9},
                      'axisLine':{'lineStyle':{'color':'#30415b'}}}],
            'yAxis':[{'type':'value','scale':True,'axisLabel':{'formatter':'{value}','fontSize':10},
                      'splitLine':{'lineStyle':{'color':'#213049','type':'dashed'}}},
                     {'type':'value','gridIndex':1,'splitNumber':2,'axisLabel':{'fontSize':9},'splitLine':{'show':False}}],
            'series':series}
    result['xAxis'].append({'type':'category','gridIndex':1,'data':times,'axisLabel':{'show':False}})
    if not candle and payload.get('prev'):
        series[0]['markLine']={'symbol':'none','silent':True,'label':{'formatter':'昨收'},
                              'lineStyle':{'color':'#6c809a','type':'dashed'},'data':[{'yAxis':payload['prev']}]}
    return result


def freshness(timestamp, now=None):
    now=now or datetime.now(CN)
    active=now.weekday()<5 and ('09:30'<=now.strftime('%H:%M')<='11:30' or '13:00'<=now.strftime('%H:%M')<='15:00')
    if not timestamp:
        return '等待源端时间'
    ts=datetime.fromtimestamp(timestamp/1000,CN)
    age=max(0,int((now-ts).total_seconds()))
    if not active:
        return '休市 · 保留最近报价'
    return ('盘中 · 报价距当前 '+str(age)+' 秒') if age<=30 else ('行情可能延迟 · 距当前 '+str(age)+' 秒')


def render(names, candidates):
    codes=list(dict.fromkeys(list(candidates)+list(names)))
    if not codes:
        st.info('暂未取得股票目录。')
        return
    st.markdown('##### 个股行情详情')
    code=st.selectbox('打开个股',codes,format_func=lambda c:f'{names.get(c,c)} {c}',
                      key='detail_code',filter_mode='fuzzy',placeholder='输入名称或代码')
    period=st.radio('行情周期',['分时','日K','5日','10日','3个月'],horizontal=True,key='detail_period')
    chart_panel(code,period)


@st.fragment(run_every=1)
def chart_panel(code,period):
    now=datetime.now(CN)
    try:
        quotes,ts=detail_quote(code)
        q=quotes.get(code,{})
        st.caption(f'报价时间（北京）{datetime.fromtimestamp(ts/1000,CN):%Y-%m-%d %H:%M:%S} · {freshness(ts,now)} · 页面检查 {now:%H:%M:%S}')
        if q:
            st.caption(f'现价 {q["price"]:.2f}　涨跌幅 {q["pct"]:+.2f}% · 腾讯财经报价')
    except Exception:
        st.caption('报价暂不可用；下方保留可取得的曲线数据。')
    try:
        candle=period in ('日K','10日','3个月')
        if candle:
            payload=daily(code)[-{'日K':60,'10日':10,'3个月':60}[period]:]
            source='腾讯财经日K · 不复权'
            last=payload[-1]['time']+'（日K日期，不是秒级报价）'
        else:
            payload=minutes(code,period=='5日')
            source=payload['source']+' · 1分钟采样'
            last=payload['points'][-1]['time']
        st.caption('曲线截止 '+last+' · '+source)
        st.echarts_chart(option(payload,candle),height=390,key='detail_chart_'+code+'_'+period)
        st.caption('黄线为当日累计成交均价（成交额÷成交股数），5日视图逐日重置。曲线为分钟采样，最新报价可快于曲线；均价缺失时留空。' if not candle else '区间按最近交易日取数；日K与分钟曲线具有不同更新频率。')
    except Exception:
        st.warning('该股票曲线暂不可用，稍后自动重试。')


@st.cache_data(ttl=1,show_spinner=False)
def detail_quote(code):
    return public_quotes((code,))
