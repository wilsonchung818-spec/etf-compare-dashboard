export default function(component) {
  const {parentElement, data} = component;
  const root = parentElement.querySelector('.trend-root');
  const plot = root.querySelector('.trend-plot');
  const svg = root.querySelector('svg.trend-svg');
  const details = root.querySelector('.trend-details');
  const button = root.querySelector('.trend-fullscreen');
  root.data = data;
  const ns = 'http://www.w3.org/2000/svg';
  function node(tag, attrs, text) {
    const n = document.createElementNS(ns, tag);
    for (const [k,v] of Object.entries(attrs)) n.setAttribute(k,v);
    if (text !== undefined) n.textContent = text;
    return n;
  }
  function render() {
    const d = root.data, dates = d.dates, series = d.series;
    const w = Math.max(240, plot.clientWidth), h = Math.max(180, plot.clientHeight);
    const l=53, r=w-12, t=12, b=h-28;
    const vals = series.flatMap(s=>s.values.filter(Number.isFinite));
    svg.replaceChildren();
    svg.setAttribute('viewBox',`0 0 ${w} ${h}`);
    if (!vals.length || !dates.length) {
      svg.append(node('text',{x:12,y:30,fill:'#8796aa'},'暂无走势数据'));
      details.replaceChildren(); return;
    }
    let lo=Math.min(...vals), hi=Math.max(...vals);
    const raw=(hi-lo || 2)/5, mag=10**Math.floor(Math.log10(raw));
    const step=[1,2,2.5,5,10].map(n=>n*mag).find(n=>n>=raw) || mag*10;
    lo=Math.floor(lo/step)*step; hi=Math.ceil(hi/step)*step;
    if (lo===hi) hi=lo+step;
    const x=i=>l+(r-l)*i/Math.max(1,dates.length-1);
    const y=v=>b-(b-t)*(v-lo)/(hi-lo);
    for(let v=lo, n=0; v<=hi+step/100 && n<15; v+=step,n++){
      svg.append(node('line',{x1:l,x2:r,y1:y(v),y2:y(v),stroke:'#dfe5ed','stroke-dasharray':'4 4'}));
      svg.append(node('text',{x:l-7,y:y(v)+3,'text-anchor':'end',fill:'#78879b','font-size':10},v.toFixed(2)+'%'));
    }
    const ticks=Math.min(dates.length,w<500?4:8);
    const indices=new Set(Array.from({length:ticks},(_,j)=>Math.round(j*(dates.length-1)/Math.max(1,ticks-1))));
    for(const i of indices) svg.append(node('text',{x:x(i),y:h-7,'text-anchor':i===0?'start':i===dates.length-1?'end':'middle',fill:'#78879b','font-size':10},dates[i].slice(5)));
    for(const s of series) {
      let path='', drawing=false;
      s.values.forEach((v,i)=>{
        if(!Number.isFinite(v)){drawing=false;return;}
        path+=(drawing?' L':' M')+x(i)+' '+y(v); drawing=true;
      });
      svg.append(node('path',{d:path,fill:'none',stroke:s.color,'stroke-width':2.3,'stroke-linejoin':'round','stroke-linecap':'round'}));
    }
    const cross=node('g',{'pointer-events':'none',visibility:'hidden'});
    const vertical=node('line',{y1:t,y2:b,stroke:'#8292a8','stroke-dasharray':'4 4','stroke-width':1});
    const horizontal=node('line',{x1:l,x2:r,stroke:'#8292a8','stroke-dasharray':'4 4','stroke-width':1});
    cross.append(vertical,horizontal); svg.append(cross);
    function show(index) {
      index=Math.max(0,Math.min(dates.length-1,index));
      root.index=index;
      details.replaceChildren();
      const date=document.createElement('div'); date.className='trend-date'; date.textContent=dates[index];
      const grid=document.createElement('div'); grid.className='trend-grid';
      for(const s of series){
        const row=document.createElement('div'); row.className='trend-row';
        const dot=document.createElement('i'); dot.style.background=s.color;
        const name=document.createElement('span'); name.textContent=s.name;
        const value=document.createElement('strong'), v=s.values[index];
        value.textContent=Number.isFinite(v)?(v>=0?'+':'')+v.toFixed(2)+'%':'—';
        row.append(dot,name,value); grid.append(row);
      }
      details.append(date,grid);
    }
    const selected=dates.indexOf(root.selectedDate);
    let latest=dates.length-1;
    while(latest>0 && !series.some(s=>Number.isFinite(s.values[latest]))) latest--;
    show(selected>=0?selected:latest);
    root.moveChart=(e)=>{
      const rect=svg.getBoundingClientRect();
      const px=(e.clientX-rect.left)*w/rect.width;
      const py=(e.clientY-rect.top)*h/rect.height;
      if(px<l || px>r || py<t || py>b) return;
      const i=Math.round((px-l)/(r-l)*(dates.length-1));
      root.selectedDate=dates[i]; show(i);
      vertical.setAttribute('x1',x(i)); vertical.setAttribute('x2',x(i));
      horizontal.setAttribute('y1',py); horizontal.setAttribute('y2',py);
      cross.setAttribute('visibility','visible');
      root.crossVisible=true; root.crossY=(py-t)/(b-t);
    };
    root.restoreCross=()=>{
      if(root.crossVisible && selected>=0) {
        vertical.setAttribute('x1',x(selected)); vertical.setAttribute('x2',x(selected));
        const py=t+root.crossY*(b-t);
        horizontal.setAttribute('y1',py); horizontal.setAttribute('y2',py);
        cross.setAttribute('visibility','visible');
      }
    };
    root.restoreCross();
  }
  if(!root.initialized) {
    root.initialized=true;
    svg.addEventListener('pointermove',e=>root.moveChart?.(e));
    svg.addEventListener('pointerdown',e=>root.moveChart?.(e));
    svg.addEventListener('pointerleave',()=>{root.crossVisible=false; svg.querySelector('g')?.setAttribute('visibility','hidden');});
    button.onclick=async()=>{
      try {
        if(root.classList.contains('trend-expanded')) root.classList.remove('trend-expanded');
        else if(document.fullscreenElement===root) await document.exitFullscreen();
        else if(root.requestFullscreen) await root.requestFullscreen();
        else if(root.webkitRequestFullscreen) root.webkitRequestFullscreen();
        else root.classList.toggle('trend-expanded');
      } catch(e) { root.classList.toggle('trend-expanded'); }
    };
    document.addEventListener('fullscreenchange',()=>{button.setAttribute('aria-label',document.fullscreenElement===root?'退出全屏':'全屏'); render();});
    root.observer=new ResizeObserver(()=>render()); root.observer.observe(plot);
  }
  if(root.identity!==data.identity) {
    root.identity=data.identity; root.selectedDate=null; root.crossVisible=false;
  }
  render();
}
