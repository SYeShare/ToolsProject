import {useEffect,useState} from 'react'
import {api,errorText} from '../api/client'
import type {ModelProfile,Run} from '../types'
import './BehaviorDebug.css'

const initial={local:new Date().toISOString().slice(0,10)+'T14:00',idle:30,state:'ready',recent:'我明天要面试',topic:'面试后的关心',persona:'温和，言简意赅',context:'昨天对方说今天上午有面试。'}
const samples=[
  {label:'面试后',values:{}},
  {label:'刚聊过',values:{idle:5}},
  {label:'请求安静',values:{recent:'今天别打扰我'}},
  {label:'未回复',values:{state:'waiting'}},
  {label:'无对话',values:{state:'empty',recent:''}},
  {label:'深夜',values:{local:initial.local.slice(0,11)+'23:00'}}
]
type Result={status:string;reason?:string;raw?:string;message?:string;messages?:unknown;approval?:string;model?:string;base_url?:string;max_tokens?:number;temperature?:number}
const labels:Record<string,string>={skipped:'跳过 · 未请求模型',message:'生成正文 · 未发送',invalid:'返回格式无效',silence:'角色选择沉默',preview:'待确认 · 尚未调用',running:'诊断中'}
const post=(body:object)=>api<Result>('/behavior-debug',{method:'POST',body})

