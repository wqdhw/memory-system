// 用与文件名无关的点位排列，优先让关联记忆相邻。图谱只显示已解析的真实链接。
function arrange(n, edges, w, height){
  const narrow=w<480;
  const rows=Math.min(n,Math.max(1,Math.round(Math.sqrt(n*height/w*1.55))));
  const cols=Math.ceil(n/rows);
  const width=Math.max(w,cols*(narrow?96:137));
  const h=Math.max(height-(narrow?36:0),rows*92);
  const pts=[];
  const extra=n%rows;
  for(let r=0;r<rows;r++){
    const count=Math.floor(n/rows)+(extra&&(r*2+1)%(rows*2)<extra*2?1:0);
    for(let c=0;c<count;c++){
      const pad=width/count;
      const shift=Math.sin(c*5+r*2.6)*.065;
      pts.push({x:(c+.5+shift)*pad,y:(r+.48+.112*Math.cos(c*3.6+r*1.13))*h/rows-7});
    }
  }
  const distances=([i,j])=>((pts[i].x-pts[j].x)/width)**2+((pts[i].y-pts[j].y)/h*.72)**2;
  if(n<=65){
    const cost=()=>edges.reduce((v,e)=>v+distances(e),0);
    let current=cost();
    for(let step=0;step<8;step++){
      let changed=false;
      for(let i=0;i<n;i++)for(let j=i+1;j<n;j++){
        [pts[i],pts[j]]=[pts[j],pts[i]];
        const next=cost();
        if(next<current-.0001){current=next;changed=true}
        else [pts[i],pts[j]]=[pts[j],pts[i]];
      }
      if(!changed)break;
    }
  }
  return {pts,width,h,cols};
}
export function mountGraph(el,memories,{icon,type,h,btn,openNote}){
  const ids=new Map(memories.map((m,i)=>[m.file,i]));
  const edges=[], adjacent=memories.map(()=>new Set());
  memories.forEach((m,i)=>m.targets.forEach(file=>{
    const j=ids.get(file);
    if(j==null||i===j||adjacent[i].has(j))return;
    edges.push([i,j]);adjacent[i].add(j);adjacent[j].add(i);
  }));
  const ctx=document.createElement('canvas').getContext('2d');
  let scale=1,x=0,y=0,drag,world,base=1;
  function fit(){scale=1;x=y=0;transform()}
  function transform(){
    world.setAttribute('transform',`translate(${el.clientWidth/2+x} ${el.clientHeight/2+y}) scale(${base*scale})`);
  }
  function zoom(factor,dx=0,dy=0){
    const next=Math.min(6/base,Math.max(.5,scale*factor));
    x=dx-(dx-x)*next/scale;y=dy-(dy-y)*next/scale;scale=next;transform();
  }
  function draw(){
    const w=el.clientWidth,height=el.clientHeight;
    if(!w||!height)return;
    const a=arrange(memories.length,edges,w,height),pts=a.pts;
    const mobile=w<480;
    base=Math.min(1,w/a.width,(height-(mobile?36:0))/a.h);
    ctx.font=`500 ${mobile?11:12}px "Segoe UI","Microsoft YaHei",sans-serif`;
    const lines=edges.map(([i,j])=>{
      const p=pts[i],q=pts[j];
      return `<path class="edge" d="M ${p.x} ${p.y} Q ${(p.x+q.x)/2+(p.y-q.y)*.06} ${(p.y+q.y)/2+(q.x-p.x)*.06} ${q.x} ${q.y}"/>`;
    }).join('');
    const circles=memories.map((m,i)=>{
      const {x,y}=pts[i],k=type(m);
      const radius=(mobile?11:13)+Math.min(mobile?5:9,adjacent[i].size*2);
      const limit=Math.min(a.width/a.cols*.85,2*Math.min(x,a.width-x)-8);
      let name=m.title.split(/[:：]/)[0].replace(/\s*[（(].*$/,'').trim()||m.name;
      if(ctx.measureText(name).width>limit){
        while(name.length&&ctx.measureText(name+'…').width>limit)name=name.slice(0,-1);
        name+='…';
      }
      const size=Math.round(radius*1.03);
      const svg=icon(k,size).replace('<svg ',`<svg x="${-size/2}" y="${-size/2}" `);
      return `<g transform="translate(${x} ${y})" class="node ${k}" role="button" aria-label="${h(m.title)}" tabindex="0" data-i="${i}">
        <title>${h(m.title)} · ${adjacent[i].size} 条关联</title>
        <circle r="${radius+6}" fill="currentColor" opacity=".11"/>
        ${m.status==='volatile'?`<circle r="${radius+5}" stroke="currentColor" stroke-width="1.5" stroke-dasharray="4 3" fill="none"/>`:''}
        <circle class="bubble" r="${radius}"/>${svg}
        <text y="${radius+20}" text-anchor="middle">${h(name)}</text></g>`;
    }).join('');
    el.innerHTML=`<svg width="100%" height="100%" aria-label="记忆关联图"><g class="world"><g transform="translate(${-a.width/2} ${-a.h/2-(mobile?16:0)})">${lines}${circles}</g></g></svg>
      <div class="graph-tools">${btn('in','plus','放大')}${btn('out','minus','缩小')}${btn('fit','maximize','适应画布')}</div>`;
    world=el.querySelector('.world');
    const nodes=el.querySelectorAll('.node'),links=el.querySelectorAll('.edge');
    nodes.forEach((node,i)=>{
      node.onpointerenter=()=>{
        nodes.forEach((n,j)=>n.classList.toggle('lit',i===j||adjacent[i].has(j)));
        links.forEach((l,j)=>l.classList.toggle('lit',edges[j].includes(i)));
      };
      node.onpointerleave=()=>el.querySelectorAll('.lit').forEach(n=>n.classList.remove('lit'));
      node.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();openNote(memories[i].file)}};
    });
    fit();
  }
  el.onpointerdown=e=>{
    if(e.target.closest('button')||e.button!==0)return;
    drag={mx:e.clientX,my:e.clientY,x,y,node:e.target.closest('.node')};
    el.setPointerCapture(e.pointerId);
  };
  el.onpointermove=e=>{
    if(!drag)return;
    x=drag.x+e.clientX-drag.mx;y=drag.y+e.clientY-drag.my;transform();
  };
  el.onpointerup=e=>{
    if(drag?.node&&Math.hypot(e.clientX-drag.mx,e.clientY-drag.my)<5)openNote(memories[Number(drag.node.dataset.i)].file);
    drag=null;
  };
  el.onpointercancel=()=>{drag=null};
  el.onclick=e=>{
    const act=e.target.closest('button')?.dataset.do;
    if(act==='in')zoom(1.24);else if(act==='out')zoom(.81);else if(act==='fit')fit();
  };
  el.onwheel=e=>{
    if(!e.ctrlKey&&!el.closest('.expanded'))return;
    e.preventDefault();
    const rect=el.getBoundingClientRect();
    zoom(e.deltaY<0?1.1:1/1.1,e.clientX-rect.x-rect.width/2,e.clientY-rect.y-rect.height/2);
  };
  const observer=new ResizeObserver(draw);observer.observe(el);
  return ()=>observer.disconnect();
}
