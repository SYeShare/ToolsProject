import {useEffect,useRef,useState} from 'react'
import {Shell,Empty,Reserved} from '../components/Shell'
import {Chat} from '../components/Chat'
import {Details} from '../components/Details'
import {Characters} from '../components/Characters'
import {Settings} from '../components/Settings'
import {demoRoles,demoConversations,demoInitial,demoReplies,exampleMessage,sampleUsage} from '../mock/demoData'
import type {Character,Message,Run} from '../types'
import {active} from '../types'
export function Demo({onMode}:{onMode:(m:'demo'|'local')=>void}){
  const [selected,setSelected]=useState('demo-group')
  const [page,setPage]=useState('chat')
  const [histories,setHistories]=useState(demoInitial)
  const [draft,setDraft]=useState('')
  const [run,setRun]=useState<Run|null>(null)
  const [speaker,setSpeaker]=useState<Character|undefined>(demoRoles[1])
  const [partial,setPartial]=useState('')
  const [paused,setPaused]=useState(false)
  const [maxTurns,setMaxTurns]=useState(3)
  const [mention,setMention]=useState('')
  const timer=useRef<ReturnType<typeof setTimeout>|null>(null)
  const epoch=useRef(0)
  const conv=demoConversations.find(c=>c.id===selected)!
  const members=demoRoles.filter(r=>conv.member_ids.includes(r.id))
  function clear(){epoch.current++;if(timer.current!==null){clearTimeout(timer.current);timer.current=null}}
  useEffect(()=>()=>{epoch.current++;if(timer.current!==null)clearTimeout(timer.current)},[])
  function stop(){clear();setPartial('');setRun(r=>r&&active(r)?{...r,status:'cancelled'}:r)}
  function select(id:string){stop();setSelected(id);setDraft('');setRun(null);setMention('');setSpeaker(demoRoles.find(r=>r.id===demoConversations.find(c=>c.id===id)?.member_ids[0]));setPage('chat')}
  function send(){
    if(paused||active(run)||!draft.trim()||timer.current!==null)return
    const id='demo-'+crypto.randomUUID()
    const turnCount=conv.kind==='group'?maxTurns:1
    const start=Math.max(0,members.findIndex(r=>r.id===mention))
    const marker=++epoch.current
    setHistories(h=>({...h,[selected]:[...h[selected],exampleMessage(id, h[selected].length+1,draft)]}))
    setDraft('')
    function turn(i:number){
      if(epoch.current!==marker)return
      const role=members[(start+i)%members.length],text=demoReplies[(start+i)%demoReplies.length]
      setSpeaker(role);setPartial('');setRun({id,conversation_id:selected,status:'running',max_turns:turnCount,current_turn:i+1,error_code:null})
      let n=0
      function tick(){
        if(epoch.current!==marker)return
        n+=3
        setPartial(text.slice(0,n))
        if(n<text.length){timer.current=setTimeout(tick,55);return}
        setHistories(h=>({...h,[selected]:[...h[selected],exampleMessage(id+'-'+i,h[selected].length+1,text,role)]}))
        setPartial('')
        if(i+1<turnCount){timer.current=setTimeout(()=>turn(i+1),250)}
        else{timer.current=null;setRun(r=>r?{...r,status:'completed'}:r)}
      }
      timer.current=setTimeout(tick,300)
    }
    turn(0)
  }
  const details=page==='chat'?<Details role={speaker??members[0]} run={run} usage={sampleUsage} demo group={conv.kind==='group'} maxTurns={conv.kind==='group'?maxTurns:1}/>:undefined
  return <Shell mode="demo" onMode={onMode} connected={false} usage={sampleUsage} paused={paused} onPause={()=>{if(!paused)stop();setPaused(!paused)}} conversations={demoConversations} roles={demoRoles} selected={selected} page={page} onSelect={select} onPage={x=>{stop();setPage(x)}} onNew={()=>{stop();setPage('new')}} details={details}>
    {page==='chat'?<Chat key={selected} conversation={conv} roles={demoRoles} messages={histories[selected]} run={run} draft={draft} onDraft={setDraft} onSend={send} onStop={stop} busy={false} disabled={paused} partial={partial} speaker={speaker} demo maxTurns={maxTurns} onTurns={conv.kind==='group'?setMaxTurns:undefined} onMention={setMention} mention={mention}/>:page==='roles'?<Characters roles={demoRoles} readOnly onChat={r=>{const c=demoConversations.find(c=>c.kind==='private'&&c.member_ids.includes(r.id));if(c)select(c.id)}}/>:page==='settings'?<Settings demo connected={false} usage={sampleUsage}/>:page==='new'?<Empty title="创建真实本地会话" description="演示模式不会写入数据库。切换本地私聊后可创建角色及会话。" action={<button className="primary" onClick={()=>onMode('local')}>进入本地私聊</button>}/>:<Reserved page={page}/>}
  </Shell>
}
