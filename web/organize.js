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
  return [['项目识别',suggest]];
}
