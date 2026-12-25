import {useEffect,useState} from 'react'
import {api} from './api/client'

const origin=location.origin
const send=(fields:object)=>window.postMessage({type:'cyber-edge-request',...fields},origin)
const valid=(ev:MessageEvent)=>ev.origin===origin&&ev.source===window&&ev.data?.type==='cyber-edge-result'
// Probe the actual document on send. Old extensions return an untagged heartbeat.
async function paired(){
  try{return (await api<{online:boolean}>('/edge/status',{signal:AbortSignal.timeout(1500)})).online}
  catch{return false}
}
export async function checkEdge():Promise<boolean>{
  if(await paired())return true
  return new Promise(resolve=>{
    const probe=crypto.randomUUID()
    function finish(ready:boolean){
      clearTimeout(timer)
      window.removeEventListener('message',receive)
      resolve(ready)
    }
    function receive(ev:MessageEvent){
      if(valid(ev)&&typeof ev.data.ready==='boolean'&&(!ev.data.probe||ev.data.probe===probe))finish(ev.data.ready)
    }
    const timer=setTimeout(()=>{
      finish(false)
      window.postMessage({type:'cyber-edge-result',ready:false,probe},origin)
    },1600)
    window.addEventListener('message',receive)
    send({probe})
  })
}
export function useEdgeReader(){
  const [ready,setReady]=useState(false)
  const [desktop,setDesktop]=useState(false)
  useEffect(()=>{
    const update=()=>{if(!document.hidden)void paired().then(setDesktop)}
    update()
    const timer=setInterval(update,10000)
    document.addEventListener('visibilitychange',update)
    return ()=>{clearInterval(timer);document.removeEventListener('visibilitychange',update)}
  },[])
  useEffect(()=>{
    function receive(ev:MessageEvent){
      if(valid(ev)&&typeof ev.data.ready==='boolean')setReady(ev.data.ready)
    }
    window.addEventListener('message',receive)
    send({})
    return ()=>window.removeEventListener('message',receive)
  },[])
  return ready||desktop
}

type Answer={text?:string;truncated?:boolean;error?:string}
function extract(url:string,signal:AbortSignal,extended=false){
  return new Promise<Answer>(resolve=>{
    const id=crypto.randomUUID()
    const finish=(data:Answer)=>{
      clearTimeout(timer)
      window.removeEventListener('message',receive)
      signal.removeEventListener('abort',stop)
      resolve(data)
    }
    const stop=()=>finish({error:'EDGE_OFF'})
    const receive=(ev:MessageEvent)=>{
      if(!valid(ev))return
      if(ev.data.ready===false)return stop()
      if(ev.data.id===id)finish(ev.data.result??{error:'EDGE_OFF'})
    }
    const timer=setTimeout(()=>finish({error:'EDGE_TIMEOUT'}),13500)
    window.addEventListener('message',receive)
    signal.addEventListener('abort',stop,{once:true})
    send({id,url,extended})
  })
}

export async function handleEdge(run:string,signal:AbortSignal){
  const path='/runs/'+run+'/edge-read'
  try{
    const {extended,...job}=await api<{url:string;ticket:string;extended?:boolean}>(path,{method:'POST',body:{action:'claim'},signal})
    if(signal.aborted)return
    const {text,truncated,error}=await extract(job.url,signal,extended)
    if(!signal.aborted)await api(path,{method:'POST',body:{action:'result',...job,text,truncated,error},signal})
  }catch{ /* A cancelled or expired handoff cannot be replayed. */ }
}
