import {makeDrafts} from './drafts.js';
import {makeIncidents} from './incidents.js';
import {makeExperiments} from './experiments.js';

export function makeProjects({api,view,modal,h,icon,pill,show,notify,refresh,openNote,proposal,openFailures}){
  const labels={progress:'已确认进展',next_step:'下一步',blockers:'待核实与阻碍',baseline:'实验基线',settings:'实验配置',result:'实验结果',decision:'采用方案',rationale:'选择理由',alternatives:'放弃的方案'};
  const states={fresh:'有效',soon:'即将到期',expired:'已过期',unknown:'需核实',future:'日期异常',archived:'已归档'};
  const statusText=c=>c.pending?'待审批':c.rating==='review'?'手动待复核':c.rating==='unavailable'?'标记不可用':states[c.validity.state];
  const valid=c=>['fresh','soon'].includes(c.validity.state)&&!['review','unavailable'].includes(c.rating);
  const request=(action,data={})=>api('projects',{...data,action});
  const drafts=makeDrafts({h,icon,pill,notify});
  const experiments=makeExperiments({request,modal,h,icon,pill,show,notify});
  const incidents=makeIncidents({api,view,modal,h,icon,pill,show,notify,refresh,openNote,proposal,tabs,openFailures});
  function tabs(active){
    return `<div class="work-head">
      <nav class="work-tabs" aria-label="工作接续">
        <a href="#today" ${active==='today'?'aria-current="page"':''}>${icon('calendar',16)}今日接续</a>
        <a href="#sessions" ${active?'':'aria-current="page"'}>${icon('sessions',16)}近期会话</a>
        <a href="#projects" ${active===true?'aria-current="page"':''}>${icon('project',16)}项目档案</a>
        <a href="#incidents" ${active==='incidents'?'aria-current="page"':''}>${icon('health',16)}故障经验</a>
      </nav>
      ${active==='incidents'?`<div class="exp-buttons">
        <button class="exp-preview" data-failures>${icon('sessions',16)}从排障会话整理</button>
        <button class="primary" data-record>${icon('plus',16)}记录故障</button></div>`:active===true?`<div class="exp-buttons">
        <button class="exp-preview" data-trial>${icon('observe',16)}指标试算</button>
        <button class="primary" data-create>${icon('plus',16)}新建档案</button></div>`:''}</div>`;
  }
  function renderCard(c,index){
    const fields=Object.entries(labels).filter(([k])=>c.fields[k]);
    const lines=fields.map(([k,label])=>`<dt>${label}</dt><dd>${h(c.fields[k])}</dd>`).join('');
    const state=c.validity.state;
    return `<article class="box work-card">
      <div class="work-name"><h2>${h(c.project)}</h2>${pill(c.environment,'purple')}</div>
      <div class="resume-meta">
        ${pill(statusText(c),valid(c)&&!c.pending&&state==='fresh'?'teal':'orange')}
        <span>核实于 ${h(c.verified||'未知')}${valid(c)?' · 有效至 '+h(c.validity.until):''}</span>
        ${c.pending?'<a class="more" href="#inbox">待审变更</a>':''}
      </div>
      ${valid(c)?`<dl>${lines}</dl>`:`<details><summary>仅供核对 · 查看历史进展</summary><dl>${lines}</dl></details>`}
      ${c.experiment&&valid(c)?`<div class="exp-summary"><b>${c.experiment.metrics.length} 项实测</b>
        ${c.experiment.metrics.map(m=>`<span>${h(m.name)}　${h(m.value)} ${h(m.unit)}</span>`).join('')}</div>`:''}
      ${incidents.related(c.incidents)}
      <div class="work-actions">
        <button data-record="${index}">${icon('health',15)}记录故障</button>
        ${c.experiment&&valid(c)?`<button data-comparison="${index}">${icon('observe',15)}实验对比</button>`:''}
        <button data-open="${index}">${icon('clock',15)}原文、反馈与历史</button>
        ${c.pending?'':`<button data-update="${index}">${icon('edit',15)}${valid(c)?'更新进展':'重新核实'}</button>`}
        ${valid(c)?`<button data-brief="${index}">${icon('copy',15)}复制接续摘要</button>`:''}
      </div></article>`;
  }
  async function load(){
    view.innerHTML='<div class="box empty">正在本机读取项目档案…</div>';
    const node=view.firstElementChild;
    try{
      const {cards,skipped}=await request('list');
      if(!node.isConnected)return;
      const root=document.createElement('div');
      root.innerHTML=tabs(true)+`
        <div class="work-info box">
          <div>${icon('layers',21)}<strong>按项目和环境分开记录</strong></div>
          <p>每个环境保留一份已核实的进展和下一步。更新需批准，过期后请重新核实。接续摘要会附上与当前阻碍匹配的同环境故障经验。</p>
          ${skipped?`<p class="warn">有 ${skipped} 份档案无法解析，请在记忆库检查原文。</p>`:''}
        </div>
        ${cards.length?`<div class="resume-grid">${cards.map(renderCard).join('')}</div>`:
          `<div class="box work-empty">${icon('project',32)}<h2>还没有已批准的项目档案</h2>
           <p>新建一份档案，或从近期会话选择一条摘录作为核对依据。</p>
           <p>也可以先用「指标试算」比较基线和实测值，无需保存档案。</p>
           <div><a href="#sessions">查看近期会话 ${icon('arrow',15)}</a><a href="#inbox">查看待审提议 ${icon('arrow',15)}</a></div></div>`}`;
      view.replaceChildren(root);
      root.onclick=async e=>{
        const b=e.target.closest('button');
        if(!b)return;
        const d=b.dataset;
        if('trial' in d)experiments.trial();
        if('record' in d)incidents.edit({scope:cards[d.record]});
        if('comparison' in d)experiments.history(cards[d.comparison]);
        if('create' in d)edit(null);
        if('update' in d)edit(cards[d.update]);
        if('open' in d)openNote(cards[d.open].file);
        if('brief' in d){
          const c=cards[d.brief];
          b.disabled=true;
          try{
            const now=await request('brief',{project:c.project,environment:c.environment});
            if(!b.isConnected)return;
            if(now.version!==c.version){notify('档案已变化，请刷新后再复制');return}
            try{
              await navigator.clipboard.writeText(now.text);
              notify('已复制所选项目和环境的接续摘要');
            }catch{show('接续摘要',`<div class="dialog-body"><p>请手动选择复制</p><pre>${h(now.text)}</pre></div>`)}
          }catch(err){notify(err.message)}finally{b.disabled=false}
        }
      };
    }catch(err){if(node.isConnected)node.textContent=err.message}
  }
  async function fromSession(selection){
    const session_refs=(selection.items||[selection.item]).map(m=>m.ref);
    show('生成档案草稿','<div class="empty">正在本机核对所选摘录…</div>');
    const node=modal.querySelector('.empty');
    try{
      const [draft,{cards}]=await Promise.all([
        request('draft',{session_source:selection.source,session_refs}),request('list')
      ]);
      if(!node.isConnected||!modal.open)return;
      if(!cards.length)return edit(null,draft);
      const recommended=cards.filter(c=>valid(c)&&!c.pending&&
        (selection.suggestion===c.file||['project','environment'].every(k=>draft.fill[k]===c[k]))&&
        ['project','environment'].every(k=>!draft.candidates[k].some(r=>r.reason==='明确名称'&&r.value!==c[k])));
      const target=recommended.length===1?recommended[0]:null;
      if(target)cards.sort((a,b)=>Number(b===target)-Number(a===target));
      show('选择项目和环境',`<div class="dialog-body">
        <p class="hint">${h(draft.name)} · 已选择 ${draft.items.length} 条摘录。请选择实际项目和环境，已有内容将保留。</p>
        ${['project','environment'].map(key=>{
          const names=draft.candidates[key].map(c=>h(c.value));
          return names.length?`<p class="draft-scope">${key==='project'?'项目线索':'环境线索'}　${names.join('、')}</p>`:'';
        }).join('')}
        <div class="work-options">${cards.map((c,i)=>`<button data-dest="${i}" ${c.pending?'disabled':''}>
          ${c===target?'推荐核对　':''}${h(c.project)} · ${h(c.environment)} ${pill(statusText(c),valid(c)&&!c.pending?'gray':'orange')}</button>`).join('')}</div>
        <button class="primary" data-create>${icon('plus',15)}新建其他项目或环境</button></div>`);
      modal.querySelector('[data-create]').onclick=()=>edit(null,draft);
      modal.querySelectorAll('[data-dest]').forEach(b=>b.onclick=()=>edit(cards[b.dataset.dest],draft));
    }catch(err){if(node.isConnected)node.textContent=err.message}
  }
  function edit(c,draft,seed){
    const label=(key,text,placeholder)=>`<label>${text}
      <input name="${key}" required maxlength="60" placeholder="${placeholder}" value="${h(c?.[key])}" ${c?'readonly':''}></label>`;
    const area=(key,placeholder,required=false)=>`<label>${labels[key]}${required?'':'（选填）'}
      <textarea name="${key}" rows="2" maxlength="2000" placeholder="${placeholder}" ${required?'required':''}>${h(c?.fields[key])}</textarea></label>`;
    const hasExperiment=c?.experiment||['baseline','settings','result'].some(k=>c?.fields[k]);
    show(draft?(c?'核对档案更新草稿':'核对项目档案草稿'):(c?'更新项目档案':'新建项目档案'),`<form id="entry" class="work-form">
      <div class="dialog-body">
        ${drafts.proof(draft,c)}
        <div class="work-pair">${label('project','项目名称','例如 预约服务')}${label('environment','环境名称','例如 测试环境')}</div>
        ${c?`<p class="hint">当前档案状态为「${statusText(c)}」。提交更新将重新核实所有字段，请检查仍然有效的内容。</p>`:''}
        ${area('progress','已经完成且有依据的工作',true)}
        ${area('next_step','下一步做什么，怎样确认已完成',true)}
        ${area('blockers','缺失的信息、待验证的假设或依赖')}
        <details ${c?.fields.decision?'open':''}><summary>方案与理由（选填）</summary>
          ${area('decision','最终选用了什么方案')}
          ${area('rationale','依据、约束或取舍')}
          ${area('alternatives','放弃了什么方案，原因是什么')}
        </details>
        <details ${hasExperiment?'open':''}><summary>实验记录（选填）</summary>
          ${area('baseline','对照版本、样本和原始指标')}
          ${area('settings','版本、参数、资源规模和测试方法')}
          ${area('result','实验现象、误差和待验证的解释')}
          <div data-editor></div></details>
        <div data-changes role="status"></div>
        <label class="work-confirm"><input type="checkbox" name="confirmed" required>我已核对项目、环境和所填内容</label>
        <p class="hint">请使用环境别名，不要填写凭据。批准后保存为本地快照，跳过周度模型整理。</p>
      </div>
      <footer><button type="button" data-do="close">取消</button><button class="primary" type="submit">提交审批</button></footer>
    </form>`,'wide');
    const form=modal.querySelector('form');
    if(seed){
      for(const key of ['project','environment','progress'])form.elements[key].value=seed[key]||'';
      form.querySelector('.dialog-body').insertAdjacentHTML('afterbegin','<p class="hint">来自工作台仓库的最近 3 次本地提交。请检查范围与实际结果，提交记录不能证明已经部署。</p>');
    }
    drafts.bind(form,draft,c);
    const metrics=experiments.editor(form.querySelector('[data-editor]'),c?.experiment);
    const warning=form.querySelector('[data-changes]');
    let token='';
    form.addEventListener('input',e=>{
      if(!warning.contains(e.target)&&e.target.name!=='confirmed'){
        token='';
        warning.replaceChildren();
        form.elements.confirmed.checked=false;
      }
    });
    form.onsubmit=async e=>{
      e.preventDefault();
      const data=Object.fromEntries(new FormData(form));
      data.confirmed=form.elements.confirmed.checked;
      if(token&&warning.querySelector('input')?.checked)data.ack_changes=token;
      data.experiment=metrics.read();
      if(c)data.version=c.version;
      if(draft)Object.assign(data,{session_source:draft.source,session_refs:draft.items.map(m=>m.ref)});
      const button=form.querySelector('[type="submit"]');
      button.disabled=true;
      try{
        const result=await request('propose',data);
        if(result.changes){
          if(!form.isConnected||!modal.open)return;
          token=result.key;
          warning.innerHTML=`<h3>送审前核对变化</h3>
            ${result.changes.map(r=>`<p class="journal-line"><b>${h(r.field)}</b>　${h(r.before)} → ${h(r.after)}</p>`).join('')}
            <label class="work-confirm"><input type="checkbox" required>确认以上变更，保留新值</label>`;
          warning.scrollIntoView({block:'center'});
          return;
        }
        // 复用打开的对话框。先关闭再打开可能让迟到的 close 事件取消新预览。
        notify(result.message);
        await refresh();
        if(form.isConnected&&modal.open)await proposal(result.id);
      }catch(err){notify(err.message)}finally{button.disabled=false}
    };
  }
  async function updateDaily(selected){
    const node=view.firstElementChild;
    try{
      const result=await request('list');
      if(!node?.isConnected||modal.open)return;
      const card=result.cards.find(c=>c.file===selected.file);
      if(!card||card.version!==selected.version||card.pending||!valid(card))return notify('档案状态已变化，请刷新后重试');
      edit(card);
    }catch(e){notify(e.message)}
  }
  return {tabs,load,fromSession,incidents,openNote,reviewChange:async id=>{await refresh();await proposal(id)},create:seed=>edit(null,null,seed),updateDaily};
}
