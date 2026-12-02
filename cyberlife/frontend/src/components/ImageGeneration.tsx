import {useEffect,useRef,useState} from 'react'
import {api,apiImage,errorText} from '../api/client'
const ROOT='/media/image-generation'
type Settings={enabled:boolean;daily_limit:number;revision:number;used:number;day_utc:string;provider:string;model:string;preview_count:number;preview_limit:number;preview_bytes:number;preview_limit_bytes:number}
type Job={id:string;state:'running'|'completed'|'failed'|'unknown';size:number;prompt_chars:number;created_at:string;ended_at:string|null;error_code:string|null;preview_available:boolean;asset_id:string|null;saved_at:string|null;discarded_at:string|null;sha256:string|null}
export function ImageGenerationPanel({onSaved}:{onSaved:()=>void}){
 const [settings,setSettings]=useState<Settings|null>(null),[enabled,setEnabled]=useState(false),[limit,setLimit]=useState(5),[prompt,setPrompt]=useState(''),[size,setSize]=useState<256|512>(512)
 const [jobs,setJobs]=useState<Job[]>([]),[busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState(''),[selected,setSelected]=useState(''),[src,setSrc]=useState('')
 const lock=useRef(false),alive=useRef(true),request=useRef<AbortController|null>(null),url=useRef('')
 function release(){if(url.current)URL.revokeObjectURL(url.current);url.current=''}
 function clear(){release();setSrc('');setSelected('')}
 async function load(signal:AbortSignal){const [s,j]=await Promise.all([api<Settings>(ROOT+'/settings',{signal}),api<{items:Job[]}>(ROOT+'/jobs',{signal})]);if(signal.aborted||!alive.current)return;setSettings(s);setEnabled(s.enabled);setLimit(s.daily_limit);setJobs(j.items)}
 useEffect(()=>{alive.current=true;const c=new AbortController();void load(c.signal).catch(e=>{if(!c.signal.aborted)setError(errorText(e))});return()=>{alive.current=false;c.abort();request.current?.abort();release()}},[])
 async function action(fn:(signal:AbortSignal)=>Promise<void>){if(lock.current)return;lock.current=true;setBusy(true);setError('');setNotice('');const c=new AbortController();request.current=c;try{await fn(c.signal)}catch(e){if(alive.current&&!c.signal.aborted)setError(errorText(e))}finally{lock.current=false;if(request.current===c)request.current=null;if(alive.current)setBusy(false)}}
 function saveConfig(){if(!settings||!Number.isInteger(limit)||limit<0||limit>20||(enabled&&!limit))return;if(enabled&&!settings.enabled&&!window.confirm('启用本地Mock图片生成？仅生成几何测试图，不调用AI模型，不收费。'))return;void action(async signal=>{await api(ROOT+'/settings',{method:'PATCH',body:{enabled,daily_limit:limit,expected_revision:settings.revision},signal});await load(signal);setNotice('图片生成配置已保存')})}
 async function show(j:Job,signal:AbortSignal){clear();const path=j.preview_available?ROOT+'/jobs/'+j.id+'/preview':j.asset_id?'/media/images/'+j.asset_id+'/original':'';if(!path)return;const blob=await apiImage(path,signal);if(signal.aborted||!alive.current)return;url.current=URL.createObjectURL(blob);setSelected(j.id);setSrc(url.current)}
 function generate(){if(!settings?.enabled||!prompt.trim()||prompt.length>2000)return;const text=prompt,side=size,key=crypto.randomUUID();void action(async signal=>{
  const p=await api<{approval_token:string;prompt:string;size:number;model:string}>(ROOT+'/preview',{method:'POST',body:{prompt:text,size:side,client_key:key},signal})
  if(signal.aborted||!window.confirm('确认生成1张本地Mock几何测试图？不识别提示词含义、不调用真实AI、不收费。\n模型：'+p.model+'\n尺寸：'+p.size+'×'+p.size+'\n提示词：'+p.prompt+'\n占用1次每日生成额度；结果需另行保存。'))return
  const j=await api<Job>(ROOT+'/jobs',{method:'POST',body:{prompt:text,size:side,approval_token:p.approval_token},signal})
  if(signal.aborted)return;await load(signal)
  if(j.state==='completed'){await show(j,signal);setNotice('本地模拟图片已生成，尚未保存到资源库')}else setError('生成未完成：'+(j.error_code??j.state)+'，不会自动重试')
 })}
 function save(j:Job){if(!window.confirm('保存此模拟生成图到图片资源库？之后可手动设为头像或选择为聊天附件，不会自动发送。'))return;void action(async signal=>{const result=await api<Job>(ROOT+'/jobs/'+j.id+'/save',{method:'POST',body:{confirm:true},signal});if(signal.aborted)return;await load(signal);await show(result,signal);onSaved();setNotice('生成图已保存到图片库')})}
 function discard(j:Job){if(!window.confirm('丢弃尚未保存的生成预览？本次生成记录和已用额度仍保留。'))return;void action(async signal=>{await api(ROOT+'/jobs/'+j.id+'/discard',{method:'POST',body:{confirm:true},signal});if(selected===j.id)clear();await load(signal);setNotice('生成预览已丢弃')})}
 const labels={running:'生成中',completed:'已完成',failed:'失败',unknown:'结果未知'}
 return <section className="detail-card image-generation"><h2>图片生成</h2><p className="muted">独立生成配置 · Mock 几何测试图（非真实 AI 生成）· 不外发、不收费。真实生成模型待接入。</p>
 {settings&&<><p>模型：{settings.model} · UTC 今日 {settings.used} / {settings.daily_limit} 张 · 待保存预览 {settings.preview_count} / {settings.preview_limit}（{(settings.preview_bytes/1048576).toFixed(2)} MiB）</p><div className="media-fields"><label><input type="checkbox" aria-label="启用Mock图片生成" checked={enabled} disabled={busy} onChange={e=>setEnabled(e.target.checked)}/>启用Mock图片生成</label><label>每日张数<input type="number" min={0} max={20} aria-label="图片生成每日张数" value={limit} disabled={busy} onChange={e=>setLimit(Number(e.target.value))}/></label></div><div className="modal-actions"><button disabled={busy||!Number.isInteger(limit)||limit<0||limit>20||enabled&&!limit} onClick={saveConfig}>保存生成配置</button><button disabled={busy} onClick={()=>void action(load)}>刷新生成记录</button></div></>}
 <label>图片提示词<textarea aria-label="图片生成提示词" rows={3} maxLength={2000} value={prompt} disabled={busy} onChange={e=>setPrompt(e.target.value)} placeholder="输入想生成的图片内容（当前仅用于确定模拟图案）"/></label>
 <label>生成尺寸<select aria-label="图片生成尺寸" disabled={busy} value={size} onChange={e=>setSize(Number(e.target.value) as 256|512)}><option value={256}>256 × 256</option><option value={512}>512 × 512</option></select></label>
 <div className="modal-actions"><button className="primary" disabled={busy||!settings?.enabled||!prompt.trim()||settings.used>=settings.daily_limit} onClick={generate}>{busy?'处理中…':'生成模拟图片'}</button></div>
 {src&&<div className="avatar-preview"><img src={src} alt="模拟生成图预览"/><div><strong>Mock 模拟图</strong><p>不代表真实 AI 识图或生成能力</p><button onClick={clear}>关闭生成预览</button></div></div>}
 <details open><summary>生成记录（最近 {jobs.length} 条）</summary>{jobs.map(j=><div className="speech-clip" key={j.id}><strong>{labels[j.state]} · Mock · {j.size} × {j.size}</strong><p className="muted">{new Date(j.created_at).toLocaleString()} · 提示词 {j.prompt_chars} 字符 · 无外部费用 · {j.preview_available?'待保存':j.asset_id?'已存入图片库':j.saved_at?'库图已删除':j.discarded_at?'已丢弃':j.error_code??'无可用预览'}</p><div className="modal-actions">{(j.preview_available||j.asset_id)&&<button disabled={busy} onClick={()=>void action(signal=>show(j,signal))}>查看生成图</button>}{j.preview_available&&<><button disabled={busy} onClick={()=>save(j)}>保存到图片库</button><button disabled={busy} onClick={()=>discard(j)}>丢弃生成预览</button></>}</div></div>)}</details>
 {notice&&<p role="status">{notice}</p>}{error&&<p role="alert" className="chat-error">{error}</p>}
 </section>
}
