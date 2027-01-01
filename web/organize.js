export function organizer({api,h,pill,notify,show,sessions,projects,panel,alive,warning}){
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
  return [['项目识别',suggest],['记忆分层',layers],['工作偏好',preferences]];
}
