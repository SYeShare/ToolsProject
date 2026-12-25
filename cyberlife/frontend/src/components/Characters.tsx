import {useState} from 'react'
import {RoleAccounts} from './RoleAccounts'
import {Plus,Edit3,Archive,MessageCircle} from 'lucide-react'
import {Avatar,Empty} from './Shell'
import type {Character,CharacterDraft,ModelProfile,Conversation} from '../types'
import {emptyDraft} from '../types'
import {errorText} from '../api/client'
import {DigitalLife} from './DigitalLife'
import {RoleVoice} from './RoleVoice'
import {RoleAvatar} from './RoleAvatar'
import {PersonaHistory} from './PersonaHistory'
const voices=[
  {name:'活泼直率',persona:'好奇心强，爱分享小发现，玩笑有分寸。',style:'短句为主，偶尔分两三条接话或用表情。聊得开心时会接梗，朋友疲惫时少追问。',reply:'今天电量见底了吧，先瘫会儿 😄'},
  {name:'温柔细腻',persona:'善于察觉细节，愿意倾听，尊重对方安静的需要。',style:'语气轻柔，先接住情绪，需要时另起一段。避免空泛鼓励，给对方留白。',reply:'嗯，辛苦啦。想安静一会儿也好。'},
  {name:'理性务实',persona:'独立、有主见，重视事实，也懂得适时收住建议。',style:'简短直接，尽量一条说完，偶尔冷幽默。对方求助时先说最有用的一步。',reply:'那今天就到这儿。剩下的，明天再算。'},
] as const

