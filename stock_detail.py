"""分钟分时与日K详情：东财/腾讯公开数据；缺失均价不补造。"""
from datetime import datetime, timezone, timedelta
from urllib.request import Request, urlopen
from urllib.parse import urlencode
from urllib.error import HTTPError, URLError
import json
import re
import math
import time
import logging
from pathlib import Path
import tempfile
import os
import streamlit as st

CN = timezone(timedelta(hours=8))
DETAIL_VERSION = 6
LOG = logging.getLogger(__name__)


def failure_reason(exc):
    if isinstance(exc,HTTPError):
        return 'HTTP '+str(exc.code)
    if isinstance(exc,URLError):
        return '连接错误/'+type(exc.reason).__name__
    return type(exc).__name__


def refresh_bucket():
    now=datetime.now(CN)
    active=now.weekday()<5 and ('09:30'<=now.strftime('%H:%M')<='11:30' or '13:00'<=now.strftime('%H:%M')<='15:00')
    return int(time.time()/(1 if active else 300))


def curve_file(code,five):
    folder=Path(tempfile.gettempdir())/'stock-detail-curves-v4'
    folder.mkdir(exist_ok=True)
    return folder/f'{code}_{int(five)}.json'


def save_curve(code,five,payload):
    try:
        target=curve_file(code,five)
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf8',dir=target.parent,delete=False) as out:
            json.dump(payload,out,ensure_ascii=False)
            temporary=out.name
        os.replace(temporary,target)
    except OSError:
        pass


def saved_curve(code,five):
    try:
        payload=json.loads(curve_file(code,five).read_text(encoding='utf8'))
        if payload.get('points'):
            return {**payload,'stale':True}
    except (OSError,ValueError,TypeError):
        pass
    return None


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
    raw_blocks=obj.get('data') or []
    blocks=raw_blocks if isinstance(raw_blocks,list) else [raw_blocks]
    blocks=[b for b in blocks if isinstance(b,dict)]
    if not five and blocks:
        blocks=[max(blocks,key=lambda b:str(b.get('date','')))]
    points = []
    for block in sorted(blocks, key=lambda x: x.get('date','')):
        day = str(block.get('date','')).replace('-','')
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


def minutes(code, five=False):
    return _minutes_cached(code,five,refresh_bucket())


