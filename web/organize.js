import {network} from './relations.js';

export function organizer({api,h,icon,pill,notify,show,sessions,projects,panel,alive,warning}){
  const request=(action,data={})=>api('organize',{action,...data});
  const fail=(node,e)=>{if(alive(node))node.textContent=e.message};
  async function suggest(){
    const node=panel('项目识别');
    try{
      const d=await request('suggest');
      if(!alive(node))return;
      node.innerHTML=`<p class="hint">近 30 天核对了 ${d.total} 组会话，有 ${d.rows.length} 组项目线索。选择一组回看原始摘录，仅勾选同一项目同一环境的内容。</p>
        ${warning(d)}
        ${d.rows.map((r,i)=>`<button class="day-thread" data-pick="${i}">
          <span class="resume-meta">${pill(({match:'已有档案',new:'名称线索',ambiguous:'需拆分'})[r.kind],r.kind==='match'?'teal':'gray')}
          ${h(r.name)} · ${h(r.time)} · ${r.count} 条</span>
          <b class="journal-line">${h([r.project,r.environment].filter(Boolean).join(' · ')||'多个可能的项目或环境')}</b>
          <small>${h(r.reason)}</small></button>`).join('')||'<p class="empty">暂未识别到项目。使用“项目：名称，环境：测试区”可以帮助识别。</p>'}
        <button class="more" data-start>手动新建档案</button>`;
      node.querySelector('[data-start]').onclick=()=>projects.create();
      node.querySelectorAll('[data-pick]').forEach(b=>b.onclick=()=>{
        const r=d.rows[b.dataset.pick];
        sessions.timeline({...r,suggestion:r.kind==='match'?r.file:''},{day:r.time.slice(0,10)});
      });
    }catch(e){fail(node,e)}
  }
  async function layers(){
    const node=panel('记忆分层');
    try{
      const d=await request('layers');
      if(!alive(node))return;
      node.innerHTML=`<p class="hint">会话线索单独保留在近 30 天时间线。工作快照超过 ${d.days} 天未核实会自动降权，归档需审批，点开可核实或查看历史版本。</p>
        ${d.skipped?`<p class="warn">${d.skipped} 个文件无法读取</p>`:''}
        <div class="journal-search"><select aria-label="用途筛选">${['全部用途','工作','经验','长期知识','偏好'].map(t=>`<option>${t}</option>`).join('')}</select></div><div data-list></div>`;
      const select=node.querySelector('select'),list=node.querySelector('[data-list]');
      function render(){
        const rows=d.rows.filter(r=>!select.selectedIndex||r.layer===select.value);
        list.innerHTML=[1,0,2].map(t=>{
          const group=rows.filter(r=>r.tier===t);
          return group.length?`<h3>${['正常参考','待复核 · 降权','已归档'][t]} · ${group.length}</h3>
            ${group.map(r=>`<button class="day-thread" data-open-layer="${h(r.file)}">
              <span class="resume-meta">${pill(r.layer,t?'gray':'teal')} ${h(r.reason)}</span>
              <span class="journal-line">${h(r.title)}</span></button>`).join('')}`:'';
        }).join('')||'<p class="empty">这一层暂时没有记忆。</p>';
        list.querySelectorAll('button').forEach(b=>b.onclick=()=>projects.openNote(b.dataset.openLayer));
      }
      select.onchange=render;
      render();
    }catch(e){fail(node,e)}
  }
  async function preferences(){
    const node=panel('工作偏好');
    try{
      const d=await request('preferences');
      if(!alive(node))return;
      node.innerHTML=`<p class="hint">近 30 天至少两组会话线索才列为建议。以下是可编辑的参考措辞，不代表已确认的习惯或授权。审批后才生效。</p>
        ${warning(d)}
        ${d.rows.map((r,i)=>{
          const label=r.pending?'待审批':r.held?'需复核':r.usable?'已启用':r.version?'已停用':r.count>=2?'建议核对':'手动设置';
          return `<details class="habit" ${r.count>=2&&!r.version?'open':''}>
            <summary>${h(r.title)}　${pill(label,r.usable?'teal':'gray')}　${r.count} 组线索</summary>
            ${r.examples.length?`<details><summary>查看本机依据</summary>${r.examples.map(m=>`<p class="journal-line">${h(m.day)} · ${h(m.name)}　${h(m.text)}</p>`).join('')}</details>`:''}
            ${r.pending?'<p class="hint">请先在收件箱处理待审提议。</p>':r.held?'<p class="hint">请在记忆库核对原文、版本和标记。</p>':
            `<form data-pref="${i}"><textarea class="journal-text" aria-label="${h(r.title)}偏好" maxlength="160" rows="2" required>${h(r.value)}</textarea>
            <label><input type="checkbox" required> 我已核对这条偏好</label>
            <div class="work-actions"><button type="submit">${r.active?'修改并送审':'启用并送审'}</button>
            ${r.active?'<button type="submit" value="off">停用并送审</button>':''}</div></form>`}
          </details>`;
        }).join('')}`;
      for(const form of node.querySelectorAll('form')){
        const r=d.rows[form.dataset.pref],input=form.querySelector('textarea'),confirm=form.querySelector('input');
        input.oninput=()=>{confirm.checked=false};
        form.onsubmit=async e=>{
          e.preventDefault();
          const active=e.submitter?.value!=='off';
          const btn=e.submitter;
          if(btn)btn.disabled=true;
          try{
            const result=await request('preference',{key:r.key,version:r.version,value:active?input.value:r.value,active,confirmed:confirm.checked});
            if(alive(node))await projects.reviewChange(result.id);
          }catch(err){notify(err.message)}finally{if(btn)btn.disabled=false}
        };
      }
    }catch(e){fail(node,e)}
  }
  async function handover(){
    const node=panel('助手交接');
    try{
      const d=await request('peers');
      if(!alive(node))return;
      if(!d.rows.length){
        node.innerHTML='<p class="empty">还没有可交接的已批准项目。请先从会话或 Git 提交起草项目档案，审批后再交接。</p><button class="more">识别项目线索</button>';
        node.querySelector('button').onclick=suggest;
        return;
      }
      node.innerHTML=`<div class="journal-search">
        <select aria-label="交接环境">${d.rows.map(r=>`<option value="${h(r.profile)}">${h(r.label)}</option>`).join('')}</select>
        <select aria-label="目标助手">${d.assistants.map(a=>`<option value="${h(a)}">${h(({codex:'Codex',opencode:'OpenCode',zcode:'ZCode'})[a])}</option>`).join('')}</select>
        </div><label><input type="checkbox"> 附上已批准的工作偏好</label>
        <p class="hint">仅在本机预览。命令可在本机 PowerShell 重读最新版本，含本机路径，请检查接收方。</p><div data-result></div>`;
      const [profile,assistant]=node.querySelectorAll('select'),target=node.querySelector('[data-result]');
      let seq=0;
      async function render(){
        const id=++seq;
        const args={profile:profile.value,assistant:assistant.value,preferences:node.querySelector('input').checked};
        target.textContent='正在核对当前版本…';
        try{
          const d=await request('handover',args);
          if(id!==seq||!alive(node))return;
          target.innerHTML=`<p class="hint">内容指纹　${h(d.fingerprint.slice(0,12))}</p>
            <textarea readonly class="journal-text" rows="8" aria-label="交接摘要">${h(d.text)}</textarea>
            <button class="primary" data-key="text">复制摘要</button>
            <details class="habit"><summary>本机 PowerShell 命令</summary>
              <textarea readonly class="journal-text" rows="4" aria-label="交接命令">${h(d.command)}</textarea>
              <button class="more" data-key="command">复制命令</button></details>`;
          for(const b of target.querySelectorAll('button'))b.onclick=async()=>{
            try{
              const now=await request('handover',args);
              if(id!==seq||!alive(node))return;
              if(d.fingerprint!==now.fingerprint||d.version!==now.version){
                notify('资料有变化，请重新核对');
                return render();
              }
              try{await navigator.clipboard.writeText(now[b.dataset.key]);notify('已复制到剪贴板')}
              catch{b.previousElementSibling.select();notify('请手动复制选中的内容')}
            }catch(err){if(id===seq)target.textContent=err.message}
          };
        }catch(err){if(id===seq)target.textContent=err.message}
      }
      node.onchange=render;
      await render();
    }catch(e){fail(node,e)}
  }
  async function quality(){
    const node=panel('质量检查');
    try{
      const {summary:s,findings,trend,failed}=await request('quality');
      if(!alive(node))return;
      const search=s.search;
      const dots=[...trend,{date:s.date,total:findings.length}],max=Math.max(1,...dots.map(d=>d.total));
      node.innerHTML=`<div class="resume-meta">${pill(s.notes+' 条记忆','teal')} ${s.ready} 个项目可接续 · ${s.held} 个暂缓</div>
        <h3>待核对 · ${findings.length} 项</h3>
        <div class="quality-history">${dots.map(d=>`<div><b>${d.total}</b>
          <i style="height:${Math.max(2,42*d.total/max)}px"></i><small>${h(d.date.slice(5))}</small></div>`).join('')}</div>
        <p class="hint">今天为实时检查结果，之前为当日首次检查的记录。${failed?'最近一次自动检查失败，请检查报告目录。':''}</p>
        <p class="hint">${!search.available?'检索统计暂不可用':!search.requests?'近 7 天暂无可用的网页或命令行检索记录。':
        `近 7 天共 ${search.requests} 次检索 · ${search.empty} 次无结果 · ${search.irrelevant} 次不相关反馈`}</p>
        ${findings.map(f=>`<article class="day-thread">${pill(f.kind,'orange')}<p class="journal-line">${h(f.why)}</p>
          <div class="work-actions">${f.targets.map(t=>`<button data-quality="${h(t.file)}">${h(t.title)}</button>`).join('')}</div></article>`).join('')||
          '<p class="empty">本次检查未发现需要处理的项目。</p>'}`;
      node.querySelectorAll('[data-quality]').forEach(b=>b.onclick=()=>projects.openNote(b.dataset.quality));
    }catch(e){fail(node,e)}
  }
  return [['工作关系图',()=>network({request,panel,h,pill,icon,projects,alive})],['质量检查',quality],['项目识别',suggest],['助手交接',handover],['记忆分层',layers],['工作偏好',preferences]];
}
