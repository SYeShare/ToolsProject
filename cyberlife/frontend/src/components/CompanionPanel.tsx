import {useEffect,useState} from 'react'
import {api,errorText} from '../api/client'
import type {Conversation} from '../types'
type Policy={conversation_id:string;revision:number;enabled:number;active:boolean;allow_greeting:number;allow_event:number;quiet_start:string;quiet_end:string;offset_minutes:number;cooldown_minutes:number;issued_at:string|null;expires_at:string|null}
type Suggestion={can_remind:boolean;followup:"available"|"scheduled"|"sent";id:string;revision:number;title:string;event_date:string;content:string}
type Plan={approval_token:string;due:string;expires_at:string;role_name:string;cost:string;config:{content:string;title:string};expires_in:number}
type Draft={enabled:boolean;allow_greeting:boolean;allow_event:boolean;quiet_start:string;quiet_end:string;offset_minutes:number;cooldown_minutes:number}
const blank:Draft={enabled:false,allow_greeting:true,allow_event:true,quiet_start:"22:00",quiet_end:"08:00",offset_minutes:-new Date().getTimezoneOffset(),cooldown_minutes:120}
export function CompanionPanel({conversations,initial,busy,paused,action}:{conversations:Conversation[];initial:string;busy:boolean;paused:boolean;action:(fn:()=>Promise<void>)=>Promise<void>}){
 const [cid,setCid]=useState(conversations.some(c=>c.id===initial)?initial:conversations[0]?.id??"")
 const [policy,setPolicy]=useState<Policy|null>(null),[draft,setDraft]=useState<Draft>(blank),[suggestions,setSuggestions]=useState<Suggestion[]>([])
 const [kind,setKind]=useState<"greeting"|"event"|"followup">("greeting"),[event,setEvent]=useState(""),[day,setDay]=useState(""),[clock,setClock]=useState("09:00")
 const [plan,setPlan]=useState<Plan|null>(null),[notice,setNotice]=useState(""),[error,setError]=useState("")
 const [loading,setLoading]=useState(false)
 useEffect(()=>{if(!conversations.some(c=>c.id===cid)){setCid(conversations[0]?.id??"");setPolicy(null);setPlan(null)}},[conversations,cid])
 const root="/conversations/"+cid
 function display(p:Policy){setPolicy(p);setDraft({enabled:!!p.enabled,allow_greeting:!!p.allow_greeting,allow_event:!!p.allow_event,quiet_start:p.quiet_start,quiet_end:p.quiet_end,offset_minutes:p.revision?p.offset_minutes:-new Date().getTimezoneOffset(),cooldown_minutes:p.cooldown_minutes});setPlan(null)}
 async function refresh(){display(await api<Policy>(root+"/companion-policy"));setSuggestions((await api<{items:Suggestion[]}>(root+"/companion-suggestions")).items);setEvent("")}
 useEffect(()=>{if(!cid)return;const c=new AbortController();setLoading(true);setPolicy(null);setSuggestions([]);setEvent("");setPlan(null);setNotice("");setError("");Promise.all([api<Policy>(root+"/companion-policy",{signal:c.signal}),api<{items:Suggestion[]}>(root+"/companion-suggestions",{signal:c.signal})]).then(([p,s])=>{if(!c.signal.aborted){display(p);setSuggestions(s.items)}}).catch(e=>{if(!c.signal.aborted)setError(errorText(e))}).finally(()=>{if(!c.signal.aborted)setLoading(false)});return()=>c.abort()},[cid])
 function change(p:Partial<Draft>){setDraft(d=>({...d,...p}));setPlan(null)}
 const disabled=busy||loading||!policy
 const changed=!!policy&&Object.entries(draft).some(([k,v])=>typeof v==="boolean"?Number(v)!==policy[k as keyof Policy]:v!==policy[k as keyof Policy])
 function save(){if(!policy||draft.enabled&&paused)return;if(!window.confirm(draft.enabled?"确认7天陪伴策略授权？只允许明确确认的本地固定文本，不自动创建任务。修改策略会停用原陪伴任务。":"撤销陪伴策略并停用其未发送任务？"))return;void action(async()=>{await api(root+"/companion-policy",{method:"PATCH",body:{expected_revision:policy.revision,...draft,confirm:true}});await refresh();setNotice(draft.enabled?"陪伴策略已授权":"陪伴策略已撤销")})}
 const selected=suggestions.find(e=>e.id===event)
 const payload={conversation_id:cid,expected_revision:policy?.revision??0,kind,event_id:kind!=="greeting"?selected?.id??null:null,event_revision:kind!=="greeting"?selected?.revision??null:null,local_date:day,clock}
 const canPlan=!!policy?.active&&!paused&&!changed&&!disabled&&!!day&&!!clock&&(kind!=="greeting"?!!selected&&(kind==="event"?selected.can_remind:selected.followup==="available")&&!!policy.allow_event:!!policy.allow_greeting)
 function preview(){if(!canPlan)return;void action(async()=>{setPlan(await api<Plan>("/companion-jobs/preview",{method:"POST",body:payload}));setNotice("")})}
 function confirm(){if(!plan||!canPlan||!window.confirm("确认创建本次陪伴任务？仅在显示的时间与会话发送显示的固定正文；不补发。"))return;void action(async()=>{await api("/companion-jobs",{method:"POST",body:{...payload,id:crypto.randomUUID(),approval_token:plan.approval_token,confirm:true}});setPlan(null);if(kind==="followup")await refresh();setNotice("陪伴任务已创建")})}
 return <section className="detail-card memory-controls companion-panel"><h2>主动陪伴策略</h2><p>独立授权，默认关闭。支持已启用模型的私聊，固定文本 0 次模型调用；每日每会话1条、全局3条（UTC日），仍受普通任务限额、安静时段与冷却限制。不会自动创建任务或要求回复。</p>
 <label>陪伴会话<select aria-label="陪伴会话" value={cid} disabled={busy||!conversations.length} onChange={e=>setCid(e.target.value)}>{conversations.map(c=><option key={c.id} value={c.id}>{c.title}</option>)}</select></label>
 {!conversations.length&&<p>请先创建可用的私聊。</p>}
 {policy&&<><p>策略状态：{policy.active?"已授权":policy.enabled?"已失效":"未启用"} · revision {policy.revision}{policy.expires_at?" · 授权至 "+new Date(policy.expires_at).toLocaleString("zh-CN"):""}</p>
 <form className="memory-controls" onSubmit={e=>{e.preventDefault();save()}}>
 <label className="check-label"><input aria-label="启用陪伴策略" type="checkbox" checked={draft.enabled} disabled={disabled||paused&&!draft.enabled} onChange={e=>change({enabled:e.target.checked})}/>启用陪伴策略（7天授权）</label>
 <label className="check-label"><input type="checkbox" checked={draft.allow_greeting} disabled={disabled} onChange={e=>change({allow_greeting:e.target.checked})}/>允许轻量问候</label>
 <label className="check-label"><input type="checkbox" checked={draft.allow_event} disabled={disabled} onChange={e=>change({allow_event:e.target.checked})}/>允许生活事件提醒和跟进</label>
 <label>安静开始<input aria-label="陪伴安静开始" type="time" required value={draft.quiet_start} disabled={disabled} onChange={e=>change({quiet_start:e.target.value})}/></label>
 <label>安静结束<input aria-label="陪伴安静结束" type="time" required value={draft.quiet_end} disabled={disabled} onChange={e=>change({quiet_end:e.target.value})}/></label>
 <label>固定UTC偏移（分钟）<input aria-label="陪伴时区偏移" type="number" min={-720} max={840} required value={draft.offset_minutes} disabled={disabled} onChange={e=>change({offset_minutes:Number(e.target.value)})}/></label>
 <label>冷却分钟（至少120）<input aria-label="陪伴冷却" type="number" min={120} max={10080} required value={draft.cooldown_minutes} disabled={disabled} onChange={e=>change({cooldown_minutes:Number(e.target.value)})}/></label>
 <div className="role-actions"><button className="primary" disabled={disabled||paused&&draft.enabled||draft.quiet_start===draft.quiet_end||draft.enabled&&!draft.allow_event&&!draft.allow_greeting}>保存陪伴策略</button><button type="button" disabled={disabled} onClick={()=>void action(refresh)}>刷新陪伴策略</button></div>
 </form>
 <h3>单次陪伴任务预览</h3><p>在记忆页批准带日期的计划或纪念日。提醒可安排在事件前或当天，跟进可安排在当天结束后或随后七天内。改期后需重新预览。每个事件只跟进一次，未回复上次主动消息或要求安静时跳过。</p>
 <label>类型<select aria-label="陪伴任务类型" value={kind} disabled={disabled} onChange={e=>{setKind(e.target.value as "greeting"|"event"|"followup");setEvent("");setPlan(null)}}><option value="greeting">轻量问候</option><option value="event">生活事件提醒</option><option value="followup">生活事件跟进</option></select></label>
 {kind!=="greeting"&&<label>事件建议<select aria-label="陪伴事件建议" value={event} disabled={disabled} onChange={e=>{setEvent(e.target.value);setPlan(null)}}><option value="">选择已审核事件</option>{suggestions.filter(s=>kind==="followup"||s.can_remind).map(s=><option disabled={kind==="followup"&&s.followup!=="available"} key={s.id} value={s.id}>{s.event_date} · {s.title}{kind==="followup"&&(s.followup==="sent"?" · 已问过":s.followup==="scheduled"?" · 已安排":"")}</option>)}</select></label>}
 <label>日期（策略固定UTC偏移）<input type="date" aria-label="陪伴日期" value={day} disabled={disabled} onChange={e=>{setDay(e.target.value);setPlan(null)}}/></label>
 <label>时间<input type="time" aria-label="陪伴时间" value={clock} disabled={disabled} onChange={e=>{setClock(e.target.value);setPlan(null)}}/></label>
 <button disabled={!canPlan} onClick={preview}>预览陪伴任务</button>
 {plan&&<div className="detail-card companion-preview"><strong>{plan.config.title} · {plan.role_name}</strong><p>{plan.config.content}</p><p>UTC {plan.due} · {plan.cost}</p><p>预览120秒有效，取消不创建任务；修改策略或事件后须重新预览。</p><div className="role-actions"><button disabled={busy} onClick={()=>setPlan(null)}>取消陪伴预览</button><button className="primary" disabled={!canPlan} onClick={confirm}>确认创建陪伴任务</button></div></div>}
 </>}{notice&&<p role="status">{notice}</p>}{error&&<p className="chat-error" role="alert">{error}</p>}</section>
}
