"""参考图的三页驾驶舱视图。只渲染真实值，缺失数据保留空态。"""
from html import escape
from math import cos, sin, pi
from collections import Counter

COLORS = ['#55e5d0', '#5ca6ff', '#ffcb24', '#a68afa', '#2bc99a']
UI_VERSION = 3


def e(value):
    return escape(str(value))


def val(value, suffix='', signed=False):
    return ('—' if value is None else format(value, '+.2f' if signed else '.2f') + suffix)


def pct(value):
    return '<span class="' + ('red' if value is not None and value > 0 else 'teal') + '">' + val(value, '%', True) + '</span>'


def stock(code, names):
    return '<b>' + e(names.get(code, code)) + '</b><small class="code">' + e(code) + '</small>'


def empty(text='暂无已授权数据', detail='取得有效数据后自动更新'):
    return f'<div class="empty"><span>—</span><p>{e(text)}</p><small>{e(detail)}</small></div>'


def panel(num, title, content, note='', css=''):
    return f'<section class="panel {css}"><div class="panel-head"><h3><i>{num:02}</i>{title}</h3><small>{note}</small></div>{content}</section>'


def kpi(title, value, note, cls=''):
    return f'<article class="kpi"><small>{title}</small><strong>{value}</strong><p class="{cls}">{note}</p></article>'


def table(headers, rows, css=''):
    if not rows:
        return empty('本轮扫描暂无符合条件的标的', '按最近完整日线计算')
    return '<div class="table-wrap"><table class="qt ' + css + '"><thead><tr>' + ''.join(
        '<th>' + h + '</th>' for h in headers) + '</tr></thead><tbody>' + ''.join(
        '<tr>' + ''.join('<td>' + str(x) + '</td>' for x in row) + '</tr>' for row in rows) + '</tbody></table></div>'


def spark(bars, color):
    values = [x.get('close') for x in bars[-20:] if x.get('close')]
    if len(values) < 2:
        return '<small>日线不足</small>'
    low, high = min(values), max(values)
    points = ' '.join(f'{i*95/(len(values)-1):.1f},{30-(v-low)/(high-low or 1)*26:.1f}' for i,v in enumerate(values))
    return f'<svg class="spark" viewBox="0 0 100 36" role="img" aria-label="近20日日线走势"><polyline points="{points}" stroke="{color}" stroke-width="2" fill="none"/></svg>'


def radar(codes, metrics, names):
    if not codes:
        return empty('日线不足，暂不绘制五维图')
    # 每个维度都有数值定义，情绪/质量缺失时不画满雷达。
    axes = ['趋势', '量能', '反转', '情绪', '质量']
    def point(index, radius):
        angle = -pi / 2 + index * 2*pi/5
        return 145 + cos(angle)*radius, 140 + sin(angle)*radius
    svg = '<svg viewBox="0 0 300 280" class="radar" role="img" aria-label="五维评分雷达图">'
    for radius in [25, 50, 75, 100]:
        pts = ' '.join(f'{x:.1f},{y:.1f}' for x,y in (point(i,radius) for i in range(5)))
        svg += f'<polygon points="{pts}" fill="none" stroke="#ffffff0c"/>'
    for i, label in enumerate(axes):
        x,y=point(i,100); tx,ty=point(i,124)
        svg += f'<line x1="145" y1="140" x2="{x}" y2="{y}" stroke="#ffffff0b"/><text x="{tx}" y="{ty}" text-anchor="middle" fill="#8092ac" font-size="12">{label}</text>'
    legends=''
    for j,c in enumerate(codes[:2]):
        m=metrics[c]
        scores = [min(100,max(0,50+(m['20日涨幅'] or 0)*2)), min(100,(m['量比5/20'] or 0)*50),
                  100-(m['RSI14'] or 50), None, None]
        # 缺失维度留空，避免雷达将无数据误示为零。
        pts=' '.join(f'{x:.1f},{y:.1f}' for x,y in (point(i,scores[i]) for i in range(3)))
        svg += f'<polyline points="{pts}" fill="none" stroke="{COLORS[j]}" stroke-width="2"/>'
        legends+=f'<div><i style="background:{COLORS[j]}"></i>{e(names[c])}<b>{val(m["分数"])}</b></div>'
    return '<div class="radar-layout">'+svg+'</svg><div class="chart-legend">'+legends+'<p>情绪、质量暂无值<br>缺失维度不计分</p></div></div>'


