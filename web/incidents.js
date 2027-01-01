export function makeIncidents({api,view,modal,h,icon,pill,show,notify,refresh,openNote,proposal,tabs,openFailures}){
  const request=(action,data={})=>api('incidents',{...data,action});
  const labels={symptom:'故障现象',conditions:'适用条件',cause:'已确认原因',solution:'处理方法',verification:'验证方法与结果'};
  const states={fresh:'有效',soon:'即将到期',expired:'已过期',unknown:'需核实',future:'日期异常',archived:'已归档'};
  function details(c){
    return `<dl>${Object.entries(labels).filter(([k])=>c.fields[k]).map(([k,name])=>`<dt>${name}</dt><dd>${h(c.fields[k])}</dd>`).join('')}</dl>`;
  }
  function related(cards,allowOpen=true){
    if(!cards?.length)return '';
    return `<section class="case-related"><strong>${icon('health',16)}可能相关的故障经验 · ${cards.length}</strong>
      <p class="hint">同项目、同环境。请先核实适用条件，历史方法仅供参考。</p>
      ${cards.map(c=>`<details><summary>${h(c.title)}</summary>
        <small>${h(c.reason)} · ${h(c.verified)} 核实${c.rating==='preferred'?' · 优先参考':''}</small>${details(c)}
        ${allowOpen?`<button type="button" class="more" data-note="${h(c.file)}">原文与反馈 ${icon('arrow',15)}</button>`:''}</details>`).join('')}</section>`;
  }
  function entry(c,i){
    const state=c.validity.state;
    const status=c.pending?'待审变更':state==='archived'?'已归档':!c.approved?'版本未核实':c.rating==='review'?'手动待复核':c.rating==='unavailable'?'已暂停':states[state];
    return `<article class="box work-card case-card">
      <div class="work-name"><h2>${h(c.title)}</h2>${pill(status,c.eligible?'teal':'orange')}</div>
      <div class="resume-meta">${pill(c.project,'blue')}${pill(c.environment,'purple')}<span>${h(c.verified||'未知日期')} 核实</span></div>
      ${c.rating==='review'?'<p class="warn">已手动标记需复核，暂停提示。可在原文中撤销。</p>':
        c.rating==='unavailable'?'<p class="warn">标记不可用，暂停提示。</p>':c.rating==='preferred'&&c.eligible?pill('优先参考','teal'):''}
      <p>${h(c.fields.symptom)}</p>
      <details><summary>${c.eligible?'查看处理与验证':'仅供核对 · 不参与提示'}</summary>${details(c)}</details>
      <div class="work-actions">
        <button data-original="${i}">${icon('clock',15)}原文、反馈与历史</button>
        ${c.pending?'<a href="#inbox">处理待审变更</a>':`<button data-update="${i}">${icon('edit',15)}${c.eligible?'更新经验':'重新核实'}</button>`}
      </div></article>`;
  }
  function suggestOnInput(root,read){
    let seq=0,timer;
    const output=root.querySelector('[data-hints]');
    return ()=>{
      clearTimeout(timer);
      const current=++seq, data=read();
      output.replaceChildren();
      if(!data?.project||!data.environment||!data.symptom)return;
      timer=setTimeout(async()=>{
        if(!output.isConnected)return;
        try{
          const rows=await request('suggest',data);
          if(!output.isConnected||seq!==current)return;
          const matches=rows.filter(c=>c.file!==data.exclude);
          output.innerHTML=related(matches,root.tagName!=='FORM')||`<p class="hint">未找到该项目和环境下已核实的相似经验。</p>`;
        }catch(e){if(current===seq)output.textContent=e.message}
      },300);
    };
  }
  function edit({card,scope,draft}={}){
    const names=card||scope;
    const text=(key,label,placeholder)=>`<label>${label}<input name="${key}" required maxlength="${key==='title'?80:60}"
      value="${h(names?.[key])}" ${card||scope&&key!=='title'?'readonly':''} placeholder="${placeholder}"></label>`;
    const area=(key,hint)=>`<label>${labels[key]}${key==='cause'?'（选填）':''}
      <textarea name="${key}" rows="2" maxlength="2000" ${key!=='cause'?'required':''} placeholder="${hint}">${h(card?.fields[key])}</textarea></label>`;
    show(card?'更新故障经验':'记录故障经验',`<form id="entry" class="work-form case-form" autocomplete="off">
      <div class="dialog-body">
        ${draft?`<div class="resume-proof"><strong>会话摘录 · ${h(draft.item.time)}</strong>
          <p>${h(draft.item.text)}</p><small>仅这条摘录随提议保存。请单独填写已经实际验证的处理过程。</small></div>`:''}
        <p class="hint">使用项目和环境别名，勿填凭据、个人信息或完整日志。批准后将写入本地记忆，跳过周度模型整理。</p>
        <div class="work-pair">${text('project','项目名称','与项目档案保持一致')}${text('environment','环境名称','与环境别名保持一致')}</div>
        ${text('title','故障标题','简要描述故障，例如导出任务超时')}
        ${area('symptom','保留错误码和关键现象，删除敏感片段')}
        <div data-hints aria-live="polite"></div>
        ${area('conditions','适用版本、触发条件、前置检查')}
        ${area('cause','原因未确认时请留空')}
        ${area('solution','实际有效的步骤及注意事项')}
        ${area('verification','如何验证恢复、实际观察到什么')}
        <label class="work-confirm"><input name="confirmed" type="checkbox" required>我已核对环境、处理方法和实际验证结果</label>
      </div>
      <footer><button type="button" data-do="close">取消</button><button class="primary" type="submit">提交审批</button></footer>
      </form>`,'wide');
    const form=modal.querySelector('form');
    const check=suggestOnInput(form,()=>({project:form.elements.project.value.trim(),environment:form.elements.environment.value.trim(),symptom:form.elements.symptom.value.trim(),exclude:card?.file}));
    for(const key of ['project','environment','symptom'])form.elements[key].oninput=check;
    form.onsubmit=async e=>{
      e.preventDefault();
      const data=Object.fromEntries(new FormData(form));
      data.confirmed=form.elements.confirmed.checked;
      if(card)data.version=card.version;
      if(draft)Object.assign(data,{session_source:draft.source,session_ref:draft.item.ref});
      const b=form.querySelector('[type=submit]');
      b.disabled=true;
      try{
        const result=await request('propose',data);
        notify(result.message);
        await refresh();
        if(form.isConnected&&modal.open)await proposal(result.id);
      }catch(err){notify(err.message)}finally{b.disabled=false}
    };
  }
  async function load(){
    view.innerHTML='<div class="box empty">正在读取本机故障经验…</div>';
    const node=view.firstElementChild;
    try{
      const {cards,skipped}=await request('list');
      if(!node.isConnected)return;
      const scopes=[...new Map(cards.map(c=>[JSON.stringify([c.project,c.environment]),{project:c.project,environment:c.environment}])).values()];
      const root=document.createElement('div');
      root.innerHTML=tabs('incidents')+`<section class="work-info box">
        <div>${icon('health',21)}<strong>把验证过的处理方法留给下一次排障</strong></div>
        <p>项目档案中的「待核实与阻碍」会自动匹配相同项目和环境下的有效经验。只提示线索，不执行操作。</p>
        ${skipped?`<p class="warn">有 ${skipped} 份故障记录无法读取，请在记忆库核对原文。</p>`:''}
        ${cards.length?`<div class="case-lookup">
          <select aria-label="选择项目和环境"><option value="">全部项目与环境</option>
            ${scopes.map((s,i)=>`<option value="${i}">${h(s.project)} · ${h(s.environment)}</option>`).join('')}</select>
          <input aria-label="按故障现象查找" placeholder="先选择项目和环境，再输入错误码或现象" disabled maxlength="2000" autocomplete="off"></div>
          <section data-hints aria-live="polite"></section>`:''}
        </section>
        ${cards.length?`<div class="resume-count" data-count></div><div class="resume-grid" data-cases></div>`:
          `<section class="box work-empty">${icon('health',32)}<h2>还没有已批准的故障经验</h2>
           <p>可从近期排障会话中选择一条摘录，再补充适用条件、处理方法和验证结果。</p>
           <div><button data-failures>查看排障会话 ${icon('arrow',15)}</button><a href="#inbox">查看待审提议 ${icon('arrow',15)}</a></div></section>`}`;
      view.replaceChildren(root);
      const scope=root.querySelector('select');
      const selected=()=>scope?.value?scopes[Number(scope.value)]:null;
      if(cards.length){
        const query=root.querySelector('input');
        const check=suggestOnInput(root,()=>({...selected(),symptom:query.value.trim()}));
        query.oninput=check;
        scope.onchange=()=>{
          const s=selected();
          query.disabled=!s;query.value='';check();
          const list=cards.filter(c=>!s||s.project===c.project&&s.environment===c.environment);
          root.querySelector('[data-count]').textContent=`共 ${list.length} 条经验 · ${list.filter(c=>c.eligible).length} 条可用于提示`;
          root.querySelector('[data-cases]').innerHTML=list.map(c=>entry(c,cards.indexOf(c))).join('');
        };
        scope.onchange();
      }
      root.onclick=e=>{
        const d=e.target.closest('button')?.dataset;
        if(!d)return;
        if('record' in d)edit({scope:selected()});
        if('update' in d)edit({card:cards[d.update]});
        if('original' in d)openNote(cards[d.original].file);
        if('failures' in d)openFailures();
      };
    }catch(err){if(node.isConnected)node.textContent=err.message}
  }
  return {load,edit,related};
}
