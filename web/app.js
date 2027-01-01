import {makeDaily} from './daily.js';
import {makeProjects} from './projects.js';
import {makeSessions} from './sessions.js';
import {makeLifecycle} from './lifecycle.js';
import {makeObserver} from './observe.js';
import { mountGraph } from './graph.js';

const paths = {
  calendar:'M5 5h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2zM8 3v4M16 3v4M3 10h18M8 15l3 3 5-5',
  sessions:'M3 4h18v13H9l-6 4zM7 9h10M7 13h6',
  observe:'M3 18V7M8 18v-6M13 18V4M18 18V9M3 21h18',
  home:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  library:'M4 4v16M8 4v16M12 4v16M16 4l5 16',
  inbox:'M3 14l4-10h10l4 10v6H3zM3 14h5l2 3h4l2-3h5',
  reports:'M14 2H5v20h14V7zM14 2v6h5M9 12h6M9 16h6',
  search:'M18 10a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0ZM16 16l5 5',
  moon:'M20.8 14A9 9 0 0 1 10 3.2 9 9 0 1 0 20.8 14Z',
  sun:'M17 12a5 5 0 1 1-10 0 5 5 0 0 1 10 0ZM12 2v2M2 12h2M20 12h2M12 20v2M5 5l1.5 1.5M17.5 17.5L19 19M5 19l1.5-1.5M17.5 6.5L19 5',
  refresh:'M20 10a8 8 0 0 0-14-4L3 9m0-5v5h5m-4 5a8 8 0 0 0 14 4l3-3m0 5v-5h-5',
  plus:'M5 12h14M12 5v14',minus:'M5 12h14',close:'M6 6l12 12M6 18L18 6',
  db:'M20 6a8 3.5 0 1 1-16 0 8 3.5 0 1 1 16 0ZM4 6v12a8 3.5 0 0 0 16 0V6M4 12a8 3.5 0 0 0 16 0',
  clock:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM12 7v5l3 2',
  layers:'M2 7l10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5',
  check:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM8 12l3 3 5-6',
  health:'M2 12h5l3-9 4 18 3-9h5',
  arrow:'M4 12h16m-6-6 6 6-6 6',right:'M9 6l6 6-6 6',
  maximize:'M4 9V4h5m6 0h5v5M4 15v5h5m6 0h5v-5',
  graph:'M10 5a2.5 2.5 0 1 0 5 0 2.5 2.5 0 1 0-5 0ZM3 18a2.5 2.5 0 1 0 5 0 2.5 2.5 0 1 0-5 0Zm13 0a2.5 2.5 0 1 0 5 0 2.5 2.5 0 1 0-5 0ZM11 7l-5 8m8-8 4 8M8 18h8',
  list:'M3 6h1m4 0h13M3 12h1m4 0h13M3 18h1m4 0h13',
  project:'M3 5h7l2 3h9v12H3z',environment:'M3 4h18v13H3zM12 17v4m-4 0h8',
  reference:'M12 6c-3-2-6-2-10-1v14c4-1 7-1 10 1 3-2 6-2 10-1V5c-4-1-7-1-10 1v14',
  user:'M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM4.5 20a7.5 5.5 0 0 1 15 0',
  copy:'M8 8h12v13H8zM4 16H3V3h12v1',
  wand:'M5 3v6M2 6h6m10 10v6m-3-3h6M4 20l-1-2L17 4l3 3L6 21zM13 8l3 3',
  edit:'M15 5l4 4M4 20l4-1L21 6l-3-3L5 16z',
};
const icon=(key,size=18)=>`<svg class="ic" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[key]||paths.reports}"/></svg>`;
const $=sel=>document.querySelector(sel);
const h=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c]);
const pages={home:'总览',sessions:'会话接续',library:'记忆库',inbox:'收件箱',observe:'观测中心',reports:'运行报告'};
const types={environment:'环境',user:'用户',project:'项目',reference:'参考',other:'其他'};
const type=m=>Object.hasOwn(types,m.type)?m.type:'other';
const states={active:'长期',volatile:'快照',archived:'归档'};
const statuses={pending:'待审批',awaiting_draft:'待起草',applied:'已批准',rejected:'已驳回','noop-reviewed':'无需合并'};
const kinds={new:'新增',archive:'归档',update:'更新',merge:'合并'};
const pct=n=>n==null?'—':n+'%';
const btn=(act,name,label)=>`<button class="iconbtn" data-do="${act}" title="${label}" aria-label="${label}">${icon(name)}</button>`;
const pill=(label,color='')=>`<span class="pill ${color}">${h(label)}</span>`;
const empty=msg=>`<div class="empty">${h(msg)}</div>`;
const modal=$('#modal');
const view=$('#view');
let s, graphMode='graph', filter='all', status='all', order='time', inboxFilter='pending', graphCleanup;
let busy=false, running=false, toastTimer, searchSeq=0, detailSeq=0, currentPlan, currentNote;
function page(){if(['#today','#projects','#incidents'].includes(location.hash))return 'sessions';return Object.hasOwn(pages,location.hash.slice(1))?location.hash.slice(1):'home'}
function notify(text){
  clearTimeout(toastTimer); (modal.open?modal:document.body).appendChild($('#toast')); $('#toast').textContent=text; $('#toast').hidden=false;
  toastTimer=setTimeout(()=>$('#toast').hidden=true,4200);
}
function theme(dark){
  document.documentElement.dataset.theme=dark?'dark':'light';
  $('#theme').innerHTML=icon(dark?'sun':'moon',19);
  $('#theme').title=dark?'浅色模式':'深色模式';
  $('#theme').setAttribute('aria-label',$('#theme').title);
}
theme(localStorage.getItem('memory-theme')==='dark');
$('#theme').onclick=()=>{theme(document.documentElement.dataset.theme!=='dark');localStorage.setItem('memory-theme',document.documentElement.dataset.theme)};
$('#openSearch').innerHTML=icon('search',17)+'<span>搜索记忆</span><kbd>Ctrl K</kbd>';
$('#capture').innerHTML=icon('plus')+'记录记忆';
$('#refresh').innerHTML=icon('refresh',17);

