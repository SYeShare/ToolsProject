import type {Page,StreamEvent} from '../types'
const BASE='/api/v1'
declare const __CYBERLIFE_BUILD__:{version:string;stage:string;built_at:string;kind:string}
const UI_CONTRACT=__CYBERLIFE_BUILD__.version+'/1'
export class ApiError extends Error {
  constructor(public code:string,message:string,public status:number){super(message)}
}
export const errorText=(e:unknown)=>e instanceof TypeError && /fetch|network|load failed/i.test(e.message) ? '无法连接本地服务，请确认 Start-CyberLife.bat 已启动。' : e instanceof Error ? e.message : '未知错误'
let token:string|null=null
async function checked(res:Response){
  if(res.ok)return res
  const body=await res.json().catch(()=>null)
  throw new ApiError(body?.error?.code ?? 'HTTP_ERROR',body?.error?.message ?? ('请求失败 '+res.status),res.status)
}
export async function connect(signal?:AbortSignal){
  token=null
  const health=await checked(await fetch(BASE+'/health',{signal,cache:'no-store'})).then(r=>r.json())
  if(health.version!==__CYBERLIFE_BUILD__.version||health.ui_contract!==UI_CONTRACT||!health.private_context){
    token=null
    throw new Error('前后端版本不一致：网页 v'+__CYBERLIFE_BUILD__.version+'，服务 v'+(health.version??'未知')+'。请更新完整程序包、重新启动后刷新网页（Ctrl+F5）。')
  }
  const session=await checked(await fetch(BASE+'/session',{signal,cache:'no-store'})).then(r=>r.json())
  if(typeof session.token!=='string'||!session.token||health.provider!=='mock')throw new Error('后端版本或模式不兼容')
  token=session.token
  return health
}
export async function api<T>(path:string,opts:{method?:string;body?:unknown;signal?:AbortSignal}={}):Promise<T>{
  if(!token)throw new Error('请先连接本地服务')
  const response=await checked(await fetch(BASE+path,{
    method:opts.method??'GET',signal:opts.signal,cache:'no-store',
    headers:{'X-Session-Token':token,'X-CyberLife-UI':UI_CONTRACT,...(opts.body!==undefined?{'Content-Type':'application/json'}:{})},
    body:opts.body===undefined?undefined:JSON.stringify(opts.body)
  }))
  return response.json() as Promise<T>
}
export async function apiBlob(path:string,signal?:AbortSignal):Promise<Blob>{
  if(!token)throw new Error('请先连接本地服务')
  const res=await checked(await fetch(BASE+path,{signal,cache:'no-store',headers:{'X-Session-Token':token}}))
  if(res.headers.get('content-type')?.split(';')[0]!=='audio/wav')throw new Error('音频格式无效')
  return res.blob()
}
export async function apiImage(path:string,signal?:AbortSignal):Promise<Blob>{
  if(!token)throw new Error('请先连接本地服务')
  const res=await checked(await fetch(BASE+path,{signal,cache:'no-store',headers:{'X-Session-Token':token}}))
  if(res.headers.get('content-type')?.split(';')[0]!=='image/png')throw new Error('图片格式无效')
  return res.blob()
}
export async function uploadAvatar<T>(path:string,body:Blob,signal?:AbortSignal):Promise<T>{
  if(!token)throw new Error('请先连接本地服务')
  return checked(await fetch(BASE+path,{method:'POST',body,signal,cache:'no-store',headers:{'X-Session-Token':token,'X-CyberLife-UI':UI_CONTRACT,'Content-Type':'image/png'}})).then(r=>r.json()) as Promise<T>
}
export async function apiWav<T>(path:string,body:Blob,approval:string,signal?:AbortSignal):Promise<T>{
  if(!token)throw new Error('请先连接本地服务')
  const response=await checked(await fetch(BASE+path,{method:'POST',body,signal,cache:'no-store',headers:{'Content-Type':'audio/wav','X-Session-Token':token,'X-CyberLife-UI':UI_CONTRACT,'X-Media-Approval':approval}}))
  return response.json() as Promise<T>
}
export async function allPages<T>(path:string,signal?:AbortSignal){
  const result:T[]=[]
  let cursor:string|null=null
  do {
    const page:Page<T>=await api<Page<T>>(path+'?limit=100'+(cursor?'&cursor='+encodeURIComponent(cursor):''),{signal})
    result.push(...page.items)
    if(page.next_cursor===cursor&&cursor!==null)throw new Error('分页游标重复')
    cursor=page.next_cursor
  }while(cursor)
  return result
}
export async function streamRun(id:string,signal:AbortSignal,onEvent:(event:StreamEvent)=>void){
  if(!token)throw new Error('请先连接本地服务')
  const res=await checked(await fetch(BASE+'/runs/'+encodeURIComponent(id)+'/events',{
    signal,cache:'no-store',headers:{'X-Session-Token':token,'Last-Event-ID':'0',Accept:'text/event-stream'}
  }))
  if(!res.body||!res.headers.get('content-type')?.includes('text/event-stream'))throw new Error('无有效事件流')
  const reader=res.body.getReader()
  const decoder=new TextDecoder()
  let buffer='',last=0
  function consume(block:string){
    let name='',data=''
    for(const line of block.split(/\r?\n/)){
      if(line.startsWith('event:'))name=line.slice(6).trim()
      if(line.startsWith('data:'))data+=(data?'\n':'')+line.slice(5).trimStart()
    }
    if(!data)return
    const event={...JSON.parse(data),name} as StreamEvent
    if(event.run_id!==id)throw new Error('事件运行标识不匹配')
    if(name==='resync')throw new Error('需要重新同步运行')
    if(!Number.isInteger(event.seq)||event.seq<=0)throw new Error('事件序号无效')
    if(event.seq<=last)return
    if(event.seq!==last+1)throw new Error('事件序号缺失，请重连')
    last=event.seq
    onEvent(event)
  }
  try{
    while(true){
      const {value,done}=await reader.read()
      buffer+=decoder.decode(value,{stream:!done})
      let match:RegExpExecArray|null
      while((match=/\r?\n\r?\n/.exec(buffer))){
        consume(buffer.slice(0,match.index));buffer=buffer.slice(match.index+match[0].length)
      }
      if(done){if(buffer.trim())throw new Error('事件流不完整');break}
      if(buffer.length>1_000_000)throw new Error('事件过大')
    }
  }finally{await reader.cancel().catch(()=>{});reader.releaseLock()}
}

export async function uploadFileAsset<T>(path:string,body:Blob,signal?:AbortSignal):Promise<T>{
  if(!token)throw new Error('请先连接本地服务')
  return checked(await fetch(BASE+path,{method:'POST',body,signal,cache:'no-store',headers:{'X-Session-Token':token,'X-CyberLife-UI':UI_CONTRACT,'Content-Type':'application/octet-stream'}})).then(r=>r.json()) as Promise<T>
}
export async function downloadFileAsset(path:string,signal?:AbortSignal):Promise<Blob>{
  if(!token)throw new Error('请先连接本地服务')
  const res=await checked(await fetch(BASE+path,{signal,cache:'no-store',headers:{'X-Session-Token':token}}))
  if(res.headers.get('content-type')?.split(';')[0]!=='application/octet-stream')throw new Error('文件响应类型无效')
  return res.blob()
}
