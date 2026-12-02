import {useEffect,useRef,useState} from 'react'
import {api,errorText} from '../api/client'
type Config={revision:number;enabled:boolean;daily_calls:number;daily_seconds:number;daily_budget_micros:number;used:{calls:number;ms:number;micros:number};day_utc:string;endpoint:string;model:string;key_env:string;has_key:boolean;estimated_micros_per_second:number;mock_used:number;mock_limit:number}
type Entry={id:string;provider:string;state:string;duration_ms:number;estimated_micros:number;created_at:string;error_code:string|null}
const money=(n:number)=>'$'+(n/1000000).toFixed(6)
export function STTSettings(){
  const [cfg,setCfg]=useState<Config|null>(null),[enabled,setEnabled]=useState(false),[calls,setCalls]=useState('0'),[seconds,setSeconds]=useState('0'),[budget,setBudget]=useState('0')
  const [records,setRecords]=useState<Entry[]>([]),[busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('')
  const lock=useRef(false)
  function apply(s:Config){setCfg(s);setEnabled(s.enabled);setCalls(String(s.daily_calls));setSeconds(String(s.daily_seconds));setBudget(String(s.daily_budget_micros))}
  async function load(signal?:AbortSignal){
    const [s,r]=await Promise.all([api<Config>('/media/stt-settings',{signal}),api<{items:Entry[]}>('/media/stt-requests',{signal})])
    if(signal?.aborted)return
    apply(s);setRecords(r.items)
  }
  useEffect(()=>{const c=new AbortController();void load(c.signal).catch(e=>{if(!c.signal.aborted)setError(errorText(e))});return()=>c.abort()},[])
  async function action(fn:()=>Promise<void>){if(lock.current)return;lock.current=true;setBusy(true);setError('');setNotice('');try{await fn()}catch(e){setError(errorText(e))}finally{lock.current=false;setBusy(false)}}
  const valid=(s:string,max:number)=>/^\d{1,7}$/.test(s)&&Number(s)<=max
  function save(){if(!cfg||!valid(calls,100)||!valid(seconds,3600)||!valid(budget,1000000))return
    if(enabled&&!window.confirm('启用官方 OpenAI 短录音识别？每次转写仍须独立确认；本地金额为估算，不是远端硬预算。'))return
    void action(async()=>{apply(await api<Config>('/media/stt-settings',{method:'PATCH',body:{enabled,daily_calls:Number(calls),daily_seconds:Number(seconds),daily_budget_micros:Number(budget),expected_revision:cfg.revision}}));setNotice('真实 STT 设置已保存')})
  }
  return <section className="detail-card stt-settings"><h2>录音识别 · 真实 STT</h2><p className="muted">仅支持官方固定 HTTPS 接口，不复用聊天 Key，不支持中转。默认关闭；真实 TTS 待后续阶段。</p>
    {cfg&&<><dl><dt>地址</dt><dd>{cfg.endpoint}</dd><dt>模型</dt><dd>{cfg.model}</dd><dt>独立密钥</dt><dd>{cfg.key_env} · {cfg.has_key?'已检测到':'未配置'}</dd><dt>真实次数（UTC）</dt><dd>{cfg.used.calls} / {cfg.daily_calls}</dd><dt>录音时长</dt><dd>{(cfg.used.ms/1000).toFixed(2)} / {cfg.daily_seconds} 秒</dd><dt>本地估算预算</dt><dd>{money(cfg.used.micros)} / {money(cfg.daily_budget_micros)}</dd><dt>模拟 STT 共用次数</dt><dd>{cfg.mock_used} / {cfg.mock_limit}</dd></dl>
    <div className="media-fields"><label>每日真实次数<input aria-label="每日真实STT次数" type="number" min={0} max={100} value={calls} disabled={busy} onChange={e=>setCalls(e.target.value)}/></label><label>每日录音秒数<input aria-label="每日真实STT秒数" type="number" min={0} max={3600} value={seconds} disabled={busy} onChange={e=>setSeconds(e.target.value)}/></label><label>每日预算（百万分之一美元）<input aria-label="每日真实STT估算预算" type="number" min={0} max={1000000} value={budget} disabled={busy} onChange={e=>setBudget(e.target.value)}/></label></div>
    <p className="muted">当前预算 {money(Number(budget)||0)}；本地按整秒向上估算 {money(cfg.estimated_micros_per_second)}/秒。未知请求保留估算和次数，不自动重试。Key 仅从启动进程环境读取。</p>
    <label><input type="checkbox" aria-label="启用真实STT" checked={enabled} disabled={busy} onChange={e=>setEnabled(e.target.checked)}/>启用真实 STT</label>
    <div className="modal-actions"><button className="primary" disabled={busy||!valid(calls,100)||!valid(seconds,3600)||!valid(budget,1000000)||(enabled&&(!cfg.has_key||!Number(calls)||!Number(seconds)||!Number(budget)))} onClick={save}>保存真实STT设置</button><button disabled={busy} onClick={()=>void action(()=>load())}>刷新录音记录</button></div>
    <details><summary>录音转写记录（最近 {records.length} 条）</summary>{records.map(r=><p key={r.id}>{r.provider==='mock'?'Mock':'OpenAI'} · {r.state} · {(r.duration_ms/1000).toFixed(2)}秒 · {r.provider==='mock'?'无外部费用':money(r.estimated_micros)+' 本地估算'} · {new Date(r.created_at).toLocaleString()} {r.error_code??''}</p>)}<p className="muted">不保存录音、转写正文或密钥；未知结果不会重发。</p></details></>}
    {notice&&<p role="status">{notice}</p>}{error&&<p role="alert" className="chat-error">{error}</p>}
  </section>
}
