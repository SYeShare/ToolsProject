import {useEffect,useRef,useState} from 'react'
import {api,apiBlob,errorText} from '../api/client'
type Clip={cached?:boolean;id:string;provider:'mock'|'windows';voice_id:string;rate:number;state:string;bytes:number|null;duration_ms:number|null;error_code:string|null;created_at:string}
type Preview={cached?:boolean;approval_token:string;provider:string;voice_id:string;rate:number;text:string;characters:number}
export function SpeechPlayer({rid,cid,mid,onClose}:{rid:string;cid?:string;mid?:string;onClose:()=>void}){
  const query=cid&&mid?'?cid='+encodeURIComponent(cid)+'&mid='+encodeURIComponent(mid):''
  const base='/characters/'+rid+'/speech'
  const [clips,setClips]=useState<Clip[]>([]),[busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState(''),[src,setSrc]=useState(''),[playing,setPlaying]=useState('')
  const audio=useRef<HTMLAudioElement>(null),url=useRef(''),lock=useRef(false),alive=useRef(true),req=useRef<AbortController|null>(null)
  function release(){if(audio.current){audio.current.pause();audio.current.removeAttribute('src');audio.current.load()}if(url.current)URL.revokeObjectURL(url.current);url.current=''}
  function clear(){release();setSrc('');setPlaying('')}
  async function load(signal?:AbortSignal){
    const v=await api<{items:Clip[]}>(base+query,{signal})
    if(alive.current&&!signal?.aborted)setClips(v.items)
  }
  useEffect(()=>{
    alive.current=true;const c=new AbortController()
    void load(c.signal).catch(e=>{if(!c.signal.aborted)setError(errorText(e))})
    const hide=()=>{if(document.hidden){req.current?.abort();release();onClose()}}
    document.addEventListener('visibilitychange',hide)
    return()=>{alive.current=false;c.abort();req.current?.abort();release();document.removeEventListener('visibilitychange',hide)}
  },[rid,cid,mid])
  async function action(fn:(signal:AbortSignal)=>Promise<void>){
    if(lock.current)return;lock.current=true;setBusy(true);setError('');setNotice('')
    const c=new AbortController();req.current=c
    try{await fn(c.signal)}catch(e){if(alive.current&&!c.signal.aborted)setError(errorText(e))}
    finally{lock.current=false;if(req.current===c)req.current=null;if(alive.current)setBusy(false)}
  }
  function generate(){void action(async signal=>{
    const p=await api<Preview>(base+'/preview'+query,{method:'POST',body:{client_key:crypto.randomUUID()},signal})
    if(signal.aborted)return
    if(!window.confirm((p.cached?'复用已有有效音频（不增加合成次数）：':'')+'使用 '+(p.provider==='mock'?'Mock 模拟提示音（非语音）':'Windows 本地音色')+' '+p.voice_id+'，语速 '+p.rate+'，生成以下 '+p.characters+' 字符的音频？不会调用收费 API。\n\n'+p.text))return
    clear()
    const clip=await api<Clip>(base+query,{method:'POST',body:{approval_token:p.approval_token},signal})
    if(signal.aborted)return
    await load(signal)
    if(clip.state==='completed')setNotice(clip.cached?'已复用已有音频，不增加合成次数。':'语音已生成，请点击加载播放。')
    else setError('合成未完成：'+(clip.error_code??clip.state))
  })}
  function play(c:Clip){void action(async signal=>{
    clear()
    const blob=await apiBlob(base+'/'+c.id+'/audio'+query,signal)
    if(signal.aborted||!alive.current)return
    url.current=URL.createObjectURL(blob);setSrc(url.current);setPlaying(c.id);setNotice('音频已加载，使用播放控件播放、暂停或拖动。')
  })}
  function remove(c:Clip){if(!window.confirm('删除此音频？文字和生成记录保留，旧备份可能仍含音频。'))return
    void action(async signal=>{if(playing===c.id)clear();await api(base+'/'+c.id+query,{method:'DELETE',body:{confirm:true},signal});await load(signal);setNotice('音频已删除（逻辑空间已释放）')})
  }
  return <div className="modal-backdrop"><section className="modal speech-modal" role="dialog" aria-modal="true" aria-label={mid?'消息语音':'音色试听'}>
    <h2>{mid?'消息语音':'角色音色试听'}</h2><p className="muted">手动生成及播放。历史音频保留原音色，播放不重复合成；Mock 仅提示音，Windows 使用已安装本地声音。支持单条1–500字符。</p>
    <button className="primary" disabled={busy} onClick={generate}>{mid?'生成语音':'生成试听'}</button>
    {clips.length===0&&<p>暂无音频记录。</p>}
    {clips.map(c=><div className="speech-clip" key={c.id}><strong>{c.provider==='mock'?'Mock 模拟提示音':'Windows'} · {c.voice_id}</strong><p className="muted">语速 {c.rate} · {c.state} · {c.duration_ms!==null?(c.duration_ms/1000).toFixed(2)+' 秒':'无音频'} · {new Date(c.created_at).toLocaleString()} {c.error_code??''}</p>{c.bytes!==null&&<div className="modal-actions"><button disabled={busy} onClick={()=>play(c)}>加载播放</button><button disabled={busy} onClick={()=>remove(c)}>删除音频</button></div>}</div>)}
    {src&&<div><audio ref={audio} controls src={src} preload="metadata"/><button disabled={busy} onClick={clear}>停止播放</button></div>}
    {busy&&<p role="status">正在处理…</p>}{notice&&<p role="status">{notice}</p>}{error&&<p role="alert" className="chat-error">{error}</p>}
    <div className="modal-actions"><button onClick={()=>{req.current?.abort();release();onClose()}}>关闭语音</button></div>
  </section></div>
}
