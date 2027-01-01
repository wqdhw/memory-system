import {organizer} from './organize.js';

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
  async function digest(weekly,date){
    const node=panel(weekly?'工作周报':'收工小结');
    try{
      const d=await api('daily',{action:'digest',weekly,date});
      if(!alive(node))return;
      node.innerHTML=`<div class="journal-search">
        <input type="date" aria-label="报告日期" value="${h(date||d.end)}">
        <button class="more" data-switch>${weekly?'切为日报':'切为周报'}</button>
        <button class="primary" data-copy>复制正文</button></div>
        <p class="hint">${d.count} 个项目环境 · 暂缓 ${d.excluded} 个。仅包含批准进展，可编辑后复制。切换日期或关闭后编辑会丢弃。</p>
        <textarea aria-label="报告正文" class="journal-text" rows="9">${h(d.text)}</textarea>
        <p class="hint">工作台运行时，18 点后自动在本机 reports/work 生成有进展的日报和周报。</p>
        ${d.failed?'<p class="warn">上次自动生成失败，请检查本机报告目录与权限。</p>':''}
        <h3>待核实线索 · ${d.total} 组</h3>
        <p class="hint">最多显示最近 12 组，不计入报告。点开可选择摘录起草档案。</p>
        <div class="resume-meta">${d.topics.map(t=>pill(t.name+' '+t.count,'gray')).join('')}</div>
        ${warning(d)}
        ${d.clues.map((c,i)=>`<button class="day-thread" data-clue="${i}">
          <span class="resume-meta">${pill(c.name,'teal')} <time>${h(c.time)}</time><small>${c.count} 条 ${icon('right',14)}</small></span>
          <span class="day-snippet">${h(c.text)}</span></button>`).join('')}`;
      const input=node.querySelector('input');
      input.onchange=()=>{if(input.value)digest(weekly,input.value)};
      node.querySelector('[data-switch]').onclick=()=>digest(!weekly,input.value);
      node.querySelector('[data-copy]').onclick=async()=>{
        const text=node.querySelector('textarea');
        try{await navigator.clipboard.writeText(text.value);notify('已复制报告正文')}
        catch{text.select();notify('请手动复制选中的正文')}
      };
      node.querySelectorAll('[data-clue]').forEach(b=>b.onclick=()=>{
        const c=d.clues[b.dataset.clue];
        sessions.timeline(c,{day:c.day});
      });
    }catch(e){if(alive(node))node.textContent=e.message}
  }
  async function decisions(){
    const node=panel('决策历史');
    try{
      const {rows}=await api('daily',{action:'decisions'});
      if(!alive(node))return;
      node.innerHTML=`<p class="hint">按批准版本列出。当前可接续的版本排在最前，历史选择需要重新核实。</p>
        ${rows.map(r=>`<article class="day-thread"><div class="resume-meta">
          ${pill(r.active?'当前采用':'历史记录',r.active?'teal':'gray')}<b>${h(r.project)} · ${h(r.environment)}</b>
          <time>${h(r.time)}</time></div><strong class="journal-line">${h(r.decision)}</strong>
          <div class="journal-line">选择理由　${h(r.rationale)}</div>
          ${r.alternatives?`<div class="journal-line">放弃的方案　${h(r.alternatives)}</div>`:''}</article>`).join('')||
          '<p class="empty">还没有已批准的决策。新建或更新项目档案时，展开「方案与理由」即可记录。</p>'}`;
    }catch(e){if(alive(node))node.textContent=e.message}
  }
  async function backups(message=''){
    const node=panel('备份与恢复');
    try{
      const d=await api('backups',{action:'list'});
      if(!alive(node))return;
      node.innerHTML=`<p class="hint">包括记忆、索引原文、审批及证据、历史版本、标记、提取游标、工作小结和本机评测题。模型及可重建索引、原始会话库和真实配置不打包。</p>
        <p class="warn">备份为未加密的私人 ZIP 文件，请保存在受保护的位置，勿提交到 Git。</p>
        <p class="journal-line">${h(d.folder)}</p>
        <button class="primary" data-op="create">创建本机备份</button>
        <div data-message role="status" class="journal-line">${h(message)}</div>
        <p class="hint">仅恢复自己创建且可信的备份。恢复会生成独立副本，保留原库。副本默认关闭会话采集，检索索引需要重新配置。</p>
        ${d.rows.map((r,i)=>`<article class="day-thread"><span class="journal-line">${h(r.name)} · ${Math.ceil(r.size/1024)} KB</span>
          <div class="work-actions"><button data-op="verify" data-i="${i}">校验</button>
          <button data-op="restore" data-i="${i}">恢复到新目录</button></div></article>`).join('')||'<p class="empty">还没有本机备份</p>'}`;
      const msg=node.querySelector('[data-message]');
      node.onclick=async e=>{
        const b=e.target.closest('[data-op]');
        if(!b)return;
        const {op,i}=b.dataset;
        const name=d.rows[i]?.name;
        if(op!=='verify'&&!confirm(op==='create'?'在本机创建含私有数据的未加密 ZIP 备份？':`确认该备份来自可信的本机，恢复到新目录？\n${name}`))return;
        node.querySelectorAll('button').forEach(x=>x.disabled=true);
        msg.textContent='正在本机处理，请稍候…';
        try{
          const r=await api('backups',{action:op,name,confirmed:true});
          if(!alive(node))return;
          const status=`${r.notes} 份 Markdown（含索引） · ${r.proposals} 份提议 · ${r.files} 个数据文件`;
          if(op==='create')return backups('已创建并校验　'+status);
          msg.textContent=op==='verify'?'校验通过　'+status:
            `已恢复独立副本　${status}\n${r.directory}\n在副本目录用当前 Python 环境运行 python dashboard.py --port 8392`;
          msg.scrollIntoView({block:'center'});
        }catch(err){msg.textContent=err.message}
        finally{node.querySelectorAll('button').forEach(x=>x.disabled=false)}
      };
    }catch(e){if(alive(node))node.textContent=e.message}
  }
  return bar=>{
    const more=organizer({api,h,icon,pill,notify,show,sessions,projects,panel,alive,warning});
    const tools=[['工作时间线',()=>timeline()],...more,['收工小结',()=>digest(false)],['工作周报',()=>digest(true)],['决策历史',decisions],['备份与恢复',()=>backups()]];
    const group=(name,labels)=>`<div class="journal-group"><strong>${name}</strong><div>${labels.map(label=>{
      const i=tools.findIndex(tool=>tool[0]===label);
      return `<button data-tool="${i}">${h(label)}</button>`;
    }).join('')}</div></div>`;
    bar.innerHTML=group('工作',['工作时间线','项目识别','助手交接','收工小结','工作周报','决策历史'])+
      group('维护',['工作关系图','质量检查','记忆分层','工作偏好','备份与恢复']);
    bar.onclick=e=>{
      const b=e.target.closest('[data-tool]');
      if(b)tools[b.dataset.tool][1]();
    };
  };
}
