import {useEffect,useRef,useState} from 'react'
import {api,apiWav,errorText} from '../api/client'

type Profile={id:string;label:string;capability:string;enabled:boolean}
type Config={enabled:boolean;has_key:boolean;model:string;endpoint:string;mock_limit:number;mock_used:number;used:{calls:number;ms:number;micros:number};daily_calls:number}
type Preview={approval_token:string;provider:string;model:string;endpoint:string|null;estimated_micros:number;duration_ms:number}
type Result={id:string;state:string;text:string|null;simulated:boolean;replayed:boolean}
type Phase='idle'|'permission'|'recording'|'recorded'|'working'|'result'
type Capture={stream:MediaStream;context:AudioContext;node?:AudioWorkletNode;source?:MediaStreamAudioSourceNode;gain?:GainNode;pcm:Int16Array;count:number;rate:number;timer?:number}
const worklet="class CyberLifePCM extends AudioWorkletProcessor {constructor(){super();this.remaining=sampleRate*60}process(inputs){if(this.remaining<=0)return false;const x=inputs[0]?.[0];if(x?.length){const n=Math.min(x.length,this.remaining),out=new Int16Array(n);for(let i=0;i<n;i++){const v=Math.max(-1,Math.min(1,x[i]));out[i]=v<0?v*32768:v*32767}this.remaining-=n;this.port.postMessage(out,[out.buffer])}return this.remaining>0}} registerProcessor('cyberlife-pcm',CyberLifePCM)"
function wav(samples:Int16Array,rate:number){
  const b=new ArrayBuffer(44+samples.length*2),v=new DataView(b)
  const str=(at:number,s:string)=>Array.from(s).forEach((c,i)=>v.setUint8(at+i,c.charCodeAt(0)))
  str(0,'RIFF');v.setUint32(4,b.byteLength-8,true);str(8,'WAVE');str(12,'fmt ');v.setUint32(16,16,true)
  v.setUint16(20,1,true);v.setUint16(22,1,true);v.setUint32(24,rate,true);v.setUint32(28,rate*2,true)
  v.setUint16(32,2,true);v.setUint16(34,16,true);str(36,'data');v.setUint32(40,samples.length*2,true)
  for(let i=0;i<samples.length;i++)v.setInt16(44+i*2,samples[i],true)
  return new Blob([b],{type:'audio/wav'})
}
export function VoiceInput({cid,onClose,onInsert}:{cid:string;onClose:()=>void;onInsert:(text:string)=>boolean}){
  const [phase,setPhase]=useState<Phase>('idle'),[profiles,setProfiles]=useState<Profile[]>([]),[cfg,setCfg]=useState<Config|null>(null)
  const [selected,setSelected]=useState(''),[error,setError]=useState(''),[seconds,setSeconds]=useState(0)
  const [recording,setRecording]=useState<{blob:Blob;url:string;ms:number}|null>(null),[text,setText]=useState(''),[simulated,setSimulated]=useState(false)
  const capture=useRef<Capture|null>(null),generation=useRef(0),mounted=useRef(true),request=useRef<AbortController|null>(null),url=useRef(''),locked=useRef(false)
  function release(){
    const c=capture.current;capture.current=null
    if(!c)return
    if(c.timer!==undefined)window.clearTimeout(c.timer)
    c.stream.getTracks().forEach(t=>{t.onended=null;t.stop()})
    if(c.node){c.node.port.onmessage=null;c.node.port.close();c.node.disconnect()}
    c.source?.disconnect();c.gain?.disconnect();void c.context.close().catch(()=>{})
  }
  function clearAudio(){if(url.current){URL.revokeObjectURL(url.current);url.current=''}setRecording(null)}
  function stop(keep:boolean){
    generation.current++;const c=capture.current
    release()
    if(!mounted.current)return
    if(keep&&c&&c.count>0){
      const blob=wav(c.pcm.subarray(0,c.count),c.rate),ms=Math.ceil(c.count*1000/c.rate)
      clearAudio();url.current=URL.createObjectURL(blob);setRecording({blob,url:url.current,ms});setPhase('recorded')
    }else{clearAudio();setPhase('idle');setSeconds(0)}
  }
  function close(){generation.current++;request.current?.abort();release();onClose()}
  useEffect(()=>{
    mounted.current=true
    const c=new AbortController()
    void Promise.all([api<{items:Profile[]}>('/media/profiles',{signal:c.signal}),api<Config>('/media/stt-settings',{signal:c.signal})]).then(([p,s])=>{
      if(c.signal.aborted)return
      const ps=p.items.filter(x=>x.enabled&&x.capability==='stt');setProfiles(ps);setCfg(s);setSelected(ps[0]?.id??(s.enabled&&s.has_key?'openai-stt':''))
    }).catch(e=>{if(!c.signal.aborted)setError(errorText(e))})
    const hide=()=>{if(document.hidden){generation.current++;request.current?.abort();release();onClose()}}
    document.addEventListener('visibilitychange',hide)
    return()=>{mounted.current=false;generation.current++;c.abort();request.current?.abort();release();if(url.current)URL.revokeObjectURL(url.current);document.removeEventListener('visibilitychange',hide)}
  // This modal is keyed by conversation and closes on a navigation/visibility change.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  },[cid])
  async function start(){
    if(locked.current||capture.current||phase==='permission')return
    const id=++generation.current;clearAudio();setText('');setSeconds(0);setError('');setPhase('permission')
    let stream:MediaStream|undefined,ctx:AudioContext|undefined
    try{
      if(!navigator.mediaDevices?.getUserMedia||!window.AudioContext)throw Error('当前浏览器不支持麦克风录音')
      stream=await navigator.mediaDevices.getUserMedia({audio:{channelCount:1},video:false})
      if(!mounted.current||id!==generation.current){stream.getTracks().forEach(t=>t.stop());return}
      ctx=new AudioContext({sampleRate:16000})
      const rate=ctx.sampleRate
      if(!Number.isInteger(rate)||rate<8000||rate>48000||!ctx.audioWorklet)throw Error('当前浏览器不支持所需 PCM 录音格式')
      const c:Capture={stream,context:ctx,pcm:new Int16Array(rate*60),count:0,rate}
      capture.current=c
      c.timer=window.setTimeout(()=>{if(capture.current===c){stop(false);setError('录音设备初始化超时')}},10000)
      const moduleUrl=URL.createObjectURL(new Blob([worklet],{type:'application/javascript'}))
      try{await ctx.audioWorklet.addModule(moduleUrl)}finally{URL.revokeObjectURL(moduleUrl)}
      if(!mounted.current||id!==generation.current)return
      c.source=ctx.createMediaStreamSource(stream);c.node=new AudioWorkletNode(ctx,'cyberlife-pcm',{numberOfInputs:1,numberOfOutputs:1,channelCount:1,channelCountMode:'explicit'});c.gain=ctx.createGain();c.gain.gain.value=0
      c.node.port.onmessage=e=>{
        if(capture.current!==c||id!==generation.current)return
        const chunk=e.data as Int16Array,n=Math.min(chunk.length,c.pcm.length-c.count)
        c.pcm.set(chunk.subarray(0,n),c.count);c.count+=n;setSeconds(Math.floor(c.count/c.rate))
        if(c.count===c.pcm.length)stop(true)
      }
      stream.getTracks().forEach(t=>t.onended=()=>{if(capture.current===c){stop(false);setError('麦克风已断开，录音取消')}})
      c.source.connect(c.node);c.node.connect(c.gain);c.gain.connect(ctx.destination)
      await ctx.resume()
      if(capture.current===c&&id===generation.current){
        window.clearTimeout(c.timer);c.timer=window.setTimeout(()=>{if(capture.current===c)stop(true)},60000)
        setPhase('recording')
      }
    }catch(e){
      if(ctx&&capture.current?.context===ctx)release()
      else{stream?.getTracks().forEach(t=>t.stop());if(ctx&&ctx.state!=='closed')void ctx.close().catch(()=>{})}
      if(mounted.current&&id===generation.current){setPhase('idle');setError('录音失败：'+errorText(e))}
    }
  }
  async function transcribe(){
    if(!recording||!selected||locked.current)return
    locked.current=true;setError('');setPhase('working')
    const c=new AbortController();request.current=c;const gen=++generation.current
    try{
      const bytes=await recording.blob.arrayBuffer()
      const hash=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes))).map(x=>x.toString(16).padStart(2,'0')).join('')
      const provider=selected==='openai-stt'?'openai':'mock'
      const p=await api<Preview>('/conversations/'+cid+'/stt-preview',{method:'POST',body:{provider,profile_id:selected,client_key:crypto.randomUUID(),sha256:hash,bytes:bytes.byteLength,duration_ms:recording.ms},signal:c.signal})
      if(c.signal.aborted||gen!==generation.current)return
      const message=p.provider==='openai'?'将本次录音（'+(p.duration_ms/1000).toFixed(2)+' 秒）发送至 '+p.endpoint+' / '+p.model+'？仅外发录音，不附带角色或聊天记录。估算 $'+(p.estimated_micros/1000000).toFixed(6)+'，非实际账单，发送后取消仍可能收费。':'使用本地 Mock 测试此录音？结果为固定模拟文字，不代表实际识别。'
      if(!window.confirm(message)){setPhase('recorded');return}
      const r=await apiWav<Result>('/conversations/'+cid+'/stt-transcribe',recording.blob,p.approval_token,c.signal)
      if(c.signal.aborted||gen!==generation.current)return
      if(!r.text||r.replayed)throw Error('没有可用转写结果；原请求不会自动重复执行')
      setText(r.text);setSimulated(r.simulated);clearAudio();setPhase('result')
    }catch(e){if(!c.signal.aborted&&gen===generation.current&&mounted.current){setError(errorText(e));setPhase('recorded')}}
    finally{if(request.current===c)request.current=null;locked.current=false}
  }
  return <div className="modal-backdrop"><section className="modal voice-modal" role="dialog" aria-modal="true" aria-label="语音输入">
    <h2>语音输入</h2><p className="muted">短时录音最多60秒。仅在确认转写时发送录音；未发送文字及录音不写入历史。转写后编辑并插入草稿，不自动发送。</p>
    <label>识别服务<select aria-label="识别服务" value={selected} onChange={e=>setSelected(e.target.value)} disabled={phase==='recording'||phase==='permission'||phase==='working'||phase==='result'}>
      <option value="">请选择已启用的 STT 服务</option>{profiles.map(p=><option key={p.id} value={p.id}>{p.label}（Mock）</option>)}{cfg?.enabled&&cfg.has_key&&<option value="openai-stt">OpenAI · {cfg.model}</option>}
    </select></label>
    {!selected&&<p className="muted">请先在系统设置启用 STT 模拟配置或真实 STT。</p>}
    {phase==='idle'&&<button className="primary" disabled={!selected} onClick={()=>void start()}>开始录音</button>}
    {phase==='permission'&&<><p role="status">等待麦克风授权…</p><button onClick={()=>stop(false)}>取消录音</button></>}
    {phase==='recording'&&<><p role="status">正在录音 · {seconds} / 60 秒</p><div className="modal-actions"><button className="primary" onClick={()=>stop(true)}>停止录音</button><button onClick={()=>stop(false)}>取消录音</button></div></>}
    {(phase==='recorded'||phase==='working')&&recording&&<><p>本地录音 · {(recording.ms/1000).toFixed(2)} 秒</p><audio controls src={recording.url} preload="metadata"/><div className="modal-actions"><button className="primary" disabled={phase==='working'||!selected} onClick={()=>void transcribe()}>转文字</button><button disabled={phase==='working'} onClick={()=>stop(false)}>删除录音</button></div>{phase==='working'&&<p role="status">识别处理中…关闭后不会插入结果，已外发请求可能计费。</p>}</>}
    {phase==='result'&&<><p role="status">{simulated?'Mock 模拟结果（非实际识别）':'识别结果，请核对并编辑'}</p><textarea aria-label="转写文字" maxLength={8000} value={text} onChange={e=>setText(e.target.value)}/><button className="primary" disabled={!text.trim()} onClick={()=>{if(onInsert(text))close();else setError('插入后超过输入长度限制，请缩短文字')}}>插入草稿</button></>}
    {error&&<p className="chat-error" role="alert">{error}</p>}
    <div className="modal-actions"><button onClick={close}>{phase==='working'?'关闭（已发请求可能计费）':'关闭语音输入'}</button></div>
  </section></div>
}