function VoicePresets({draft,update}:{draft:CharacterDraft;update:(d:CharacterDraft)=>void}){
  const [index,setIndex]=useState(0)
  const [example,setExample]=useState('')
  const voice=voices[index]
  function apply(){
    if((draft.persona.trim()||draft.style.trim())&&!window.confirm('用所选预设替换草稿中的人格和说话风格？原有背景、边界和模型保持不变，保存角色后生效。'))return
    update({...draft,persona:voice.persona,style:voice.style+'\n语气示例（非真实经历）：“今天好累” → “'+voice.reply+'”'})
  }
  return <details className="voice-presets">
    <summary>人格与对话示例</summary>
    <div>{voices.map((v,i)=><button type="button" key={v.name} aria-pressed={index===i} onClick={()=>setIndex(i)}>{v.name}</button>)}</div>
    <p>{voice.persona} {voice.style}</p>
    <p>你说「今天好累」</p><blockquote>{voice.reply}</blockquote>
    <button type="button" className="secondary" onClick={apply}>应用到人格和说话风格</button>
    <label>自定义回复示例<input maxLength={300} placeholder="写一句这个角色会说的话" value={example} onChange={e=>setExample(e.target.value)}/></label>
    <button type="button" disabled={!example.trim()} onClick={()=>{
      update({...draft,style:[draft.style,'语气示例（非真实经历）：'+example.trim()].filter(Boolean).join('\n')})
      setExample('')
    }}>追加到说话风格</button>
    <small>可在下方直接编辑。保存后用于角色对话，Mock 只返回模拟消息。</small>
  </details>
}
export function Characters({roles,readOnly=false,onSave,onArchive,onChat,models,onAvatarChange,onPersonaChange}:{roles:Character[];readOnly?:boolean;onSave?:(draft:CharacterDraft,existing:Character|null)=>Promise<void>;onArchive?:(r:Character)=>Promise<void>;onChat?:(r:Character)=>void;models?:ModelProfile[];onAvatarChange?:(rid:string,revision:number,assetId:string|null)=>void;onPersonaChange?:(role:Character)=>void}){
  const [personaRole,setPersonaRole]=useState<string|null>(null)
  const [accountRole,setAccountRole]=useState<Character|null>(null)
  const [avatarRole,setAvatarRole]=useState<string|null>(null)
  const [voiceRole,setVoiceRole]=useState<string|null>(null)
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
    <div className="role-grid">{roles.map(r=>
      <article className="role-card" key={r.id}>
        <div className="role-info">
          <Avatar role={r} size="large"/>
          <h2>{r.name} <span className="ai-badge">AI</span></h2>
          <p>{r.persona||'暂无简介'}</p>
          <div className="tags"><span>{r.archived_at?'已归档':r.enabled?'已启用':'已停用'}</span><span>{models?.find(m=>m.id===r.model_profile_id)?.label??'Mock'}</span></div>
        </div>
        <div className="role-actions">
          <button disabled={busy||!onChat||!r.enabled||!!r.archived_at} onClick={()=>onChat?.(r)}><MessageCircle size={15}/>私聊</button>
          <button disabled={readOnly||busy||!!r.archived_at} onClick={()=>edit(r)}><Edit3 size={15}/>编辑</button>
          <button disabled={readOnly||busy||!!r.archived_at} onClick={()=>setVoiceRole(r.id)}>声音</button>
          <button disabled={readOnly||busy||!!r.archived_at} onClick={()=>archive(r)}><Archive size={15}/>归档</button>
          <button disabled={readOnly||busy||!!r.archived_at||!onPersonaChange} onClick={()=>setPersonaRole(r.id)}>人格版本</button>
          {!readOnly&&<button disabled={busy} onClick={()=>setAccountRole(r)}>关联账号</button>}
          <button disabled={readOnly||busy||!!r.archived_at||!onAvatarChange} onClick={()=>setAvatarRole(r.id)}>头像</button>
        </div>
      </article>
    )}</div>
    {personaRole&&<PersonaHistory key={personaRole} rid={personaRole} onClose={()=>setPersonaRole(null)} onChange={r=>onPersonaChange?.(r)}/>}
    {accountRole&&<RoleAccounts role={accountRole} close={()=>setAccountRole(null)}/>}
    {avatarRole&&<RoleAvatar key={avatarRole} rid={avatarRole} onClose={()=>setAvatarRole(null)} onChange={(rev,id)=>onAvatarChange?.(avatarRole,rev,id)}/>}
    {voiceRole&&<RoleVoice key={voiceRole} rid={voiceRole} onClose={()=>setVoiceRole(null)}/>}
    {editing!==undefined&&<div className="modal-backdrop"><form className="modal" onSubmit={e=>{e.preventDefault();void save()}}><h2>{editing?'编辑角色':'新建角色'}</h2>{error&&<p role="alert" className="chat-error">{error}</p>}<label>名称<input required maxLength={64} value={draft.name} onChange={e=>setDraft({...draft,name:e.target.value})}/></label><VoicePresets draft={draft} update={setDraft}/>{(['persona','style','background','boundaries'] as const).map((key,i)=><label key={key}>{['人格','说话风格','背景','边界'][i]}<textarea maxLength={12000} value={draft[key]} onChange={e=>setDraft({...draft,[key]:e.target.value})}/></label>)}{models&&<label>绑定模型<select value={draft.model_profile_id} onChange={e=>setDraft({...draft,model_profile_id:e.target.value})}>{models.map(m=><option key={m.id} value={m.id} disabled={!m.enabled&&m.id!==draft.model_profile_id}>{m.label}{m.enabled?'':'（停用）'}</option>)}</select></label>}{editing&&!readOnly&&<DigitalLife key={editing.id} rid={editing.id}/>}<label className="check-label"><input type="checkbox" checked={draft.enabled} onChange={e=>setDraft({...draft,enabled:e.target.checked})}/>启用角色</label><div className="modal-actions"><button type="button" disabled={busy} onClick={()=>setEditing(undefined)}>取消</button><button className="primary" disabled={busy||!draft.name.trim()||draft.persona.length+draft.style.length+draft.background.length+draft.boundaries.length>12000}>保存</button></div></form></div>}
  </section>
}
export function NewConversation({roles,models,existing,initialRole,onClose,onCreate}:{roles:Character[];models:ModelProfile[];existing?:Conversation;initialRole?:string;onClose:()=>void;onCreate:(kind:'private'|'group',ids:string[],title:string)=>Promise<void>}){
  const available=roles.filter(r=>r.enabled&&!r.archived_at&&models.some(m=>m.id===r.model_profile_id&&m.enabled))
  const groupAvailable=available
  const [kind,setKind]=useState<'private'|'group'>(existing?'group':'private')
  const [id,setId]=useState(initialRole&&available.some(r=>r.id===initialRole)?initialRole:available[0]?.id??'')
  const [ids,setIds]=useState<string[]>(existing?.member_ids??[])
  const [title,setTitle]=useState(existing?.title??'')
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  const validGroup=ids.length>=2&&ids.length<=10&&ids.every(x=>groupAvailable.some(r=>r.id===x))
  function move(index:number,direction:number){
    const next=[...ids],other=index+direction
    if(other<0||other>=next.length)return
    ;[next[index],next[other]]=[next[other],next[index]]
    setIds(next)
  }
  async function save(){
    if(busy||(kind==='private'?!id:!validGroup))return
    setBusy(true);setError('')
    try{await onCreate(kind,kind==='private'?[id]:ids,title.trim()||(kind==='private'?available.find(r=>r.id===id)?.name??'私聊':'新群聊'));onClose()}catch(e){setError(errorText(e))}finally{setBusy(false)}
  }
  return <div className="modal-backdrop"><form className="modal" onSubmit={e=>{e.preventDefault();void save()}}>
    <h2>{existing?'管理群成员':'新建会话'}</h2>
    {!existing&&<label>会话类型<select value={kind} disabled={busy} onChange={e=>setKind(e.target.value as 'private'|'group')}><option value="private">私聊</option><option value="group">群聊</option></select></label>}
    {kind==='private'?<><label>角色<select value={id} onChange={e=>setId(e.target.value)}>{available.map(r=><option key={r.id} value={r.id}>{r.name}</option>)}</select></label>{!available.length&&<p className="muted">请先创建并启用一个角色。</p>}</>:<>
      <p className="muted">群聊支持 2～10 个启用的角色，可混用本地 Mock 和外部模型。外部发言前需确认本次计划。新成员直接读取加入后的消息。</p>
      <div className="member-select">{groupAvailable.map(r=><label className="check-label" key={r.id}><input type="checkbox" checked={ids.includes(r.id)} disabled={busy||(!ids.includes(r.id)&&ids.length>=10)} onChange={e=>setIds(old=>e.target.checked?[...old,r.id]:old.filter(x=>x!==r.id))}/>{r.name} <small>· {models.find(m=>m.id===r.model_profile_id)?.label}</small></label>)}</div>
      {groupAvailable.length<2&&<p className="muted">至少创建两个可用角色。</p>}
      <div className="member-order">{ids.map((member,index)=>{const availableMember=groupAvailable.find(r=>r.id===member);return <div className="member-order-row" key={member}><span>{index+1}. {roles.find(r=>r.id===member)?.name??'未知角色'}{availableMember?'':'（不可用）'}</span><button type="button" className="secondary" disabled={busy||index===0} onClick={()=>move(index,-1)}>↑</button><button type="button" className="secondary" disabled={busy||index===ids.length-1} onClick={()=>move(index,1)}>↓</button><button type="button" className="secondary" disabled={busy} onClick={()=>setIds(old=>old.filter(x=>x!==member))}>移除</button></div>})}</div>
    </>}
    {!existing&&<label>会话名称<input maxLength={128} value={title} onChange={e=>setTitle(e.target.value)} placeholder="可留空使用默认名称"/></label>}
    {error&&<p role="alert" className="chat-error">{error}</p>}<div className="modal-actions"><button type="button" disabled={busy} onClick={onClose}>取消</button><button className="primary" disabled={busy||(kind==='private'?!id:!validGroup)}>{existing?'保存成员':'创建'}</button></div>
  </form></div>
}
