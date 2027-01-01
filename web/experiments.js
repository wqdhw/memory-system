export function makeExperiments({request,modal,h,icon,pill,show,notify}){
  const directions={higher:'越高越好',lower:'越低越好'};
  const labels={better:'改善',worse:'退步',equal:'持平',skipped:'未比较'};
  const tones={better:'teal',worse:'red',equal:'blue',skipped:'gray'};
  const example={protocol:'演示数据 · 固定样本 · 并发 16',metrics:[
    {name:'P95 延迟',unit:'ms',direction:'lower',baseline:'120',value:'88'},
    {name:'吞吐量',unit:'条/秒',direction:'higher',baseline:'930',value:'980'},
    {name:'命中率',unit:'%',direction:'higher',baseline:'95.2',value:'94.7'}
  ]};
  function row(m={}){
    const input=(k,name,limit,placeholder)=>`<label>${name}<input data-field="${k}" maxlength="${limit}" value="${h(m[k])}" placeholder="${placeholder}" ${k==='baseline'?'':'required'}></label>`;
    return `<div class="exp-line">
      ${input('name','指标名称',50,'P95 延迟')}
      ${input('unit','单位',20,'ms')}
      <label>优化方向<select data-field="direction" required>
        <option value="">请选择</option>${Object.entries(directions).map(([v,label])=>`<option value="${v}" ${m.direction===v?'selected':''}>${label}</option>`).join('')}
      </select></label>
      ${input('baseline','基线值',32,'选填')}
      ${input('value','实测值',32,'如 88')}
      <button type="button" class="iconbtn" data-remove aria-label="移除此指标" title="移除此指标">${icon('close',16)}</button></div>`;
  }
  function results(data){
    const format=(v,u)=>v?`${h(v)} <small>${h(u)}</small>`:'—';
    const counts=Object.keys(labels).map(k=>pill(labels[k]+' '+data.counts[k],tones[k])).join('');
    const rows=data.rows.map(r=>`<tr>
      <th scope="row">${h(r.name)}<small>${h(directions[r.direction])}</small></th>
      <td>${format(r.reference,r.ref_unit)}</td><td>${format(r.value,r.unit)}</td>
      <td>${r.reason?'—':`${format(r.delta,r.delta_unit)}<small>${h(r.relative??'基线非正，省略相对值')}</small>`}</td>
      <td>${pill(labels[r.status],tones[r.status])}${r.reason?`<small>${h(r.reason)}</small>`:''}</td></tr>`).join('');
    return `<div class="exp-score">${counts}</div>
      <div class="exp-table"><table aria-label="实验指标对比">
      <thead><tr><th>指标</th><th>${data.prior_protocol?'历史实测':'基线'}</th><th>当前实测</th><th>变化量 / 相对变化</th><th>判断</th></tr></thead>
      <tbody>${rows}</tbody></table></div>
      <p class="hint">按所选方向判断数值变化，不代表统计显著性。百分比指标的绝对变化以百分点表示。</p>`;
  }
  function editor(container,initial,trial=false){
    let revision=0;
    container.innerHTML=`<section class="exp-edit">
      <div class="exp-top"><strong>量化指标</strong>
        ${trial?'<button type="button" data-example>填入示例</button>':''}
        <button type="button" data-add>${icon('plus',15)}添加指标</button></div>
      <div data-group>
        <label>测试条件<input data-protocol maxlength="160" placeholder="固定的样本、并发数和测试时长" value="${h(initial?.protocol)}"></label>
        <small>同组指标使用相同条件。变动的参数请另记在实验配置里。百分比请填 95.2，单位填 %。</small>
        <div data-lines>${(initial?.metrics||(trial?[{}]:[])).map(row).join('')}</div>
        <button type="button" class="exp-preview" data-calculate>${icon('observe',15)}${trial?'计算对比':'预览基线对比'}</button>
      </div>
      <p data-off class="hint">${initial?'已移除全部指标，提交并批准后将从当前档案移除。':'可选填延迟、吞吐量、命中率等指标。可保留空白基线，之后和历史版本比较。'}</p>
      <div aria-live="polite" data-output></div></section>`;
    const find=s=>container.querySelector(s);
    const protocol=find('[data-protocol]'), lines=find('[data-lines]'), output=find('[data-output]');
    function changed(){
      revision++;
      const n=lines.children.length;
      find('[data-add]').disabled=n>=10;
      find('[data-group]').hidden=!n;
      find('[data-off]').hidden=!!n;
      protocol.required=!!n;
      output.replaceChildren();
    }
    const read=()=>lines.children.length?{
      protocol:protocol.value.trim(),
      metrics:[...lines.children].map(el=>Object.fromEntries([...el.querySelectorAll('[data-field]')].map(e=>[e.dataset.field,e.value.trim()])))
    }:null;
    container.addEventListener('input',changed);
    find('[data-add]').onclick=()=>{
      lines.insertAdjacentHTML('beforeend',row());
      changed();
      lines.lastElementChild.querySelector('input').focus();
    };
    lines.onclick=e=>{
      const remove=e.target.closest('[data-remove]');
      if(remove){remove.closest('.exp-line').remove();changed()}
    };
    async function calculate(){
      for(const f of container.querySelectorAll('input,select'))if(!f.reportValidity())return;
      const seq=++revision;
      output.textContent='正在计算…';
      try{
        const result=await request('calculate',{experiment:read()});
        if(seq!==revision||!output.isConnected)return;
        output.innerHTML=results(result);
        output.scrollIntoView({block:'nearest'});
      }catch(err){if(seq===revision)output.textContent=err.message}
    }
    find('[data-calculate]').onclick=calculate;
    if(trial)find('[data-example]').onclick=()=>{
      if(protocol.value||[...lines.querySelectorAll('[data-field]')].some(e=>e.value)){
        notify('已填写内容，示例不会覆盖当前输入');return;
      }
      protocol.value=example.protocol;
      lines.innerHTML=example.metrics.map(row).join('');
      changed();calculate();
    };
    changed();
    return {read,calculate};
  }
  function trial(){
    show('实验指标试算',`<form id="entry" autocomplete="off"><div class="dialog-body">
      <p class="hint">仅在本机计算。关闭窗口即清空，本次输入不会创建档案或提议。</p>
      <div data-editor></div></div><footer><button type="button" data-do="close">关闭试算</button></footer></form>`,'wide');
    const form=modal.querySelector('form');
    modal.addEventListener('close',()=>form.remove(),{once:true});
    const model=editor(form.querySelector('[data-editor]'),null,true);
    form.onsubmit=e=>{e.preventDefault();if(model.read())model.calculate()};
  }
  function history(card){
    show('实验对比',`<div class="dialog-body exp-history"><h3>${h(card.project)} · ${h(card.environment)}</h3>
      <p class="hint">仅使用该项目和环境的记录。请核对测试条件与参数。</p>
      <label>选择对照<select data-ref><option value="">本次手填基线</option></select></label>
      <div data-report aria-live="polite"></div></div>`,'wide');
    const select=modal.querySelector('[data-ref]'), output=modal.querySelector('[data-report]');
    let seq=0;
    async function load(){
      const current=++seq;
      output.textContent='正在读取指标…';
      try{
        const report=await request('experiments',{project:card.project,environment:card.environment,version:card.version,reference:select.value});
        if(!output.isConnected||seq!==current)return;
        select.innerHTML='<option value="">本次手填基线</option>'+report.runs.map(r=>
          `<option value="${h(r.key)}">${h(r.time)} · ${h(r.label||r.protocol)} · ${h(r.key.slice(0,8))}</option>`).join('');
        select.value=report.reference;
        const noteLabels={baseline:'实验基线',settings:'实验配置',result:'实验结果'};
        const details=Object.entries(report.notes).map(([k,v])=>`
          <tr><th scope="row">${noteLabels[k]}</th>${report.reference?`<td>${h(v.previous||'—')}</td>`:''}<td>${h(v.current||'—')}</td></tr>`).join('');
        output.innerHTML=`${report.pending?'<p class="warn">待审变更未计入此次对比。</p>':''}
          ${report.runs.length?'':'<p class="hint">暂无其他已批准的指标版本。</p>'}
          <p><b>测试条件</b>　${h(report.protocol)}</p>
          ${report.prior_protocol&&report.prior_protocol!==report.protocol?`<p class="warn">对照条件不同，已跳过数值判断。对照为 ${h(report.prior_protocol)}</p>`:''}
          ${results(report)}
          ${details?`<div class="exp-table exp-notes"><table><thead><tr><th>记录</th>${report.reference?'<th>对照版本</th>':''}<th>当前版本</th></tr></thead><tbody>${details}</tbody></table></div>`:''}
          <button type="button" class="exp-preview" data-copy>${icon('copy',15)}复制对比结果</button>`;
        output.querySelector('[data-copy]').onclick=async()=>{
          try{await navigator.clipboard.writeText(report.text);notify('已复制当前对比结果')}
          catch{show('对比结果',`<div class="dialog-body"><pre>${h(report.text)}</pre></div>`)}
        };
      }catch(err){if(current===seq)output.textContent=err.message}
    }
    select.onchange=load;
    load();
  }
  return {editor,trial,history};
}