@st.cache_data(ttl=600, max_entries=32, show_spinner=False)
def _minutes_cached(code, five, bucket):
    errors=[]
    if not five and time.monotonic() >= minute_health().get(('eastmoney',code),0):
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
                result={'points':points,'prev':num(data.get('preClose')),
                        'source':'东方财富公开分时','resolution':'1分钟'}
                save_curve(code,five,result)
                return result
            raise ValueError('empty')
        except Exception as exc:
            errors.append('东方财富:'+failure_reason(exc))
            minute_health()[('eastmoney',code)]=time.monotonic()+60
    paths=['day/query'] if five else ['minute/query','day/query']
    for host in ['web.ifzq.gtimg.cn','ifzq.gtimg.cn']:
        for path in paths:
            key=(host,path,code)
            if time.monotonic()<minute_health().get(key,0):
                continue
            try:
                payload=json.loads(read('https://'+host+'/appstock/app/'+path,{'code':symbol(code)}))
                result=parse_tencent(payload,code,five)
                if not result['points']:
                    raise ValueError('empty')
                result['source']='腾讯财经分时'+('（备用接口）' if path=='day/query' and not five else '')
                save_curve(code,five,result)
                return result
            except Exception as exc:
                errors.append(host+'/'+path+':'+failure_reason(exc))
                minute_health()[key]=time.monotonic()+60
    cached=saved_curve(code,five)
    reason='；'.join(errors) or '数据源暂处于重试冷却期'
    LOG.warning('minute_curve_unavailable code=%s five=%s reason=%s',code,five,reason)
    if cached:
        return {**cached,'note':'在线请求失败，显示最近保存曲线。'+reason}
    raise ValueError('分时源均未返回有效数据：'+reason)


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
    fields=[('close','收盘价','#2878e8')] if daily_line else [('price','成交价格','#2878e8'),('average','成交均价','#e3a22f')]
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
    clean={'color':'#7286a4','fontFamily':'Arial, Microsoft YaHei, sans-serif','fontSize':11,
           'textBorderWidth':0,'textShadowBlur':0,'hideOverlap':True}
    result={'animation':False,'backgroundColor':'#ffffff',
            'textStyle':clean,'legend':{'data':[s['name'] for s in series[:-1]],'top':4,'textStyle':clean},
            'tooltip':{'trigger':'axis','confine':True,'axisPointer':{'type':'cross'},
                       'backgroundColor':'#ffffff','borderColor':'#dce5f2','textStyle':{'color':'#233852'}},
            'axisPointer':{'link':[{'xAxisIndex':'all'}]},
            'grid':[{'left':64,'right':20,'top':40,'height':'59%'},
                    {'left':64,'right':20,'top':'79%','height':'13%'}],
            'xAxis':[{'type':'category','data':labels,'boundaryGap':False,
                      'axisLabel':{**clean,'interval':max(0,math.ceil(len(rows)/5)-1),'margin':14},
                      'axisLine':{'lineStyle':{'color':'#dce5f2'}},'axisTick':{'show':False}}],
            'yAxis':[{'type':'value','min':round(minimum,2),'max':round(maximum,2),'interval':step,
                      'axisLabel':{'show':False},'axisLine':{'show':False},'axisTick':{'show':False},
                      'splitLine':{'lineStyle':{'color':'#dce5f2','type':'dashed'}}},
                     {'type':'value','gridIndex':1,'splitNumber':2,'axisLabel':{**clean,'fontSize':10},
                      'splitLine':{'show':False}}],
            'series':series}
    result['xAxis'].append({'type':'category','gridIndex':1,'data':labels,'axisLabel':{'show':False}})
    # 原生ECharts graphic坐标锚定网格，显示无描边的价格刻度。
    result['graphic']=[{'type':'text','left':6,'top':f'{10+(maximum-value)/(maximum-minimum or 1)*59:.2f}%',
                        'silent':True,'style':{'text':f'{value:.2f}','fill':'#7286a4',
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


def comparison_data(payloads, quotes, period):
    """多股从共同可用起点比较；分时相对各自当日昨收。缺点不补零。"""
    historical=period not in ('分时','五日')
    records={c: (p if historical else p['points']) for c,p in payloads.items()}
    records={c:r for c,r in records.items() if r}
    start=max((r[0]['time'] for r in records.values()), default='') if len(records)>1 else ''
    if period=='分时' and records:
        latest_day=max(r[-1]['time'][:10] for r in records.values())
        records={c:[x for x in r if x['time'][:10]==latest_day] for c,r in records.items()}
    series={}; summary={}
    for c,rows in records.items():
        rows=[r for r in rows if r['time']>=start]
        field='close' if historical else 'price'
        if not rows:
            continue
        base=payloads[c].get('prev') if period=='分时' else rows[0][field]
        # 对应昨收缺失时，仅当报价交易日一致才采用报价昨收。
        if period=='分时' and not base:
            q=quotes.get(c,{})
            if q.get('stamp','')[:10]==rows[-1]['time'][:10]:
                base=q.get('prev')
        if not base or base<=0:
            summary[c]={'pct':None,'start':rows[0]['time'],'end':rows[-1]['time'],'price':rows[-1][field]}
            continue
        values={r['time']:(r[field]/base-1)*100 for r in rows}
        series[c]=values
        summary[c]={'pct':values[rows[-1]['time']],'start':rows[0]['time'],
                    'end':rows[-1]['time'],'price':rows[-1][field]}
    return series,summary


def comparison_option(series,names,period):
    dates=sorted({t for values in series.values() for t in values})
    first=next(iter(series.values()))
    dummy=[{'time':t,'close':first.get(t),'volume':None} for t in dates]
    result=option(dummy,True,period)
    colors=['#2878e8','#08a6a6','#9363d7','#e3a22f','#e76b86','#637994','#27a5c4','#b59521']
    result['series']=[{'name':f'{names.get(c,c)} {c}','type':'line',
                       'data':[values.get(t) for t in dates],'showSymbol':False,'connectNulls':False,
                       'lineStyle':{'width':2,'color':colors[i%len(colors)]},
                       'itemStyle':{'color':colors[i%len(colors)]},'emphasis':{'disabled':True}}
                      for i,(c,values) in enumerate(series.items())]
    result['legend']['data']=[r['name'] for r in result['series']]
    result['legend']['type']='scroll'
    result['legend']['pageTextStyle']={'color':'#233852'}
    result['xAxis']=result['xAxis'][:1]
    # 分时日期标签需要保留时分，不沿用日线的月日标签。
    result['xAxis'][0]['data']=[t[11:16] if period=='分时' else
                              t[5:10]+'\n'+t[11:16] if period=='五日' else
                              t if period in ('三年','五年','十年') else t[5:10] for t in dates]
    result['axisPointer']={'type':'cross'}
    result['grid']={'left':70,'right':20,'top':48,'bottom':48}
    values=[v for data in series.values() for v in data.values()]
    lo,hi=min(values),max(values)
    pad=max((hi-lo)*.1,.1)
    step=max(.01,round((hi-lo+2*pad)/4,2))
    minimum=math.floor((lo-pad)/step)*step; maximum=math.ceil((hi+pad)/step)*step
    result['yAxis']=result['yAxis'][:1]
    result['yAxis'][0].update(min=round(minimum,2),max=round(maximum,2),interval=step,
                            name='累计涨跌幅（%）',nameTextStyle={'color':'#7286a4'},
                            axisLabel={'show':True,'color':'#7286a4','fontSize':11,
                                       'formatter':'{value}%','textBorderWidth':0})
    result.pop('graphic',None)
    return result


@st.cache_resource(show_spinner=False)
def detail_chart_component():
    folder=Path(__file__).resolve().parent
    return st.components.v2.component(
        'stock_detail_fine_chart',
        html='<div class="quote-chart"><div class="quote-top"><div class="quote-stats"></div>'
             '<button class="quote-expand" type="button" aria-label="全屏查看行情" title="全屏">⛶</button></div>'
             '<div class="quote-stamp"></div><div class="quote-plot">'
             '<svg class="quote-svg" role="img" aria-label="价格、成交均价与成交量联动图"></svg></div></div>',
        css=(folder/'detail_chart.css').read_text(encoding='utf8'),
        js=(folder/'detail_chart.js').read_text(encoding='utf8'))


def fine_chart_data(payload,historical,code,period):
    rows=([{'time':r['time'],'price':r['close'],'average':None,'volume':r.get('volume')}
           for r in payload] if historical else payload['points'])
    base=payload.get('prev') if not historical and period=='分时' else None
    if not base and rows:
        base=rows[0]['price']
    return {'rows':rows,'base':base,'period':period,'identity':code+'_'+period}


def render(names, candidates):
    codes=list(dict.fromkeys(list(candidates)+list(names)))
    if not codes:
        st.info('暂未取得股票目录。')
        return
    st.markdown('##### 个股行情')
    code=st.selectbox('打开个股',codes,format_func=lambda c:f'{names.get(c,c)} {c}',
                      key='detail_code',filter_mode='fuzzy',placeholder='输入名称或代码')
    if 'detail_compare' in st.session_state:
        st.session_state['detail_compare']=[c for c in st.session_state['detail_compare'] if c!=code and c in codes]
    extra=st.multiselect('新增个股对比',[c for c in codes if c!=code],
                         format_func=lambda c:f'{names.get(c,c)} {c}',
                         placeholder='搜索名称或代码，可增加多只；点击 × 取消',
                         max_selections=7,key='detail_compare')
    if st.session_state.get('detail_period') not in PERIODS:
        st.session_state['detail_period']='分时'
    period=st.radio('行情周期',PERIODS,horizontal=True,key='detail_period')
    chart_panel(code,period,tuple(extra),names)


@st.fragment(run_every=1)
def chart_panel(code,period,extra=(),names=None):
    names=names or {}
    codes=tuple(dict.fromkeys((code,)+tuple(extra)))
    now=datetime.now(CN)
    q={}; quotes={}
    if st.button('重新获取行情',key='detail_retry'):
        _minutes_cached.clear()
        _detail_quotes_cached.clear()
        minute_health().clear()
    try:
        quotes,ts=detail_quotes(codes)
        now=datetime.now(CN)
        q=quotes.get(code,{})
        st.caption(f'报价时间（北京）{datetime.fromtimestamp(ts/1000,CN):%Y-%m-%d %H:%M:%S} · {freshness(ts,now)} · 页面检查 {now:%H:%M:%S}')
        if q and len(codes)==1:
            st.caption(f'现价 {q["price"]:.2f}　涨跌幅 {q["pct"]:+.2f}% · 腾讯财经报价')
    except Exception:
        st.caption('报价暂不可用；下方保留可取得的曲线数据。')
    payloads={}; failed={}
    daily_line=period not in ('分时','五日')
    for current in codes:
        try:
            raw=daily(current,period) if daily_line else minutes(current,period=='五日')
            if not daily_line and raw.get('stale'):
                st.warning(f'{current} 在线分时请求失败，保留最近曲线（截止 {raw["points"][-1]["time"]}）。')
            payloads[current]=overlay_quote(raw,quotes.get(current,{}),daily_line)
        except Exception as exc:
            failed[current]=str(exc) if isinstance(exc,ValueError) else type(exc).__name__
            LOG.warning('detail_curve_failed code=%s period=%s reason=%s',current,period,failed[current])
    if failed:
        st.warning('曲线暂不可用：'+'、'.join(failed)+('；其他股票继续显示。' if payloads else '；最新报价仍显示在上方。'))
        with st.expander('查看行情源状态'):
            for current,reason in failed.items():
                st.caption(current+'：'+reason)
            st.caption('可点击“重新获取行情”立即重试。请求失败不会使用日线或虚构点冒充分时。')
    if not payloads:
        return
    try:
        daily_line=period not in ('分时','五日')
        payload=payloads.get(code) or next(iter(payloads.values()))
        if daily_line:
            source='腾讯财经历史日线 · 不复权 · 每日收盘折线'
            last=payload[-1]['time']
        else:
            source=payload['source']+' · 1分钟采样'
            last=payload['points'][-1]['time']
        st.caption('曲线截止 '+last+' · '+source)
        series,summary=comparison_data(payloads,quotes,period)
        if len(codes)>1:
            if series:
                st.echarts_chart(comparison_option(series,names,period),height=400,
                                 key='detail_chart_compare_'+'_'.join(codes)+'_'+period)
            else:
                st.info('暂无可计算的共同对比区间或有效昨收价。')
        else:
            detail_chart_component()(data=fine_chart_data(payload,daily_line,code,period),
                                     key='detail_fine_'+code+'_'+period)
        table=[]
        for c in codes:
            s=summary.get(c,{})
            table.append({'股票':f'{names.get(c,c)} {c}',
                          f'{period}涨跌幅':f'{s["pct"]:+.2f}%' if s.get('pct') is not None else '—',
                          '区间起点':s.get('start','—'),'数据截止':s.get('end','—')})
        st.dataframe(table,hide_index=True,width='stretch')
        st.caption('分时涨跌幅相对当日昨收；其他周期相对所示区间首个有效价格。多股采用共同可用起点，缺失日期留空。')
        if not daily_line:
            st.caption('白线末端叠加同日最新报价；黄线为累计成交均价，五日视图逐日重置。分钟采样仍有自身更新间隔，缺失均价不补造。')
        else:
            st.caption(f'实际覆盖 {payload[0]["time"]} 至 {payload[-1]["time"]}，共 {len(payload)} 个交易日；上市较晚或源端缺失时显示实际可得范围。')
    except Exception:
        st.warning('该股票曲线暂不可用，稍后自动重试。')


@st.cache_data(ttl=1,show_spinner=False)
def detail_quote(code):
    return public_quotes((code,))


def detail_quotes(codes):
    return _detail_quotes_cached(codes,refresh_bucket())


@st.cache_data(ttl=600,max_entries=64,show_spinner=False)
def _detail_quotes_cached(codes,bucket):
    return public_quotes(codes)