async function api(path,data){
  const res=await fetch('/api/'+path,data?{method:'POST',headers:{'Content-Type':'application/json','X-Memory-Token':s.token},body:JSON.stringify(data)}:{});
  const json=await res.json();
  if(!res.ok) throw Error(json.error||'操作未完成');
  return json;
}
async function refresh(){
  if(busy)return;
  busy=true;$('#refresh').classList.add('spin');
  try{
    s=await api('stats');
    $('#notice').hidden=!s.skipped.length;
    $('#notice').textContent='无法解析的记忆文件有 '+s.skipped.join('、');
    render();
  }catch(e){
    $('#notice').hidden=false;$('#notice').textContent='刷新失败，'+e.message+'。请检查本地服务后重试。';
    if(!s)view.innerHTML='';
  }finally{busy=false;$('#refresh').classList.remove('spin')}
}
$('#refresh').onclick=refresh;

function render(){
  if(!s)return;
  graphCleanup?.();graphCleanup=null;
  const p=page();
  $('#nav').innerHTML=Object.entries(pages).map(([k,v])=>`<a href="#${k}" ${p===k?'aria-current="page"':''}>${icon(k,17)}${v}${k==='inbox'&&s.inbox.pending_n?`<b>${s.inbox.pending_n}</b>`:''}</a>`).join('');
  $('#title').textContent=location.hash==='#today'?'今日接续':p==='home'?'记忆总览':pages[p];
  $('#updated').textContent=`更新于 ${s.now.slice(11)}`;
  if(p==='home')home();
  else if(p==='sessions'){
    if(location.hash==='#today')return daily.load(s);
    if(location.hash==='#incidents')return projects.incidents.load();
    return location.hash==='#projects'?projects.load():sessions.load();
  }
  else if(p==='library')library();
  else if(p==='inbox')inbox();
  else if(p==='observe')observer.load();
  else reports();
}
window.addEventListener('hashchange',()=>{modal.close();render();window.scrollTo(0,0)});
function metric(label,value,subtitle,key,color,action){
  return `<button class="metric box ${color}" data-do="${action}"><span class="metric-name">${label}</span>
    <strong>${value}</strong><small>${subtitle}</small><span class="tile">${icon(key,23)}</span></button>`;
}
const more=(target,text='查看全部')=>`<a class="more" href="#${target}">${text}${icon('arrow',15)}</a>`;
const projects=makeProjects({api,view,modal,h,icon,pill,show,notify,refresh,openNote,proposal,
  openFailures:()=>sessions.openFailures()});
