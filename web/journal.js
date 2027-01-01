export function makeJournal({api,h,pill,icon,notify,show,sessions,projects}){
  function panel(title){
    show(title,'<div class="dialog-body journal-panel"><p class="hint">正在核对本机记录…</p></div>','wide');
    return document.querySelector('#modal .journal-panel');
  }
  const alive=node=>node.isConnected&&node.closest('dialog')?.open;
  const warning=d=>d.issues?.length?`<p class="warn">以下来源读取不完整　${d.issues.map(h).join('、')}</p>`:'';
  async function timeline(q='',file='',page=1){
    const node=panel('工作时间线');
    try{
      const d=await api('daily',{action:'timeline',q,file,page});
      if(!alive(node))return;
      const pages=Math.max(1,Math.ceil(d.total/20));
      node.innerHTML=`<form class="journal-search">
        <input aria-label="时间线关键词" type="search" maxlength="120" placeholder="项目名称、任务或环境" value="${h(q)}">
        <select aria-label="项目环境"><option value="">全部项目</option>
          ${d.profiles.map(p=>`<option value="${h(p.file)}" ${file===p.file?'selected':''}>${h(p.label)}</option>`).join('')}</select>
        <button class="primary" type="submit">筛选</button></form>
        <p class="hint">近 30 天 · ${d.total} 条记录 · ${d.sources} 个会话来源。历史进展以批准时间为准，点击线索回看该会话当天的全部摘录。</p>
        ${warning(d)}
        ${d.events.map((r,i)=>{
          const saved=r.kind==='approved';
          const tag=saved?'已批准的进展':r.links?'引用过 '+r.links+' 条':'会话线索';
          const body=`<span class="resume-meta">${pill(tag,saved?'teal':'gray')}<time>${h(r.time)}</time>
            <b>${h(r.name)}</b>${saved?'':`<small>${r.count} 条匹配 ${icon('right',15)}</small>`}</span>
            <span class="journal-line">${h(r.text)}</span>`;
          return saved?`<article class="day-thread">${body}</article>`:`<button class="day-thread" data-event="${i}">${body}</button>`;
        }).join('')||'<p class="empty">没有匹配的时间线记录，可尝试更短的关键词。</p>'}
        ${pages>1?`<div class="resume-pages"><button class="more" data-page="-1" ${page===1?'disabled':''}>上一页</button>
        ${page} / ${pages}<button class="more" data-page="1" ${page>=pages?'disabled':''}>下一页</button></div>`:''}`;
      node.querySelector('form').onsubmit=e=>{
        e.preventDefault();
        timeline(node.querySelector('input').value.trim(),node.querySelector('select').value);
      };
      node.onclick=e=>{
        const b=e.target.closest('button');
        if(!b)return;
        if('page' in b.dataset)timeline(q,file,page+Number(b.dataset.page));
        if('event' in b.dataset){
          const r=d.events[b.dataset.event];
          sessions.timeline(r,{day:r.time.slice(0,10)});
        }
      };
    }catch(e){if(alive(node))node.textContent=e.message}
  }
  return bar=>{
    const tools=[['工作时间线',()=>timeline()]];
    bar.innerHTML=tools.map(([label],i)=>`<button data-tool="${i}">${h(label)}</button>`).join('');
    bar.onclick=e=>{
      const b=e.target.closest('[data-tool]');
      if(b)tools[b.dataset.tool][1]();
    };
  };
}
