import {useState} from 'react'
import {Plus,Edit3,Archive,MessageCircle} from 'lucide-react'
import {Avatar,Empty} from './Shell'
import type {Character,CharacterDraft,ModelProfile} from '../types'
import {emptyDraft} from '../types'
import {errorText} from '../api/client'
export function Characters({roles,readOnly=false,onSave,onArchive,onChat,models}:{roles:Character[];readOnly?:boolean;onSave?:(draft:CharacterDraft,existing:Character|null)=>Promise<void>;onArchive?:(r:Character)=>Promise<void>;onChat?:(r:Character)=>void;models?:ModelProfile[]}){
  const [editing,setEditing]=useState<Character|null|undefined>(undefined)
  const [draft,setDraft]=useState(emptyDraft)
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  function edit(r:Character|null){
    setEditing(r);setDraft(r?{name:r.name,persona:r.persona,style:r.style,background:r.background,boundaries:r.boundaries,model_profile_id:r.model_profile_id,enabled:!!r.enabled}:emptyDraft());setError('')
  }
  async function save(){
    if(!onSave||busy)return
    setBusy(true);setError('')
    try{await onSave(draft,editing??null);setEditing(undefined)}catch(e){setError(errorText(e))}finally{setBusy(false)}
  }
  async function archive(r:Character){
    if(!onArchive||busy||!window.confirm('归档 '+r.name+'？历史消息保留，之后不能开启新回复。'))return
    setBusy(true);setError('')
    try{await onArchive(r)}catch(e){setError(errorText(e))}finally{setBusy(false)}
  }
  return <section className="page"><div className="page-heading"><div><h1>角色库</h1><p>{readOnly?'演示角色 · 不写入数据库':'配置本地角色人格、语言风格与背景'}</p></div><button className="primary" disabled={readOnly||busy} onClick={()=>edit(null)}><Plus size={17}/>新建角色</button></div>
    {error&&<p className="chat-error" role="alert">{error}</p>}
    {!roles.length&&<Empty title="还没有角色" description="创建一个角色，之后即可开启独立私聊。"/>}
    <div className="role-grid">{roles.map(r=><article className="role-card" key={r.id}><Avatar role={r} size="large"/><h2>{r.name} <span className="ai-badge">AI</span></h2><p>{r.persona||'暂无简介'}</p><div className="tags"><span>{r.archived_at?'已归档':r.enabled?'已启用':'已停用'}</span><span>{models?.find(m=>m.id===r.model_profile_id)?.label??'Mock'}</span></div><div className="role-actions"><button disabled={busy||!onChat||!r.enabled||!!r.archived_at} onClick={()=>onChat?.(r)}><MessageCircle size={15}/>私聊</button><button disabled={readOnly||busy||!!r.archived_at} onClick={()=>edit(r)}><Edit3 size={15}/>编辑</button><button disabled={readOnly||busy||!!r.archived_at} onClick={()=>archive(r)}><Archive size={15}/>归档</button></div></article>)}</div>
    {editing!==undefined&&<div className="modal-backdrop"><form className="modal" onSubmit={e=>{e.preventDefault();void save()}}><h2>{editing?'编辑角色':'新建角色'}</h2>{error&&<p role="alert" className="chat-error">{error}</p>}<label>名称<input required maxLength={64} value={draft.name} onChange={e=>setDraft({...draft,name:e.target.value})}/></label>{(['persona','style','background','boundaries'] as const).map((key,i)=><label key={key}>{['人格','说话风格','背景','边界'][i]}<textarea maxLength={12000} value={draft[key]} onChange={e=>setDraft({...draft,[key]:e.target.value})}/></label>)}{models&&<label>绑定模型<select value={draft.model_profile_id} onChange={e=>setDraft({...draft,model_profile_id:e.target.value})}>{models.map(m=><option key={m.id} value={m.id} disabled={!m.enabled&&m.id!==draft.model_profile_id}>{m.label}{m.enabled?'':'（停用）'}</option>)}</select></label>}<label className="check-label"><input type="checkbox" checked={draft.enabled} onChange={e=>setDraft({...draft,enabled:e.target.checked})}/>启用角色</label><div className="modal-actions"><button type="button" disabled={busy} onClick={()=>setEditing(undefined)}>取消</button><button className="primary" disabled={busy||!draft.name.trim()||draft.persona.length+draft.style.length+draft.background.length+draft.boundaries.length>12000}>保存</button></div></form></div>}
  </section>
}
export function NewConversation({roles,onClose,onCreate}:{roles:Character[];onClose:()=>void;onCreate:(r:Character,title:string)=>Promise<void>}){
  const available=roles.filter(r=>r.enabled&&!r.archived_at)
  const [id,setId]=useState(available[0]?.id??'')
  const [title,setTitle]=useState('')
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  return <div className="modal-backdrop"><form className="modal" onSubmit={async e=>{e.preventDefault();const role=available.find(r=>r.id===id);if(!role||busy)return;setBusy(true);try{await onCreate(role,title.trim()||role.name);onClose()}catch(e){setError(errorText(e))}finally{setBusy(false)}}}><h2>新建私聊</h2><p className="muted">真实多角色群聊待 P2 阶段开放。</p>{!available.length&&<p>请先创建并启用一个角色。</p>}<label>角色<select value={id} onChange={e=>setId(e.target.value)}>{available.map(r=><option key={r.id} value={r.id}>{r.name}</option>)}</select></label><label>会话名称<input maxLength={128} value={title} onChange={e=>setTitle(e.target.value)} placeholder="默认使用角色名称"/></label>{error&&<p role="alert" className="chat-error">{error}</p>}<div className="modal-actions"><button type="button" disabled={busy} onClick={onClose}>取消</button><button className="primary" disabled={!id||busy}>创建</button></div></form></div>
}
