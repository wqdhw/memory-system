// 只展示服务端从选中摘录得到的候选。未送审的内容随表单关闭而丢弃。
export function makeDrafts({h,icon,pill,notify}){
  const names={project:'项目名称',environment:'环境名称',progress:'已确认进展',next_step:'下一步',blockers:'待核实与阻碍'};

  function proof(draft,existing){
    if(!draft)return '';
    const count=Object.values(draft.candidates).flat().length;
    const filled=existing?0:Object.keys(draft.fill).length;
    const mismatch=existing&&['project','environment'].some(key=>
      draft.candidates[key].some(row=>row.reason==='明确名称'&&row.value!==existing[key]));
    const notice=existing?'保留原档案内容。下方建议可手动追加，请核对项目和环境。':
      filled?`已预填 ${filled} 项，请逐项核对。`:count?'点击字段下的建议即可填入。':'没有明确的填写建议，请参考下方摘录手动填写。';
    return `<div class="resume-proof draft-proof">
      <div class="resume-meta">${pill(draft.name,'teal')}<strong>${draft.items.length} 条摘录 · ${count} 项候选</strong></div>
      <p>${notice} 历史请求不代表工作已完成。</p>
      ${mismatch?'<p class="warn">所选摘录中的名称与目标档案不一致。请核对项目与环境，如有误请取消并重新选择。</p>':''}
      ${draft.warnings.map(msg=>`<p class="warn">${h(msg)}</p>`).join('')}
      <details ${!count||draft.items.length===1?'open':''}><summary>核对所选摘录</summary>
        ${draft.items.map((m,i)=>`<div class="draft-source">
          <small>摘录 ${i+1} · ${h(m.time)}</small><p>${h(m.text)}</p></div>`).join('')}
      </details>
      <small>送审时所有勾选的摘录都将留在本机提议中，包括未采用的建议所对应的摘录。只有表单字段会写入批准后的档案。</small>
    </div>`;
  }

  function bind(form,draft,existing){
    if(!draft)return;
    const confirm=form.elements.confirmed;
    for(const [key,label] of Object.entries(names)){
      const input=form.elements[key], candidates=draft.candidates[key];
      if(!input||input.readOnly||!candidates.length)continue;
      if(!existing&&draft.fill[key])input.value=draft.fill[key];
      const list=document.createElement('div');
      list.className='draft-options';
      list.setAttribute('role','group');
      list.setAttribute('aria-label',label+'候选');
      const field=input.closest('label');
      const wrap=document.createElement('div');
      wrap.className='draft-field';
      field.replaceWith(wrap);
      wrap.append(field,list);
      const single=input.tagName==='INPUT';
      function render(){
        const current=input.value.trim();
        list.innerHTML=candidates.map((row,i)=>{
          const selected=current.split('\n').some(v=>v.trim()===row.value);
          const locked=single&&current;
          const verb=selected?'已填入':locked?'清空后可用':current?'追加':'填入';
          return `<button type="button" data-pick="${i}" ${selected||locked?'disabled':''}
              class="${selected?'is-used':''}" aria-label="${h(verb+' · '+label+' · 摘录 '+(row.index+1)+' · '+row.value)}">
            <span><small>摘录 ${row.index+1} · ${h(row.reason)}</small>${!selected?`<span>${h(row.value)}</span>`:''}</span>
            <b>${selected?icon('check',14):''}${verb}</b></button>`;
        }).join('');
      }
      list.onclick=e=>{
        const b=e.target.closest('button[data-pick]');
        if(!b||b.disabled)return;
        const value=candidates[b.dataset.pick].value;
        const text=[input.value.trimEnd(),value].filter(Boolean).join('\n');
        if(text.length>input.maxLength)return notify('超出字段长度，请先精简现有内容');
        input.value=text;
        input.dispatchEvent(new Event('input',{bubbles:true}));
        input.focus();
      };
      input.addEventListener('input',render);
      render();
    }
    form.addEventListener('input',e=>{if(e.target!==confirm)confirm.checked=false});
  }
  return {proof,bind};
}
