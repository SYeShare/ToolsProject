import {useLayoutEffect,useState} from 'react'
import {active,type Message,type Run} from '../types'

export const speeds={natural:'自然连发',quick:'快速连发',single:'单个气泡'} as const
type Speed=keyof typeof speeds

// Only short, plain paragraphs qualify. Preserve Markdown and long explanations.
export function parts(text:string){
  if(text.length>210||!text.includes('\n')||/[|\x60*~_]|https?:|^\s*(?:[#>+-]|[\d一二三四五六七八九十]+[.、)）]|[•●])|[:：]\s*$/im.test(text))return [text]
  const lines=text.trim().split(/\r?\n[ \t]*(?:\r?\n[ \t]*)+/)
  return lines.length>=2&&lines.length<=3&&lines.every(x=>x.length<=88&&!x.includes('\n'))?lines:[text]
}

export function useReplyPace(cid:string,run:Run|null,last:Message|undefined,partial:string){
  const key='cyberlife.pace.'+cid
  const [preference,setPreference]=useState<{key:string;speed:Speed}>()
  const [progress,setProgress]=useState({turn:'',shown:1})
  useLayoutEffect(()=>{
    let saved:string|null=null
    try{saved=localStorage.getItem(key)}catch{}
    setPreference({key,speed:saved==='quick'||saved==='single'?saved:'natural'})
  },[key])
  const speed=preference?.key===key?preference.speed:'natural'
  function choose(value:Speed){
    setPreference({key,speed:value})
    try{localStorage.setItem(key,value)}catch{}
  }
  const turn=run?cid+':'+run.id+':'+(run.current_turn||1):''
  const live=active(run)
  const latest=last?.sender_kind==='character'&&last.run_id===run?.id&&last.turn_index===(run?.current_turn||1)?last:undefined
  const enabled=speed!=='single'
  const timed=enabled&&!window.matchMedia('(prefers-reduced-motion: reduce)').matches
  const chunks=timed?parts(partial||latest?.content||''):['']
  // Keep the same clock across streaming and commit. Never replay history.
  useLayoutEffect(()=>{
    if(!timed||!run||(!live&&run.status!=='completed')){
      if(progress.turn)setProgress({turn:'',shown:1})
    }else if(live&&progress.turn!==turn&&!latest){
      setProgress({turn,shown:1})
    }
  },[turn,live,run?.status,timed,progress.turn,latest?.id])
  const shown=timed&&turn===progress.turn?progress.shown:3
  const delay=speed==='quick'?160:Math.min(680,280+(chunks[shown-1]?.length??0)*12)
  const waiting=chunks.length>shown
  useLayoutEffect(()=>{
    if(!waiting)return
    const timer=window.setTimeout(()=>setProgress(prev=>prev.turn===turn?{turn,shown:prev.shown+1}:prev),delay)
    return ()=>window.clearTimeout(timer)
  },[waiting,shown,turn,delay])
  return {speed,choose,enabled,shown,latestId:latest?.id,waiting}
}