const sessions=makeSessions({api,h,pill,icon,notify,view,capture,projects,modal,show});
const daily=makeDaily({api,view,h,pill,icon,show,notify,projects,sessions});
const life=makeLifecycle({api,h,pill,icon,show,notify,refresh,proposal,current:()=>s});
function home(){
  const f=s.freshness, ib=s.inbox, db=s.db;
  const categories=Object.keys(types).filter(k=>s.memories.some(m=>type(m)===k));
  const edges=new Set(s.memories.flatMap(m=>m.targets.map(t=>JSON.stringify([t,m.file].sort()))));
  view.innerHTML=`${daily.banner(s)}<section class="metrics">
    ${metric('记忆总数',s.total,`长期 ${s.statuses.active}　快照 ${f.volatile}　归档 ${s.statuses.archived}`,'layers','teal','allnotes')}
    ${metric('快照新鲜度',pct(f.ratio),f.volatile?`${f.due} 条需复核　${f.soon} 条即将到期`:'暂无快照','clock',f.due?'orange':'blue','snapshots')}
    ${metric('索引同步',db.error?'—':`${db.ready} / ${db.total}`,db.error|| (db.issues.length?`${db.issues.length} 项待同步 · 点击检查`:`全文 ${db.fts} 块　向量 ${db.vectors} 块`),'db',db.error||db.issues.length?'orange':'purple','index')}
    ${metric('提议接受率',pct(ib.accept_rate),`已批准 ${ib.applied}　已驳回 ${ib.rejected}`,'check','orange','history')}
  </section>
  <div class="layout">
    <section class="box graphbox">
      <div class="section-head"><h2>记忆图谱</h2><span class="meta">${s.total} 个节点 · ${edges.size} 条关联</span>
        <div class="switch"><button data-do="graph" aria-label="图谱" title="图谱" aria-pressed="${graphMode==='graph'}">${icon('graph',17)}</button><button data-do="list" aria-label="列表" title="列表" aria-pressed="${graphMode==='list'}">${icon('list',17)}</button></div>
        ${btn('expand','maximize','展开视图')}
      </div>
      ${graphMode==='graph'?`<div id="canvas"></div><div class="legend">${categories.map(k=>`<button data-filter="${k}" class="${k}"><i></i>${types[k]}</button>`).join('')}<span><i></i>快照</span></div>`:
      `<div class="graph-list">${noteList(s.memories)}</div>`}
    </section>
    <aside>
      <section class="box queue">
        <div class="section-head"><h2>待审批</h2>${pill(ib.pending_n,'orange')}${more('inbox')}</div>
        ${ib.pending.slice(0,3).map(p=>proposalRow(p,true)).join('')||empty('没有待审批的提议')}
      </section>
      <section class="box system">
        <div class="section-head"><h2>系统运行</h2>${more('reports','运行报告')}</div>
        ${runRow('curator')}${runRow('harvest')}
        <button class="test" data-do="health">${icon('health')}${running?'正在体检…':s.health?'查看检索体检结果':'检索体检'}${icon('right',15)}</button>
      </section>
    </aside>
  </div>
  <section class="box recent"><div class="section-head"><h2>最近更新</h2>${more('library','进入记忆库')}</div>${noteList(s.memories.slice(0,5))}</section>`;
  if(graphMode==='graph'){
    if(s.total)graphCleanup=mountGraph($('#canvas'),s.memories,{icon,type,h,btn,openNote});
    else $('#canvas').innerHTML=empty('记录第一条记忆后，图谱将在这里显示');
  }
}
function runRow(k){
  const r=s.runs[k], report=s.reports[k], last=r?r.at.slice(5,16):report?report.file.slice(0,10):'未记录运行';
  const text=r?r.exit==='0'?'成功':'失败':report?'有报告':'未运行';
  return `<div class="run">${icon(k==='curator'?'layers':'wand',17)}<span>${k==='curator'?'记忆整理':'会话提取'}</span>
  <small title="${h(r?.at||report?.file)}">${h(last)}</small>${pill(text,r?r.exit==='0'?'teal':'red':'gray')}</div>`;
}
function proposalRow(p,compact=false){
  return `<button class="row proposal" data-proposal="${h(p.id)}">
  <span class="kind ${p.kind==='new'?'teal':'purple'}">${icon(p.kind==='new'?'plus':'edit',17)}</span>
  <span class="row-body"><b>${h(p.title)}</b><small>${h(p.reason||p.id)}</small></span>
  ${compact?'':`<small>${h(p.at.slice(0,10))}</small>${pill(statuses[p.status]||p.status,p.status==='pending'?'orange':'gray')}`}${icon('right',16)}</button>`;
}
function noteList(notes, snippets){
  return notes.map(m=>`<button class="row note" data-note="${h(m.file)}">
    <span class="kind ${type(m)}">${icon(type(m))}</span>
    <span class="row-body"><b>${m.rating==='review'?'<span class="rating-tag caution">待复核</span>':m.rating==='preferred'?'<span class="rating-tag">优先</span>':''}${h(m.title)}</b><small>${h(snippets?.get(m.file)||m.description||m.file)}</small></span>
    ${pill(types[type(m)],type(m))}${life.label(m,pill(states[m.status]||m.status,'gray'))}
    <small>${h(m.updated.slice(0,10))}</small>${icon('right',16)}</button>`).join('')||empty('没有匹配的记忆');
}
function library(){
  const visible=s.memories.filter(m=>status==='all'||life.match(m,status));
  const tabs={all:'全部',...Object.fromEntries(Object.entries(types).filter(([k])=>s.memories.some(m=>type(m)===k)))};
  view.innerHTML=`${life.overview(s,status)}<section class="box collection">${life.summary(s.ratings,status)}<div class="filters">
    ${Object.entries(tabs).map(([k,v])=>`<button data-filter="${k}" aria-pressed="${filter===k}">${v} ${visible.filter(m=>k==='all'||type(m)===k).length}</button>`).join('')}
    <select id="status" aria-label="状态">${Object.entries({all:'全部状态',...states,...life.filters}).map(([k,v])=>`<option value="${k}" ${status===k?'selected':''}>${v}</option>`).join('')}</select>
    <select id="order" aria-label="排序"><option value="time">${['due','soon','volatile'].includes(status)?'优先复核':'最近修改'}</option><option value="title" ${order==='title'?'selected':''}>按名称</option></select>
    </div><div id="notes"></div></section>`;
  const rows=visible.filter(m=>filter==='all'||type(m)===filter);
  if(order==='time'&&['due','soon','volatile'].includes(status))rows.sort((a,b)=>(a.validity?.remaining??-Infinity)-(b.validity?.remaining??-Infinity));
  if(order==='title')rows.sort((a,b)=>a.title.localeCompare(b.title,'zh'));
  const noMarks=status==='review'?'没有手动标记为待复核的记忆':status==='preferred'?'没有标记为优先参考的记忆':'';
  $('#notes').innerHTML=!rows.length&&noMarks&&filter==='all'?empty(noMarks):noteList(rows);
  $('#status').onchange=e=>{status=e.target.value;library()};
  $('#order').onchange=e=>{order=e.target.value;library()};
}
function inbox(){
  const rows=s.inbox.rows;
  const tabs={pending:'待审批',awaiting_draft:'待起草',history:'处理历史',all:'全部'};
  const show=k=>rows.filter(r=>k==='all'||(k==='history'?!['pending','awaiting_draft'].includes(r.status):r.status===k));
  view.innerHTML=`<section class="box collection"><div class="filters">${Object.entries(tabs).map(([k,v])=>`<button data-inbox="${k}" aria-pressed="${inboxFilter===k}">${v} ${show(k).length}</button>`).join('')}</div>
  ${show(inboxFilter).map(p=>proposalRow(p)).join('')||empty('这里暂无提议')}</section>`;
}
function reports(){
  view.innerHTML=`<section class="box overview"><div><h2>${h(s.project)}</h2>
    <p>索引实体 ${s.db.entities??'—'} · 全文索引 ${s.db.fts??'—'} 块 · 向量索引 ${s.db.vectors??'—'} 块</p>
    <small>记忆总数不含索引页。索引实体包含该项目的索引页。</small></div>
    <button class="primary" data-do="health">${icon('health')}检索体检</button></section>
    <div class="report-grid">${['curator','harvest'].map(k=>`<section class="box report">${runRow(k)}<div class="article">${markdown(s.reports[k]?.text||'暂无报告')}</div></section>`).join('')}</div>`;
}

