import {useEffect,useRef,useState} from 'react'
import {api,errorText} from '../api/client'
import {statusText} from '../types'
import {CompanionPanel} from './CompanionPanel'
import type {Conversation,Character,RunStatus,ModelProfile} from '../types'
type Config={conversation_id:string;title:string;content:string;kind:'greeting'|'reminder';frequency:'daily'|'once';local_date:string|null;clock:string;offset_minutes:number;quiet_start:string;quiet_end:string;enabled:boolean;generation:'text'|'ai';window_end:string|null;idle_minutes:number;turns:number;include_memory:boolean;include_relation:boolean;cooldown_minutes:number}
type Job=Omit<Config,'enabled'>&{id:string;character_id:string;revision:number;enabled:number;next_due_at:string|null;approval_expires_at?:string|null;companion?:boolean;life_share?:boolean}
type Occurrence={job_id:string;title:string;conversation_id:string;scheduled_at:string;recorded_at:string;status:'sent'|'skipped';reason:string|null;message_id:string|null;run_id?:string|null;run_status?:RunStatus|null;error_code?:string|null}
type Data={items:Job[];history:Occurrence[];global_daily_limit:number;role_daily_limit:number;ai_daily_calls:number;ai_daily_tokens:number}
type Preview={approval_token:string;topic:string;instruction:string;roles:{name:string;persona:Record<string,string>;provider:string;model_name:string;base_url:string;max_output_tokens:number;context_text:string}[];authorization_days:number;daily_calls:number;daily_tokens:number}
const reasons:Record<string,string>={no_discovery:'没有合适的新发现',awaiting_reply:'上次分享后尚未交流',life_unavailable:'数字生活暂不可用',expired:'离线或过期',paused:'全局暂停',disk_low:'磁盘空间不足',quiet:'安静时段',role_unavailable:'角色不可用',busy:'会话忙碌',daily_limit:'达到每日上限',approval_expired:'授权已失效',not_idle:'未达到未交流时间',cooldown:'主动交流冷却期',companion_revoked:'陪伴策略失效',companion_source_changed:'事件已变化或失效',companion_daily_limit:'陪伴每日上限'}
const format=(v:string|null)=>v?new Date(v).toLocaleString('zh-CN',{hour12:false}):'—'
function config(j:Job):Config{return {conversation_id:j.conversation_id,title:j.title,content:j.content,kind:j.kind,frequency:j.frequency,local_date:j.local_date,clock:j.clock,offset_minutes:j.offset_minutes,quiet_start:j.quiet_start,quiet_end:j.quiet_end,enabled:!!j.enabled,generation:j.generation,window_end:j.window_end,idle_minutes:j.idle_minutes,turns:j.turns,include_memory:!!j.include_memory,include_relation:!!j.include_relation,cooldown_minutes:j.cooldown_minutes??0}}
export function Tasks({conversations,roles,models,initial,paused,onChat}:{conversations:Conversation[];roles:Character[];models:ModelProfile[];initial:string;paused:boolean;onChat:(cid:string)=>void}){
  const eligible=conversations.filter(c=>c.member_ids.length>0&&c.member_ids.every(id=>roles.some(r=>r.id===id&&r.enabled&&!r.archived_at)))
  const [data,setData]=useState<Data|null>(null)
  const [shareCid,setShareCid]=useState('')
  const [shareTime,setShareTime]=useState('19:30')
  const [editing,setEditing]=useState<Job|null|undefined>(undefined)
  const [draft,setDraft]=useState<Config>({conversation_id:'',title:'早安问候',content:'早上好，今天也祝你顺利。',kind:'greeting',frequency:'daily',local_date:null,clock:'09:00',offset_minutes:-new Date().getTimezoneOffset(),quiet_start:'22:00',quiet_end:'08:00',enabled:false,generation:'text',window_end:null,idle_minutes:0,turns:1,include_memory:false,include_relation:false,cooldown_minutes:0})
  const [busy,setBusy]=useState(false)
  const [review,setReview]=useState<{preview:Preview;config:Config;job:Job|null;key:string}|null>(null)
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
    const privateTargets=eligible.filter(c=>c.kind==='private')
    setDraft(j?config(j):{conversation_id:privateTargets.some(c=>c.id===initial)?initial:privateTargets[0]?.id??eligible[0]?.id??'',title:'早安问候',content:'早上好，今天也祝你顺利。',kind:'greeting',frequency:'daily',local_date:null,clock:'09:00',offset_minutes:-new Date().getTimezoneOffset(),quiet_start:'22:00',quiet_end:'08:00',enabled:false,generation:'text',window_end:null,idle_minutes:0,turns:1,include_memory:false,include_relation:false,cooldown_minutes:0})
    setEditing(j);setError('')
  }
  async function persist(j:Job|null,c:Config,key:string,approval_token?:string){
    await api('/scheduled-jobs'+(j?'/'+j.id:''),{method:j?'PATCH':'POST',body:j?{expected_revision:j.revision,config:c,approval_token}:{id:key,config:c,approval_token}})
    setEditing(undefined);setReview(null)
  }
  async function prepare(j:Job|null,c:Config,key:string){
    if(c.generation==='ai'&&c.enabled){
      const preview=await api<Preview>('/scheduled-jobs/preview',{method:'POST',body:c})
      setReview({preview,config:c,job:j,key})
    }else await persist(j,c,key)
  }
  function save(){if(editing===undefined)return;void action(()=>prepare(editing,draft,requestKey.current))}
  function toggle(j:Job){void action(()=>prepare(j,{...config(j),enabled:!j.enabled},j.id))}
  function changeTarget(cid:string,mode=draft.generation){
    const target=eligible.find(c=>c.id===cid)
    setDraft({...draft,conversation_id:cid,generation:mode,include_memory:mode==='ai'&&draft.include_memory,include_relation:mode==='ai'&&target?.kind==='private'&&draft.include_relation,turns:mode==='ai'&&target?.kind==='group'?Math.min(3,target.member_ids.length):1})
  }
  function remove(j:Job){if(!window.confirm('删除任务并停止未来触发？已发送消息和执行记录仍保留。'))return;void action(async()=>{await api('/scheduled-jobs/'+j.id,{method:'DELETE',body:{expected_revision:j.revision}})})}
  const privateChats=eligible.filter(c=>c.kind==='private'&&c.member_ids.length===1)
  const shareTarget=privateChats.find(c=>c.id===shareCid)
  const sharing=data?.items.find(j=>j.life_share&&j.enabled&&j.character_id===shareTarget?.member_ids[0])
  function startShare(){
    if(!shareTarget||sharing)return
    void action(async()=>{
      await api('/digital-life/sharing',{method:'POST',body:{id:crypto.randomUUID(),character_id:shareTarget.member_ids[0],conversation_id:shareTarget.id,clock:shareTime,offset_minutes:-new Date().getTimezoneOffset()}})
    })
  }
  function stopShare(j:Job){
    void action(async()=>{await api('/scheduled-jobs/'+j.id,{method:'DELETE',body:{expected_revision:j.revision}})})
  }
  const name=(cid:string)=>conversations.find(c=>c.id===cid)?.title??'不可用会话'
  return <section className="page task-page">
    <div className="page-heading"><div><h1>任务中心</h1><p>定时文本与受控 AI 主动任务 · 默认停用</p></div><button className="primary" disabled={busy||!data||!eligible.length} onClick={()=>edit(null)}>新建任务</button></div>
    <div className="detail-card task-overview"><p>{paused?'全局已暂停：到期任务跳过':'调度器运行中（服务开启时）'} · 每日全局 {data?.global_daily_limit??10} 条 / 单角色 {data?.role_daily_limit??3} 条（UTC 日）</p><p className="muted">错过、安静时段或会话忙碌时不补发。关闭浏览器不停止后端；退出软件则停止调度。定时消息进入聊天历史。AI任务须另行授权，最多7天；每日6次模型请求、12000 Token 本地预算，实际供应商计费可能不同。</p></div>
    <details className="detail-card life-share">
      <summary>数字生活 · 主动分享</summary>
      <p>每天在指定时间检查一次，仅向选定的本地私聊分享近 7 天检索、已留存且有角色看法的 B 站视频。包括符合条件的已有和后续留存内容。</p>
      <div className="life-share-options">
        <label>目标私聊<select aria-label="主动分享目标私聊" value={shareCid} disabled={busy} onChange={e=>setShareCid(e.target.value)}>
          <option value="">请选择私聊</option>
          {privateChats.map(chat=><option key={chat.id} value={chat.id}>{roles.find(r=>r.id===chat.member_ids[0])?.name} · {chat.title} · {chat.id.slice(0,6)}</option>)}
        </select></label>
        <label>检查时间（本地）<input type="time" aria-label="分享检查时间" value={shareTime} disabled={busy} min="08:00" max="21:59" onChange={e=>setShareTime(e.target.value)}/></label>
        <button className="primary" disabled={!data||busy||paused||!shareTarget||!!sharing||shareTime<'08:00'||shareTime>'21:59'} onClick={startShare}>开启主动分享</button>
      </div>
      {sharing&&<p role="status">该角色已开启 · {name(sharing.conversation_id)} · 下次检查 {format(sharing.next_due_at)}。更换时间或会话前请先停止原任务。</p>}
      <p className="muted">08:00–21:59 可选，按保存时的时区执行。每个角色 24 小时最多一条。近 15 分钟有聊天、上一次分享尚未回应或无新内容时跳过。不会额外搜索、调用模型或对外发帖。</p>
    </details>
    <CompanionPanel conversations={eligible.filter(c=>c.kind==='private'&&roles.some(r=>r.id===c.member_ids[0]&&models.some(m=>m.id===r.model_profile_id&&m.enabled&&m.provider==='mock')))} initial={initial} busy={busy||editing!==undefined||!!review} paused={paused} action={action}/>
    {error&&editing===undefined&&<p className="chat-error" role="alert">{error}</p>}
    {!eligible.length&&<p className="muted">请先创建可用的私聊角色及会话。</p>}
    {!data?<p className="muted">加载任务中…</p>:<><div className="role-grid task-grid">{data.items.map(j=><article className="role-card task-card" key={j.id}><h2>{j.title}</h2><span className="tag">{j.enabled?'已启用':'已停用'}</span><p>{j.life_share?'生活发现':j.companion?'受控陪伴 · 固定文本':j.generation==='ai'?'AI 主动交流':j.kind==='greeting'?'定时问候':'定时提醒'} · {name(j.conversation_id)}</p><p>{j.frequency==='daily'?'每天':j.local_date} {j.clock}{j.window_end?'–'+j.window_end+' 随机':''}（UTC {j.offset_minutes>=0?'+':''}{j.offset_minutes/60} 小时）</p><p>安静时段 {j.quiet_start===j.quiet_end?'关闭':j.quiet_start+'–'+j.quiet_end}</p><p>下次触发：{format(j.next_due_at)}（浏览器时间）</p><p>{j.content}</p>{j.generation==='ai'&&<p>授权至：{format(j.approval_expires_at??null)} · {j.turns}轮 · 未交流 {j.idle_minutes} 分钟 · 冷却 {j.cooldown_minutes} 分钟 · {j.include_memory?'使用记忆':'不使用记忆'}{j.include_relation?'、关系':''}</p>}<div className="role-actions">{j.life_share?<button disabled={busy} onClick={()=>stopShare(j)}>{j.enabled?'停止分享':'移除分享任务'}</button>:j.companion?<span className="muted">陪伴任务由策略管理，撤销策略或删除任务可停用。</span>:<><button disabled={busy} onClick={()=>toggle(j)}>{j.enabled?'停用':'启用'}</button><button disabled={busy} onClick={()=>edit(j)}>编辑任务</button></>}{!j.life_share&&<button disabled={busy} onClick={()=>remove(j)}>删除任务</button>}<button disabled={!conversations.some(c=>c.id===j.conversation_id)} onClick={()=>onChat(j.conversation_id)}>打开会话</button></div></article>)}</div>
    {!data.items.length&&<p className="muted">暂无任务。新建后手动启用。</p>}
    <section className="detail-card task-history"><h2>执行记录（最近100条）</h2>{data.history.length?data.history.map(o=><div key={o.job_id+o.scheduled_at} className="task-occurrence"><strong>{o.title}</strong><span>{o.run_status?statusText[o.run_status]+(o.error_code?' · '+o.error_code:''):o.status==='sent'?'已发送':'已跳过 · '+(reasons[o.reason??'']??o.reason)}</span>{o.run_id&&o.run_status&&['queued','running','cancel_requested'].includes(o.run_status)&&<button className="secondary" disabled={busy} onClick={()=>void action(async()=>{await api('/runs/'+o.run_id+'/cancel',{method:'POST',body:{}})})}>停止运行</button>}<p className="muted">计划 {format(o.scheduled_at)} · 记录 {format(o.recorded_at)} · {name(o.conversation_id)}</p></div>):<p className="muted">暂无执行记录。</p>}</section></>}
    {editing!==undefined&&<div className="modal-backdrop"><form className="modal" onSubmit={e=>{e.preventDefault();save()}}><h2>{editing?'编辑任务':'新建任务'}</h2><label>生成方式<select aria-label="生成方式" value={draft.generation} onChange={e=>{const mode=e.target.value as Config['generation'];const cid=mode==='text'&&eligible.find(c=>c.id===draft.conversation_id)?.kind==='group'?eligible.find(c=>c.kind==='private')?.id??'':draft.conversation_id;changeTarget(cid,mode)}}><option value="text">固定文本（不调用模型）</option><option value="ai">AI 主动生成</option></select></label><label>目标会话<select required value={draft.conversation_id} onChange={e=>changeTarget(e.target.value)}>{eligible.filter(c=>draft.generation==='ai'||c.kind==='private').map(c=><option key={c.id} value={c.id}>{c.kind==='group'?'群聊':'私聊'} · {c.title}</option>)}</select></label>
      <label>任务名称<input aria-label="任务名称" required maxLength={80} value={draft.title} onChange={e=>setDraft({...draft,title:e.target.value})}/></label>
      <label>类型<select value={draft.kind} onChange={e=>setDraft({...draft,kind:e.target.value as Config['kind']})}><option value="greeting">定时问候</option><option value="reminder">定时提醒</option></select></label>
      <label>{draft.generation==='ai'?'交流主题':'发送文本'}<textarea required maxLength={500} value={draft.content} onChange={e=>setDraft({...draft,content:e.target.value})}/></label>
      <label>频率<select value={draft.frequency} onChange={e=>setDraft({...draft,frequency:e.target.value as Config['frequency'],window_end:null})}><option value="daily">每日</option><option value="once">单次</option></select></label>
      {draft.frequency==='once'&&<label>日期<input type="date" required value={draft.local_date??''} onChange={e=>setDraft({...draft,local_date:e.target.value||null})}/></label>}
      <label>触发时间<input type="time" required value={draft.clock} onChange={e=>setDraft({...draft,clock:e.target.value})}/></label>
      {draft.frequency==='daily'&&<label>随机时间窗结束（留空为固定）<input type="time" value={draft.window_end??''} onChange={e=>setDraft({...draft,window_end:e.target.value||null})}/></label>}<label>至少未交流分钟数（0 不限制）<input type="number" min={0} max={10080} value={draft.idle_minutes} onChange={e=>setDraft({...draft,idle_minutes:Number(e.target.value)})}/></label>{draft.generation==='ai'&&eligible.find(c=>c.id===draft.conversation_id)?.kind==='group'&&<label>主动群聊轮次<select value={draft.turns} onChange={e=>setDraft({...draft,turns:Number(e.target.value)})}><option value={2}>2</option>{(eligible.find(c=>c.id===draft.conversation_id)?.member_ids.length??0)>=3&&<option value={3}>3</option>}</select></label>}<label>主动消息冷却分钟数（同会话，0 不限制）<input type="number" min={0} max={10080} value={draft.cooldown_minutes} onChange={e=>setDraft({...draft,cooldown_minutes:Number(e.target.value)})}/></label>{draft.generation==="ai"&&<><label className="check-label"><input type="checkbox" checked={draft.include_memory} onChange={e=>setDraft({...draft,include_memory:e.target.checked})}/>使用本会话已审核相关记忆</label>{eligible.find(c=>c.id===draft.conversation_id)?.kind==="private"&&<label className="check-label"><input type="checkbox" checked={draft.include_relation} onChange={e=>setDraft({...draft,include_relation:e.target.checked})}/>使用本角色已启用关系设定</label>}<p className="muted">仅发送授权预览中列出的资料；资料变化后需重新授权，不读取历史聊天。</p></>}<label>固定 UTC 偏移（分钟）<input type="number" required min={-720} max={840} step={1} value={draft.offset_minutes} onChange={e=>setDraft({...draft,offset_minutes:Number(e.target.value)})}/></label><p className="muted">中国 +480，日本 +540；固定偏移不自动切换夏令时。</p>
      <label>安静时段开始<input type="time" required value={draft.quiet_start} onChange={e=>setDraft({...draft,quiet_start:e.target.value})}/></label><label>安静时段结束<input type="time" required value={draft.quiet_end} onChange={e=>setDraft({...draft,quiet_end:e.target.value})}/></label><p className="muted">开始与结束相同表示关闭安静时段。</p>
      <label className="check-label"><input type="checkbox" checked={draft.enabled} onChange={e=>setDraft({...draft,enabled:e.target.checked})}/>启用任务</label>{error&&<p role="alert" className="chat-error">{error}</p>}
      <div className="modal-actions"><button type="button" disabled={busy} onClick={()=>setEditing(undefined)}>取消</button><button className="primary" disabled={busy||!draft.conversation_id||!draft.title.trim()||!draft.content.trim()}>保存任务</button></div></form></div>}
    {review&&<div className="modal-backdrop"><section className="modal" role="dialog" aria-label="主动任务授权"><h2>确认主动任务授权</h2><p>有效期 {review.preview.authorization_days} 天；每天最多 {review.preview.daily_calls} 次调用及 {review.preview.daily_tokens} Token 本地预算。仅发送以下主题、角色设定、本任务前序角色回复及下方已选资料，不发送历史聊天。资料变化后授权失效。外部请求可能计费，HTTP 为明文；可随时停用或全局暂停。</p><pre className="context-preview">{review.preview.topic+'\n'+review.preview.instruction}</pre>{review.preview.roles.map((r,i)=><div key={i}><strong>{i+1}. {r.name} → {r.model_name} · {r.base_url||'本地 Mock'}（输出≤{r.max_output_tokens} Token）</strong><pre className="context-preview">{JSON.stringify(r.persona,null,2)}</pre>{r.context_text&&<pre className="context-preview">{r.context_text}</pre>}</div>)}{error&&<p className="chat-error">{error}</p>}<div className="modal-actions"><button disabled={busy} onClick={()=>setReview(null)}>取消授权</button><button className="primary" disabled={busy} onClick={()=>void action(()=>persist(review.job,review.config,review.key,review.preview.approval_token))}>确认授权并启用</button></div></section></div>}
  </section>
}
