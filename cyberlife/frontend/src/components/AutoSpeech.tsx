import {useEffect,useRef,useState} from 'react'
import {Volume2,Headphones} from 'lucide-react'
import {api,apiBlob,errorText} from '../api/client'

type Grant={active:boolean;grant_id:string;continuous:boolean;seconds_left:number;remaining:number}
type Preview={preview_id:string;roles:{name:string;provider:string;voice_id:string;rate:number}[];max_seconds:number;max_calls:number;per_run_limit:number}
type Next={state:'idle'|'exhausted'|'ready';seq?:number;clip?:{id:string;character_id:string;message_id:string;provider:string;voice_id:string}}
type Phase='idle'|'generating'|'playing'|'waiting'
export function AutoSpeech({onActive,onAttention,cid,group,disabled,blocked,wake,onRecord}:{onActive:(v:boolean)=>void;onAttention:(v:string)=>void;cid:string;group:boolean;disabled:boolean;blocked:boolean;wake:string;onRecord:()=>void}){
  const enableButton=useRef<HTMLButtonElement>(null)
  const [continuous,setContinuous]=useState(false),[grant,setGrant]=useState<Grant|null>(null)
  const [phase,setPhase]=useState<Phase>('idle'),[note,setNote]=useState(''),[error,setError]=useState(''),[starting,setStarting]=useState(false),[nextRecord,setNextRecord]=useState(false)
  useEffect(()=>onActive(!!grant),[!!grant,onActive])
  useEffect(()=>{
    onAttention(error?'朗读异常':phase==='waiting'?'继续播放':grant?.continuous&&nextRecord&&phase==='idle'?'下一轮录音':'')
  },[error,phase,grant?.continuous,nextRecord,onAttention])
  const g=useRef<Grant|null>(null),alive=useRef(true),epoch=useRef(0),startLock=useRef(false),pollLock=useRef(false),nextLock=useRef(false)
  const state=useRef<Phase>('idle'),audio=useRef<HTMLAudioElement>(null),url=useRef(''),nextAbort=useRef<AbortController|null>(null),startAbort=useRef<AbortController|null>(null)
  const blockedRef=useRef(blocked),disabledRef=useRef(disabled),workPending=useRef(false),lastWake=useRef(wake),lastBeat=useRef(0)
  blockedRef.current=blocked;disabledRef.current=disabled
  const root='/conversations/'+cid
  function changePhase(p:Phase){state.current=p;if(alive.current)setPhase(p)}
  function release(){
    const a=audio.current,oldUrl=url.current;url.current=''
    if(a){a.pause();a.removeAttribute('src');a.load()}
    if(oldUrl)URL.revokeObjectURL(oldUrl)
  }
  function stop(message='',failure=false){
    const old=g.current;g.current=null;workPending.current=false;epoch.current++
    nextAbort.current?.abort();startAbort.current?.abort();release();changePhase('idle')
    if(alive.current){setGrant(null);setNextRecord(false);setStarting(false);setNote(failure?'':message);setError(failure?message:'')}
    if(old)void api(root+'/voice-policy',{method:'DELETE',body:{grant_id:old.grant_id}}).catch(()=>{})
  }
  useEffect(()=>{
    alive.current=true
    const hide=()=>{if(document.hidden)stop('页面已隐藏，自动朗读已停止')}
    const leave=()=>stop()
    document.addEventListener('visibilitychange',hide);window.addEventListener('pagehide',leave)
    return()=>{alive.current=false;stop();document.removeEventListener('visibilitychange',hide);window.removeEventListener('pagehide',leave)}
  },[cid])
  useEffect(()=>{
    if(disabled&&(g.current||startLock.current))stop('会话不可用，自动朗读已停止')
    else if(blocked&&(state.current!=='idle'||nextLock.current||startLock.current))stop('语音操作已中断，自动朗读已停止')
  },[blocked,disabled])
  async function start(){
    if(startLock.current||g.current||blockedRef.current||disabledRef.current||document.hidden)return
    startLock.current=true;setStarting(true);setError('');setNote('');setNextRecord(false)
    const version=++epoch.current,c=new AbortController();startAbort.current=c
    try{
      const p=await api<Preview>(root+'/voice-policy/preview',{method:'POST',body:{continuous},signal:c.signal})
      if(version!==epoch.current||c.signal.aborted)return
      const text='仅当前前台会话，最多 '+p.max_seconds/60+' 分钟 / '+p.max_calls+' 次（每轮最多 '+p.per_run_limit+' 条），仅新提交的成功聊天回复。使用本地声音，不发送外部语音请求。刷新、切换、暂停或配置变化后重新授权。\n'+p.roles.map(r=>r.name+' · '+(r.provider==='mock'?'Mock 提示音':'Windows')+' · '+r.voice_id+' · 语速 '+r.rate).join('\n')+(continuous?'\n连续模式仅提示下一轮手动录音、确认转写及发送。':'')
      if(!window.confirm(text)||document.hidden||version!==epoch.current)return
      const result=await api<Grant>(root+'/voice-policy',{method:'POST',body:{preview_id:p.preview_id},signal:c.signal})
      if(!alive.current||version!==epoch.current||document.hidden||disabledRef.current||blockedRef.current){
        void api(root+'/voice-policy',{method:'DELETE',body:{grant_id:result.grant_id}}).catch(()=>{});return
      }
      g.current=result;lastBeat.current=Date.now();workPending.current=false;setGrant(result);setNote('已授权，仅朗读接下来完成的新回复。')
    }catch(e){if(alive.current&&!c.signal.aborted&&version===epoch.current)setError(errorText(e))}
    finally{startLock.current=false;if(startAbort.current===c)startAbort.current=null;if(alive.current)setStarting(false)}
  }
  async function heartbeat(){
    const old=g.current
    if(!old||pollLock.current)return
    pollLock.current=true
    try{
      const s=await api<Grant>(root+'/voice-policy/'+old.grant_id)
      if(g.current?.grant_id===old.grant_id){g.current=s;lastBeat.current=Date.now();setGrant(s)}
    }catch(e){if(g.current?.grant_id===old.grant_id)stop(errorText(e),true)}
    finally{pollLock.current=false}
  }
  async function pull(){
    const old=g.current
    if(!old||!workPending.current||nextLock.current||blockedRef.current||disabledRef.current||document.hidden||state.current!=='idle')return
    nextLock.current=true;changePhase('generating')
    const c=new AbortController();nextAbort.current=c
    const version=epoch.current,requestedWake=lastWake.current
    const valid=()=>alive.current&&!c.signal.aborted&&version===epoch.current&&g.current?.grant_id===old.grant_id&&!document.hidden&&!blockedRef.current&&!disabledRef.current
    try{
      const r=await api<Next>(root+'/voice-next',{method:'POST',body:{grant_id:old.grant_id},signal:c.signal})
      if(!valid())return
      if(r.state==='exhausted'){stop('本次或今日自动朗读次数已用完');return}
      if(r.state==='idle'){workPending.current=lastWake.current!==requestedWake;changePhase('idle');return}
      if(!r.clip)throw Error('缺少语音结果')
      if(!group)workPending.current=lastWake.current!==requestedWake
      setNextRecord(false);changePhase('generating')
      const clip=r.clip
      const blob=await apiBlob('/characters/'+clip.character_id+'/speech/'+clip.id+'/audio?cid='+encodeURIComponent(cid)+'&mid='+encodeURIComponent(clip.message_id),c.signal)
      if(!valid())return
      const s=await api<Grant>(root+'/voice-policy/'+old.grant_id,{signal:c.signal})
      if(!valid())return
      g.current=s;lastBeat.current=Date.now();setGrant(s)
      const a=audio.current;if(!a)throw Error('播放组件不可用')
      release();url.current=URL.createObjectURL(blob);a.src=url.current
      setNote((clip.provider==='mock'?'Mock 提示音 · ':'')+clip.voice_id+' · 消息 '+r.seq)
      changePhase('playing')
      try{await a.play()}catch{if(valid()){changePhase('waiting');setNote('浏览器阻止自动播放，请点击继续播放。')}}
    }catch(e){if(alive.current&&!c.signal.aborted&&version===epoch.current)stop(errorText(e),true)}
    finally{if(nextAbort.current===c)nextAbort.current=null;nextLock.current=false}
  }
  useEffect(()=>{if(lastWake.current!==wake){lastWake.current=wake;if(g.current)workPending.current=true}},[wake])
  useEffect(()=>{
    if(!grant?.grant_id)return
    const timer=window.setInterval(()=>{if(Date.now()-lastBeat.current>16000){stop('前台连接超时，已停止朗读',true);return}void heartbeat();void pull()},1200)
    void heartbeat();void pull()
    return()=>window.clearInterval(timer)
  },[grant?.grant_id])
  function ended(){
    if(!g.current||state.current==='idle')return
    release();changePhase('idle')
    if(g.current.remaining===0){stop('本次或今日自动朗读次数已用完');return}
    if(g.current.continuous)setNextRecord(true)
    setNote('本条播放完成，等待下一条新回复。')
  }
  async function resume(){
    if(!g.current||blockedRef.current||disabledRef.current||document.hidden)return
    const id=g.current.grant_id
    if(Date.now()-lastBeat.current>16000){stop('前台连接超时，已停止朗读',true);return}
    // The click's transient user activation must reach play() directly.
    // The already authorized clip is local; recheck the grant concurrently.
    void heartbeat()
    changePhase('playing')
    try{await audio.current?.play()}
    catch(e){if(g.current?.grant_id===id){changePhase('waiting');setNote('播放未启动，请使用播放器的播放按钮。')}}
  }
  return <div className="auto-speech" aria-label="会话语音模式">
    {!grant?<>{!group&&<label><Headphones size={18}/><input type="checkbox" aria-label="连续语音模式" checked={continuous&&!group} disabled={group||starting||disabled} onChange={e=>setContinuous(e.target.checked)}/>连续模式（手动录音）</label>}<button ref={enableButton} className="secondary" disabled={starting||disabled||blocked} onClick={()=>void start()}><Volume2 size={18}/>{starting?'授权中…':'启用自动朗读'}</button></>:<>
      <span role="status">自动朗读已启用 · 剩余 {grant.remaining} 次 / {Math.ceil(grant.seconds_left/60)} 分钟</span><button className="secondary" onClick={()=>stop('已停止自动朗读')}>停止朗读</button>
      {phase==='generating'&&<span>正在准备语音…</span>}
      {phase==='waiting'&&<button onClick={()=>void resume()}>继续播放</button>}
      {grant.continuous&&nextRecord&&phase==='idle'&&<button disabled={blocked||disabled} onClick={()=>{setNextRecord(false);onRecord()}}>下一轮录音</button>}
    </>}
    <audio ref={audio} controls hidden={phase==='idle'||phase==='generating'} onEnded={ended} onError={()=>{if(g.current&&url.current)stop('语音播放失败，已停止自动朗读',true)}}/>
    {note&&<span className="muted">{note}</span>}
    {error&&<div className="chat-error">
      <span role="alert">{error}</span>
      <button type="button" aria-label="关闭朗读异常提示" onClick={()=>{
        setError('')
        enableButton.current?.focus()
      }}>关闭</button>
    </div>}
  </div>
}
