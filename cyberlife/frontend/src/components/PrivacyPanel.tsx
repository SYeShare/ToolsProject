import {useEffect,useState} from 'react'
import {api,errorText} from '../api/client'
import type {Conversation} from '../types'
type Section="memories"|"events"|"social"
type Audit={id:string;action:string;counts_json:string;created_at:string}
type Mutation={expected_revision:number;action:"delete"|"revoke";sections:Section[]}
type Preview={counts:Record<string,number>;jobs:number;shared_copies:number;approval_token:string;preserved:string[];revokes:string[]}
type ImportMemory={content:string;category:string;valid_from:string|null;valid_until:string|null}
type ImportEvent={kind:string;title:string;description:string;event_date:string|null;valid_from:string|null;valid_until:string|null}
type ImportBody={expected_revision:number;memories:ImportMemory[];events:ImportEvent[]}
type ImportPlan=ImportBody&{approval_token:string}
const names:Record<string,string>={memories:"记忆",merges:"合并来源",outgoing_copies:"对外共享副本",events:"生活事件",social:"关系、日记及状态",relations:"关系",diaries:"日记",character_states:"虚构状态",relation_events:"关系建议",delete:"删除资料",revoke:"撤销授权",import:"导入资料"}
export function PrivacyPanel({onConversations}:{onConversations?:(items:Conversation[])=>void}){
 const [convs,setConvs]=useState<Conversation[]>([]),[cid,setCid]=useState(""),[sections,setSections]=useState<Section[]>(["memories","events","social"])
 const [audit,setAudit]=useState<Audit[]>([]),[busy,setBusy]=useState(false),[error,setError]=useState(""),[notice,setNotice]=useState("")
 const [mutation,setMutation]=useState<{body:Mutation;plan:Preview}|null>(null)
 const [input,setInput]=useState(""),[importPlan,setImportPlan]=useState<{body:ImportBody;plan:ImportPlan}|null>(null)
 const root="/conversations/"+cid+"/privacy"
 async function refresh(){const r=await api<{items:Conversation[]}>("/conversations");setConvs(r.items);onConversations?.(r.items);setAudit(cid?(await api<{items:Audit[]}>(root+"/audit")).items:[])}
 useEffect(()=>{let alive=true;api<{items:Conversation[]}>("/conversations").then(r=>{if(alive){setConvs(r.items);setCid(r.items[0]?.id??"")}}).catch(e=>{if(alive)setError(errorText(e))});return()=>{alive=false}},[])
 useEffect(()=>{if(!cid)return;const c=new AbortController();setAudit([]);api<{items:Audit[]}>(root+"/audit",{signal:c.signal}).then(r=>{if(!c.signal.aborted)setAudit(r.items)}).catch(e=>{if(!c.signal.aborted)setError(errorText(e))});return()=>c.abort()},[cid])
 async function action(fn:()=>Promise<void>){if(busy||!cid)return;setBusy(true);setError("");setNotice("");try{await fn()}catch(e){setError(errorText(e))}finally{setBusy(false)}}
 function reset(){setMutation(null);setImportPlan(null)}
 async function revision(){return (await api<Conversation>("/conversations/"+cid)).revision??0}
 function exportData(){void action(async()=>{const data=await api(root+"/export",{method:"POST",body:{sections}});const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:"application/json"}));const a=document.createElement("a");a.href=url;a.download="cyberlife-personal-"+cid+".json";a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);setNotice("资料导出已生成")})}
 function preview(actionType:"delete"|"revoke"){void action(async()=>{reset();const body:Mutation={expected_revision:await revision(),action:actionType,sections:actionType==="delete"?sections:[]};const plan=await api<Preview>(root+"/preview",{method:"POST",body});setMutation({body,plan})})}
 function apply(){if(!mutation||!window.confirm("确认执行显示的资料治理操作？删除不可从当前库直接撤销；历史、备份与已外发数据不受影响。"))return;void action(async()=>{await api(root+"/apply",{method:"POST",body:{...mutation.body,approval_token:mutation.plan.approval_token,confirm:true}});setMutation(null);await refresh();setNotice("资料治理操作已完成")})}
 async function importPreview(){await action(async()=>{reset();if(new TextEncoder().encode(input).length>2*1024*1024)throw Error("导入文本超过2MiB");const raw=JSON.parse(input);const source=raw.format==="cyberlife-personal-data-v1"?raw.sections:raw;if(!source||typeof source!=="object"||Array.isArray(source))throw Error("请输入记忆/事件JSON对象");const mem=source.memories??[],events=source.events??[];if(!Array.isArray(mem)||!Array.isArray(events))throw Error("memories/events必须为数组");if(mem.some(m=>m.superseded||m.share_source_id))throw Error("合并原记录或共享副本不可直接导入，请从独立来源选择资料");const body:ImportBody={expected_revision:await revision(),memories:mem.map(m=>({content:m.content,category:m.category??"uncategorized",valid_from:m.valid_from??null,valid_until:m.valid_until??null})),events:events.map(e=>({kind:e.kind,title:e.title,description:e.description??"",event_date:e.event_date??null,valid_from:e.valid_from??null,valid_until:e.valid_until??null}))};const plan=await api<ImportPlan>(root+"/import-preview",{method:"POST",body});setImportPlan({body,plan})})}
 function importApply(){if(!importPlan||!window.confirm("确认将显示的资料导入目标Mock私聊？所有资料均为待审核，不导入授权和任务。"))return;void action(async()=>{await api(root+"/import",{method:"POST",body:{...importPlan.body,approval_token:importPlan.plan.approval_token,confirm:true}});setImportPlan(null);setInput("");await refresh();setNotice("资料已导入，请在记忆页审核")})}
 return <section className="detail-card memory-controls privacy-panel"><h2>会话资料治理</h2><p>只处理选定会话资料；不删除聊天、费用、历史任务、媒体、渠道、角色设定、备份或外部供应商数据。导出文件可能含私人正文，请安全保存。</p>
 <label>会话<select aria-label="资料治理会话" value={cid} disabled={busy} onChange={e=>{setCid(e.target.value);reset();setNotice("");setError("")}}>{convs.map(c=><option key={c.id} value={c.id}>{c.title} · {c.kind==="private"?"私聊":"群聊"}</option>)}</select></label>
 {(["memories","events","social"] as Section[]).map(k=><label className="check-label" key={k}><input type="checkbox" checked={sections.includes(k)} disabled={busy} onChange={e=>{setSections(s=>e.target.checked?[...s,k]:s.filter(x=>x!==k));reset()}}/>{names[k]}</label>)}
 <div className="role-actions"><button disabled={busy||!cid||!sections.length} onClick={exportData}>导出会话资料</button><button disabled={busy||!cid||!sections.length} onClick={()=>preview("delete")}>预览删除资料</button><button disabled={busy||!cid} onClick={()=>preview("revoke")}>预览撤销授权</button></div>
 {mutation&&<div className="detail-card privacy-preview"><strong>{names[mutation.body.action]} · 120秒有效</strong><p>{Object.entries(mutation.plan.counts).map(([k,v])=>(names[k]??k)+" "+v+"条").join("，")||"不删除资料"}</p><p>停用任务 {mutation.plan.jobs} 项；受影响共享记录 {mutation.plan.shared_copies} 项</p><p>撤销：{mutation.plan.revokes.join("、")}</p><p>保留：{mutation.plan.preserved.join("、")}</p><div className="role-actions"><button disabled={busy} onClick={reset}>取消资料治理</button><button className="primary" disabled={busy} onClick={apply}>确认资料治理</button></div></div>}
 <h3>导入记忆及生活事件</h3><p>仅Mock私聊，每批最多20条，粘贴选定的JSON或本工具导出的JSON；只提取记忆、事件，不导入关系、权限或来源，所有新记录待审核。</p>
 <textarea aria-label="导入资料JSON" rows={4} value={input} disabled={busy} placeholder={'{"memories":[{"content":"喜欢摄影","category":"preference"}],"events":[]}'} onChange={e=>{setInput(e.target.value);reset()}}/>
 <button disabled={busy||!cid||!input.trim()} onClick={()=>void importPreview()}>预览导入资料</button>
 {importPlan&&<div className="detail-card privacy-import-preview"><strong>待审核导入 · 120秒有效</strong>{importPlan.plan.memories.map((m,i)=><p key={i}>{m.category} · {m.content} · {m.valid_from??"不限"} 至 {m.valid_until??"不限"}</p>)}{importPlan.plan.events.map((e,i)=><p key={i}>{e.kind} · {e.title} · {e.description} · {e.event_date??"无日期"} · {e.valid_from??"不限"} 至 {e.valid_until??"不限"}</p>)}<div className="role-actions"><button disabled={busy} onClick={reset}>取消导入</button><button disabled={busy} className="primary" onClick={importApply}>确认导入资料</button></div></div>}
 <details><summary>最近资料治理记录（{audit.length}）</summary>{audit.map(a=><p key={a.id}>{names[a.action]} · {a.created_at} · {Object.entries(JSON.parse(a.counts_json)).map(([k,v])=>(names[k]??k)+" "+String(v)).join("，")}</p>)}</details>{notice&&<p role="status">{notice}</p>}{error&&<p role="alert" className="chat-error">{error}</p>}</section>
}
