import {useCallback,useEffect,useRef,useState} from 'react'
import {Shell,Empty,Reserved} from '../components/Shell'
import {Characters,NewConversation} from '../components/Characters'
import {Settings} from '../components/Settings'
import {BillingPage} from '../components/Billing'
import {LocalChat} from './LocalChat'
import {Details} from '../components/Details'
import {Memories} from '../components/Memories'
import {ChannelsPage} from '../components/Channels'
import {Tasks} from '../components/Tasks'
import {SocialPage} from '../components/Social'
import {api,allPages,connect,errorText} from '../api/client'
import type {Character,CharacterDraft,Conversation,Run,Usage,ModelProfile,RuntimeState} from '../types'
export function Local({onMode}:{onMode:(m:'demo'|'local')=>void}){
  const [roles,setRoles]=useState<Character[]>([])
  const [models,setModels]=useState<ModelProfile[]>([])
  const [conversations,setConversations]=useState<Conversation[]>([])
  // 草稿仅存于本地页面内存，切换会话或功能页时按会话隔离。
  const [drafts,setDrafts]=useState<Record<string,{text:string;revision:number}>>({})
  function editDraft(cid:string,text:string,submittedRevision?:number){
    setDrafts(old=>{
      const revision=old[cid]?.revision??0
      if(submittedRevision!==undefined&&submittedRevision!==revision)return old
      return {...old,[cid]:{text,revision:revision+1}}
    })
  }
  const [selected,setSelected]=useState(()=>new URLSearchParams(location.search).get('conversation')??'')
  const [page,setPage]=useState('chat')
  const networkJump=useRef(false)
  useEffect(()=>{
    if(page!=='settings'||!networkJump.current)return
    networkJump.current=false
    const advanced=document.querySelector<HTMLDetailsElement>('.network-advanced')
    if(advanced)advanced.open=true
    document.querySelector('.info-network [aria-label="联网连接方式"]')?.scrollIntoView({block:'center'})
  },[page])
  const [connected,setConnected]=useState(false)
  const [connecting,setConnecting]=useState(false)
  const [error,setError]=useState('')
  const [usage,setUsage]=useState<Usage|null>(null)
  const [run,setRun]=useState<Run|null>(null)
  const [newChat,setNewChat]=useState(false)
  const [editGroup,setEditGroup]=useState<Conversation|undefined>(undefined)
  const [initialRole,setInitialRole]=useState<string|undefined>(undefined)
  const [generation,setGeneration]=useState(0)
  const controller=useRef<AbortController|null>(null)
  const [lockNav,setLockNav]=useState(false)
  const [runtime,setRuntime]=useState<RuntimeState|null>(null)
  const [runtimeBusy,setRuntimeBusy]=useState(false)
  const [runtimeError,setRuntimeError]=useState('')
  const [stopped,setStopped]=useState(false)
  const reloadUsage=useCallback(async()=>{try{setUsage(await api<Usage>('/usage'))}catch{setUsage(null)}},[])
  const reconnect=useCallback(async()=>{
    controller.current?.abort()
    const c=new AbortController();controller.current=c
    setConnecting(true);setConnected(false);setError('');setRun(null);setUsage(null)
    try{
      await connect(c.signal)
      const [rs,cs,u,ms]=await Promise.all([allPages<Character>('/characters',c.signal),allPages<Conversation>('/conversations',c.signal),api<Usage>('/usage',{signal:c.signal}),allPages<ModelProfile>('/models',c.signal)])
      if(c.signal.aborted)return
      setRoles(rs);setConversations(cs);setUsage(u);setModels(ms)
      setSelected(old=>cs.some(x=>x.id===old)?old:cs[0]?.id??'')
      setStopped(false);setConnected(true);setGeneration(x=>x+1)
    }catch(e){if(!c.signal.aborted){setError(errorText(e))}}
    finally{if(!c.signal.aborted)setConnecting(false)}
  },[])
  useEffect(()=>{void reconnect();return()=>controller.current?.abort()},[reconnect])
  useEffect(()=>{
    if(!connected)return
    const url=new URL(location.href)
    if(selected)url.searchParams.set('conversation',selected)
    else url.searchParams.delete('conversation')
    history.replaceState(null,'',url)
  },[selected,connected])
  useEffect(()=>{
    if(!connected)return
    let alive=true
    const refresh=async()=>{try{const state=await api<RuntimeState>('/runtime');if(alive)setRuntime(state)}catch{if(alive)setRuntime(null)}}
    void refresh()
    const timer=setInterval(()=>void refresh(),1500)
    return()=>{alive=false;clearInterval(timer)}
  },[connected])
  async function togglePause(){
    if(!runtime||runtimeBusy)return
    setRuntimeBusy(true);setRuntimeError('')
    try{setRuntime(await api<RuntimeState>('/runtime/pause',{method:'POST',body:{paused:!runtime.paused}}))}catch(e){setRuntimeError(errorText(e))}finally{setRuntimeBusy(false)}
  }
  async function stopService(){
    if(runtimeBusy||!runtime?.managed||!window.confirm('退出 CyberLife？所有正在运行和排队的聊天将停止，已完成消息保留。'))return
    setRuntimeBusy(true);setRuntimeError('')
    try{await api('/runtime/stop',{method:'POST',body:{}});setConnected(false);setRuntime(null);setUsage(null);setError('');setStopped(true)}catch(e){setRuntimeError('退出未确认：'+errorText(e))}finally{setRuntimeBusy(false)}
  }
  function select(id:string){if(lockNav)return;if(id!==selected||page!=='chat')setRun(null);setSelected(id);setPage('chat')}
  function navigate(id:string){if(lockNav||id===page)return;setRun(null);setPage(id)}
  async function save(draft:CharacterDraft,existing:Character|null){
    const result=await api<Character>(existing?'/characters/'+existing.id:'/characters',{method:existing?'PATCH':'POST',body:existing?{expected_revision:existing.revision,changed_fields:draft}:draft})
    if(existing&&existing.model_profile_id!==result.model_profile_id&&
      existing.name===result.name&&existing.persona===result.persona&&existing.style===result.style&&
      existing.background===result.background&&existing.boundaries===result.boundaries&&!!existing.enabled===!!result.enabled){
      const before=models.find(m=>m.id===existing.model_profile_id)
      const after=models.find(m=>m.id===result.model_profile_id)
      if(before?.enabled&&after?.enabled&&before.provider===after.provider&&before.base_url===after.base_url){
        for(const c of conversations.filter(c=>c.member_ids.includes(result.id))){
          try{
            const key='cyberlife.text.v1.'+c.id
            const value=localStorage.getItem(key)
            if(!value)continue
            const split=value.indexOf('|')
            const scope=JSON.parse(value.slice(0,split))
            const member=scope[2].find(([id]:[string])=>id===result.id)
            if(member?.[1]!==existing.revision||scope[1]!== (c.revision??null))continue
            if(c.kind==='private'||scope[3]===before.id){
              if(scope[3]!==before.id||scope[4]!==before.revision)continue
              scope[3]=after.id
              scope[4]=after.revision
            }
            member[1]=result.revision
            localStorage.setItem(key,JSON.stringify(scope)+value.slice(split))
          }catch{ /* Unavailable or obsolete local grant: confirm on next send. */ }
        }
      }
    }
    setRoles(old=>existing?old.map(r=>r.id===result.id?result:r):[...old,result])
  }
  async function archive(role:Character){
    const result=await api<Character>('/characters/'+role.id,{method:'DELETE',body:{expected_revision:role.revision}})
    setRoles(old=>old.map(r=>r.id===role.id?result:r))
  }
  async function create(kind:'private'|'group',ids:string[],title:string){
    const result=await api<Conversation>('/conversations',{method:'POST',body:{kind,title,member_ids:ids}})
    setConversations(old=>[...old,result]);select(result.id)
  }
  async function editMembers(_kind:'private'|'group',ids:string[]){
    if(!editGroup)return
    const result=await api<Conversation>('/conversations/'+editGroup.id+'/members',{method:'PATCH',body:{expected_revision:editGroup.revision,member_ids:ids}})
    setConversations(old=>old.map(c=>c.id===result.id?result:c))
    setGeneration(n=>n+1)
  }
  const conv=conversations.find(c=>c.id===selected)
  const role=roles.find(r=>r.id===(conv?.kind==='group'&&run?.current_character_id?run.current_character_id:conv?.member_ids[0]))
  const model=models.find(m=>m.id===role?.model_profile_id)
  const groupReady=!!conv&&conv.member_ids.length>=2&&conv.member_ids.every(id=>roles.some(r=>r.id===id&&r.enabled&&!r.archived_at&&models.some(m=>m.id===r.model_profile_id&&m.enabled)))
  const groupExternal=!!conv&&conv.kind==='group'&&conv.member_ids.some(id=>roles.some(r=>r.id===id&&models.some(m=>m.id===r.model_profile_id&&m.provider==='openai_compatible')))
  return <Shell paused={runtime?.paused} onPause={runtime&&!runtime.closing&&!runtime.storage_fault&&!runtimeBusy?()=>void togglePause():undefined} modelLabel={conv?.kind==='group'?(groupExternal?'多模型群聊':'群聊 Mock'):model?.label??'Mock'} mode="local" onMode={m=>{if(!lockNav)onMode(m)}} connected={connected} usage={usage} conversations={conversations} roles={roles} selected={selected} page={page} onSelect={select} onPage={navigate} onNew={()=>{if(!lockNav&&connected){setInitialRole(undefined);setNewChat(true)}else if(!lockNav)setPage('settings')}} details={page==='chat'&&connected&&conv?<Details onBudget={()=>navigate('settings')} group={conv.kind==='group'} model={model} role={role} run={run} usage={usage} demo={false}/>:undefined}>
    {!connected&&page!=='settings'?<Empty title={connecting?'正在检查本地服务':stopped?'软件已退出':'本地服务未连接'} description={stopped?'请在 CyberLife 目录双击 Start-CyberLife.bat，启动后再连接。网页不能直接启动本机程序。':(error||'请先双击 Start-CyberLife.bat 启动服务，再连接。演示模式不需要后端。')} action={<button className="primary" disabled={connecting} onClick={()=>void reconnect()}>{stopped?'启动后重新连接':'重新连接'}</button>}/>:page==='chat'?(conv?<LocalChat onNetwork={()=>{if(!lockNav){networkJump.current=true;navigate('settings')}}} onBudget={()=>navigate('settings')} key={conv.id+'-'+generation}
      input={drafts[conv.id]??{text:'',revision:0}}
      onDraft={(text,submittedRevision)=>editDraft(conv.id,text,submittedRevision)}
      conversation={conv} role={role} roles={roles} model={model} groupReady={groupReady} groupExternal={groupExternal} runtimeBlocked={!!(runtime?.paused||runtime?.closing||runtime?.storage_fault||runtime?.disk?.low)} onManageMembers={conv.kind==='group'?()=>setEditGroup(conv):undefined} onRun={setRun} onUsage={reloadUsage} onNavLock={setLockNav}/>:<Empty title="开始你的赛博生活" description="先创建角色，再创建本地私聊或群聊。示例角色不会自动写入数据库。" action={<button className="primary" onClick={()=>navigate('roles')}>创建角色</button>}/>):page==='roles'?<Characters models={models} roles={roles} onPersonaChange={role=>setRoles(old=>old.map(r=>r.id===role.id?role:r))} onAvatarChange={(rid,revision,avatar_asset_id)=>setRoles(old=>old.map(r=>r.id===rid?{...r,revision,avatar_asset_id}:r))} onSave={save} onArchive={archive} onChat={r=>{const c=conversations.find(c=>c.kind==='private'&&c.member_ids.includes(r.id));if(c)select(c.id);else {setInitialRole(r.id);setNewChat(true)}}}/>:page==='social'?<SocialPage conversations={conversations} roles={roles} models={models} initial={selected} onUsage={reloadUsage}/>:page==='memory'?<Memories conversations={conversations} roles={roles} models={models} initial={selected} onUsage={reloadUsage}/>:page==='tasks'?<Tasks conversations={conversations} roles={roles} models={models} initial={selected} paused={!!runtime?.paused} onChat={select}/>:page==='channels'||page==='review'?<ChannelsPage onUsage={reloadUsage} key={page} reviewPage={page==='review'} paused={!!runtime?.paused} onReview={()=>navigate('review')}/>:page==='billing'?<BillingPage/>:page==='settings'?<Settings onBudget={setUsage} onConversations={setConversations} runtime={runtime} runtimeBusy={runtimeBusy} runtimeError={runtimeError} stopped={stopped} onStop={runtime?.managed?()=>void stopService():undefined} models={models} onModelChange={m=>{setModels(old=>m.archived_at?old.filter(x=>x.id!==m.id):old.some(x=>x.id===m.id)?old.map(x=>x.id===m.id?m:x):[...old,m]);void reloadUsage()}} demo={false} connected={connected} usage={usage} busy={connecting} error={error} onConnect={()=>{if(!lockNav)void reconnect()}}/>:<Reserved page={page}/>}
    {newChat&&<NewConversation models={models} initialRole={initialRole} roles={roles} onClose={()=>setNewChat(false)} onCreate={create}/>}
    {editGroup&&<NewConversation models={models} existing={editGroup} roles={roles} onClose={()=>setEditGroup(undefined)} onCreate={editMembers}/>}
  </Shell>
}
