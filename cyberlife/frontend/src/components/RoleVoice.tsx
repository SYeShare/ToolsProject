import {useEffect,useRef,useState} from 'react'
import {api,errorText} from '../api/client'
import {SpeechPlayer} from './SpeechPlayer'
type Voice={character_id:string;provider:'off'|'mock'|'windows';profile_id:string|null;voice_id:string;rate:number;revision:number}
type Profile={id:string;label:string;enabled:boolean;capability:string}
type NativeVoice={id:string;language:string}
type Config={enabled:boolean;windows_available:boolean;mock_voices:string[]}
export function RoleVoice({rid,onClose}:{rid:string;onClose:()=>void}){
  const [saved,setSaved]=useState<Voice|null>(null),[draft,setDraft]=useState<Voice|null>(null),[cfg,setCfg]=useState<Config|null>(null),[profiles,setProfiles]=useState<Profile[]>([]),[voices,setVoices]=useState<NativeVoice[]>([])
  const [busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState(''),[audition,setAudition]=useState(false)
  const lock=useRef(false)
  useEffect(()=>{const c=new AbortController();void Promise.all([api<Voice>('/characters/'+rid+'/voice',{signal:c.signal}),api<Config>('/media/tts-settings',{signal:c.signal}),api<{items:Profile[]}>('/media/profiles',{signal:c.signal})]).then(([v,s,p])=>{
    if(c.signal.aborted)return;setSaved(v);setDraft(v);setCfg(s);setProfiles(p.items.filter(x=>x.capability==='tts'))
  }).catch(e=>{if(!c.signal.aborted)setError(errorText(e))});return()=>c.abort()},[rid])
  async function action(fn:()=>Promise<void>){if(lock.current)return;lock.current=true;setBusy(true);setError('');setNotice('');try{await fn()}catch(e){setError(errorText(e))}finally{lock.current=false;setBusy(false)}}
  const dirty=!!draft&&JSON.stringify(draft)!==JSON.stringify(saved)
  function provider(p:Voice['provider']){if(!draft)return;setDraft({...draft,provider:p,profile_id:p==='mock'?(profiles.find(x=>x.enabled)?.id??profiles[0]?.id??null):null,voice_id:p==='mock'?(cfg?.mock_voices[0]??''):p==='windows'?(voices[0]?.id??''):'',rate:p==='off'?0:draft.rate})}
  function save(){if(!draft||!saved)return;void action(async()=>{
    const v=await api<Voice>('/characters/'+rid+'/voice',{method:'PATCH',body:{provider:draft.provider,profile_id:draft.profile_id,voice_id:draft.voice_id,rate:draft.rate,expected_revision:saved.revision}})
    setDraft(v);setSaved(v);setNotice('角色音色已保存')
  })}
  if(audition)return <SpeechPlayer rid={rid} onClose={()=>setAudition(false)}/>
  return <div className="modal-backdrop"><section className="modal" role="dialog" aria-modal="true" aria-label="角色声音设置"><h2>角色声音设置</h2><p className="muted">各角色独立音色与语速；新配置仅影响新合成，不改变已保存音频。Windows 声音由本机安装情况决定。</p>
    {draft&&cfg&&<><label>声音服务<select aria-label="角色语音服务" value={draft.provider} disabled={busy} onChange={e=>provider(e.target.value as Voice['provider'])}><option value="off">不使用语音</option><option value="mock">Mock 模拟提示音</option><option value="windows" disabled={!cfg.windows_available}>Windows 本地声音</option></select></label>
    {draft.provider==='mock'&&<><label>TTS 模拟配置<select aria-label="角色TTS配置" value={draft.profile_id??''} disabled={busy} onChange={e=>setDraft({...draft,profile_id:e.target.value||null})}><option value="">请选择</option>{profiles.map(p=><option key={p.id} value={p.id}>{p.label}{p.enabled?'':'（停用）'}</option>)}</select></label><label>模拟音色<select aria-label="角色音色" value={draft.voice_id} disabled={busy} onChange={e=>setDraft({...draft,voice_id:e.target.value})}>{cfg.mock_voices.map(v=><option key={v} value={v}>{v==='mock-soft'?'柔和提示音':'明亮提示音'}</option>)}</select></label></>}
    {draft.provider==='windows'&&<><button disabled={busy} onClick={()=>void action(async()=>{const v=await api<{items:NativeVoice[]}>('/media/tts-voices');setVoices(v.items);if(!draft.voice_id&&v.items.length)setDraft({...draft,voice_id:v.items[0].id});setNotice(v.items.length?'已读取本地音色':'本机没有可用音色')})}>读取本机音色</button><label>本地音色<select aria-label="角色音色" value={draft.voice_id} disabled={busy} onChange={e=>setDraft({...draft,voice_id:e.target.value})}><option value="">请选择本机音色</option>{draft.voice_id&&!voices.some(v=>v.id===draft.voice_id)&&<option value={draft.voice_id}>{draft.voice_id}（已选）</option>}{voices.map(v=><option key={v.id} value={v.id}>{v.id} · {v.language}</option>)}</select></label>{!cfg.enabled&&<p className="muted">系统设置中的 Windows TTS 尚未启用，保存后仍不可生成。</p>}</>}
    {draft.provider!=='off'&&<label>语速（-5 至 +5，0为默认）<input aria-label="角色语速" type="range" min={-5} max={5} step={1} value={draft.rate} disabled={busy} onChange={e=>setDraft({...draft,rate:Number(e.target.value)})}/>{draft.rate}</label>}
    <div className="modal-actions"><button className="primary" disabled={busy||!dirty||(draft.provider!=='off'&&!draft.voice_id)||(draft.provider==='mock'&&!draft.profile_id)} onClick={save}>保存音色</button><button disabled={busy||dirty||saved?.provider==='off'} onClick={()=>setAudition(true)}>音色试听</button></div></>}
    {notice&&<p role="status">{notice}</p>}{error&&<p role="alert" className="chat-error">{error}</p>}
    <div className="modal-actions"><button onClick={onClose}>关闭声音设置</button></div>
  </section></div>
}