def distribution(codes, industries):
    counts=Counter(industries.get(c,'未分类') for c in codes)
    if not codes:
        return empty('暂无入选标的')
    total=len(codes); offset=0; arcs=''; legend=''
    for i,(name,n) in enumerate(counts.most_common()):
        color=COLORS[i%5]; fraction=n/total
        arcs+=f'<circle cx="95" cy="95" r="67" fill="none" stroke="{color}" stroke-width="17" pathLength="100" stroke-dasharray="{fraction*100-.6:.2f} {100-fraction*100+.6:.2f}" stroke-dashoffset="{-offset:.2f}" transform="rotate(-90 95 95)"/>'
        offset+=fraction*100
        legend+=f'<div><i style="background:{color}"></i>{e(name)}<b>{n}</b></div>'
    return f'<div class="donut-layout"><svg viewBox="0 0 190 190" role="img" aria-label="行业分布">{arcs}<text x="95" y="93" text-anchor="middle" fill="#eef3fc" font-size="27" font-weight="650">{total}</text><text x="95" y="116" text-anchor="middle" fill="#6d809b" font-size="11">入选</text></svg><div class="chart-legend">{legend}</div></div>'


def gauge(value=None):
    # 公开数据缺失时保留仪表外观，指针不指向虚构值。
    return '<div class="gauge"><svg viewBox="0 0 300 165" role="img" aria-label="市场情绪温度暂无数据"><path d="M35 140 A115 115 0 0 1 265 140" fill="none" stroke="#ffffff0b" stroke-width="12" stroke-linecap="round"/><text x="150" y="125" text-anchor="middle" fill="#eef3fc" font-size="40" font-weight="650">—</text><text x="150" y="155" text-anchor="middle" fill="#70819a" font-size="11">暂无全市场情绪数据</text></svg></div>'


def progress_rows(rows):
    return ''.join(f'<div class="hbar"><span>{e(label)}</span><div><i style="width:{max(0,min(100,value))}%;background:{color}"></i></div><b>{display}</b></div>' for label,value,display,color in rows)


def selection(selected, names, metrics, bars, current, industries, scan=None, preview=False):
    usable=[c for c in selected if metrics[c]['分数'] is not None]
    falling=sorted([c for c in selected if metrics[c]['涨跌序列']<=-3],key=lambda c:metrics[c]['涨跌序列'])
    rising=sorted([c for c in selected if metrics[c]['涨跌序列']>=3],key=lambda c:metrics[c]['涨跌序列'],reverse=True)
    ranked=sorted(usable,key=lambda c:metrics[c]['分数'],reverse=True)
    chosen=[c for c in ranked if metrics[c]['分数']>=60]
    valid=[x for x in current.values() if x.get('pct') is not None]
    up=sum(x['pct']>0 for x in valid); down=sum(x['pct']<0 for x in valid)
    top=kpi('上证指数','—','指数行情尚未接入')+kpi('创业板指','—','指数行情尚未接入')+kpi('盯盘报价 · 涨 / 跌',f'{up} / {down}',f'有效报价 {len(valid)} 只')+kpi('涨停 / 跌停','— / —','待接入全市场涨跌停池')+kpi('市场情绪温度','—','待接入全市场统计')
    rows1=[[stock(c,names),f'<strong class="streak">{-metrics[c]["涨跌序列"]}<small>天</small></strong>',pct(metrics[c]['20日涨幅']),val(metrics[c]['分数'])] for c in falling[:6]]
    rows2=[[stock(c,names),f'<strong class="streak">{metrics[c]["涨跌序列"]}<small>日</small></strong>',pct(metrics[c]['20日涨幅']),'<span class="teal">延续</span>'] for c in rising[:6]]
    rows3=[]
    for i,c in enumerate(ranked[:6]):
        score=metrics[c]['分数']
        rows3.append([f'<small class="rank">{i+1:02}</small>'+stock(c,names)+f'<small class="signal">{e(industries.get(c,"未分类"))} · {metrics[c]["涨跌序列"]} 日序列</small>',f'<b>{score:.1f}</b><div class="score-bar"><i style="width:{score}%"></i></div>'])
    counts=([scan[k] for k in ('universe','eligible','signals','scored','chosen')] if scan else [len(selected),len(usable),len(set(falling+rising)),len(chosen),len(chosen[:20])])
    funnel=''.join(f'<div class="funnel-row" style="width:{100-i*8}%;background:rgba(85,229,208,{.06+i*.055})"><span>{label}</span><b>{n}</b></div>' for i,(label,n) in enumerate(zip(['全市场标的','非ST / 满60日 / 日均成交额≥1亿','规则信号触发','评分 ≥ 60','自动盯盘（最多20）'],counts)))
    cards=panel(1,'连续下跌 · 超跌反转',table(['标的','连跌','20日涨跌幅','综合分'],rows1),f'命中 {len(falling)} 只')
    cards+=panel(2,'连续上涨 · 趋势延续',table(['标的','连涨','20日涨幅','状态'],rows2),'3日 / 5日 / 10日')
    cards+=panel(3,'综合评分 · 今日 Top 6',table(['标的 / 信号','评分'],rows3),'可用指标简化评分')
    funnel_body = empty('正在补齐20/60日历史', '完整过滤和评分完成后显示正式漏斗') if preview else '<div class="funnel">'+funnel+'</div>'
    bottom=panel(4,'五维评分',radar(ranked,metrics,names),'趋势 / 反转 · 可用维度')+panel(5,'选股漏斗',funnel_body,'待历史补齐' if preview else f'{counts[0]} → {counts[-1]}')+panel(6,'入选行业分布',distribution(chosen[:20],industries),'自动规则候选')
    return '<div class="kpis">'+top+'</div><div class="panels selection">'+cards+'</div><div class="panels bottom">'+bottom+'</div>'


