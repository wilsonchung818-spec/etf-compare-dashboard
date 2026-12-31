"""分钟分时与日K详情：东财/腾讯公开数据；缺失均价不补造。"""
from datetime import datetime, timezone, timedelta
from urllib.request import Request, urlopen
from urllib.parse import urlencode
import json
import re
import math
import time
import streamlit as st

CN = timezone(timedelta(hours=8))
DETAIL_VERSION = 2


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


@st.cache_resource(show_spinner=False)
def minute_health():
    return {}


@st.cache_data(ttl=1, show_spinner=False)
def minutes(code, five=False):
    if not five and time.monotonic() >= minute_health().get(code,0):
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
            minute_health()[code]=time.monotonic()+60
    path='day/query' if five else 'minute/query'
    result = parse_tencent(json.loads(read('https://web.ifzq.gtimg.cn/appstock/app/'+path, {'code':symbol(code)})), code, five)
    if not result['points']:
        raise ValueError('未取得有效分钟数据')
    return result


PERIODS = ['分时','五日','日','一个月','三个月','六个月','一年','三年','五年','十年']


def month_before(day, months):
    import calendar
    y, m = divmod(day.year * 12 + day.month - 1 - months, 12)
    return day.replace(year=y, month=m+1, day=min(day.day, calendar.monthrange(y,m+1)[1]))


@st.cache_data(ttl=3600, show_spinner=False)
def history_window(code, start, end):
    # 每段不超过两年，避免腾讯单次640条上限造成长周期截断。
    first=datetime.strptime(start,'%Y-%m-%d').date()
    last=datetime.strptime(end,'%Y-%m-%d').date()
    current=first; all_rows={}
    while current<=last:
        stop=min(last,current+timedelta(days=700))
        data=json.loads(read('https://web.ifzq.gtimg.cn/appstock/app/fqkline/get',
                             {'param':f'{symbol(code)},day,{current},{stop},640,'}))['data'][symbol(code)]
        for f in data.get('day') or []:
            if len(f)>=6 and all(num(x) is not None for x in f[1:6]) and start<=f[0]<=end:
                all_rows[f[0]]={'time':f[0], 'close':float(f[2]), 'volume':float(f[5])}
        current=stop+timedelta(days=1)
    if not all_rows:
        raise ValueError('未取得历史日线')
    return [all_rows[k] for k in sorted(all_rows)]


def daily(code, period='日'):
    end=datetime.now(CN).date()
    months={'一个月':1,'三个月':3,'六个月':6,'一年':12,'三年':36,'五年':60,'十年':120}.get(period,5)
    rows=history_window(code,month_before(end,months).isoformat(),end.isoformat())
    return rows[-60:] if period=='日' else rows


def option(payload, daily_line=False, period='分时'):
    rows=payload if daily_line else payload['points']
    series=[]
    fields=[('close','收盘价','#f2f6ff')] if daily_line else [('price','成交价格','#f2f6ff'),('average','成交均价','#ffcb24')]
    for field,name,color in fields:
        series.append({'name':name,'type':'line','data':[r[field] for r in rows],
                       'showSymbol':False,'connectNulls':False,
                       'lineStyle':{'width':2,'color':color},'itemStyle':{'color':color},
                       'emphasis':{'disabled':True}})
    series.append({'name':'成交量（手）','type':'bar','xAxisIndex':1,'yAxisIndex':1,
                   'data':[r['volume'] for r in rows],'itemStyle':{'color':'#397eaa'}})
    times=[r['time'] for r in rows]
    years=period in ('三年','五年','十年')
    if daily_line:
        labels=[t if years else t[5:10] for t in times]
    elif period=='五日':
        labels=[t[5:10]+'\n'+t[11:16] for t in times]
    else:
        labels=[t[11:16] for t in times]
    # 价格轴预先生成固定两位小数刻度，避免默认长小数及文字描边。
    prices=[v for line in series if line['type']=='line' for v in line['data'] if v is not None]
    low,high=(min(prices),max(prices)) if prices else (0,1)
    padding=max((high-low)*.12,high*.002,.02)
    step=max(.01,round((high-low+2*padding)/4,2))
    minimum=math.floor((low-padding)/step)*step
    maximum=math.ceil((high+padding)/step)*step
    ticks=[round(minimum+i*step,2) for i in range(int(round((maximum-minimum)/step))+1)]
    clean={'color':'#f2f6ff','fontFamily':'Arial, Microsoft YaHei, sans-serif','fontSize':11,
           'textBorderWidth':0,'textShadowBlur':0,'hideOverlap':True}
    result={'animation':False,'backgroundColor':'#0b111d',
            'textStyle':clean,'legend':{'data':[s['name'] for s in series[:-1]],'top':4,'textStyle':clean},
            'tooltip':{'trigger':'axis','confine':True,'axisPointer':{'type':'cross'},
                       'backgroundColor':'#142137','borderColor':'#30415b','textStyle':{'color':'#fff'}},
            'axisPointer':{'link':[{'xAxisIndex':'all'}]},
            'grid':[{'left':64,'right':20,'top':40,'height':'59%'},
                    {'left':64,'right':20,'top':'79%','height':'13%'}],
            'xAxis':[{'type':'category','data':labels,'boundaryGap':False,
                      'axisLabel':{**clean,'interval':max(0,math.ceil(len(rows)/5)-1),'margin':14},
                      'axisLine':{'lineStyle':{'color':'#30415b'}},'axisTick':{'show':False}}],
            'yAxis':[{'type':'value','min':round(minimum,2),'max':round(maximum,2),'interval':step,
                      'axisLabel':{'show':False},'axisLine':{'show':False},'axisTick':{'show':False},
                      'splitLine':{'lineStyle':{'color':'#213049','type':'dashed'}}},
                     {'type':'value','gridIndex':1,'splitNumber':2,'axisLabel':{**clean,'fontSize':10},
                      'splitLine':{'show':False}}],
            'series':series}
    result['xAxis'].append({'type':'category','gridIndex':1,'data':labels,'axisLabel':{'show':False}})
    # 原生ECharts graphic坐标锚定网格，显示无描边的价格刻度。
    result['graphic']=[{'type':'text','left':6,'top':f'{10+(maximum-value)/(maximum-minimum or 1)*59:.2f}%',
                        'silent':True,'style':{'text':f'{value:.2f}','fill':'#f2f6ff',
                        'font':'11px Arial','textAlign':'right','textVerticalAlign':'middle'}} for value in ticks]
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


