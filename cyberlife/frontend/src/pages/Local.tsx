import {useCallback,useEffect,useRef,useState} from 'react'
import {Shell,Empty,Reserved} from '../components/Shell'
import {Characters,NewConversation} from '../components/Characters'
import {Settings} from '../components/Settings'
import {LocalChat} from './LocalChat'
import {Details} from '../components/Details'
import {api,allPages,connect,errorText} from '../api/client'
import type {Character,CharacterDraft,Conversation,Run,Usage,ModelProfile} from '../types'
export function Local({onMode}:{onMode:(m:'demo'|'local')=>void}){
  const [roles,setRoles]=useState<Character[]>([])
  const [models,setModels]=useState<ModelProfile[]>([])
  const [conversations,setConversations]=useState<Conversation[]>([])
  const [selected,setSelected]=useState('')
  const [page,setPage]=useState('chat')
  const [connected,setConnected]=useState(false)
  const [connecting,setConnecting]=useState(false)
  const [error,setError]=useState('')
  const [usage,setUsage]=useState<Usage|null>(null)
  const [run,setRun]=useState<Run|null>(null)
  const [newChat,setNewChat]=useState(false)
  const [generation,setGeneration]=useState(0)
  const controller=useRef<AbortController|null>(null)
  const [lockNav,setLockNav]=useState(false)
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
      setConnected(true);setGeneration(x=>x+1)
    }catch(e){if(!c.signal.aborted){setError(errorText(e));setRoles([]);setConversations([]);setSelected('')}}
    finally{if(!c.signal.aborted)setConnecting(false)}
  },[])
  useEffect(()=>{void reconnect();return()=>controller.current?.abort()},[reconnect])
  function select(id:string){if(lockNav)return;if(id!==selected||page!=='chat')setRun(null);setSelected(id);setPage('chat')}
  function navigate(id:string){if(lockNav||id===page)return;setRun(null);setPage(id)}
  async function save(draft:CharacterDraft,existing:Character|null){
    const result=await api<Character>(existing?'/characters/'+existing.id:'/characters',{method:existing?'PATCH':'POST',body:existing?{expected_revision:existing.revision,changed_fields:draft}:draft})
    setRoles(old=>existing?old.map(r=>r.id===result.id?result:r):[...old,result])
  }
  async function archive(role:Character){
    const result=await api<Character>('/characters/'+role.id,{method:'DELETE',body:{expected_revision:role.revision}})
    setRoles(old=>old.map(r=>r.id===role.id?result:r))
  }
  async function create(role:Character,title:string){
    const result=await api<Conversation>('/conversations',{method:'POST',body:{kind:'private',title,member_ids:[role.id]}})
    setConversations(old=>[...old,{...result,member_ids:[role.id]}]);select(result.id)
  }
  const conv=conversations.find(c=>c.id===selected)
  const role=roles.find(r=>r.id===conv?.member_ids[0])
  const model=models.find(m=>m.id===role?.model_profile_id)
  return <Shell modelLabel={model?.label??'Mock'} mode="local" onMode={m=>{if(!lockNav)onMode(m)}} connected={connected} usage={usage} conversations={conversations} roles={roles} selected={selected} page={page} onSelect={select} onPage={navigate} onNew={()=>{if(!lockNav&&connected)setNewChat(true);else if(!lockNav)setPage('settings')}} details={page==='chat'&&connected&&conv?<Details model={model} role={role} run={run} usage={usage} demo={false}/>:undefined}>
    {!connected&&page!=='settings'?<Empty title={connecting?'正在连接本地服务':'本地服务未连接'} description={error||'请先启动 Python 后端，再连接。演示模式不需要后端。'} action={<button className="primary" disabled={connecting} onClick={()=>void reconnect()}>重新连接</button>}/>:page==='chat'?(conv?<LocalChat key={conv.id+'-'+generation} conversation={conv} role={role} roles={roles} model={model} onRun={setRun} onUsage={reloadUsage} onNavLock={setLockNav}/>:<Empty title="开始你的赛博生活" description="先创建角色，再创建本地私聊。示例角色不会自动写入数据库。" action={<button className="primary" onClick={()=>navigate('roles')}>创建角色</button>}/>):page==='roles'?<Characters models={models} roles={roles} onSave={save} onArchive={archive} onChat={r=>{const c=conversations.find(c=>c.member_ids.includes(r.id));if(c)select(c.id);else setNewChat(true)}}/>:page==='settings'?<Settings models={models} onModelChange={m=>setModels(old=>old.some(x=>x.id===m.id)?old.map(x=>x.id===m.id?m:x):[...old,m])} demo={false} connected={connected} usage={usage} busy={connecting} error={error} onConnect={()=>{if(!lockNav)void reconnect()}}/>:<Reserved page={page}/>}
    {newChat&&<NewConversation roles={roles} onClose={()=>setNewChat(false)} onCreate={create}/>}
  </Shell>
}