function show(title,content,cls=''){
  detailSeq++;currentPlan=null;currentNote=null;
  if(modal.contains($('#toast')))document.body.appendChild($('#toast'));
  modal.className=cls;
  modal.innerHTML=`<div class="dialog-head"><h2 id="dialogTitle">${h(title)}</h2>${btn('close','close','关闭')}</div>${content}`;
  if(!modal.open)modal.showModal();
  modal.scrollTop=0;
}
function markdown(text){
  let code=false;
  return String(text).split('\n').map(line=>{
    if(line.startsWith('\x60\x60\x60')){code=!code;return code?'<pre>':'</pre>'}
    if(code)return h(line)+'\n';
    const heading=line.match(/^(#{1,6})\s+(.+)/);
    const safe=h(heading?heading[2]:line).replace(/\*\*([^*]+)\*\*/g,'<b>$1</b>').replace(/\x60([^\x60]+)\x60/g,'<code>$1</code>');
    return heading?`<h3>${safe}</h3>`:line?`<p>${safe.replace(/^[-*] /,'• ')}</p>`:'';
  }).join('')+(code?'</pre>':'');
}
async function openNote(file,trace=null){
  if(trace?.event&&trace.position<5){
    api('feedback',{event:trace.event,position:trace.position,value:'opened'}).catch(()=>{});
  }
  const m=s.memories.find(m=>m.file===file);
  if(!m)return notify('未找到记忆，请刷新');
  show(m.title,empty('正在读取…'),'wide');
  const seq=detailSeq;
  try{
    const note=await api('note?file='+encodeURIComponent(file));
    if(detailSeq!==seq)return;
    const linked=s.memories.filter(n=>m.targets.includes(n.file)||n.targets.includes(file));
    const age=life.panel(m,note);
    show(m.title,`<div class="dialog-body"><div class="tags">${pill(types[type(m)],type(m))}${pill(states[m.status]||m.status,'gray')}<small>${h(m.file)}　${h(m.updated)}</small><button class="more" data-do="copy">${icon('copy',16)}复制正文</button></div>${age}
      ${trace?`<div class="o-why"><small>${h(rankInfo(trace))}<br>本次匹配 · ${h(observer.fields(trace.row))}</small>
        ${trace.event&&trace.position<5?observer.choices(trace.event,trace.position):''}</div>`:''}
      ${life.controls(m,note)}
      ${linkedProposals(file)}
      <div class="article">${markdown(note.body)}</div>
      ${life.verifyButton(m,note)}
      ${linked.length?`<h3>关联记忆 · ${linked.length}</h3>${noteList(linked)}`:''}</div>`,'wide');
    currentNote=note.body;
    life.bind(m,note);
  }catch(e){if(seq===detailSeq)show('无法读取',empty(e.message))}
}
function linkedProposals(file){
  const records=s.inbox.rows.filter(p=>p.status==='applied'&&p.files.includes(file));
  return records.length?`<details><summary>来源与审批 · ${records.length} 条</summary>${records.map(p=>proposalRow(p)).join('')}</details>`:'';
}
const modeNames={hybrid:'混合',lexical:'全文',semantic:'语义'};
function rankInfo(trace){
  const r=trace.row;
  const ranks=[];
  if(r.lexical_rank)ranks.push('全文第 '+r.lexical_rank+' 名');
  if(r.semantic_rank)ranks.push('语义第 '+r.semantic_rank+' 名');
  if(r.cosine!=null)ranks.push((r.matched==='summary'?'摘要':'片段')+'相似度 '+r.cosine.toFixed(3));
  if(r.reserved)ranks.push('保留强全文候选');
  if(r.rating==='review')ranks.push('检索时已标记需复核，放在末尾');
  if(r.rating==='preferred')ranks.push('检索时已标记同分优先');
  return [modeNames[trace.mode]+'第 '+(trace.position+1)+' 名',...ranks].join(' · ');
}
function openSearch(){
  let mode=localStorage.getItem('memory.searchMode');
  if(!Object.hasOwn(modeNames,mode))mode=s.default_mode||'lexical';
  show('搜索记忆',`<div class="dialog-body"><label class="query">${icon('search')}<input type="search" id="query" placeholder="搜索标题、文件名和正文…" maxlength="256" autocomplete="off"></label>
    <div class="mode-tabs" role="group" aria-label="检索方式">${Object.entries(modeNames).map(([key,name])=>`<button data-mode="${key}" aria-pressed="${mode===key}">${name}</button>`).join('')}</div>
    <div id="matches"><h3>最近更新</h3>${noteList(s.memories.slice(0,5))}</div></div>`,'wide');
  const field=$('#query'); field.focus();
  let timer;
  field.oninput=()=>{
    const q=field.value.trim(), id=++searchSeq;
    $('#matches').innerHTML=empty('正在搜索…');
    clearTimeout(timer);
    timer=setTimeout(async()=>{
      try{
        if(!field.isConnected||!modal.open||id!==searchSeq)return;
        const batch=q?await api('search',{q,trace:true,mode}):{rows:[]};
        const result=batch.rows;
        if(id!==searchSeq||!field.isConnected)return;
        const notes=q?result.map(r=>{
          const m=s.memories.find(m=>m.file===r.file);
          return m&&{...m,rating:r.rating};
        }).filter(Boolean):s.memories.slice(0,5);
        $('#matches').innerHTML=`<h3>${q?modeNames[batch.mode]+'检索 · '+notes.length+' 条 · '+batch.ms+' ms':'最近更新'}</h3>`+noteList(notes,new Map(result.map(r=>[r.file,r.snippet])));
        if(!notes.length&&batch.has_id)$('#matches').innerHTML=empty('没有找到匹配该编号的记忆。请核对编号，或去掉编号按主题查找。');
        if(batch.mode==='hybrid'&&result.length&&!result.some(r=>r.semantic_rank)){
          $('#matches').insertAdjacentHTML('afterbegin','<p class="warn">只找到关键词匹配，语义相似度较低。请核对是否为同一对象。</p>');
        }
        if(batch.warning)$('#matches').insertAdjacentHTML('afterbegin',`<p class="warn">${h(batch.warning)}</p>`);
        if(q)$('#matches').querySelectorAll('[data-note]').forEach(button=>{
          const position=result.findIndex(r=>r.file===button.dataset.note);
          button.onclick=e=>{e.stopPropagation();openNote(button.dataset.note,{event:batch.event,position,row:result[position],mode:batch.mode})};
        });
      }catch(e){if(field.isConnected)$('#matches').innerHTML=empty(e.message)}
    },320);
  };
  modal.querySelectorAll('[data-mode]').forEach(button=>button.onclick=()=>{
    mode=button.dataset.mode;
    localStorage.setItem('memory.searchMode',mode);
    modal.querySelectorAll('[data-mode]').forEach(b=>b.setAttribute('aria-pressed',String(b===button)));
    field.focus();if(field.value.trim())field.oninput();
  });
  field.onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing&&$('#matches button'))$('#matches button').click()};
}
function capture(draft){
  show(draft?'整理为记忆':'记录记忆',`<form id="entry"><div class="dialog-body">
    ${draft?'<div class="resume-proof"><strong>原会话摘录 · 仅供核对</strong><p>'+h(draft.item.text)+'</p><small>请写下已确认的结论和适用条件。所选摘录会随提议保存在本机。批准后该记忆将跳过周度模型整理。</small></div>':''}
    <label>标题<input name="title" maxlength="80" placeholder="这条记忆叫什么？" required></label>
    <label>记忆类型<select name="type"><option value="user">用户偏好</option><option value="project">项目</option><option value="environment">环境</option><option value="reference">参考资料</option></select></label>
    <label>正文<textarea name="body" rows="7" maxlength="30000" placeholder="写下想保留的内容，支持 Markdown 和 [[关联记忆]]" required></textarea></label>
    <p class="hint">先存入收件箱。审批通过后，才会写入本地 Markdown 记忆库。</p></div>
    <footer><button type="button" data-do="close">取消</button><button class="primary" type="submit">存入收件箱</button></footer></form>`);
  if(draft){
    const fields=$('#entry').elements;
    fields.type.value='project';
    fields.body.placeholder='已确认的结论、适用的项目、仍需核实的部分。不要粘贴凭据。';
  }
  $('#entry input').focus();
  $('#entry').onsubmit=async e=>{
    e.preventDefault();
    const button=e.submitter;
    button.disabled=true;
    try{
      const data=Object.fromEntries(new FormData(e.target));
      if(draft)Object.assign(data,{session_ref:draft.item.ref,session_source:draft.source});
      const result=await api('capture',data);
      if(e.target.isConnected)modal.close();notify(result.message);inboxFilter='pending';await refresh();
    }catch(err){notify(err.message)}finally{button.disabled=false}
  };
}
async function proposal(id){
  const p=s.inbox.rows.find(p=>p.id===id);
  if(!p)return notify('提议已变化，请刷新');
  show(p.title,empty('正在读取提议…'),'wide');
  const seq=detailSeq;
  try{
    const plan=await api('proposal?id='+encodeURIComponent(id));
    if(seq!==detailSeq)return;
    const pending=p.status==='pending', waiting=p.status==='awaiting_draft';
    const evidence=Array.isArray(plan.evidence)?plan.evidence:[String(plan.evidence)];
    const refs=plan.refs||[];
    const evidenceHtml=evidence.map((line,index)=>{
      const ref=refs.find(r=>r.evidence_index===index);
      return `<div class="o-ref"><pre>${h(line)}</pre>${ref?
        `<small>${pill(ref.excerpt?'本地会话摘录':'已匹配原句','teal')} ${h(ref.source)} · ${h(new Date(ref.ts).toLocaleString('zh-CN'))}</small>
        <small>${ref.excerpt?'摘录标识':('会话 '+h(ref.session||'未记录')+' · 消息')} ${h(ref.message||'未记录')}</small>`:
        pill(pending?'原句未定位，请人工核对':'未记录消息位置','orange')}</div>`;
    }).join('');
    const bodies=plan.changes.map(c=>`<h3>${h(c.file)}</h3>${c.diff!=null?
      `<pre>${h(c.diff||'正文没有变化')}</pre><details><summary>查看提议全文</summary><pre>${h(c.body)}</pre></details>`:
      `<pre>${h(c.body)}</pre>`}`).join('');
    show(p.title,`<div class="dialog-body">
      <div class="tags">${pill(kinds[p.kind]||p.kind,'teal')}${pill(statuses[p.status]||p.status,'gray')}<small>${h(p.at)} · ${h(p.source)}</small></div>
      <p>${h(p.reason)}</p>${plan.reason?`<p>驳回原因　${h(plan.reason)}</p>`:''}
      ${evidence.length?`<details ${pending?'open':''}><summary>来源证据 · 已定位 ${refs.length} / ${evidence.length}</summary>${evidenceHtml}</details>`:
        String(p.source).startsWith('harvest/')?'<p class="warn">未提供可定位的来源证据，请核实内容。</p>':''}
      ${plan.warning?`<p class="warn">${h(plan.warning)}</p>`:''}
      ${waiting?'<p class="hint">等待周度提取任务起草合并稿。</p>':''}${bodies}</div>
      ${pending||waiting?`<footer id="decision"><button data-do="reject" class="danger">驳回</button>${pending&&!plan.warning?'<button class="primary" data-do="approve">批准写入</button>':''}</footer>`:''}`,'wide');
    currentPlan={id,version:plan.version,files:p.files};
  }catch(e){if(seq===detailSeq)show('无法读取提议',empty(e.message))}
}
function confirmDecision(action){
  const approve=action==='approve';
  $('#decision').innerHTML=`<div class="confirm">${approve?`确认写入 ${h(currentPlan.files.join('、'))} 并更新索引？原文件将自动备份。`:'<input id="reason" placeholder="驳回原因（选填）" maxlength="500">'}</div>
    <button data-proposal="${h(currentPlan.id)}">返回</button>
    <button class="${approve?'primary':'danger'}" data-do="commit-${action}">${approve?'确认写入':'确认驳回'}</button>`;
  $('#decision').scrollIntoView({block:'nearest'});
}
async function commit(action){
  const decision=$('#decision');
  const payload={...currentPlan,action,reason:$('#reason')?.value||''};
  decision.innerHTML='<span class="hint">正在处理，请勿重复操作…</span>';
  try{
    const result=await api('decide',payload);
    if(decision.isConnected)modal.close();notify(result.message);
    await refresh();
  }catch(e){
    if(decision.isConnected)decision.innerHTML=`<span class="warn">${h(e.message)}</span><button data-do="close">关闭</button>`;
    await refresh();
  }
}
function healthPanel(){
  const r=s.health;
  const note='用本地评测集对照全文搜索和 Basic Memory 的检索结果。去索引指标会跳过 MEMORY.md，并按笔记去重。';
  const data=r?`<div class="scores">${[['全文首位',r.local1],['原始首位',r.recall1],['去索引首位',r.recall1_real],['去索引前三',r.recall3]].map(([label,v])=>`<div>${label}<strong>${pct(v)}</strong></div>`).join('')}</div>
   ${r.index&&r.index!==s.db.signature?'<p class="warn">索引版本已变化，建议重新体检。</p>':''}
   <small>${h(r.time)} · ${r.total} 题 · Basic Memory 执行失败 ${r.errors} 题，失败项不计入其命中率</small>
   ${r.results.map(row=>`<details><summary>${pill(row.local_hit?'命中':'未命中',row.local_hit?'teal':'orange')} ${h(row.q)}</summary>
   <p>期望文件　${h(row.expect)}<br>全文首位　${h(row.local_top||'无结果')}<br>原始首位　${h(row.error||row.top||'无结果')}<br>去索引排名　${row.rank_in_real??'—'}　原始得分　${row.score??'—'}</p></details>`).join('')}`:'';
  show('检索体检',`<div class="dialog-body"><p>${note}</p>${running?'<p class="hint">正在本机逐题检索，可以关闭此窗口继续浏览…</p>':data}</div>
    <footer>${running?'':`<button class="primary" data-do="run">${icon('health')}${r?'重新体检':'开始体检'}</button>`}</footer>`,'wide health');
}
async function runHealth(){
  if(running)return;running=true;healthPanel();
  try{
    s.health=await api('health');notify(s.health.warning||'检索体检已完成');
  }catch(e){notify(e.message)}
  finally{
    running=false;
    if(modal.open&&modal.classList.contains('health'))healthPanel();
    if(page()==='home'||page()==='observe')render();
  }
}
function navigate(target){
  if(page()===target)render();else location.hash=target;
}
const observer=makeObserver({view,api,h,icon,pct,pill,show,notify,refresh,runHealth,openSearch,openNote,ratingsSummary:life.summary});
const actions={
  close:()=>modal.close(),approve:()=>confirmDecision('approve'),reject:()=>confirmDecision('reject'),
  'commit-approve':()=>commit('approve'),'commit-reject':()=>commit('reject'),
  graph:()=>{graphMode='graph';render()},list:()=>{graphMode='list';render()},
  expand:()=>{const el=$('.graphbox');el.classList.toggle('expanded');el.querySelector('[data-do=expand]').innerHTML=icon(el.matches('.expanded')?'close':'maximize')},
  allnotes:()=>{filter=status='all';navigate('library')},snapshots:()=>{filter='all';status='volatile';navigate('library')},
  history:()=>{inboxFilter='history';navigate('inbox')},index:()=>navigate('observe'),
  health:healthPanel,run:runHealth,
  copy:async()=>{try{await navigator.clipboard.writeText(currentNote);notify('已复制正文')}catch{notify('无法访问剪贴板，请选中正文复制')}},
};
$('#capture').onclick=()=>s&&capture();
$('#openSearch').onclick=()=>s&&openSearch();
document.addEventListener('click',e=>{
  const el=e.target.closest('button,a');
  if(!el||!s)return;
  const d=el.dataset;
  if(el.matches('a[href="#inbox"]')){inboxFilter='pending';if(page()==='inbox')inbox()}
  if(el.matches('a[href="#library"]')){filter=status='all';if(page()==='library')library()}
  if(d.do)actions[d.do]?.();
  if(d.rate&&modal.contains(el))observer.rate(el);
  if(d.proposal)proposal(d.proposal);
  if(d.note)openNote(d.note);
  if(d.filter){filter=d.filter;if(page()==='home')status='all';navigate('library')}
  if(d.review){filter='all';status=page()==='library'&&status===d.review?'all':d.review;order='time';navigate('library')}
  if(d.inbox){inboxFilter=d.inbox;inbox()}
});
modal.addEventListener('close',()=>{detailSeq++;if(modal.contains($('#toast')))document.body.appendChild($('#toast'))});
modal.addEventListener('click',e=>{
  if(e.target!==modal||$('#entry'))return;
  const r=modal.getBoundingClientRect();
  if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)modal.close();
});
document.addEventListener('keydown',e=>{
  if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'&&s&&!modal.open){e.preventDefault();openSearch()}
  if(e.key==='Escape'&&!modal.open&&$('.expanded'))actions.expand();
});
refresh();