def monitor(selected,names,metrics,bars,current,industries):
    alerts=[]
    for c in selected:
        m=metrics[c]; q=current.get(c,{})
        if q.get('price') and m['MA20']:
            deviation=(q['price']/m['MA20']-1)*100
            if deviation < -3:
                alerts.append((c,f'最新价低于 MA20 {deviation:.2f}%', '观察风险 · 快照条件', 'yellow'))
        if m['涨跌序列'] <= -3:
            alerts.append((c,f'{-m["涨跌序列"]} 日连续下跌', '观察反转 · 日线条件','teal'))
        if m['涨跌序列'] >= 3:
            alerts.append((c,f'{m["涨跌序列"]} 日连续上涨', '关注趋势 · 日线条件','red'))
    top=kpi('监控标的',str(len(selected)),'全市场规则自动生成')+kpi('当前条件命中',str(len(alerts)),'快照条件 / 日线条件')+kpi('组合仓位','—','未连接持仓数据')+kpi('组合浮盈','—','未连接持仓成本')+kpi('情绪温度','—','全市场数据暂缺')
    al=''.join(f'<div class="alert-row"><small>观察</small><div>{stock(c,names)}<span> · {text}</span><p class="{cls}">→ {action}</p></div></div>' for c,text,action,cls in alerts[:6]) or empty('当前未触发观察条件')
    watch=table(['标的','现价','今日','20日形态'],[[stock(c,names),val(current.get(c,{}).get('price')),pct(current.get(c,{}).get('pct')),spark(bars.get(c,[]), '#ff646b' if (current.get(c,{}).get('pct') or 0)>0 else '#55e5d0')] for c in selected[:8]])
    emotion=gauge()+'<div class="mini-stats"><span>涨停 <b>—</b></span><span>炸板 <b>—</b></span><span>晋级率 <b>—</b></span></div>'+empty('连板天梯待接入','暂不以自选池推算全市场')
    mid=panel(1,'实时观察',al,'最快1秒检查 · 自动退避')+panel(2,'自动盯盘池',watch,'现价 / 今日 / 20日形态')+panel(3,'情绪 · 天梯',emotion,'全市场数据待接入')
    by_sector={}
    for c in selected:
        score=metrics[c]['分数']
        if score is not None:
            by_sector.setdefault(industries.get(c,'未分类'),[]).append(score)
    heat=progress_rows([(k,sum(v)/len(v),f'{sum(v)/len(v):.0f}',COLORS[i%5]) for i,(k,v) in enumerate(sorted(by_sector.items(),key=lambda x:sum(x[1])/len(x[1]),reverse=True))]) if by_sector else empty('行业评分暂无可用样本')
    bottom=panel(4,'板块热度','<div class="heat">'+heat+'</div>','池内评分均值 · 非资金热度')+panel(5,'封板质量',gauge()+empty('涨停池 / 炸板池尚未接入','封板率、昨日涨停表现暂无值'))+panel(6,'龙虎榜净买',empty('龙虎榜数据尚未接入','保留数据时间与金额口径后展示'),'亿元')
    return '<div class="kpis">'+top+'</div><div class="panels monitor">'+mid+'</div><div class="panels bottom">'+bottom+'</div>'


DIMENSIONS=[
 ('趋势动量', [('均线多头排列','MA5 > 10 > 20 > 60','日K · 待扩展'),('20日涨幅','以20条日线首末价计算','已计算'),('相对强度 RS','20日跑赢沪深300','待接入基准'),('距52周新高','距年内最高价','历史窗口不足'),('ADX(14)','趋势有效性','待扩展')]),
 ('量能资金', [('量比','当前量 / 同时段均量','分钟数据暂缺'),('均量比','5日 / 20日均量','已计算'),('换手率','成交股数 / 流通股本','股本数据暂缺'),('量价背离','价格与成交量同向性','待扩展'),('成交额门槛','20日均额 ≥ 1亿','已自动过滤')]),
 ('超跌反转', [('连跌天数','按收盘价逐日比较','已计算'),('累计跌幅','20条日线首末价','已计算'),('BIAS20','距MA20偏离','快照价与MA20'),('RSI(14) / KDJ','14日涨跌幅简单均值RSI','RSI已计算'),('MACD底背离','新低价与DIF背离','待扩展')]),
 ('情绪资金', [('涨停 / 炸板 / 连板','全市场池与晋级率','待接入'),('龙虎榜净买','净买额 / 市值','待接入'),('人气榜排名','较昨日排名变化','待接入'),('个股异动','日内异动次数','待接入'),('板块热度','当前池行业评分均值','池内统计')]),
 ('质量估值', [('PE / PB分位','5年历史分位','待接入'),('ROE / 增速','财报期与同比增速','待接入'),('股息率 / 现金流','披露期现金流','待接入'),('市值区间','50–500亿','待接入'),('硬性剔除','ST / 次新 / 停牌','ST / 上市与日线不足60日 / 无最新日线已剔除')])]


