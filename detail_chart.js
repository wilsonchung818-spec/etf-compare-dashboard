export default function(component) {
  const root=component.parentElement.querySelector('.quote-chart');
  const plot=root.querySelector('.quote-plot'), svg=root.querySelector('.quote-svg');
  const stats=root.querySelector('.quote-stats'), stamp=root.querySelector('.quote-stamp');
  const button=root.querySelector('.quote-expand');
  root.data=component.data;
  const ns='http://www.w3.org/2000/svg';
  function el(tag,attrs={},text) {
    const n=document.createElementNS(ns,tag);
    for(const [k,v] of Object.entries(attrs)) n.setAttribute(k,v);
    if(text!==undefined) n.textContent=text;
    return n;
  }
  const finite=Number.isFinite;
  const red='#d95565',green='#079c89',muted='#7f8da0';
  const format=n=>finite(n)?n.toFixed(2):'—';
  function volume(n) {
    if(!finite(n)) return '—';
    if(n>=1e8) return (n/1e8).toFixed(2)+'亿';
    if(n>=1e4) return (n/1e4).toFixed(2)+'万';
    return n.toLocaleString('zh-CN',{maximumFractionDigits:0});
  }
  function draw() {
    const d=root.data,rows=d.rows||[];
    const width=Math.max(270,plot.clientWidth),height=plot.clientHeight;
    svg.replaceChildren(); svg.setAttribute('viewBox',`0 0 ${width} ${height}`);
    if(!rows.length) return;
    const small=width<550, l=small?7:10,r=width-(small?7:10);
    const top=23,bottom=height*.61,volTop=height*.71,volBottom=height-22;
    const price=rows.map(r=>r.price).filter(finite);
    const values=price.concat(rows.map(r=>r.average).filter(finite));
    const base=finite(d.base)&&d.base>0?d.base:price[0];
    const radius=Math.max(...values.map(v=>Math.abs(v-base)),base*.002,.01)*1.08;
    const minimum=Math.min(...values),maximum=Math.max(...values);
    const padding=Math.max((maximum-minimum)*.08,maximum*.002,.01);
    const low=d.period==='分时'?base-radius:Math.max(.001,minimum-padding);
    const high=d.period==='分时'?base+radius:maximum+padding;
    const y=v=>bottom-(v-low)/(high-low)*(bottom-top);
    function tradingMinute(t) {
      const hhmm=t.slice(11,16),m=Number(hhmm.slice(0,2))*60+Number(hhmm.slice(3,5));
      return m<=690?Math.max(0,m-570):121+Math.max(0,m-780);
    }
    const xs=rows.map((row,i)=>d.period==='分时'?tradingMinute(row.time)/241:i/Math.max(1,rows.length-1));
    const x=i=>l+xs[i]*(r-l);
    const g=el('g');svg.append(g);
    function line(x1,y1,x2,y2,color,dash='') {
      g.append(el('line',{x1,y1,x2,y2,stroke:color,'stroke-width':1,...(dash?{'stroke-dasharray':dash}:{})}));
    }
    const font=small?11:12;
    for(let j=0;j<=4;j++) {
      const yy=top+(bottom-top)*j/4;
      line(l,yy,r,yy,j===2&&d.period==='分时'?'#b4bfcd':'#eef1f6',j===2&&d.period==='分时'?'6 5':'');
      if(j%2===0) {
        const value=high-(high-low)*j/4,pct=(value/base-1)*100;
        const color=Math.abs(pct)<.001?'#697b91':pct>0?red:green;
        g.append(el('text',{x:l+2,y:yy+(j===0?14:j===4?-5:-5),fill:color,'font-size':font,'font-weight':j===2?400:550},format(value)));
        g.append(el('text',{x:r-2,y:yy+(j===0?14:j===4?-5:-5),fill:color,'font-size':font,'text-anchor':'end'},(pct>0?'+':'')+pct.toFixed(2)+'%'));
      }
    }
    for(let j=0;j<=4;j++) {
      const xx=l+(r-l)*j/4;
      line(xx,top,xx,bottom,'#eef1f6');
      line(xx,volTop,xx,volBottom,'#eef1f6');
    }
    let ticks;
    if(d.period==='分时') ticks=[[l,'09:30'],[l+(r-l)/2,'11:30 / 13:00'],[r,'15:00']];
    else {
      const count=small?3:5;
      ticks=Array.from({length:count},(_,j)=>{
        const i=Math.round(j*(rows.length-1)/(count-1));
        const t=rows[i].time;
        return [x(i),d.period==='五日'?t.slice(5,10):['三年','五年','十年'].includes(d.period)?t.slice(0,10):t.slice(5,10)];
      });
    }
    ticks.forEach(([xx,t],i)=>g.append(el('text',{x:xx,y:bottom+19,fill:muted,'font-size':font-1,
      'text-anchor':i===0?'start':i===ticks.length-1?'end':'middle'},t)));
    const pathFor=(field)=>{
      let path='',open=false,day='';
      rows.forEach((row,i)=>{
        const value=row[field];
        if(!finite(value)){open=false;return;}
        if(field==='average'&&day&&day!==row.time.slice(0,10)) open=false;
        path+=(open?'L':'M')+x(i).toFixed(2)+','+y(value).toFixed(2);
        open=true;day=row.time.slice(0,10);
      });return path;
    };
    const pricePath=pathFor('price');
    if(rows.every(row=>finite(row.price))) {
      g.append(el('path',{d:pricePath+`L${x(rows.length-1)},${bottom}L${x(0)},${bottom}Z`,fill:'#2878e807',stroke:'none'}));
    }
    g.append(el('path',{d:pricePath,fill:'none',stroke:'#38669c','stroke-width':small?1.45:1.6,'stroke-linejoin':'round'}));
    g.append(el('path',{d:pathFor('average'),fill:'none',stroke:'#e3a22f','stroke-width':small?1.3:1.5,'stroke-linejoin':'round'}));
    const lastPrice=rows[rows.length-1].price;
    if(finite(lastPrice)) line(l,y(lastPrice),r,y(lastPrice),'#99a6b8','4 5');
    const vols=rows.map(row=>row.volume).filter(finite),maxVol=vols.length?Math.max(...vols):0;
    const vY=v=>volBottom-(v/(maxVol||1))*(volBottom-volTop);
    [0,.5,1].forEach(k=>{
      const yy=volBottom-(volBottom-volTop)*k;
      line(l,yy,r,yy,'#eef1f6');
      if(k)g.append(el('text',{x:r-2,y:yy+12,fill:muted,'font-size':font-1,'text-anchor':'end'},vols.length?volume(maxVol*k):'—'));
    });
    const bw=Math.max(.6,Math.min(4,(r-l)/(d.period==='分时'?242:rows.length)*.65));
    rows.forEach((row,i)=>{
      if(!finite(row.volume))return;
      const previous=i?rows[i-1].price:base;
      const color=row.price>previous?red:row.price<previous?green:'#a8b3c2';
      g.append(el('rect',{x:x(i)-bw/2,y:vY(row.volume),width:bw,height:Math.max(.2,volBottom-vY(row.volume)),fill:color}));
    });
    const volTitle=el('text',{x:l+2,y:volTop-10,fill:'#50627b','font-size':font});g.append(volTitle);
    const cross=el('g',{visibility:'hidden'}),vertical=el('line',{stroke:'#8b98a9','stroke-width':.8,'stroke-dasharray':'4 4'}),horizontal=el('line',{stroke:'#8b98a9','stroke-width':.8,'stroke-dasharray':'4 4'});
    cross.append(vertical,horizontal);svg.append(cross);
    const box=el('rect',{width:58,height:19,rx:3,fill:'#526b88'}),priceLabel=el('text',{'font-size':10,fill:'#fff','text-anchor':'middle'});
    cross.append(box,priceLabel);
    function show(index) {
      const row=rows[index],pct=(row.price/base-1)*100;
      stats.replaceChildren();
      [['价',format(row.price)],['幅',(pct>0?'+':'')+pct.toFixed(2)+'%'],['均',format(row.average)],['量',volume(row.volume)]].forEach(([label,value])=>{
        const span=document.createElement('span');span.append(document.createTextNode(label+' '));
        const strong=document.createElement('strong');strong.textContent=value;
        strong.style.color=label==='均'?'#ce921e':label==='量'?'#50627b':pct>0?red:pct<0?green:'#50627b';
        span.append(strong);stats.append(span);
      });
      stamp.textContent=row.time+' · '+(d.period==='分时'?'相对昨收':'相对区间基准');
      volTitle.textContent='成交量（手）  '+volume(row.volume);
    }
    let selected=root.selectedTime?rows.findIndex(row=>row.time===root.selectedTime):-1;
    if(selected<0)selected=rows.length-1;
    show(selected);
    function setCross(index,py) {
      vertical.setAttribute('x1',x(index));vertical.setAttribute('x2',x(index));vertical.setAttribute('y1',top);vertical.setAttribute('y2',volBottom);
      py=Math.max(top,Math.min(bottom,py));
      horizontal.setAttribute('x1',l);horizontal.setAttribute('x2',r);horizontal.setAttribute('y1',py);horizontal.setAttribute('y2',py);
      box.setAttribute('x',l);box.setAttribute('y',py-10);priceLabel.setAttribute('x',l+29);priceLabel.setAttribute('y',py+3);
      priceLabel.textContent=format(high-(py-top)/(bottom-top)*(high-low));cross.setAttribute('visibility','visible');
    }
    root.move=(event)=>{
      const rect=svg.getBoundingClientRect(),px=(event.clientX-rect.left)*width/rect.width;
      const py=(event.clientY-rect.top)*height/rect.height;
      if(px<l||px>r||py<top||py>volBottom)return;
      let index=0,distance=Infinity;
      xs.forEach((_,i)=>{const diff=Math.abs(x(i)-px);if(diff<distance){distance=diff;index=i;}});
      root.selectedTime=rows[index].time;root.crossVisible=true;
      root.crossRatio=(Math.min(bottom,py)-top)/(bottom-top);show(index);setCross(index,py);
    };
    root.leave=()=>{root.crossVisible=false;root.selectedTime=null;cross.setAttribute('visibility','hidden');show(rows.length-1);};
    if(root.crossVisible&&selected>=0)setCross(selected,top+root.crossRatio*(bottom-top));
  }
  if(!root.initialized) {
    root.initialized=true;
    svg.addEventListener('pointermove',event=>root.move?.(event));
    svg.addEventListener('pointerdown',event=>root.move?.(event));
    svg.addEventListener('pointerleave',()=>root.leave?.());
    button.onclick=async()=>{
      try {
        if(root.classList.contains('expanded'))root.classList.remove('expanded');
        else if(document.fullscreenElement===root)await document.exitFullscreen();
        else if(root.requestFullscreen)await root.requestFullscreen();
        else root.classList.toggle('expanded');
      } catch(_){root.classList.toggle('expanded');}
      draw();
    };
    root.observer=new ResizeObserver(draw);root.observer.observe(plot);
    document.addEventListener('fullscreenchange',draw);
  }
  if(root.identity!==component.data.identity){root.identity=component.data.identity;root.selectedTime=null;root.crossVisible=false;}
  draw();
}
