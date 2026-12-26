import {useEffect,useRef,useState} from 'react'
import {api,errorText} from '../api/client'
import type {Conversation,Character,ModelProfile} from '../types'
import {DraftPanel} from './DraftPanel'
import {LifeEvents} from './LifeEvents'
import {MemoryLineage} from './MemoryLineage'
type Category="uncategorized"|"preference"|"fact"|"event"|"plan"|"character_lore"
const categories:Record<Category,string>={uncategorized:"未分类",preference:"偏好",fact:"事实",event:"事件",plan:"计划",character_lore:"虚构角色设定"}
type Memory={superseded:number;replacement_id:string|null;share_source_id:string|null;share_source_valid:number;share_source_cid:string|null;category:Category|null;valid_from:string|null;valid_until:string|null;id:string;content:string;status:'pending'|'approved'|'rejected';revision:number;character_id:string|null;source_message_id:string|null;anchor_seq:number;updated_at:string}
const labels={pending:'待审核',approved:'已启用',rejected:'已拒绝'}
const recallLimit=2048
const recallBytes=(text:string)=>new TextEncoder().encode(text.trim()).length
function RecallHint({text,editing=false}:{text:string;editing?:boolean}){
  const bytes=recallBytes(text)
  if(bytes>recallLimit){
    return <p role="status" className="chat-error">正文占 {bytes} 字节，可保存，但超过普通聊天检索上限 {recallLimit} 字节。请拆成较短的记忆后再使用。</p>
  }
  return editing?<p className="muted">正文占 {bytes} 字节。普通聊天每次最多检索 3 条，合计不超过 {recallLimit} 字节（UTF-8）。</p>:null
}
export function Memories({conversations,roles,models,initial,onUsage}:{conversations:Conversation[];roles:Character[];models:ModelProfile[];initial:string;onUsage:()=>void}){
  const [cid,setCid]=useState(conversations.some(c=>c.id===initial)?initial:conversations[0]?.id??'')
  const [items,setItems]=useState<Memory[]>([])
  const [active,setActive]=useState<Record<string,number>>({})
  const [picked,pick]=useState<Record<string,number>>({})
  const [scopeReady,setScopeReady]=useState(false)
  const [query,setQuery]=useState('')
  const [filter,setFilter]=useState('all')
  const [categoryFilter,setCategoryFilter]=useState('all')
  const [lineageLocked,setLineageLocked]=useState(false)
  const [meta,setMeta]=useState<{memory:Memory;category:Category;valid_from:string|null;valid_until:string|null}|null>(null)
  const [editing,setEditing]=useState<Memory|null|undefined>(undefined)
  const [content,setContent]=useState('')
  const [status,setStatus]=useState<Memory['status']>('approved')
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  const [notice,setNotice]=useState('')
  const pending=useRef(false)
  const root='/conversations/'+cid+'/memories'
  const conv=conversations.find(c=>c.id===cid)
  const role=roles.find(r=>r.id===conv?.member_ids[0])
  const eligible=!!role?.enabled&&!role.archived_at&&models.some(m=>m.id===role.model_profile_id&&m.enabled&&m.provider==='openai_compatible')
  useEffect(()=>{
    const c=new AbortController()
    pick({});setActive({});setScopeReady(false);setItems([]);setError('');setNotice('');setEditing(undefined);setMeta(null)
    if(!cid)return
    setBusy(true);pending.current=true
    if(conv?.kind==='private')void api<{active:Record<string,number>}>('/conversations/'+cid+'/role-memory',{signal:c.signal}).then(data=>{
      if(!c.signal.aborted){setActive(data.active);setScopeReady(true)}
    }).catch(e=>{if(!c.signal.aborted)setError(errorText(e))})
    void api<{items:Memory[]}>(root,{signal:c.signal}).then(r=>{if(!c.signal.aborted)setItems(r.items)}).catch(e=>{if(!c.signal.aborted)setError(errorText(e))}).finally(()=>{if(!c.signal.aborted){pending.current=false;setBusy(false)}})
    return()=>c.abort()
  },[root,cid])
  async function action(fn:()=>Promise<void>){
    if(pending.current||!cid)return
    pending.current=true;setBusy(true);setError('');setNotice('')
    try{await fn()}catch(e){setError(errorText(e))}finally{pending.current=false;setBusy(false)}
  }
  function edit(m:Memory|null){setEditing(m);setContent(m?.content??'');setStatus(m?.status??'approved')}
  async function save(){
    if(!content.trim()||editing===undefined)return
    const m=editing
    await action(async()=>{
      if(m&&status==='approved'&&!window.confirm('确认将此记忆用于后续本地对话检索？'))return
      const result=await api<Memory>(root+(m?'/'+m.id:''),{method:m?'PATCH':'POST',body:m?{content,status,expected_revision:m.revision}:{content}})
      setItems(old=>[result,...old.filter(x=>x.id!==result.id)]);setEditing(undefined)
    })
  }
  function change(m:Memory,target:Memory['status']){
    if(target==='approved'&&!window.confirm('批准此候选用于后续本地对话？'))return
    void action(async()=>{const r=await api<Memory>(root+'/'+m.id,{method:'PATCH',body:{content:m.content,status:target,expected_revision:m.revision}});setItems(old=>old.map(x=>x.id===r.id?r:x))})
  }
  function remove(m:Memory){
    if(!window.confirm('删除记忆？聊天原文和旧备份不会删除；再次提炼可能重新生成。'))return
    void action(async()=>{await api(root+'/'+m.id,{method:'DELETE',body:{expected_revision:m.revision}});setItems(old=>old.filter(x=>x.id!==m.id))})
  }
  function saveMeta(){if(!meta||!window.confirm("确认设置记忆分类及有效期？设置后仅全Mock本地检索，不使用旧外部授权。"))return;const x=meta;void action(async()=>{const m=await api<Memory>(root+"/"+x.memory.id+"/metadata",{method:"PATCH",body:{expected_revision:x.memory.revision,category:x.category,valid_from:x.valid_from,valid_until:x.valid_until,confirm:true}});setItems(old=>old.map(v=>v.id===m.id?m:v));setMeta(null);setNotice("记忆分类和有效期已保存")})}
  const shown=items.filter(m=>(categoryFilter==="all"||(m.category??"uncategorized")===categoryFilter)&&(filter==='all'||m.status===filter)&&m.content.toLocaleLowerCase().includes(query.toLocaleLowerCase()))
  const shared=(m:Memory)=>active[m.id]===m.revision
  const allowed=(m:Memory)=>m.status==='approved'&&!m.superseded&&!m.share_source_id&&(!m.category||!eligible)
  const chosen=shown.filter(m=>allowed(m)&&picked[m.id]===m.revision)
  function scope(enabled:boolean){
    const selected=chosen.filter(m=>shared(m)!==enabled)
    if(!selected.length)return
    void action(async()=>{
      let approval_token=''
      if(enabled){
        const preview=await api<{approval_token:string;targets:{character:string;model:string;base_url:string}[]}>('/conversations/'+cid+'/memory-policy/preview',{method:'POST',body:{}})
        const target=preview.targets[0]
        if(!window.confirm('将选中的 '+selected.length+' 条记忆设为「'+target.character+'」的角色记忆？\n同角色私聊（包括新会话）可按相关性自动提供给 '+target.model+' · '+(target.base_url||'本地 Mock')+'。不共享聊天全文、关系或群聊，不授权自动调用模型。编辑后需重新提升。\n'+selected.slice(0,5).map(m=>m.content.slice(0,60)).join('\n')))return
        approval_token=preview.approval_token
      }
      const result=await api<{active:Record<string,number>}>('/conversations/'+cid+'/role-memory',{method:'PATCH',body:{enabled,approval_token,revisions:Object.fromEntries(selected.map(m=>[m.id,m.revision]))}})
      setActive(result.active);pick({});setNotice((enabled?'已设为角色记忆 ':'已恢复为会话记忆 ')+selected.length+' 条')
    })
  }
  return <section className="page memory-page">
    <div className="page-heading"><div><h1>长期记忆</h1><p>本地存储 · 默认按会话隔离 · 可选择同角色私聊共享</p></div><button className="primary" disabled={busy||!cid} onClick={()=>edit(null)}>新增记忆</button></div>
    <section className="detail-card memory-controls">
      <label>会话<select value={cid} disabled={busy||editing!==undefined||!!meta||lineageLocked} onChange={e=>setCid(e.target.value)}>{conversations.map(c=><option key={c.id} value={c.id}>{c.kind==='group'?'群聊':'私聊'} · {c.title}</option>)}</select></label>
      <p className="muted">{conv?.kind==='group'?'仅本群可用；新成员不直接读取加入前记忆。':conv?'当前私聊角色 '+(roles.find(r=>r.id===conv.member_ids[0])?.name??'')+'。':'请先创建会话。'}</p>
      <div className="memory-filter"><input aria-label="搜索记忆" placeholder="搜索记忆" value={query} onChange={e=>setQuery(e.target.value)}/><select aria-label="记忆状态" value={filter} onChange={e=>setFilter(e.target.value)}><option value="all">全部</option><option value="pending">待审核</option><option value="approved">已启用</option><option value="rejected">已拒绝</option></select><select aria-label="记忆分类筛选" value={categoryFilter} onChange={e=>setCategoryFilter(e.target.value)}><option value="all">全部分类</option>{Object.entries(categories).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select><button className="secondary" disabled={busy||!cid} onClick={()=>void action(async()=>{const r=await api<{items:Memory[]}>(root+'/extract',{method:'POST',body:{}});setItems(old=>[...r.items.reverse(),...old]);setNotice('新增 '+r.items.length+' 条待审核候选')})}>从聊天提炼</button></div>
      <p className="muted">本地规则从最近50条用户消息摘取偏好、习惯等候选，不调用 AI。批准后才参与检索。外部模型会话可在聊天标题处设置记忆策略。爱好、习惯等常见问法支持本地类别匹配。角色记忆按角色和模型配置授权，原文修改后需重新提升。</p>
    </section>
    {conv?.kind==='private'&&<DraftPanel key={"draft:"+cid} cid={cid} kind="memory" eligible={eligible} disabled={busy||editing!==undefined} onComplete={()=>{onUsage();void action(async()=>{setItems((await api<{items:Memory[]}>(root)).items)})}}/>}
    {scopeReady&&conv?.kind==='private'&&<section className="detail-card">
      <strong>角色记忆 · {role?.name}</strong>
      <p className="muted">仅勾选希望在同角色私聊使用的已批准资料。只处理当前筛选内的勾选项。撤回后原会话仍保留，历史快照不变。</p>
      <div className="role-actions">
        <button disabled={busy} onClick={()=>pick(Object.fromEntries(shown.filter(allowed).map(m=>[m.id,m.revision])))}>全选可用</button>
        <button disabled={busy} onClick={()=>pick({})}>清空选择</button>
        <button disabled={busy||!chosen.some(m=>!shared(m))} onClick={()=>scope(true)}>设为角色记忆（{chosen.filter(m=>!shared(m)).length}）</button>
        <button disabled={busy||!chosen.some(shared)} onClick={()=>scope(false)}>恢复会话记忆（{chosen.filter(shared).length}）</button>
      </div>
    </section>}
    {notice&&<p role="status">{notice}</p>}{error&&<p role="alert" className="chat-error">{error}</p>}
    <div className="memory-cards">{shown.map(m=><article className="detail-card memory-card" key={m.id}><div className="tags">{scopeReady&&allowed(m)&&<label><input type="checkbox" aria-label={'选择记忆 '+m.content.slice(0,24)} disabled={busy} checked={picked[m.id]===m.revision} onChange={e=>pick({...picked,[m.id]:e.target.checked?m.revision:-1})}/>{shared(m)?'角色记忆':'会话记忆'}</label>}<span>{m.superseded?'已合并原记录':m.share_source_id&&!m.share_source_valid?'共享已失效':labels[m.status]}</span><span>{m.source_message_id?'聊天提炼':'手动添加'}</span>{m.category&&<span>{categories[m.category]} · 仅本地</span>}</div><p className="memory-content">{m.content}</p>
      <RecallHint text={m.content}/>
      {m.superseded===1&&<p className="muted">合并替代：{m.replacement_id??"已删除"}</p>}{m.share_source_id&&<p className="muted">共享来源：{m.share_source_id} · {m.share_source_valid?"源版本有效（仍检查有效期）":"源版本失效"} · 只读</p>}{m.category&&<p className="muted">UTC有效期：{m.valid_from??"不限"} 至 {m.valid_until??"不限"}（不含失效日）</p>}{m.source_message_id&&<p className="muted" title={m.source_message_id}>来源：消息 #{m.anchor_seq} · {m.source_message_id}</p>}<p className="muted">更新：{new Date(m.updated_at).toLocaleString('zh-CN')}</p><div className="role-actions">{m.status==='pending'&&<><button disabled={busy} onClick={()=>change(m,'approved')}>批准</button><button disabled={busy} onClick={()=>change(m,'rejected')}>拒绝</button></>}<button disabled={busy||!!m.superseded||!!m.share_source_id||lineageLocked} onClick={()=>edit(m)}>编辑</button><button disabled={busy||!!m.superseded||!!m.share_source_id||lineageLocked} onClick={()=>setMeta({memory:m,category:m.category??"uncategorized",valid_from:m.valid_from,valid_until:m.valid_until})}>分类与有效期</button><button disabled={busy} onClick={()=>remove(m)}>删除</button></div></article>)}</div>
    {!shown.length&&<p className="muted">暂无符合条件的记忆。</p>}
    {conv?.kind==='private'&&<MemoryLineage key={"lineage:"+cid} cid={cid} items={items} conversations={conversations} targets={conversations.filter(c=>c.id!==cid&&c.kind==="private"&&roles.some(r=>r.id===c.member_ids[0]&&r.enabled&&!r.archived_at&&models.some(m=>m.id===r.model_profile_id&&m.enabled&&m.provider==="mock")))} disabled={busy||editing!==undefined||!!meta||!role?.enabled||!models.some(m=>m.id===role.model_profile_id&&m.enabled&&m.provider==="mock")} onRefresh={async()=>setItems((await api<{items:Memory[]}>(root)).items)} onLock={setLineageLocked}/>}
    {cid&&<LifeEvents key={"events:"+cid} cid={cid} disabled={busy||editing!==undefined||!!meta||lineageLocked}/>}
    {meta&&<div className="modal-backdrop"><form className="modal" onSubmit={e=>{e.preventDefault();saveMeta()}}><h2>记忆分类与有效期</h2><p>结构化记忆仅全Mock本地检索，不发送外部模型。UTC日期左闭右开，留空不限。</p><label>分类<select aria-label="记忆分类" value={meta.category} onChange={e=>setMeta({...meta,category:e.target.value as Category})}>{Object.entries(categories).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label><label>生效日<input aria-label="记忆生效日" type="date" value={meta.valid_from??""} onChange={e=>setMeta({...meta,valid_from:e.target.value||null})}/></label><label>失效日<input aria-label="记忆失效日" type="date" value={meta.valid_until??""} onChange={e=>setMeta({...meta,valid_until:e.target.value||null})}/></label>{error&&<p className="chat-error">{error}</p>}<div className="modal-actions"><button type="button" disabled={busy} onClick={()=>setMeta(null)}>取消</button><button disabled={busy||!!(meta.valid_from&&meta.valid_until&&meta.valid_from>=meta.valid_until)} className="primary">保存分类与有效期</button></div></form></div>}
    {editing!==undefined&&<div className="modal-backdrop"><form className="modal" onSubmit={e=>{e.preventDefault();void save()}}><h2>{editing?'编辑记忆':'新增记忆'}</h2><label>记忆内容<textarea aria-label="记忆内容" required maxLength={1000} value={content} onChange={e=>setContent(e.target.value)}/></label>{editing&&<label>状态<select value={status} onChange={e=>setStatus(e.target.value as Memory['status'])}>{Object.entries(labels).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>}
      <RecallHint text={content} editing/>
      <p className="muted">全 Mock 会话在本地检索。外部模型会话开启自动授权后，发送或重试时可能附带已启用的普通记忆。设置分类或有效期的记忆仅本地使用。</p>{error&&<p className="chat-error">{error}</p>}<div className="modal-actions"><button type="button" disabled={busy} onClick={()=>setEditing(undefined)}>取消</button><button className="primary" disabled={busy||!content.trim()}>保存</button></div></form></div>}
  </section>
}