def indicator_page():
    top=kpi('指标体系','5维 / 25项','趋势 · 量能 · 反转 · 情绪 · 质量')+kpi('已接数据','2类','行情快照 · 历史日 K')+kpi('评分观察线','80 / 70 / 60','研究排序 · 不执行交易')+kpi('策略权重','2套','目标权重 · 尚未启用全维评分')+kpi('盯盘规则','3条','当前价 / 连续上涨 / 连续下跌')
    cols=''
    for i,(title,items) in enumerate(DIMENSIONS):
        rows=''.join(f'<div class="indicator-item"><b>{name}</b><p>{description}</p><small class="availability">{state}</small></div>' for name,description,state in items)
        cols+=f'<section class="panel dim" style="--accent:{COLORS[i]}"><div class="dim-title"><h3>{title}</h3><small>{["30% / 15%","25% / 20%","10% / 30%","20% / 15%","15% / 20%"][i]}</small></div>{rows}<div class="dim-foot">以源端数据与实际可用字段为准</div></section>'
    def weights(label,values):
        return '<div class="weights"><p>'+label+'<small>'+' · '.join(map(str,values))+'</small></p><div>'+''.join(f'<i style="width:{v}%;background:{COLORS[i]}"></i>' for i,v in enumerate(values))+'</div></div>'
    left=panel(1,'两套权重',weights('趋势延续线',[30,25,10,20,15])+weights('超跌反转线',[15,20,30,15,20]),'目标设计 · 非当前简化评分')
    right=panel(2,'评分 → 观察分层',''.join(f'<div class="action-row"><span>{a}</span><b style="color:{color}">{b}</b></div>' for a,b,color in [('≥ 80 · 强关注','重点核验信号','#ff646b'),('70–80 · 关注','观察趋势确认','#ffcb24'),('60–70 · 观察','加入观察清单','#55e5d0'),('< 60 · 低分','暂不入选','#6f819b')]),'研究排序，不构成仓位建议')
    return '<div class="kpis">'+top+'</div><div class="dimensions">'+cols+'</div><div class="panels two">'+left+right+'</div>'


def page(tab, selected, names, metrics, bars, current, industries, data_time, source, hist_source, now, scan=None, preview=False, live_status=''):
    header='<div class="quant-top"><div><h1><i></i>A股量化 <em>选股 · 盯盘</em> 驾驶舱</h1><p>同花顺金融数据 API · 行情快照 / 日 K / 可用指标</p></div><div class="quant-badges"><span>'+e(data_time)+'</span><b>'+e(source)+'</b></div></div>'
    freshness='<div class="freshness">数据时效（北京） '+e(data_time)+'<span>检查时间 '+now.strftime('%Y-%m-%d %H:%M:%S')+'</span></div>'
    if live_status:
        freshness='<div class="quote-state">'+e(live_status)+'</div>'+freshness
    body=indicator_page() if tab=='指标' else monitor(selected,names,metrics,bars,current,industries) if tab=='盯盘' else selection(selected,names,metrics,bars,current,industries,scan,preview)
    dates=sorted({b['day'] for rows in bars.values() for b in rows if b.get('day')})
    day=dates[-1] if dates else '暂无'
    scope = f"全市场 {scan['universe']} 只 · 过滤后 {scan['eligible']} 只 · 自动盯盘 {scan['chosen']} 只" if scan else f'规则候选 {len(selected)} 只'
    if preview:
        scope = f"10日真实数据预览 · 覆盖 {scan['history']} 只 · 连涨连跌观察 {len(selected)} 只 · 正式过滤未完成"
        freshness += '<div class="freshness" style="color:#ffcb24">最近10日预览 · 完整历史正在补齐；20/60日指标与正式入选结果尚未就绪</div>'
    footer=f'<footer><span>统计范围：{scope} · 日线截止 {day} · {e(hist_source)} · 不复权</span><span>缺失字段显示 — · 无演示数据</span></footer>'
    return '<div class="quant-app">'+freshness+header+body+footer+'</div>'
