import {useEffect,useRef,useState} from 'react'
import {api,errorText} from '../api/client'
type Kind="plan"|"occurred"|"character_lore"|"anniversary"
type EventFields={kind:Kind;title:string;description:string;event_date:string|null;valid_from:string|null;valid_until:string|null}
type LifeEvent=EventFields&{id:string;status:"pending"|"approved"|"rejected";revision:number;source_message_id:string|null}
const kinds:Record<Kind,string>={plan:"用户计划",occurred:"已发生事件",character_lore:"虚构角色事件",anniversary:"纪念日"}
const states={pending:"待审核",approved:"已批准",rejected:"已撤销/拒绝"}
const blank:EventFields={kind:"plan",title:"",description:"",event_date:null,valid_from:null,valid_until:null}
export function LifeEvents({cid,disabled}:{cid:string;disabled:boolean}){
 const [items,setItems]=useState<LifeEvent[]>([]),[editing,setEditing]=useState<LifeEvent|null|undefined>(undefined),[draft,setDraft]=useState<EventFields>(blank)
 const [status,setStatus]=useState<LifeEvent["status"]>("pending"),[query,setQuery]=useState(""),[filter,setFilter]=useState("all")
 const [busy,setBusy]=useState(false),[error,setError]=useState(""),[notice,setNotice]=useState("")
 const lock=useRef(false),root="/conversations/"+cid+"/life-events"
 useEffect(()=>{const c=new AbortController();api<{items:LifeEvent[]}>(root,{signal:c.signal}).then(r=>{if(!c.signal.aborted)setItems(r.items)}).catch(e=>{if(!c.signal.aborted)setError(errorText(e))});return()=>c.abort()},[root])
 async function action(fn:()=>Promise<void>){if(lock.current||disabled)return;lock.current=true;setBusy(true);setError("");setNotice("");try{await fn()}catch(e){setError(errorText(e))}finally{setBusy(false);lock.current=false}}
 function edit(e:LifeEvent|null){setEditing(e);setDraft(e?{kind:e.kind,title:e.title,description:e.description,event_date:e.event_date,valid_from:e.valid_from,valid_until:e.valid_until}:{...blank});setStatus(e?.status??"pending")}
 function save(){if(editing===undefined||!draft.title.trim())return;const e=editing;if(e&&!window.confirm("确认保存事件更正和审核状态？改期后旧安排停用，请在任务中心重新预览。"))return;void action(async()=>{const result=await api<LifeEvent>(root+(e?"/"+e.id:""),{method:e?"PATCH":"POST",body:e?{...draft,status,expected_revision:e.revision,confirm:true}:draft});setItems(old=>[result,...old.filter(x=>x.id!==result.id)]);setEditing(undefined);setNotice(e?(e.event_date!==draft.event_date?"已改期，请在任务中心重新安排提醒或跟进":"事件已更新"):"事件已保存，待审核")})}
 function review(e:LifeEvent,status:LifeEvent["status"]){if(!window.confirm(status==="approved"?"批准此事件用于本地检索？":"撤销此事件的检索资格？"))return;void action(async()=>{const {kind,title,description,event_date,valid_from,valid_until}=e;const result=await api<LifeEvent>(root+"/"+e.id,{method:"PATCH",body:{kind,title,description,event_date,valid_from,valid_until,status,expected_revision:e.revision,confirm:true}});setItems(old=>old.map(x=>x.id===e.id?result:x));setNotice("事件状态已更新")})}
 function closePlan(e:LifeEvent,done:boolean){
   const label=done?"完成计划并转为已发生事件":"取消计划并撤销检索"
   if(!window.confirm(label+"？关联的未发送提醒和跟进将停用。"))return
   void action(async()=>{
     const {title,description,event_date,valid_from,valid_until}=e
     const result=await api<LifeEvent>(root+"/"+e.id,{method:"PATCH",body:{
       kind:done?"occurred":"plan",title,description,event_date,valid_from,valid_until,
       status:done?"approved":"rejected",expected_revision:e.revision,confirm:true}})
     setItems(old=>old.map(x=>x.id===e.id?result:x))
     setNotice((done?"计划已完成":"计划已取消")+"，关联的未发送任务已停用")
   })
 }
 function remove(e:LifeEvent){if(!window.confirm("删除事件？原聊天、历史运行快照及旧备份不会删除。"))return;void action(async()=>{await api(root+"/"+e.id,{method:"DELETE",body:{expected_revision:e.revision,confirm:true}});setItems(old=>old.filter(x=>x.id!==e.id));setNotice("事件已删除")})}
 const shown=items.filter(e=>(filter==="all"||e.status===filter)&&(e.title+" "+e.description).toLowerCase().includes(query.toLowerCase()))
 return <section className="detail-card life-events"><h2>生活事件</h2><p className="muted">仅当前会话。批准并填写日期后，可在任务中心安排一次跟进。完成转为已发生事件，取消转为已撤销。仅全 Mock 支持本地检索。</p><div className="role-actions"><button disabled={disabled||busy} onClick={()=>edit(null)}>新建生活事件</button><button disabled={disabled||busy} onClick={()=>void action(async()=>setItems((await api<{items:LifeEvent[]}>(root)).items))}>刷新生活事件</button></div><label>搜索事件<input aria-label="搜索生活事件" value={query} onChange={e=>setQuery(e.target.value)}/></label><label>审核状态<select aria-label="生活事件筛选" value={filter} onChange={e=>setFilter(e.target.value)}><option value="all">全部</option>{Object.entries(states).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>{shown.length===0&&<p>暂无符合条件的生活事件</p>}{shown.map(e=><article className="speech-clip life-event" key={e.id}><strong>{e.title}</strong><p>{kinds[e.kind]} · {states[e.status]} · {e.event_date??"日期未指定"}</p><p>{e.description}</p><p>UTC有效期：{e.valid_from??"不限"} 至 {e.valid_until??"不限"}（不含失效日）</p>{e.source_message_id&&<p>来源消息：{e.source_message_id}</p>}<div className="role-actions">{e.kind==="plan"&&e.status==="approved"&&<>
   <button disabled={disabled||busy} onClick={()=>edit(e)}>改期</button>
   <button disabled={disabled||busy} onClick={()=>closePlan(e,true)}>完成计划</button>
   <button disabled={disabled||busy} onClick={()=>closePlan(e,false)}>取消计划</button>
 </>}{e.status!=="approved"&&<button disabled={disabled||busy} onClick={()=>review(e,"approved")}>批准生活事件</button>}{e.status!=="rejected"&&<button disabled={disabled||busy} onClick={()=>review(e,"rejected")}>撤销生活事件</button>}<button disabled={disabled||busy} onClick={()=>edit(e)}>编辑生活事件</button><button disabled={disabled||busy} onClick={()=>remove(e)}>删除生活事件</button></div></article>)}{notice&&<p role="status">{notice}</p>}{error&&<p className="chat-error" role="alert">{error}</p>}{editing!==undefined&&<div className="modal-backdrop"><form className="modal" onSubmit={e=>{e.preventDefault();save()}}><h2>{editing?"更正生活事件":"新建生活事件"}</h2><label>类型<select aria-label="生活事件类型" value={draft.kind} onChange={e=>setDraft({...draft,kind:e.target.value as Kind})}>{Object.entries(kinds).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label><label>标题<input aria-label="生活事件标题" required maxLength={100} value={draft.title} onChange={e=>setDraft({...draft,title:e.target.value})}/></label><label>描述<textarea aria-label="生活事件描述" maxLength={1000} value={draft.description} onChange={e=>setDraft({...draft,description:e.target.value})}/></label>{(["event_date","valid_from","valid_until"] as const).map((k,i)=><label key={k}>{["事件日期（可未知）","UTC生效日","UTC失效日（不含）"][i]}<input aria-label={k} type="date" value={draft[k]??""} onChange={e=>setDraft({...draft,[k]:e.target.value||null})}/></label>)}{editing&&<label>审核状态<select value={status} onChange={e=>setStatus(e.target.value as LifeEvent["status"])}>{Object.entries(states).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>}<p>标题及描述合计最多1800 UTF-8字节。新建默认待审。</p>{error&&<p className="chat-error">{error}</p>}<div className="modal-actions"><button type="button" disabled={busy} onClick={()=>setEditing(undefined)}>取消</button><button className="primary" disabled={busy||disabled||!draft.title.trim()||new TextEncoder().encode(draft.title+" "+draft.description).length>1800}>保存生活事件</button></div></form></div>}</section>
}
