import {useEffect,useRef,useState} from 'react'
import {api,errorText} from '../api/client'
type Config={revision:number;enabled:boolean;daily_calls:number;daily_characters:number;used:{calls:number;characters:number};storage_bytes:number;storage_limit:number;windows_available:boolean;cloud_available:boolean;day_utc:string}
type Entry={id:string;auto_mode:number;provider:string;voice_id:string;state:string;characters:number;bytes:number|null;error_code:string|null;created_at:string}
export function TTSSettings(){
  const [cfg,setCfg]=useState<Config|null>(null),[enabled,setEnabled]=useState(false),[calls,setCalls]=useState('0'),[chars,setChars]=useState('0'),[jobs,setJobs]=useState<Entry[]>([]),[busy,setBusy]=useState(false),[notice,setNotice]=useState(''),[error,setError]=useState('')
  const lock=useRef(false)
  function apply(s:Config){setCfg(s);setEnabled(s.enabled);setCalls(String(s.daily_calls));setChars(String(s.daily_characters))}
  async function load(signal?:AbortSignal){const [s,j]=await Promise.all([api<Config>('/media/tts-settings',{signal}),api<{items:Entry[]}>('/media/tts-requests',{signal})]);if(!signal?.aborted){apply(s);setJobs(j.items)}}
  useEffect(()=>{const c=new AbortController();void load(c.signal).catch(e=>{if(!c.signal.aborted)setError(errorText(e))});return()=>c.abort()},[])
  async function action(fn:()=>Promise<void>){if(lock.current)return;lock.current=true;setBusy(true);setError('');setNotice('');try{await fn()}catch(e){setError(errorText(e))}finally{lock.current=false;setBusy(false)}}
  const valid=(v:string,max:number)=>/^\d{1,6}$/.test(v)&&Number(v)<=max
  function save(){if(!cfg||!valid(calls,100)||!valid(chars,50000))return;if(enabled&&!window.confirm('启用 Windows 本地语音合成？仅使用系统已安装音色，手动确认后生成，无外部 API 费用。'))return
    void action(async()=>{apply(await api<Config>('/media/tts-settings',{method:'PATCH',body:{enabled,daily_calls:Number(calls),daily_characters:Number(chars),expected_revision:cfg.revision}}));setNotice('本地 TTS 设置已保存')})}
  return <section className="detail-card tts-settings"><h2>语音合成 · Windows 本地 TTS</h2><p className="muted">角色声音在角色库单独设置。真实云端 TTS 尚未开放。音频与消息在同一 SQLite 备份中保存；手动删除释放逻辑容量，旧备份可能仍含音频。</p>
    {cfg&&<><dl><dt>本地引擎</dt><dd>{cfg.windows_available?'Windows PowerShell / System.Speech（音色需实测）':'不可用'}</dd><dt>每日合成次数（UTC）</dt><dd>{cfg.used.calls} / {cfg.daily_calls}</dd><dt>每日字符数</dt><dd>{cfg.used.characters} / {cfg.daily_characters}</dd><dt>音频容量</dt><dd>{(cfg.storage_bytes/1048576).toFixed(2)} / {(cfg.storage_limit/1048576).toFixed(0)} MiB</dd></dl>
    <div className="media-fields"><label>每日本地 TTS 次数<input aria-label="每日本地TTS次数" type="number" min={0} max={100} value={calls} disabled={busy} onChange={e=>setCalls(e.target.value)}/></label><label>每日本地 TTS 字符数<input aria-label="每日本地TTS字符数" type="number" min={0} max={50000} value={chars} disabled={busy} onChange={e=>setChars(e.target.value)}/></label></div>
    <label><input type="checkbox" aria-label="启用本地TTS" checked={enabled} disabled={busy||!cfg.windows_available} onChange={e=>setEnabled(e.target.checked)}/>启用 Windows 本地 TTS</label>
    <div className="modal-actions"><button className="primary" disabled={busy||!valid(calls,100)||!valid(chars,50000)||(enabled&&(!cfg.windows_available||!Number(calls)||!Number(chars)))} onClick={save}>保存本地TTS设置</button><button disabled={busy} onClick={()=>void action(()=>load())}>刷新合成记录</button></div>
    <details><summary>语音合成记录（最近 {jobs.length} 条）</summary>{jobs.map(j=><p key={j.id}>{j.auto_mode?'自动朗读':'手动合成'} · {j.provider} · {j.voice_id} · {j.state} · {j.characters} 字符 · {j.bytes===null?'无音频':j.bytes+' B'} · 无外部费用 {j.error_code??''}</p>)}</details></>}
    {notice&&<p role="status">{notice}</p>}{error&&<p role="alert" className="chat-error">{error}</p>}
  </section>
}
