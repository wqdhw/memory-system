import {mountGraph} from './graph.js';

export async function network({request,panel,h,pill,icon,projects,alive}){
  const node=panel('工作关系图');
  try{
    const {nodes,edges,hidden}=await request('network');
    if(!alive(node))return;
    const lookup=new Map(nodes.map(n=>[n.id,n]));
    const links=new Map(nodes.map(n=>[n.id,[]]));
    for(const e of edges){
      links.get(e.a).push({id:e.b,kind:e.kind,out:true});
      links.get(e.b).push({id:e.a,kind:e.kind,out:false});
    }
    const types={'项目':'project','决策':'user','技术':'environment','故障':'reference','阻碍':'reference','记忆':'user'};
    const kinds=Object.keys(types).filter(k=>nodes.some(n=>n.kind===k));
    const btn=(act,key,label)=>`<button class="iconbtn" data-do="${act}" aria-label="${label}">${icon(key)}</button>`;
    node.innerHTML=`<div class="journal-search"><input type="search" aria-label="查找关系节点" placeholder="搜索技术、项目或记忆">
      <select aria-label="关系类型"><option value="">全部类型</option>${kinds.map(k=>`<option>${h(k)}</option>`).join('')}</select>
      <button class="more" data-clear>重置</button></div>
      <p class="hint">${nodes.length} 个节点 · ${edges.length} 条关系 · 暂不展示 ${hidden} 份记录。“提到”表示正文出现该词。选择节点可查看来源。</p>
      <div class="rel-canvas"></div><section data-side aria-live="polite"></section>
      <details class="habit"><summary>节点列表</summary><div class="work-actions" data-nodes></div></details>`;
    let canvas=node.querySelector('.rel-canvas');
    const side=node.querySelector('[data-side]');
    const input=node.querySelector('input'),filter=node.querySelector('select'),list=node.querySelector('[data-nodes]');
    let release,focus;
    function render(){
      release?.();
      const q=input.value.toLowerCase().trim();
      const selected=nodes.filter(n=>(!filter.value||n.kind===filter.value)&&n.title.toLowerCase().includes(q));
      const keys=new Set(focus?[focus]:selected.map(n=>n.id));
      for(const id of [...keys])for(const l of links.get(id))keys.add(l.id);
      const visible=nodes.filter(n=>keys.has(n.id));
      const core=lookup.get(focus);
      side.innerHTML=core?`<article class="habit"><div class="resume-meta">${pill(core.kind,'teal')}
          <b>${h(core.title)}</b></div><div class="work-actions"><button data-return>返回筛选结果</button>
          ${core.source?'<button data-source>打开来源</button>':''}</div>
          ${links.get(focus).map(l=>`<button class="day-thread" data-jump="${h(l.id)}">
            ${pill((l.out?'→ ':'← ')+l.kind,'gray')}　${h(lookup.get(l.id).title)}</button>`).join('')||'<p class="hint">暂时没有直接关联。</p>'}</article>`:
          `<p class="hint">匹配 ${selected.length} 个节点，含直接关联共 ${visible.length} 个。拖动画布或使用右下角按钮缩放。</p>`;
      list.innerHTML=selected.map(n=>`<button data-jump="${h(n.id)}">${h(n.title)}</button>`).join('');
      const data=visible.map(n=>({...n,name:n.title,file:n.id,targets:links.get(n.id).map(r=>r.id)}));
      const next=canvas.cloneNode(false);
      canvas.replaceWith(next);
      canvas=next;
      if(!data.length){canvas.innerHTML='<p class="empty">没有匹配的关系节点</p>';return}
      release=mountGraph(canvas,data,{h,icon,btn,type:n=>types[n.kind],openNote:id=>{focus=id;render()}});
    }
    input.oninput=filter.onchange=()=>{focus=null;render()};
    node.onclick=e=>{
      const b=e.target.closest('button');
      if(!b||canvas.contains(b))return;
      if('source' in b.dataset)return projects.openNote(lookup.get(focus).source);
      if('clear' in b.dataset){input.value='';filter.value=''}
      focus=b.dataset.jump;
      render();
    };
    render();
    const dialog=node.closest('dialog');
    const watcher=new MutationObserver(()=>{
      if(!alive(node)){release?.();watcher.disconnect()}
    });
    watcher.observe(dialog,{attributes:true,attributeFilter:['open'],childList:true});
  }catch(e){if(alive(node))node.textContent=e.message}
}
