import {makeJournal} from './journal.js';

export function makeDaily({api,view,h,pill,icon,show,notify,projects,sessions}){
  const journal=makeJournal({api,h,pill,icon,notify,show,sessions,projects});
  let chosenDay,chosenOn;
  function dateLabel(iso){
    const d=new Date(iso+'T12:00:00');
    return `${d.getMonth()+1} 月 ${d.getDate()} 日　周${'日一二三四五六'[d.getDay()]}`;
  }

  function banner(stats){
    const count=stats.inbox.pending_n, review=stats.ratings?.review;
    const hints=[count?count+' 条待审批':'',review?review+' 条手动待复核':''].filter(Boolean);
    return `<a class="box day-banner" href="#today">
      <span class="day-symbol">${icon('calendar',23)}</span>
      <span class="day-caption"><b>今日接续</b><small>${h(dateLabel(stats.now.slice(0,10)))}</small></span>
      <span class="day-intro">${h(hints.join('　')||'回看上次会话，核对项目阻碍和下一步')}</span>
      <span class="day-link">开始工作 ${icon('arrow',16)}</span></a>`;
  }

  function card(c,i){
    return `<article class="day-project box">
      <div class="work-name"><h2>${h(c.project)}</h2>${pill(c.environment,'purple')}<small>${h(c.verified)} 核实</small></div>
      <dl><dt>已确认进展</dt><dd>${h(c.progress)}</dd>
        ${c.decision?`<dt>采用方案</dt><dd>${h(c.decision)}</dd><dt>选择理由</dt><dd>${h(c.rationale)}</dd>`:''}
        ${c.blockers?`<dt class="day-blocked">待核实与阻碍</dt><dd>${h(c.blockers)}</dd>`:''}
        <dt>下一步</dt><dd class="day-next">${h(c.next_step)}</dd></dl>
      ${projects.incidents.related(c.incidents)}
      <div class="work-actions"><button data-handoff="${i}">${icon('copy',15)}复制接续提示</button>
        <button data-update-day="${i}">${icon('edit',15)}更新进展</button>
        <button data-note="${h(c.file)}">${icon('clock',15)}原文与反馈</button></div>
      </article>`;
  }

  function showBoard(root,data){
    const box=root.querySelector('[data-board]');
    const {ready,held,skipped}=data;
    root.classList.toggle('day-start',!ready.length);
    root.querySelector('.day-head h2').textContent=dateLabel(data.today);
    root.querySelector('[data-counts]').innerHTML=`<b>${ready.length}</b> 可接续　<b>${data.blocked}</b> 有阻碍　<b>${held.length}</b> 待确认`;
    const heldRows=held.map(c=>`<div class="day-held">
      <div><strong>${h(c.project)} · ${h(c.environment)}</strong><small>${h(c.reason)}</small></div>
      ${c.pending?'<a class="more" href="#inbox">查看审批</a>':`<button class="more" data-note="${h(c.file)}">查看原文</button>`}
    </div>`).join('');
    box.innerHTML=`${ready.length?`<h2 class="day-section">项目进展 <small>有阻碍的项目排在前面</small></h2>
      ${ready.map(card).join('')}
      <p class="hint">每次只复制一个项目环境的进展、决策、阻碍和下一步。如有排障线索，仅附标题与核实日期。分享前请检查内容。</p>`:
      `<section class="box day-onboard"><span class="day-symbol">${icon('project',23)}</span>
        <h2>${held.length||skipped?'当前没有可直接接续的档案':'从一条已核实的进展开始'}</h2>
        <p>${held.length||skipped?'请先核对下方档案。待审或未核实的内容不会写入今日提示。':'打开一条会话，勾选相关摘录，点「生成档案草稿」。核对项目、环境、进展和下一步，审批后即可在这里接续。'}</p>
        <button class="primary" data-new-day>${icon('plus',15)}新建项目档案</button>
        <button class="more" data-git-day>从本工作台的 Git 提交起草</button></section>`}
      ${held.length||skipped?`<section class="box day-hold"><div class="section-head"><h2>待确认</h2>
          <a class="more" href="#projects">管理档案 ${icon('arrow',15)}</a></div>
          ${heldRows}${skipped?`<p class="warn">${skipped} 份档案无法解析，请到记忆库核对原文。</p>`:''}</section>`:''}`;
    box.onclick=async e=>{
      const b=e.target.closest('button');
      if(!b)return;
      if(b.hasAttribute('data-git-day')){
        b.disabled=true;
        try{
          const {rows}=await api('daily',{action:'repository'});
          if(!b.isConnected||document.querySelector('#modal').open)return;
          if(!rows.length)return notify('当前工作台没有可用的本地提交记录');
          projects.create({project:'memory-system',environment:'本地',
            progress:rows.map(r=>r.day+' 本地提交 '+r.commit+' '+r.title).join('\n')});
        }catch(err){notify(err.message)}finally{b.disabled=false}
        return;
      }
      if(b.hasAttribute('data-new-day'))return projects.create();
      if(b.hasAttribute('data-update-day'))return projects.updateDaily(ready[b.dataset.updateDay]);
      if(!b.hasAttribute('data-handoff'))return;
      const selected=ready[b.dataset.handoff];
      b.disabled=true;
      try{
        const res=await api('daily',{action:'handoff',key:selected.key});
        if(!b.isConnected||document.querySelector('#modal').open)return;
        try{
          await navigator.clipboard.writeText(res.text);
          notify('已复制所选项目的接续提示');
        }catch{
          show('接续提示',`<div class="dialog-body"><p>请手动选择复制</p><pre>${h(res.text)}</pre></div>`);
        }
      }catch(err){notify(err.message)}finally{b.disabled=false}
    };
  }

  function activity(box,today){
    let seq=0;
    async function fetchDay(day='previous',page=1){
      const attempt=++seq;
      box.innerHTML='<p class="hint">正在本机读取会话线索…</p>';
      try{
        const result=await api('sessions',{day,page});
        if(!box.isConnected||attempt!==seq)return;
        if(page>1&&!result.cards.length)return fetchDay(result.day);
        const {cards,sources,dates,total}=result;
        const pages=Math.ceil(total/result.page_size);
        const label=d=>d===result.today?'今天':d===result.yesterday?'昨天':dateLabel(d);
        const warnings=sources.filter(s=>s.enabled&&s.issue).map(s=>`<p class="warn">${h(s.name)} · ${h(s.issue)}</p>`).join('');
        const colors={codex_sessions:'teal',zcode_db:'blue',opencode_db:'purple'};
        box.innerHTML=`<div class="section-head"><h2>会话线索</h2>
          <select aria-label="回看日期">${dates.map(d=>`<option value="${h(d.date)}" ${d.date===result.day?'selected':''}>${h(label(d.date))} · ${d.count} 个会话</option>`).join('')}</select></div>
          <div class="day-description"><small>${h(result.day)} · 本机时间 · 仅用户输入，点开可起草</small></div>
          ${warnings}
          ${cards.map((c,i)=>{
            const m=c.items[0];
            return `<button class="day-thread" data-thread="${i}">
              <span class="resume-meta">${pill(c.name,colors[c.source])} <time>${h(m.time.slice(-5))}</time>
              ${m.topics.length?`<span>${h(m.topics.slice(0,2).join(' · '))}</span>`:''}
              <small>${c.count} 条 ${icon('right',14)}</small></span>
              <span class="day-snippet">${h(m.text)}</span></button>`;
          }).join('')}
          ${!total?'<p class="empty">这一天没有可展示的摘录。可切换日期，或到近期会话检查已启用的来源。</p>':''}
          ${pages>1?`<div class="resume-pages"><button class="more" data-turn="-1" ${page<=1?'disabled':''}>上一页</button> ${page} / ${pages} <button class="more" data-turn="1" ${page>=pages?'disabled':''}>下一页</button></div>`:''}
          <a class="more day-all" href="#sessions">查找近 30 天会话 ${icon('arrow',15)}</a>`;
        box.querySelector('select').onchange=e=>{
          chosenDay=e.target.value;
          chosenOn=result.today;
          fetchDay(chosenDay);
        };
        box.onclick=e=>{
          const b=e.target.closest('button');
          if(!b)return;
          if('thread' in b.dataset)sessions.timeline(cards[b.dataset.thread],{day:result.day});
          if('turn' in b.dataset){fetchDay(result.day,page+Number(b.dataset.turn));box.scrollIntoView({block:'start'})}
        };
      }catch(e){
        if(box.isConnected&&attempt===seq)box.innerHTML=`<p class="warn">${h(e.message)}</p><a class="more" href="#sessions">查看近期会话</a>`;
      }
    }
    return fetchDay(chosenOn===today?chosenDay:'previous');
  }

  async function load(stats){
    const root=document.createElement('div');
    root.innerHTML=projects.tabs('today')+`<section class="box day-head">
      <div><span class="day-symbol">${icon('calendar',23)}</span><div><h2>${h(dateLabel(stats.now.slice(0,10)))}</h2>
        <small data-counts>正在核对项目档案…</small></div></div>
      <div class="work-actions">
        ${stats.ratings?.review?`<button data-review="review">手动待复核 · ${stats.ratings.review}</button>`:''}
        ${stats.freshness.due?`<button data-review="due">快照待核实 · ${stats.freshness.due}</button>`:''}
        <a class="more" href="#inbox">待审批 · ${stats.inbox.pending_n} ${icon('right',15)}</a>
      </div></section>
      <div class="box journal-bar" data-journal></div>
      <div class="day-grid"><div data-board></div><section class="box day-activity" data-activity></section></div>`;
    view.replaceChildren(root);
    journal(root.querySelector('[data-journal]'));
    const board=api('daily',{action:'board'}).then(data=>{
      if(root.isConnected)showBoard(root,data);
    }).catch(e=>{
      if(!root.isConnected)return;
      root.querySelector('[data-counts]').textContent='暂时无法核对项目档案';
      root.querySelector('[data-board]').innerHTML=`<div class="box empty">${h(e.message)}</div>`;
    });
    await Promise.all([board,activity(root.querySelector('[data-activity]'),stats.now.slice(0,10))]);
  }
  return {banner,load};
}
