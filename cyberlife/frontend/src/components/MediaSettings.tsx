import {useEffect,useRef,useState} from 'react'
import {api,errorText} from '../api/client'

type Capability='stt'|'tts'
type Profile={id:string;label:string;capability:Capability;adapter:'mock';enabled:boolean;revision:number}
type Settings={revision:number;daily_stt_limit:number;daily_tts_limit:number;used:Record<Capability,number>;day_utc:string;real_enabled:boolean;persistent_assets:boolean;stage:string}
type Job={id:string;profile_label:string;capability:Capability;state:string;error_code:string|null;created_at:string;elapsed_ms:number|null;result:{simulated:boolean;sample_text:string;asset:{mime:string;bytes:number;duration_ms:number;sha256:string}}|null;usage:{unit:string;quantity:number|null;status:string;external_cost:boolean}}
const capabilityName=(kind:Capability)=>kind==='stt'?'STT 语音识别':'TTS 语音合成'
const states:Record<string,string>={running:'测试中',completed:'已完成',failed:'失败',unknown:'中断 / 结果未知'}

export function MediaSettings(){
  const [profiles,setProfiles]=useState<Profile[]>([]),[selected,setSelected]=useState('')
  const [settings,setSettings]=useState<Settings|null>(null),[stt,setStt]=useState('10'),[tts,setTts]=useState('20')
  const [label,setLabel]=useState(''),[enabled,setEnabled]=useState(false)
  const [newLabel,setNewLabel]=useState(''),[newKind,setNewKind]=useState<Capability>('stt')
  const [jobs,setJobs]=useState<Job[]>([]),[notice,setNotice]=useState(''),[error,setError]=useState(''),[busy,setBusy]=useState(false)
  const lock=useRef(false)
  const active=profiles.find(p=>p.id===selected)
  function applySettings(value:Settings){setSettings(value);setStt(String(value.daily_stt_limit));setTts(String(value.daily_tts_limit))}
  async function load(signal?:AbortSignal,preferred?:string){
    const [p,s,j]=await Promise.all([api<{items:Profile[]}>('/media/profiles',{signal}),api<Settings>('/media/settings',{signal}),api<{items:Job[]}>('/media/jobs',{signal})])
    if(signal?.aborted)return
    setProfiles(p.items);applySettings(s);setJobs(j.items)
    setSelected(old=>p.items.some(x=>x.id===(preferred??old))?(preferred??old):(p.items[0]?.id??''))
  }
  useEffect(()=>{const c=new AbortController();void load(c.signal).catch(e=>{if(!c.signal.aborted)setError(errorText(e))});return()=>c.abort()},[])
  useEffect(()=>{setLabel(active?.label??'');setEnabled(active?.enabled??false)},[active])
  async function action(fn:()=>Promise<void>){
    if(lock.current)return
    lock.current=true;setBusy(true);setError('');setNotice('')
    try{await fn()}catch(e){setError(errorText(e))}finally{lock.current=false;setBusy(false)}
  }
  const valid=(v:string)=>/^\d{1,3}$/.test(v)&&Number(v)<=100
  const dirty=!!active&&(label!==active.label||enabled!==active.enabled)
  const quotaDirty=!!settings&&(stt!==String(settings.daily_stt_limit)||tts!==String(settings.daily_tts_limit))
  function saveQuota(){if(!settings||!valid(stt)||!valid(tts))return;void action(async()=>{
    applySettings(await api<Settings>('/media/settings',{method:'PATCH',body:{daily_stt_limit:Number(stt),daily_tts_limit:Number(tts),expected_revision:settings.revision}}))
    setNotice('模拟测试额度已保存')
  })}
  function add(){if(!newLabel.trim())return;void action(async()=>{
    const p=await api<Profile>('/media/profiles',{method:'POST',body:{id:crypto.randomUUID(),label:newLabel.trim(),capability:newKind,adapter:'mock'}})
    setNewLabel('');await load(undefined,p.id);setNotice('模拟配置已新增，默认停用')
  })}
  function saveProfile(){if(!active||!label.trim())return;void action(async()=>{
    const p=await api<Profile>('/media/profiles/'+encodeURIComponent(active.id),{method:'PATCH',body:{label:label.trim(),enabled,expected_revision:active.revision}})
    setProfiles(old=>old.map(x=>x.id===p.id?p:x));setNotice('模拟配置已保存')
  })}
  function archive(){if(!active||!window.confirm('归档此模拟配置？已完成的测试记录仍保留。'))return;void action(async()=>{
    await api('/media/profiles/'+encodeURIComponent(active.id),{method:'DELETE',body:{expected_revision:active.revision}})
    await load();setNotice('模拟配置已归档')
  })}
  function test(){if(!settings||!active||dirty||quotaDirty||!window.confirm('运行本地固定样本模拟测试？不会使用麦克风，不发送外部 API，不产生外部费用。'))return;void action(async()=>{
    const result=await api<Job>('/media/profiles/'+encodeURIComponent(active.id)+'/test',{method:'POST',body:{expected_revision:active.revision,settings_revision:settings.revision,client_key:crypto.randomUUID(),confirm:true}})
    await load();setNotice(result.state==='completed'?'本地模拟测试完成：'+(result.result?.sample_text??''):'模拟测试'+(states[result.state]??result.state)+(result.error_code?' · '+result.error_code:''))
  })}
  const used=active&&settings?settings.used[active.capability]:0
  const limit=active&&settings?(active.capability==='stt'?settings.daily_stt_limit:settings.daily_tts_limit):0
  return <section className="detail-card media-settings"><h2>语音服务设置（CL-603A）</h2>
    <p className="muted">开发阶段 · 仅本地 Mock。STT 与 TTS 配置、额度、记录独立于聊天模型和联网工具。真实录音识别见下方独立设置；本区仅 Mock 固定样本。合成与播放请使用角色声音设置及消息语音功能；本区 TTS 诊断与 Mock 合成共用次数。</p>
    {!settings?<p>正在加载媒体配置…</p>:<>
      <dl><dt>真实外部调用</dt><dd>未开放</dd><dt>STT 模拟次数（含录音，UTC日）</dt><dd>{settings.used.stt} / {settings.daily_stt_limit}</dd><dt>TTS 测试（UTC日）</dt><dd>{settings.used.tts} / {settings.daily_tts_limit}</dd><dt>日期</dt><dd>{settings.day_utc}</dd></dl>
      <div className="media-fields"><label>每日 STT 模拟测试额度<input aria-label="每日STT模拟测试额度" type="number" min={0} max={100} value={stt} disabled={busy} onChange={e=>setStt(e.target.value)}/></label><label>每日 TTS 模拟测试额度<input aria-label="每日TTS模拟测试额度" type="number" min={0} max={100} value={tts} disabled={busy} onChange={e=>setTts(e.target.value)}/></label></div>
      <button className="primary" disabled={busy||!quotaDirty||!valid(stt)||!valid(tts)} onClick={saveQuota}>保存语音额度</button>
      <div className="media-fields"><label>模拟服务配置<select aria-label="模拟服务配置" value={selected} disabled={busy} onChange={e=>setSelected(e.target.value)}><option value="">请选择</option>{profiles.map(p=><option key={p.id} value={p.id}>{p.label} · {capabilityName(p.capability)} · {p.enabled?'启用':'停用'}</option>)}</select></label></div>
      {active&&<><div className="media-fields"><label>配置名称<input aria-label="语音配置名称" maxLength={64} value={label} disabled={busy} onChange={e=>setLabel(e.target.value)}/></label><label className="media-toggle"><input aria-label="启用模拟语音配置" type="checkbox" checked={enabled} disabled={busy} onChange={e=>setEnabled(e.target.checked)}/>启用此模拟配置</label></div><div className="modal-actions"><button className="primary" disabled={busy||!dirty||!label.trim()} onClick={saveProfile}>保存语音配置</button><button className="secondary" disabled={busy||!active.enabled||dirty||quotaDirty||used>=limit} onClick={test}>模拟语音测试</button><button className="secondary" disabled={busy||dirty} onClick={archive}>归档语音配置</button></div></>}
      <details><summary>新增模拟配置</summary><div className="media-fields"><label>名称<input aria-label="新增语音配置名称" value={newLabel} maxLength={64} disabled={busy} onChange={e=>setNewLabel(e.target.value)}/></label><label>能力<select aria-label="新增语音能力" value={newKind} disabled={busy} onChange={e=>setNewKind(e.target.value as Capability)}><option value="stt">STT 语音识别</option><option value="tts">TTS 语音合成</option></select></label></div><button className="secondary" disabled={busy||!newLabel.trim()} onClick={add}>新增语音配置</button></details>
      <details className="media-history"><summary>模拟测试记录（最近 {jobs.length} 条）</summary>{jobs.length?jobs.map(j=><div className="media-job" key={j.id}><strong>{j.profile_label} · {states[j.state]??j.state}</strong><p className="muted">{capabilityName(j.capability)} · {new Date(j.created_at).toLocaleString('zh-CN')} · {j.elapsed_ms??'—'} ms · 无外部费用</p>{j.result&&<p>{j.result.sample_text} · WAV {j.result.asset.duration_ms} ms / {j.result.asset.bytes} B · {j.usage.quantity} {j.usage.unit==='ms'?'毫秒':'字符'}</p>}{j.error_code&&<p className="chat-error">{j.error_code}</p>}</div>):<p>暂无测试记录。</p>}</details>
    </>}
    <button className="secondary" disabled={busy} onClick={()=>void action(async()=>{await load();setNotice('语音设置已刷新')})}>刷新语音设置</button>
    {busy&&<p>处理中…</p>}{notice&&<p role="status">{notice}</p>}{error&&<p role="alert" className="chat-error">{error}</p>}
  </section>
}
