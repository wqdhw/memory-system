// 观察数据只在进入页面或手动刷新时读取。历史题目来自匹配的本机题集。
export function makeObserver({view,api,h,icon,pct,pill,show,notify,refresh,runHealth,openSearch,openNote,ratingsSummary}){
  let data,loading=0,repairing=false;
  const tags={title:'标题或文件名',description:'摘要',body:'正文',exact:'完整短语',related:'中英词表扩展',semantic:'语义相近'};
  const fields=r=>r.fields.map(f=>tags[f]).join(' · ');
  const fmtMs=ms=>ms==null?'—':ms<1?'< 1 ms':ms.toFixed(1)+' ms';
  const title=(text,side='')=>`<div class="o-head"><h2>${text}</h2>${side}</div>`;
  const smallStat=(name,v)=>`<div><small>${name}</small><b>${v}</b></div>`;
  const marker=(ok,yes,no)=>pill(ok?yes:no,ok?'teal':'orange');

  const labels={lexical:'全文',semantic:'语义',hybrid:'混合'};
  const groups={original:'原题',named:'带名称改写',weak:'弱改写',english:'英文',negative:'虚构编号',additional:'额外改写',other:'无关问题'};
  let working='',segment='';
  const cell=(value,total,color)=>total?`<div class="mix-score ${color}"><div><i style="width:${100*value/total}%"></i></div><b>${value}<small> / ${total}</small></b></div>`:'—';

  function compareCard(info,run,busy){
    const active=working||busy, canBuild=info.installed;
    const mark=info.ready?pill('已同步','teal'):pill(info.error?'检查失败':canBuild?'待同步':'未安装','orange');
    const status=info.error||(!canBuild?'请在项目目录运行 python -m lib.fetch_model 下载并校验模型':
      `${info.synced} / ${info.total} 条记忆 · ${info.chunks} 个正文片段 · 不含索引页`);
    const tools=`<div class="mix-tools">${canBuild?`<button data-obs="semantic" ${active?'disabled':''}>${icon('refresh',15)}${working==='semantic'?'同步中…':'同步语义索引'}</button>`:''}
      <button class="primary" data-obs="compare" ${active||!info.ready?'disabled':''}>${icon('observe',16)}${working==='compare'?'对比中…':'运行对比'}</button></div>`;
    const report=run?`
      ${!run.current?'<p class="warn">这是历史成绩。语料、题集或索引有变化，建议重新对比。</p>':''}
      ${run.ignored?'<p class="warn">扩展题与当前原题版本不符，本次仅评估原题。</p>':''}
      ${scoreTable(run.total,run.median)}
      <div class="mix-bottom"><small>${h(run.time.slice(5,16))} · ${run.total.count} 道有答案题 · ${run.total.negatives} 道无答案题 · 预加载后单次排序中位耗时</small>
      <button class="more" data-obs="details">分组与逐题排名 ${icon('right',15)}</button></div>`:
      `<p class="hint">${info.ready?'使用同一份题集与语料对比三种检索方式。':'索引未就绪时，搜索会自动使用全文检索。'}</p>`;
    return `<section class="box o-box mix"><div class="mix-head"><div><div class="mix-title"><h2>多语言检索对比</h2>${mark}</div>
        <small>MiniLM · INT8　${h(status)}</small></div>${tools}</div>${report}</section>`;
  }

  function scoreTable(total,times){
    return `<div class="mix-grid ${times?'':'mix-group'}">
       <span>检索方式</span><span>首位命中</span><span>前三命中</span><span>正确留空</span>${times?'<span>耗时</span>':''}
       ${['lexical','semantic','hybrid'].map((key,i)=>{
          const val=total.modes[key],color=['blue','purple','teal'][i];
          return `<strong class="${color}"><i></i>${labels[key]}</strong>${cell(val.top1,total.count,color)}${cell(val.top3,total.count,color)}${cell(val.empty,total.negatives,color)}
          ${times?`<span class="millis">${times[key].toFixed(1)} ms</span>`:''}`;
       }).join('')}</div>`;
  }

  function details(){
    const run=data.comparison;
    const menu=Object.keys(run.groups).map(k=>`<option value="${h(k)}">${groups[k]}</option>`).join('');
    show('检索对比详情',`<div class="dialog-body"><div class="mix-title">
      <select id="mix-filter" aria-label="题目分组"><option value="">全部题目</option>${menu}</select>
      <small>${h(run.time)} · ${h(run.algorithm)}</small></div>
      <div id="mix-rows"></div></div>`,'wide');
    const dropdown=document.querySelector('#mix-filter');
    dropdown.value=segment in run.groups?segment:'';
    dropdown.onchange=()=>{
      segment=dropdown.value;
      const part=segment?run.groups[segment]:run.total;
      const cases=run.rows.filter(r=>!segment||r.group===segment);
      const result=(r,k)=>r.negative?(r[k]?pill('返回 '+r[k]+' 条','orange'):pill('留空','teal')):
        r[k]===1?pill('第 1 名','teal'):r[k]?'第 '+r[k]+' 名':pill('未找到','orange');
      document.querySelector('#mix-rows').innerHTML=scoreTable(part)+
        `<p class="hint">无答案题按是否返回空列表评估。检索耗时不含加载模型、读取文件和网络传输。</p>
        <div class="mix-lines"><div><b>题目</b><b>全文</b><b>语义</b><b>混合</b></div>
        ${cases.map((r,i)=>`<div><span><small>${groups[r.group]} · ${i+1}</small>${h(r.q||'原题集已变更')}</span>
           ${Object.keys(labels).map(k=>`<span>${result(r,k)}</span>`).join('')}</div>`).join('')}</div>`;
    };
    dropdown.onchange();
  }

  async function job(kind){
    if(working)return;
    working=kind;
    const buttons=view.querySelectorAll('.mix-tools button');
    buttons.forEach(b=>{b.disabled=true;if(b.dataset.obs===kind)b.textContent=kind==='compare'?'对比中…':'同步中…'});
    try{
      const r=await api(kind,{});
      notify(kind==='compare'?'检索对比已完成':`语义索引已同步，更新 ${r.rebuilt} 条记忆`);
    }catch(e){notify(e.message)}
    finally{working='';await refresh()}
  }

  function indexCard(db){
    if(db.error)return `<section class="box o-box">${title('索引一致性')}<p class="warn">${h(db.error)}</p></section>`;
    const pending=db.issues.length,extra=db.extra.length, flag=pending||extra;
    const status=!flag?'已同步':pending?pending+' 项待同步':'有库外记录';
    return `<section class="box o-box">
      ${title('索引一致性',pill(status,flag?'orange':'teal'))}
      <div class="o-index">
        <div class="o-ring ${flag?'orange':'teal'}" style="--coverage:${db.total?db.ready/db.total*100:0}%">
          <span>${db.ready}<small>/ ${db.total}</small></span>
        </div>
        <div class="o-counters">${smallStat('索引实体',db.entities)}${smallStat('全文块',db.fts)}${smallStat('向量块',db.vectors)}</div>
      </div>
      <p class="hint">含索引页。核对文件校验值、全文记录和向量行是否齐全。</p>
      ${db.issues.map(r=>`<div class="o-issue"><b>${h(r.file)}</b> ${h(r.reasons.join('、'))}</div>`).join('')}
      ${extra?`<details><summary>项目内另有 ${extra} 个文件未参与校验</summary>${db.extra.map(h).join('、')}</details>`:''}
      ${pending?`<button class="test" data-obs="repair" ${repairing?'disabled':''}>${icon('refresh',16)}${repairing?'正在同步…':'仅同步异常文件'}</button>`:''}
    </section>`;
  }

  function benchmark(history,checking,db){
    const r=history.find(x=>x.same_suite);
    const action=`<button data-obs="test" class="more" ${checking?'disabled':''}>${icon('health',16)}${checking?'正在执行…':'运行体检'}</button>`;
    return `<section class="box o-box">
      ${title('基础检索体检',action)}
      ${r?`<div class="o-meters">${[['本地全文 · 首位',r.local1,'teal'],['Basic Memory · 首位',r.recall1_real,'blue'],['Basic Memory · 前三',r.recall3,'purple']].map(([label,v,t])=>
         `<div class="${t}"><span>${label}</span><div><i style="width:${v||0}%"></i></div><b>${pct(v)}</b></div>`).join('')}</div>
        <p class="hint">${h(r.time.slice(5,16))} · ${r.total} 题 · Basic Memory 已排除索引页 · 失败 ${r.errors} 题</p>
        ${!r.index?'<p class="warn">本次体检未记录索引版本，建议重测。</p>':r.index!==db.signature?'<p class="warn">索引版本与这次体检不同，建议重测。</p>':''}`:
        '<p class="o-blank">当前题集尚无成绩，运行体检后可对比检索效果。</p>'}
    </section>`;
  }

  function choices(event,position,selected){
    return `<div class="o-feedback" role="group" aria-label="仅评价本次匹配" data-event="${h(event)}" data-position="${position}">
      ${[['useful','有用'],['irrelevant','不相关']].map(([k,v])=>`<button type="button" aria-pressed="${selected===k}" data-rate="${k}">${v}</button>`).join('')}
    </div>`;
  }
  async function rate(el){
    const group=el.closest('.o-feedback'), value=el.getAttribute('aria-pressed')==='true'?'clear':el.dataset.rate;
    const {event,position}=group.dataset;
    if(group.dataset.busy)return;
    group.dataset.busy='1';
    try{
      await api('feedback',{event,position:Number(position),value});
      group.querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.rate===value)));
      if(location.hash==='#observe')await load(true);
      notify(value==='clear'?'已撤销反馈':'已记录本次匹配反馈');
    }catch(e){notify(e.message)}finally{delete group.dataset.busy}
  }

  function logCard(t,ratings){
    const rows=t.recent.map(r=>{
      const first=r.top[0], name=first?.file|| (first?'原文件已移走':'无结果');
      return `<details class="o-trace" data-id="${r.id}">
        <summary>${pill(r.channel==='web'?'网页':'CLI',r.channel==='web'?'teal':'purple')}<small>${h(r.time.slice(5,16))} · ${labels[r.mode]||"全文"}${r.fallback?"（回退）":""}</small>
          <b>${h(name)}</b><small>${r.count} 条 · ${h(fmtMs(r.ms))}</small>${icon('right',14)}</summary>
        <div class="o-trace-body"><small>事件 ${h(r.id.slice(0,8))} · ${first?'按检索排名排列，最多展示前 5 条':'未返回匹配记忆'}</small>
        ${r.top.map((m,i)=>`<div class="o-result">
          <span>${i+1}</span><div>${m.file?`<button data-record="${h(m.file)}">${h(m.file)}</button>`:'已移走'}
          <small>${h(fields(m))} · ${m.score.toFixed(2)} 分 ${m.opened?' · 已打开':''}</small></div>
          ${choices(r.id,i,m.feedback)}</div>`).join('')}</div></details>`;
    }).join('');
    const max=Math.max(...Object.values(t.days),1);
    return `<section class="box o-box o-log">
      ${ratingsSummary(ratings)}
      ${title('检索记录',pill('近 7 天','gray'))}
      <div class="o-stats">
        ${smallStat('请求',t.count)}${smallStat('无结果',t.empty)}${smallStat('耗时 P95',h(fmtMs(t.p95)))}${smallStat('有用 / 不相关',t.useful+' / '+t.irrelevant)}
      </div>
      ${t.count?`<div class="o-bars">${Object.entries(t.days).map(([day,n])=>`<div><span>${n}</span><i style="height:${Math.max(2,40*n/max)}px"></i><small>${day.slice(5)}</small></div>`).join('')}</div>
        <p class="hint">网页 ${t.web} 次 · CLI ${t.cli} 次 · 回退 ${t.fallbacks} 次 · 打开 ${t.opened} 个候选 · 最近 ${t.recent.length} 次请求</p>${rows}`:
        `<div class="o-blank">${icon('search',25)}<b>最近还没有检索记录</b><p>用工作台或 recall.py 搜索后，可在这里查看候选排名和耗时。</p><button data-obs="search" class="more">搜索记忆 ${icon('arrow',15)}</button></div>`}
      <p class="hint o-end">只统计本机网页和 CLI 的检索请求，不含直接 MCP 调用。打开与反馈分开统计，同一问题再次检索时，近 30 天对同版本的“有用”和“不相关”会调整前五条顺序。离线评测不使用个人反馈。</p>
    </section>`;
  }

  function historyCard(history){
    return `<section class="box o-box"><div class="o-head"><h2>体检历史</h2><small>近 90 天 · 最近 ${history.length} 次</small></div>
      ${history.length?`<div class="o-history">
        <div class="o-history-head"><span>时间</span><span>全文首位</span><span>去索引前三</span><span></span></div>
        ${history.map((r,i)=>`<button data-run="${i}"><span>${h(r.time.slice(5,16))}<small>${r.same_suite?(r.version==='导入'?'旧版记录':r.total+' 题'):'其他题集'} · ${r.ready==null?'未校验':r.ready+'/'+r.files+' 同步'}</small></span>
          <b>${pct(r.local1)}</b><b>${pct(r.recall3)}</b>${icon('right',14)}</button>`).join('')}</div>`:emptyHistory()}
      <p class="hint o-end">点击记录查看逐题排名和相对上一次同题集的变化。</p></section>`;
  }
  function emptyHistory(){return '<p class="o-blank">暂无记录</p>'}
  function showRun(i){
    const r=data.history[i],prev=data.history.slice(i+1).find(p=>p.suite===r.suite);
    const label=(n,key)=>{const before=prev?.[key],diff=before!=null&&n!=null?n-before:null;
      return diff===null?'':`<small>${diff>0?'+':''}${diff} 个百分点</small>`};
    const change=(a,b)=>a===b?'':a?pill('新增命中','teal'):pill('退步','orange');
    show('体检详情',`<div class="dialog-body">
      <p>${h(r.time)} · ${r.total} 题 · ${r.errors} 题失败 ${r.seconds!=null?' · '+r.seconds+' 秒':''}</p>
      <small>${r.algorithm==='lexical-bilingual-1'?'本地全文 + 中英词表':'本地全文'}　题集 ${h(r.suite.slice(0,8))}　索引 ${h(r.index||'未记录')}　${r.ready!=null?r.ready+'/'+r.files+' 项已同步':''}</small>
      <div class="scores">${[['全文首位','local1'],['原始首位','recall1'],['去索引首位','recall1_real'],['去索引前三','recall3']].map(([name,key])=>`<div>${name}<strong>${pct(r[key])}</strong>${label(r[key],key)}</div>`).join('')}</div>
      <small>${prev?'对比 '+h(prev.time)+' 的同题集成绩':'没有更早的同题集成绩'}。去索引排名按笔记去重，执行失败项不计入 Basic Memory 命中率。</small>
      ${r.cases.map((c,j)=>{
        const was=prev?.cases[j];
        return `<div class="o-case"><b>${j+1}. ${h(c.q||'原题集已变更')}</b>
          <div class="tags">${marker(c.local,'全文命中','全文未命中')}${was?change(c.local,was.local):''}
          <small>Basic Memory 去索引 ${c.failed?'执行失败':c.rank?'第 '+c.rank+' 名':'未找到'}${was&&!c.failed&&!was.failed?'　上次 '+(was.rank?'第 '+was.rank+' 名':'未找到'):''}</small></div></div>`;
      }).join('')}</div>`,'wide');
  }
  async function load(keep=false){
    const id=++loading;
    if(!keep)view.innerHTML='<div class="empty">正在核对本地索引…</div>';
    try{
      const next=await api('observations');
      if(id!==loading||location.hash!=='#observe')return;
      const opened=[...view.querySelectorAll('details[open]')].map(d=>d.dataset.id);
      data=next;
      view.innerHTML=`<div class="observatory">
        ${indexCard(next.db)}${benchmark(next.history,next.checking,next.db)}${compareCard(next.semantic,next.comparison,next.checking)}${logCard(next.traces,next.ratings)}${historyCard(next.history)}
        </div><p class="o-policy">检索事件在本机保留 30 天，体检成绩保留 90 天。观测库不保存查询原文、文件名或记忆正文。</p>`;
      if(keep)view.querySelectorAll('.o-trace').forEach(d=>d.open=opened.includes(d.dataset.id));
    }catch(e){if(id===loading&&location.hash==='#observe')view.innerHTML=`<div class="empty">${h(e.message)}</div>`}
  }
  async function repair(btn){
    if(repairing)return;
    repairing=true;btn.disabled=true;btn.textContent='正在同步…';
    try{
      const db=await api('repair',{});
      notify(db.error||db.warning||(db.issues?.length?'部分文件仍未同步':'索引校验通过'));
    }catch(e){notify(e.message)}finally{repairing=false;await refresh()}
  }
  view.addEventListener('click',e=>{
    const btn=e.target.closest('button');if(!btn)return;
    if(btn.dataset.run!==undefined)showRun(Number(btn.dataset.run));
    if(btn.dataset.obs==='details')details();
    if(['compare','semantic'].includes(btn.dataset.obs))job(btn.dataset.obs);
    if(btn.dataset.obs==='repair')repair(btn);
    if(btn.dataset.obs==='test')runHealth();
    if(btn.dataset.obs==='search')openSearch();
    if(btn.dataset.record)openNote(btn.dataset.record);
    if(btn.dataset.rate)rate(btn);
  });
  return {load,choices,rate,fields};
}
