import {useEffect,useRef,useState} from 'react'
import {api,errorText} from '../api/client'
import type {Character,Conversation,ModelProfile} from '../types'
import {DraftPanel} from './DraftPanel'
import {CharacterEvolution} from './CharacterEvolution'

type Relation={id:string;target:string;label:string;affinity:number;note:string;enabled:number;revision:number}
type Diary={id:string;title:string;content:string;status:'pending'|'approved'|'rejected';source_message_id:string|null;revision:number;updated_at:string}
type Social={relations:Relation[];diaries:Diary[]}
const statusNames={pending:'待审核',approved:'已批准',rejected:'已拒绝'}
const blankRelation={label:'朋友',affinity:50,note:'',enabled:true}
const blankDiary={title:'',content:'',status:'pending' as Diary['status']}
export function SocialPage({conversations,roles,models,initial,onUsage}:{conversations:Conversation[];roles:Character[];models:ModelProfile[];initial:string;onUsage:()=>void}){
  const [cid,setCid]=useState(conversations.some(c=>c.id===initial)?initial:conversations[0]?.id??'')
  const [rid,setRid]=useState('')
  const conv=conversations.find(c=>c.id===cid)
  const members=(conv?.member_ids??[]).map(id=>roles.find(r=>r.id===id)).filter((r):r is Character=>!!r&&!r.archived_at)
  const role=members.find(r=>r.id===rid)??members[0]
  const [locked,setLocked]=useState(false)
  return <section className="page social-page">
    <div className="page-heading"><div><h1>角色关系与日记</h1><p>本地虚构设定 · 手动维护 · 不自动外发</p></div></div>
    <section className="detail-card memory-controls">
      <label>会话<select aria-label="关系日记会话" disabled={locked} value={cid} onChange={e=>{setCid(e.target.value);setRid('')}}>{conversations.map(c=><option key={c.id} value={c.id}>{c.kind==='group'?'群聊':'私聊'} · {c.title}</option>)}</select></label>
      <label>角色<select aria-label="关系日记角色" disabled={locked} value={role?.id??''} onChange={e=>setRid(e.target.value)}>{members.map(r=><option key={r.id} value={r.id}>{r.name}</option>)}</select></label>
      <p className="muted">每个会话及角色独立保存，关系是虚构设定，不代表真实情感；日记仅供本地查看；外部私聊可逐次确认关系设定后使用。</p>
    </section>
    {role&&conv?<SocialEditor key={conv.id+':'+role.id} cid={conv.id} role={role} members={members} privateChat={conv.kind==='private'} eligible={!!role.enabled&&models.some(m=>m.id===role.model_profile_id&&m.enabled&&m.provider==='openai_compatible')} onUsage={onUsage} onLock={setLocked}/>:<p className="muted">请先建立包含可用角色的会话。</p>}
  </section>
}
function SocialEditor({cid,role,members,privateChat,eligible,onUsage,onLock}:{cid:string;role:Character;members:Character[];privateChat:boolean;eligible:boolean;onUsage:()=>void;onLock:(v:boolean)=>void}){
  const root='/conversations/'+cid+'/social/'+role.id
  const targets=[{id:'user',name:'我（用户）'},...members.filter(r=>r.id!==role.id)]
  const [data,setData]=useState<Social>({relations:[],diaries:[]})
  const [target,setTarget]=useState('user')
  const [rel,setRel]=useState(blankRelation)
  const [relRevision,setRelRevision]=useState(0)
  const [editing,setEditing]=useState<Diary|null|undefined>(undefined)
  const [draft,setDraft]=useState(blankDiary)
  const [busy,setBusy]=useState(true)
  const [loaded,setLoaded]=useState(false)
  const [error,setError]=useState('')
  const [notice,setNotice]=useState('')
  const pending=useRef(true)
  const live=useRef(true)
  function choose(id:string,rows:Relation[]){
    const old=rows.find(x=>x.target===id)
    setTarget(id);setRel(old?{label:old.label,affinity:old.affinity,note:old.note,enabled:!!old.enabled}:blankRelation);setRelRevision(old?.revision??0)
  }
  useEffect(()=>{
    const controller=new AbortController();live.current=true
    pending.current=true;onLock(true);setBusy(true)
    void api<Social>(root,{signal:controller.signal}).then(r=>{if(!controller.signal.aborted){setData(r);choose('user',r.relations);setLoaded(true)}}).catch(e=>{if(!controller.signal.aborted)setError(errorText(e))}).finally(()=>{if(!controller.signal.aborted){pending.current=false;setBusy(false);onLock(false)}})
    return()=>{controller.abort();live.current=false;onLock(false)}
  },[root,onLock])
  async function action(fn:()=>Promise<void>){
    if(pending.current)return
    pending.current=true;setBusy(true);onLock(true);setError('');setNotice('')
    try{await fn()}catch(e){if(live.current)setError(errorText(e))}finally{pending.current=false;if(live.current){setBusy(false);onLock(false)}}
  }
  function refresh(){void action(async()=>{const r=await api<Social>(root);setData(r);choose(target,r.relations);setLoaded(true);setEditing(undefined)})}
  function editDiary(d:Diary|null){setEditing(d);setDraft(d?{title:d.title,content:d.content,status:d.status}:blankDiary)}
  const saveRel=()=>void action(async()=>{
    const r=await api<Relation>(root+'/relations/'+target,{method:'POST',body:{...rel,expected_revision:relRevision}})
    setData(old=>({...old,relations:[...old.relations.filter(x=>x.target!==target),r]}));choose(target,[r]);setNotice('关系已保存')
  })
  const removeRel=()=>{if(!window.confirm('删除该角色关系设定？'))return;void action(async()=>{await api(root+'/relations/'+target,{method:'DELETE',body:{expected_revision:relRevision}});setData(old=>({...old,relations:old.relations.filter(x=>x.target!==target)}));choose(target,[]);setNotice('关系已删除')})}
  const saveDiary=()=>void action(async()=>{
    const d=editing
    const r=await api<Diary>(root+'/diaries'+(d?'/'+d.id:''),{method:d?'PATCH':'POST',body:d?{...draft,expected_revision:d.revision}:{title:draft.title,content:draft.content}})
    setData(old=>({...old,diaries:[r,...old.diaries.filter(x=>x.id!==r.id)]}));setEditing(undefined);setNotice('日记已保存')
  })
  function review(d:Diary,status:Diary['status']){
    if(!window.confirm('确认修改日记审核状态？'))return
    void action(async()=>{const r=await api<Diary>(root+'/diaries/'+d.id,{method:'PATCH',body:{title:d.title,content:d.content,status,expected_revision:d.revision}});setData(old=>({...old,diaries:old.diaries.map(x=>x.id===r.id?r:x)}))})
  }
  return <>
    {error&&<div className="chat-error" role="alert">{error}<button disabled={busy} onClick={refresh}>重新加载</button></div>}
    {notice&&<p role="status">{notice}</p>}
    <section className="detail-card memory-controls">
      <h2>{role.name} 的关系设定</h2>
      <form className="memory-controls" onSubmit={e=>{e.preventDefault();saveRel()}}>
        <label>关系对象<select aria-label="关系对象" value={target} disabled={busy||!loaded} onChange={e=>choose(e.target.value,data.relations)}>{targets.map(t=><option key={t.id} value={t.id}>{t.name}</option>)}</select></label>
        <label>关系名称<input aria-label="关系名称" value={rel.label} maxLength={64} required disabled={busy||!loaded} onChange={e=>setRel({...rel,label:e.target.value})}/></label>
        <label>亲密度设定（0–100）<input aria-label="亲密度设定" type="number" min={0} max={100} required disabled={busy||!loaded} value={rel.affinity} onChange={e=>setRel({...rel,affinity:Number(e.target.value)})}/></label>
        <label>备注<textarea maxLength={1000} disabled={busy||!loaded} value={rel.note} onChange={e=>setRel({...rel,note:e.target.value})}/></label>
        <label className="check-label"><input type="checkbox" checked={rel.enabled} disabled={busy||!loaded} onChange={e=>setRel({...rel,enabled:e.target.checked})}/>启用关系设定</label>
        <div className="role-actions"><button className="primary" disabled={busy||!loaded||!rel.label.trim()}>保存关系</button><button type="button" disabled={busy||!relRevision} onClick={removeRel}>删除关系</button></div>
        <p className="muted">{relRevision?'已保存 · 修订 '+relRevision:'尚未设置'}。亲密度仅为手动设定，不自动增长，也不改变模型权限。外部私聊须确认后才发送关系资料。</p>
      </form>
    </section>
    <CharacterEvolution root={root} relations={data.relations} targets={targets} busy={busy||!loaded||editing!==undefined} action={action} onRelation={async()=>{const r=await api<Social>(root);setData(r);choose(target,r.relations)}}/>
    <section className="detail-card memory-controls">
      <h2>{role.name} 的日记</h2>
      <p className="muted">手动写作或从该角色最近一次已保存的回复生成摘录候选。本地摘录不调用 AI；外部私聊可单次确认 AI 生成，不自动加入长期记忆。</p>
      <div className="role-actions"><button className="primary" disabled={busy||!loaded} onClick={()=>editDiary(null)}>新增日记</button><button className="secondary" disabled={busy||!loaded} onClick={()=>void action(async()=>{const r=await api<{item:Diary|null}>(root+'/diaries/extract',{method:'POST',body:{}});if(r.item){const item=r.item;setData(old=>({...old,diaries:[item,...old.diaries]}));setNotice('已生成待审核日记摘录')}else setNotice('暂无新的角色回复可摘录')})}>从回复摘录</button></div>
      {privateChat&&<DraftPanel cid={cid} kind="diary" eligible={eligible} disabled={busy||!loaded||editing!==undefined} onComplete={()=>{onUsage();void action(async()=>{const r=await api<Social>(root);setData(old=>({...old,diaries:r.diaries}))})}}/>}
      {data.diaries.length===0&&<p className="muted">暂无日记。</p>}
      {data.diaries.map(d=><article className="diary-card detail-card" key={d.id}><div className="tags"><span>{statusNames[d.status]}</span><span>{d.source_message_id?'回复摘录':'手动记录'}</span></div><h3>{d.title}</h3><p className="memory-content">{d.content}</p><p className="muted">{new Date(d.updated_at).toLocaleString('zh-CN')}</p>{d.source_message_id&&<p className="muted">来源消息：{d.source_message_id}</p>}<div className="role-actions">{d.status==='pending'&&<><button disabled={busy} onClick={()=>review(d,'approved')}>批准日记</button><button disabled={busy} onClick={()=>review(d,'rejected')}>拒绝日记</button></>}<button disabled={busy} onClick={()=>editDiary(d)}>编辑日记</button><button disabled={busy} onClick={()=>{if(window.confirm('删除日记？原聊天记录和备份不会删除。'))void action(async()=>{await api(root+'/diaries/'+d.id,{method:'DELETE',body:{expected_revision:d.revision}});setData(old=>({...old,diaries:old.diaries.filter(x=>x.id!==d.id)}))})}}>删除日记</button></div></article>)}
    </section>
    {editing!==undefined&&<div className="modal-backdrop"><form className="modal" onSubmit={e=>{e.preventDefault();saveDiary()}}><h2>{editing?'编辑日记':'新增日记'}</h2><label>标题<input aria-label="日记标题" required maxLength={128} value={draft.title} onChange={e=>setDraft({...draft,title:e.target.value})}/></label><label>正文<textarea aria-label="日记正文" required maxLength={2000} value={draft.content} onChange={e=>setDraft({...draft,content:e.target.value})}/></label>{editing&&<label>审核状态<select value={draft.status} onChange={e=>setDraft({...draft,status:e.target.value as Diary['status']})}>{Object.entries(statusNames).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>}{error&&<p className="chat-error">{error}</p>}<div className="modal-actions"><button type="button" disabled={busy} onClick={()=>setEditing(undefined)}>取消</button><button className="primary" disabled={busy||!draft.title.trim()||!draft.content.trim()}>保存日记</button></div></form></div>}
  </>
}
