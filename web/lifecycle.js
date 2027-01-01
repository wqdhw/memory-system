// 快照与审批历史。查看和比较是只读操作，写入仍走收件箱。
export function makeLifecycle({api,h,pill,icon,show,notify,refresh,proposal,current}){
  const due=m=>['expired','unknown','future'].includes(m.validity?.state);
  const collisions=m=>m.pending?.length>1;
  const tests={due,soon:m=>m.validity?.state==='soon',conflict:collisions};
  const match=(m,filter)=>Object.hasOwn(tests,filter)?tests[filter](m):m.status===filter;
  const stateNames={expired:'已过期',unknown:'日期待核实',future:'日期异常',soon:'即将到期',fresh:'有效'};
  const filters={due:'需复核',soon:'7 天内到期',conflict:'提议冲突'};

  function label(m,normal){
    if(collisions(m))return pill('提议冲突','orange');
    const v=m.validity;
    if(!v)return normal;
    if(v.state==='fresh')return pill('快照 · '+v.remaining+' 天','teal');
    return pill(v.remaining===0?'今日到期':stateNames[v.state],'orange');
  }

  function overview(s,active){
    const f=s.freshness;
    if(!f.volatile&&!f.conflict)return '';
    const snaps=s.memories.filter(m=>m.validity).sort((a,b)=>(a.validity.remaining??-Infinity)-(b.validity.remaining??-Infinity));
    const next=snaps[0], v=next?.validity;
    const notice=!next?'多条待审提议指向同一文件':due(next)?'有快照需要人工核实':
      v.remaining===0?'最近一条快照今日到期':'下次到期 '+v.until;
    return `<section class="box life-summary"><div class="life-top">
        <div><h2>复核计划</h2><small>快照有效期 ${f.days} 天 · ${h(notice)}</small></div>
        <div class="life-filters">${[['volatile','全部快照',f.volatile],...Object.entries(filters).map(([key,title])=>[key,title,f[key]])].map(([key,title,count])=>
          `<button data-review="${key}" aria-pressed="${active===key}">${title} <b>${count}</b></button>`).join('')}</div>
        </div>
        ${snaps.length?`<div class="life-cards">${snaps.slice(0,3).map(m=>{
          const x=m.validity;
          const days=x.remaining;
          const good=days!==null&&days>7;
          const when=days==null?stateNames[x.state]:days<0?'过期 '+(-days)+' 天':days===0?'今日到期':'剩余 '+days+' 天';
          return `<button data-note="${h(m.file)}" class="life-item ${good?'teal':'orange'}">
              <div><b>${h(m.title)}</b>${pill(when,good?'teal':'orange')}</div>
              <div class="life-meter"><i style="width:${Math.max(0,Math.min(100,100*(days||0)/Math.max(f.days,1)))}%"></i></div>
              <div><small>${x.until?'有效至 '+h(x.until):'请检查核实日期'}</small>${icon('right',14)}</div>
            </button>`;
        }).join('')}</div>`:''}</section>`;
  }

  function panel(m,note){
    const v=m.validity;
    const changes=note.history||[];
    const ids=m.pending||[];
    const msg=v?`<div class="life-date"><strong>${v.remaining===0?'今日到期':stateNames[v.state]}</strong>
      <small>${m.last_verified?'上次核实 '+h(m.last_verified):'缺少核实日期'}${v.until?'　有效至 '+h(v.until):''}</small></div>`:'';
    const caution=ids.length?`<div class="life-pending">${ids.length>1?'多条提议指向此记忆，批准前请对比差异。':'已有待审批提议，请先处理。'}
      ${ids.map((id,i)=>`<button data-proposal="${h(id)}">查看提议${ids.length>1?' '+(i+1):''} ${icon('right',14)}</button>`).join('')}</div>`:'';
    const versions=changes.length?`<details class="life-versions"><summary>历史版本 · ${changes.length}</summary>
      <small>只列出与当前内容不同的审批记录及备份。恢复需要重新审批。</small>
      ${changes.map((r,i)=>`<button data-version="${i}"><span>${h(r.time)} · ${r.side==='before'?'审批前备份':'已批准版本'}</span><span>对比 ${icon('right',14)}</span></button>`).join('')}</details>`:'';
    return msg+caution+versions;
  }

  function verifyButton(m,note){
    return m.validity&&!m.pending?.length&&note.status==='volatile'?
      `<div class="life-verify"><small>核对事实后，可发起日期更新。审批通过后生效。</small>
       <button class="primary" data-verify ${m.age===0?'disabled':''}>${m.age===0?'今日已核实':'我已核实，生成提议'}</button></div>`:'';
  }

  function bind(m,note){
    const box=document.querySelector('#modal');
    const verify=box.querySelector('[data-verify]');
    if(verify)verify.onclick=()=>draft(verify,m,note.version,'verify');
    box.querySelectorAll('[data-version]').forEach(b=>{
      b.onclick=async()=>{
        const origin=note.history[Number(b.dataset.version)];
        b.disabled=true;
        try{
          const r=await api('version?file='+encodeURIComponent(m.file)+'&key='+encodeURIComponent(origin.key));
          if(!b.isConnected||!box.open)return;
          if(r.version!==note.version)throw Error('当前原文已变化，请重新打开记忆。');
          show('版本对比',`<div class="dialog-body"><h3>${h(m.title)}</h3>
            <small>${h(r.time)} · ${r.side==='before'?'审批前备份':'已批准版本'}</small>
            <p>减号表示当前内容，加号表示拟恢复内容。仅恢复此文件，保留历史版本的状态和核实日期。</p>
            <pre>${h(r.diff||'只有编码或换行差异')}</pre>
            <details><summary>查看历史全文</summary><pre>${h(r.body)}</pre></details></div>
            <footer><button data-note="${h(m.file)}">返回记忆</button>
            <button class="primary" id="life-restore" ${m.pending.length?'disabled':''}>${m.pending.length?'请先处理待审批提议':'生成恢复提议'}</button></footer>`,'wide');
          const restore=box.querySelector('#life-restore');
          restore.onclick=()=>draft(restore,m,note.version,'restore',origin.key);
        }catch(err){notify(err.message)}finally{b.disabled=false}
      };
    });
  }

  async function draft(btn,m,version,action,key){
    if(btn.disabled)return;
    btn.disabled=true;
    try{
      const result=await api('lifecycle',{file:m.file,version,action,key});
      await refresh();
      if(btn.isConnected&&document.querySelector('#modal').open&&current().inbox.rows.some(r=>r.id===result.id)){
        await proposal(result.id);
      }
      notify(result.message);
    }catch(err){notify(err.message)}finally{btn.disabled=false}
  }
  return {label,filters,match,overview,panel,bind,verifyButton};
}