export function BehaviorDebug({models,reasons}:{models:ModelProfile[];reasons:Record<string,string>}){
  const [scene,setScene]=useState(initial)
  const [mode,setMode]=useState('')
  const [raw,setRaw]=useState('{"message":null}')
  const [out,show]=useState<Result>()
  const [batch,setBatch]=useState<string[]>([])
  const [error,fail]=useState('')
  const [busy,lock]=useState(false)
  const [id,track]=useState('')
  const [run,setRun]=useState<Run>()
  const external=mode!==''&&mode!=='manual'
  function reset(){show(undefined);fail('');setBatch([]);setRun(undefined)}
  function edit(change:Partial<typeof initial>){reset();setScene({...scene,...change})}
  function advance(hours:number){
    const d=new Date(scene.local+'Z')
    d.setUTCHours(d.getUTCHours()+hours)
    if(Number.isFinite(+d))edit({local:d.toISOString().slice(0,16),idle:scene.idle+hours*60})
  }
  async function preview(all=false){
    reset();lock(true)
    try{
      if(all){
        const lines=await Promise.all(samples.map(async s=>{
          const r=await post({...initial,...s.values})
          return s.label+' · '+labels[r.status]+(r.reason?' · '+reasons[r.reason]:'')
        }))
        setBatch(lines)
      }else show(await post({...scene,model_id:external?mode:null,raw:mode==='manual'?raw:null}))
    }catch(e){fail(errorText(e))}finally{lock(false)}
  }
  async function confirmOnce(){
    if(!out?.approval||busy)return
    lock(true);fail('')
    try{
      const r=await api<{run_id:string}>('/behavior-debug',{method:'POST',body:{...scene,model_id:mode,approval:out.approval}})
      show({...out,approval:undefined,status:'running'});track(r.run_id)
    }catch(e){fail(errorText(e));show(undefined);lock(false)}
  }
  useEffect(()=>{
    if(!id)return
    const ctl=new AbortController()
    let timer=0
    async function poll(){
      try{
        const r=await api<Run>('/runs/'+id,{signal:ctl.signal})
        if(ctl.signal.aborted)return
        setRun(r);fail('')
        if(['queued','running','cancel_requested'].includes(r.status)){
          timer=window.setTimeout(poll,900);return
        }
        const reply=r.diagnostic?.reply
        if(r.status==='completed'&&reply!=null){
          try{
            const parsed=await post({...scene,raw:reply})
            if(ctl.signal.aborted)return
            show(prev=>({...prev,status:parsed.status,raw:reply,message:parsed.message}))
          }catch(e){
            if(ctl.signal.aborted)return
            show(prev=>({...prev,status:'返回解析失败',raw:reply}))
            fail(errorText(e))
          }
        }else show(prev=>({...prev,status:r.error_code||r.status}))
        track('');lock(false)
      }catch(e){
        if(!ctl.signal.aborted){fail(errorText(e));timer=window.setTimeout(poll,3000)}
      }
    }
    void poll()
    return()=>{ctl.abort();clearTimeout(timer)}
  },[id,scene])
  const metrics=run?.turn_metrics?.[0]
  return <details className="detail-card behavior-debug">
    <summary>自主行为调试 · 仅预览</summary>
    <p className="muted">使用虚构私聊，默认安静时段 22:00–08:00。只模拟对话条件，不检查正式任务的授权、额度或冷却。不会推进系统时钟或向聊天发送消息。</p>
    <fieldset disabled={busy}>
      <div>{samples.map(s=><button type="button" className="secondary" key={s.label} onClick={()=>edit({...initial,...s.values})}>{s.label}</button>)}</div>
      <div className="scene-fields">
        <label>模拟当地时间<input type="datetime-local" value={scene.local} onChange={e=>edit({local:e.target.value})}/></label>
        <label>距上次交流（分钟）<input type="number" min="0" max="525600" value={scene.idle} onChange={e=>edit({idle:Number(e.target.value)})}/></label>
        <label>对话状态<select value={scene.state} onChange={e=>edit({state:e.target.value})}><option value="ready">已完成一轮</option><option value="empty">无完整私聊</option><option value="waiting">上次主动消息未回复</option></select></label>
      </div>
      <div>{[1,24,72].map(h=><button type="button" key={h} className="secondary" disabled={!scene.local} onClick={()=>advance(h)}>推进 {h} 小时</button>)}</div>
      <label>最近一句用户消息（仅本机检查拒绝打扰）<textarea maxLength={1000} value={scene.recent} onChange={e=>edit({recent:e.target.value})}/></label>
      <div className="scene-fields">
        <label>模拟人格<input maxLength={500} value={scene.persona} onChange={e=>edit({persona:e.target.value})}/></label>
        <label>交流主题<input maxLength={1000} value={scene.topic} onChange={e=>edit({topic:e.target.value})}/></label>
      </div>
      <label>模拟经历或关系（会进入模型输入）<textarea maxLength={1000} value={scene.context} onChange={e=>edit({context:e.target.value})}/></label>
      <label>测试方式<select value={mode} onChange={e=>{reset();setMode(e.target.value)}}><option value="">离线 Mock · 固定正文</option><option value="manual">手填模型返回 · 本地解析</option>{models.filter(m=>m.enabled&&m.provider!=='mock').map(m=><option key={m.id} value={m.id}>外部 · {m.label}</option>)}</select></label>
      {mode==='manual'&&<label>原始返回<textarea maxLength={4096} value={raw} onChange={e=>{reset();setRaw(e.target.value)}}/></label>}
      <div><button type="button" disabled={!scene.topic.trim()||!scene.local} onClick={()=>void preview()}>{external?'预览外部请求':'立即模拟'}</button>
      <button type="button" className="secondary" onClick={()=>void preview(true)}>离线检查 6 个预设</button></div>
    </fieldset>
    {batch.length>0&&<strong>离线预设 {batch.length} 项 · 跳过 {batch.filter(line=>line.includes(labels.skipped)).length} 项</strong>}
    {batch.map(line=><p key={line}>{line}</p>)}
    {error&&<p role="alert">{error}</p>}
    {out&&<section aria-live="polite"><strong>{labels[out.status]||out.status} {out.reason&&reasons[out.reason]}</strong>
      {out.message&&<p>{out.message}</p>}
      {out.messages!=null&&<><h4>模型输入 · 最多 {out.max_tokens} tokens</h4>
      {out.model&&<p>{out.base_url} · {out.model} · 温度 {out.temperature}</p>}
      <pre>{JSON.stringify(out.messages,null,2)}</pre></>}
      {out.raw!==undefined&&<><h4>原始返回</h4><pre>{out.raw||'（空）'}</pre></>}
      {out.approval&&<><p>将以上输入发送至该地址，可能计费并占用运行名额。诊断输入和回复在本机独立归档。离开页面不会取消请求。</p><button type="button" disabled={busy} onClick={()=>void confirmOnce()}>确认调用一次</button></>}
      {id&&<button type="button" className="secondary" onClick={()=>void api('/runs/'+id+'/cancel',{method:'POST',body:{}}).catch(e=>fail(errorText(e)))}>取消诊断</button>}
      {metrics&&<p>输入 {metrics.input_tokens??'—'} · 输出 {metrics.output_tokens??'—'} tokens · {metrics.elapsed_ms??'—'} ms</p>}
    </section>}
  </details>
}