def overlay_quote(payload, quote, historical=False):
    """仅叠加同一交易日的真实最新价，不延伸缺失的均价与成交量。"""
    if not quote.get('stamp') or not quote.get('price'):
        return payload
    ts=datetime.fromisoformat(quote['stamp'])
    day=ts.date().isoformat()
    if historical:
        if payload and payload[-1]['time']==day:
            return payload[:-1]+[{**payload[-1],'close':quote['price']}]
        return payload
    points=payload['points']
    clock=ts.strftime('%H:%M')
    if (not points or points[-1]['time'][:10]!=day or
            not ('09:30'<=clock<='11:30' or '13:00'<=clock<='15:00')):
        return payload
    last=datetime.fromisoformat(points[-1]['time']).replace(tzinfo=CN)
    if ts<=last:
        return payload
    point={'time':ts.strftime('%Y-%m-%d %H:%M:%S'),'price':quote['price'],
           'average':None,'volume':None}
    return {**payload,'points':points+[point]}


def render(names, candidates):
    codes=list(dict.fromkeys(list(candidates)+list(names)))
    if not codes:
        st.info('暂未取得股票目录。')
        return
    st.markdown('##### 个股行情')
    code=st.selectbox('打开个股',codes,format_func=lambda c:f'{names.get(c,c)} {c}',
                      key='detail_code',filter_mode='fuzzy',placeholder='输入名称或代码')
    if st.session_state.get('detail_period') not in PERIODS:
        st.session_state['detail_period']='分时'
    period=st.radio('行情周期',PERIODS,horizontal=True,key='detail_period')
    chart_panel(code,period)


@st.fragment(run_every=1)
def chart_panel(code,period):
    now=datetime.now(CN)
    q={}
    try:
        quotes,ts=detail_quote(code)
        now=datetime.now(CN)
        q=quotes.get(code,{})
        st.caption(f'报价时间（北京）{datetime.fromtimestamp(ts/1000,CN):%Y-%m-%d %H:%M:%S} · {freshness(ts,now)} · 页面检查 {now:%H:%M:%S}')
        if q:
            st.caption(f'现价 {q["price"]:.2f}　涨跌幅 {q["pct"]:+.2f}% · 腾讯财经报价')
    except Exception:
        st.caption('报价暂不可用；下方保留可取得的曲线数据。')
    try:
        daily_line=period not in ('分时','五日')
        if daily_line:
            payload=daily(code,period)
            source='腾讯财经历史日线 · 不复权 · 每日收盘折线'
            last=payload[-1]['time']
        else:
            payload=minutes(code,period=='五日')
            source=payload['source']+' · 1分钟采样'
            last=payload['points'][-1]['time']
        st.caption('曲线截止 '+last+' · '+source)
        plotted=overlay_quote(payload,q,daily_line)
        st.echarts_chart(option(plotted,daily_line,period),height=400,key='detail_chart_'+code+'_'+period)
        if not daily_line:
            st.caption('白线末端叠加同日最新报价；黄线为累计成交均价，五日视图逐日重置。分钟采样仍有自身更新间隔，缺失均价不补造。')
        else:
            st.caption(f'实际覆盖 {payload[0]["time"]} 至 {payload[-1]["time"]}，共 {len(payload)} 个交易日；上市较晚或源端缺失时显示实际可得范围。')
    except Exception:
        st.warning('该股票曲线暂不可用，稍后自动重试。')


@st.cache_data(ttl=1,show_spinner=False)
def detail_quote(code):
    return public_quotes((code,))
