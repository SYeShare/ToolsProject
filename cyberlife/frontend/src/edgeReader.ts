import {useEffect,useState} from 'react'
import {api} from './api/client'

const origin=location.origin
const send=(fields:object)=>window.postMessage({type:'cyber-edge-request',...fields},origin)
const valid=(ev:MessageEvent)=>ev.origin===origin&&ev.source===window&&ev.data?.type==='cyber-edge-result'
export function useEdgeReader(){
  const [ready,setReady]=useState(false)
  useEffect(()=>{
    function receive(ev:MessageEvent){
      if(valid(ev)&&typeof ev.data.ready==='boolean')setReady(ev.data.ready)
    }
    window.addEventListener('message',receive)
    send({})
    return ()=>window.removeEventListener('message',receive)
  },[])
  return ready
}

type Answer={text?:string;truncated?:boolean;error?:string}
function extract(url:string,signal:AbortSignal){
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
    send({id,url})
  })
}

export async function handleEdge(run:string,signal:AbortSignal){
  const path='/runs/'+run+'/edge-read'
  try{
    const job=await api<{url:string;ticket:string}>(path,{method:'POST',body:{action:'claim'},signal})
    if(signal.aborted)return
    const {text,truncated,error}=await extract(job.url,signal)
    if(!signal.aborted)await api(path,{method:'POST',body:{action:'result',...job,text,truncated,error},signal})
  }catch{ /* A cancelled or expired handoff cannot be replayed. */ }
}
