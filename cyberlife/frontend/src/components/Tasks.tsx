import {useEffect,useRef,useState} from 'react'
import {api,errorText} from '../api/client'
import type {Conversation,Character} from '../types'
type Config={conversation_id:string;title:string;content:string;kind:'greeting'|'reminder';frequency:'daily'|'once';local_date:string|null;clock:string;offset_minutes:number;quiet_start:string;quiet_end:string;enabled:boolean}
type Job=Omit<Config,'enabled'>&{id:string;character_id:string;revision:number;enabled:number;next_due_at:string|null}
type Occurrence={job_id:string;title:string;conversation_id:string;scheduled_at:string;recorded_at:string;status:'sent'|'skipped';reason:string|null;message_id:string|null}
type Data={items:Job[];history:Occurrence[];global_daily_limit:number;role_daily_limit:number}
const reasons:Record<string,string>={expired:'离线或过期',paused:'全局暂停',quiet:'安静时段',role_unavailable:'角色不可用',busy:'会话忙碌',daily_limit:'达到每日上限'}
const format=(v:string|null)=>v?new Date(v).toLocaleString('zh-CN',{hour12:false}):'—'
function config(j:Job):Config{return {conversation_id:j.conversation_id,title:j.title,content:j.content,kind:j.kind,frequency:j.frequency,local_date:j.local_date,clock:j.clock,offset_minutes:j.offset_minutes,quiet_start:j.quiet_start,quiet_end:j.quiet_end,enabled:!!j.enabled}}
export function Tasks({conversations,roles,initial,paused,onChat}:{conversations:Conversation[];roles:Character[];initial:string;paused:boolean;onChat:(cid:string)=>void}){
  const eligible=conversations.filter(c=>c.kind==='private'&&roles.some(r=>r.id===c.member_ids[0]&&r.enabled&&!r.archived_at))
  const [data,setData]=useState<Data|null>(null)
  const [editing,setEditing]=useState<Job|null|undefined>(undefined)
  const [draft,setDraft]=useState<Config>({conversation_id:'',title:'早安问候',content:'早上好，今天也祝你顺利。',kind:'greeting',frequency:'daily',local_date:null,clock:'09:00',offset_minutes:-new Date().getTimezoneOffset(),quiet_start:'22:00',quiet_end:'08:00',enabled:false})
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  const lock=useRef(false)
  const requestKey=useRef('')
  const alive=useRef(true)
  const loadVersion=useRef(0)
  async function reload(){const version=++loadVersion.current;const r=await api<Data>('/scheduled-jobs');if(alive.current&&version===loadVersion.current)setData(r)}
  useEffect(()=>{alive.current=true;let reading=false;const refresh=async()=>{if(reading||lock.current)return;reading=true;try{await reload()}catch(e){if(alive.current)setError(errorText(e))}finally{reading=false}};void refresh();const t=setInterval(()=>void refresh(),2000);return()=>{alive.current=false;clearInterval(t)}},[])
  async function action(fn:()=>Promise<void>){if(lock.current)return;lock.current=true;setBusy(true);setError('');try{await fn();await reload()}catch(e){if(alive.current)setError(errorText(e))}finally{lock.current=false;if(alive.current)setBusy(false)}}
  function edit(j:Job|null){
    requestKey.current=crypto.randomUUID()
    setDraft(j?config(j):{conversation_id:eligible.some(c=>c.id===initial)?initial:eligible[0]?.id??'',title:'早安问候',content:'早上好，今天也祝你顺利。',kind:'greeting',frequency:'daily',local_date:null,clock:'09:00',offset_minutes:-new Date().getTimezoneOffset(),quiet_start:'22:00',quiet_end:'08:00',enabled:false})
    setEditing(j);setError('')
  }
  function save(){if(editing===undefined)return;const j=editing;void action(async()=>{await api('/scheduled-jobs'+(j?'/'+j.id:''),{method:j?'PATCH':'POST',body:j?{expected_revision:j.revision,config:draft}:{id:requestKey.current,config:draft}});setEditing(undefined)})}
  function toggle(j:Job){void action(async()=>{await api('/scheduled-jobs/'+j.id,{method:'PATCH',body:{expected_revision:j.revision,config:{...config(j),enabled:!j.enabled}}})})}
  function remove(j:Job){if(!window.confirm('删除任务并停止未来触发？已发送消息和执行记录仍保留。'))return;void action(async()=>{await api('/scheduled-jobs/'+j.id,{method:'DELETE',body:{expected_revision:j.revision}})})}
  const name=(cid:string)=>conversations.find(c=>c.id===cid)?.title??'不可用会话'
  return <section className="page task-page">
    <div className="page-heading"><div><h1>任务中心</h1><p>本地定时问候与提醒 · 默认停用 · 不调用模型</p></div><button className="primary" disabled={busy||!data||!eligible.length} onClick={()=>edit(null)}>新建任务</button></div>
    <div className="detail-card task-overview"><p>{paused?'全局已暂停：到期任务跳过':'调度器运行中（服务开启时）'} · 每日全局 {data?.global_daily_limit??10} 条 / 单角色 {data?.role_daily_limit??3} 条（UTC 日）</p><p className="muted">错过、安静时段或会话忙碌时不补发。关闭浏览器不停止后端；退出软件则停止调度。定时文本保存于聊天历史，未来普通外部聊天授权可能包含该历史。</p></div>
    {error&&editing===undefined&&<p className="chat-error" role="alert">{error}</p>}
    {!eligible.length&&<p className="muted">请先创建可用的私聊角色及会话。</p>}
    {!data?<p className="muted">加载任务中…</p>:<><div className="role-grid task-grid">{data.items.map(j=><article className="role-card task-card" key={j.id}><h2>{j.title}</h2><span className="tag">{j.enabled?'已启用':'已停用'}</span><p>{j.kind==='greeting'?'定时问候':'定时提醒'} · {name(j.conversation_id)}</p><p>{j.frequency==='daily'?'每天':j.local_date} {j.clock}（UTC {j.offset_minutes>=0?'+':''}{j.offset_minutes/60} 小时）</p><p>安静时段 {j.quiet_start===j.quiet_end?'关闭':j.quiet_start+'–'+j.quiet_end}</p><p>下次触发：{format(j.next_due_at)}（浏览器时间）</p><p>{j.content}</p><div className="role-actions"><button disabled={busy} onClick={()=>toggle(j)}>{j.enabled?'停用':'启用'}</button><button disabled={busy} onClick={()=>edit(j)}>编辑任务</button><button disabled={busy} onClick={()=>remove(j)}>删除任务</button><button disabled={!conversations.some(c=>c.id===j.conversation_id)} onClick={()=>onChat(j.conversation_id)}>打开会话</button></div></article>)}</div>
    {!data.items.length&&<p className="muted">暂无任务。新建后手动启用。</p>}
    <section className="detail-card task-history"><h2>执行记录（最近100条）</h2>{data.history.length?data.history.map(o=><div key={o.job_id+o.scheduled_at} className="task-occurrence"><strong>{o.title}</strong><span>{o.status==='sent'?'已发送':'已跳过 · '+(reasons[o.reason??'']??o.reason)}</span><p className="muted">计划 {format(o.scheduled_at)} · 记录 {format(o.recorded_at)} · {name(o.conversation_id)}</p></div>):<p className="muted">暂无执行记录。</p>}</section></>}
    {editing!==undefined&&<div className="modal-backdrop"><form className="modal" onSubmit={e=>{e.preventDefault();save()}}><h2>{editing?'编辑任务':'新建任务'}</h2><label>目标私聊<select required value={draft.conversation_id} onChange={e=>setDraft({...draft,conversation_id:e.target.value})}>{eligible.map(c=><option key={c.id} value={c.id}>{c.title} · {roles.find(r=>r.id===c.member_ids[0])?.name}</option>)}</select></label>
      <label>任务名称<input aria-label="任务名称" required maxLength={80} value={draft.title} onChange={e=>setDraft({...draft,title:e.target.value})}/></label>
      <label>类型<select value={draft.kind} onChange={e=>setDraft({...draft,kind:e.target.value as Config['kind']})}><option value="greeting">定时问候</option><option value="reminder">定时提醒</option></select></label>
      <label>发送文本<textarea required maxLength={500} value={draft.content} onChange={e=>setDraft({...draft,content:e.target.value})}/></label>
      <label>频率<select value={draft.frequency} onChange={e=>setDraft({...draft,frequency:e.target.value as Config['frequency']})}><option value="daily">每日</option><option value="once">单次</option></select></label>
      {draft.frequency==='once'&&<label>日期<input type="date" required value={draft.local_date??''} onChange={e=>setDraft({...draft,local_date:e.target.value||null})}/></label>}
      <label>触发时间<input type="time" required value={draft.clock} onChange={e=>setDraft({...draft,clock:e.target.value})}/></label>
      <label>固定 UTC 偏移（分钟）<input type="number" required min={-720} max={840} step={1} value={draft.offset_minutes} onChange={e=>setDraft({...draft,offset_minutes:Number(e.target.value)})}/></label><p className="muted">中国 +480，日本 +540；固定偏移不自动切换夏令时。</p>
      <label>安静时段开始<input type="time" required value={draft.quiet_start} onChange={e=>setDraft({...draft,quiet_start:e.target.value})}/></label><label>安静时段结束<input type="time" required value={draft.quiet_end} onChange={e=>setDraft({...draft,quiet_end:e.target.value})}/></label><p className="muted">开始与结束相同表示关闭安静时段。</p>
      <label className="check-label"><input type="checkbox" checked={draft.enabled} onChange={e=>setDraft({...draft,enabled:e.target.checked})}/>启用任务</label>{error&&<p role="alert" className="chat-error">{error}</p>}
      <div className="modal-actions"><button type="button" disabled={busy} onClick={()=>setEditing(undefined)}>取消</button><button className="primary" disabled={busy||!draft.conversation_id||!draft.title.trim()||!draft.content.trim()}>保存任务</button></div></form></div>}
  </section>
}
