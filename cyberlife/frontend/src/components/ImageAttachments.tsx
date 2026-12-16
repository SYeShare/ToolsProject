import {IMAGE_ACCEPT,normalizeImage} from './imageImport'
import {useEffect,useRef,useState} from 'react'
import {api,apiImage,uploadAvatar,errorText} from '../api/client'
import type {ImagePage} from './ImageResources'
export type Attachment={asset_id:string;width:number;height:number;sha256:string}
export function AttachmentThumb({asset}:{asset:Attachment}){
 const [src,setSrc]=useState(''),[failed,setFailed]=useState(false)
 useEffect(()=>{const c=new AbortController();let u='';setSrc('');setFailed(false);void apiImage('/media/images/'+asset.asset_id+'/original',c.signal).then(b=>{if(c.signal.aborted)return;u=URL.createObjectURL(b);setSrc(u)}).catch(()=>{if(!c.signal.aborted)setFailed(true)});return()=>{c.abort();if(u)URL.revokeObjectURL(u)}},[asset.asset_id])
 return <span className="attachment-thumb">{src&&!failed?<img src={src} alt={'图片 '+asset.width+'×'+asset.height} onError={()=>setFailed(true)}/>:<span>{failed?'图片不可用':'加载图片…'}</span>}<small>{asset.width}×{asset.height}</small></span>
}
export function AttachmentPicker({open,setOpen,selected,onChange,disabled,onBusy}:{open:boolean;setOpen:(v:boolean)=>void;selected:Attachment[];onChange:(v:Attachment[])=>void;disabled:boolean;onBusy:(v:boolean)=>void}){
 const [dragging,setDragging]=useState(false),[page,setPage]=useState<ImagePage|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState('')
 const lock=useRef(false),alive=useRef(true),request=useRef<AbortController|null>(null),host=useRef<HTMLDivElement>(null)
 useEffect(()=>{alive.current=true;return()=>{alive.current=false;request.current?.abort();onBusy(false)}},[])
 async function action(fn:(signal:AbortSignal)=>Promise<void>){if(lock.current||disabled)return;lock.current=true;setBusy(true);onBusy(true);setError('');const c=new AbortController();request.current=c;try{await fn(c.signal)}catch(e){if(!c.signal.aborted&&alive.current)setError(errorText(e))}finally{lock.current=false;if(alive.current){setBusy(false);onBusy(false)}}}
 useEffect(()=>{
  if(!open)return
  host.current?.querySelector<HTMLInputElement>('input[type=file]')?.focus()
  void action(async signal=>{const p=await api<ImagePage>('/media/images?library_only=true',{signal});if(!signal.aborted)setPage(p)})},[open])
 function importFile(file?:File){if(!file||lock.current||selected.length>=4||disabled||!window.confirm('导入本地图片库并选择为附件？此操作仅保存本地图片；发送另行确认。'))return;void action(async signal=>{
   const normalized=await normalizeImage(file,signal)
   const a=await uploadAvatar<ImagePage['items'][number]>('/media/images',normalized,signal)
   if(!signal.aborted){onChange([...selected,{asset_id:a.id,width:a.width,height:a.height,sha256:a.sha256}]);setOpen(false)}
 })}
 useEffect(()=>{
  const chat=host.current?.closest('.chat')
  if(!chat)return
  function paste(e:Event){
   const event=e as ClipboardEvent,target=event.target
   if(!(target instanceof HTMLTextAreaElement)||target.getAttribute('aria-label')!=='输入消息'||disabled||lock.current)return
   const files=Array.from(event.clipboardData?.files??[]).filter(f=>f.type.startsWith('image/'))
   if(!files.length)return
   event.preventDefault()
   if(files.length!==1){setError('请每次粘贴一张图片');return}
   if(selected.length>=4){setError('最多选择4张图片');return}
   importFile(files[0])
  }
  chat.addEventListener('paste',paste)
  return()=>chat.removeEventListener('paste',paste)
 },[selected,disabled])
 useEffect(()=>{
  const area=host.current?.closest<HTMLElement>('.composer-stack')
  if(!area)return
  function over(e:DragEvent){
   if(!e.dataTransfer?.types.includes('Files'))return
   e.preventDefault()
   e.dataTransfer.dropEffect=disabled||lock.current?'none':'copy'
   setDragging(!disabled&&!lock.current)
  }
  function leave(e:DragEvent){
   if(!(e.relatedTarget instanceof Node)||!area?.contains(e.relatedTarget))setDragging(false)
  }
  function drop(e:DragEvent){
   setDragging(false)
   if(!e.dataTransfer?.types.includes('Files'))return
   e.preventDefault()
   if(disabled||lock.current)return
   const files=Array.from(e.dataTransfer.files)
   if(files.length!==1){setError('请每次拖入一张图片');return}
   if(selected.length>=4){setError('最多选择4张图片');return}
   importFile(files[0])
  }
  area.addEventListener('dragover',over)
  area.addEventListener('dragleave',leave)
  area.addEventListener('drop',drop)
  return()=>{
   area.removeEventListener('dragover',over)
   area.removeEventListener('dragleave',leave)
   area.removeEventListener('drop',drop)
  }
 },[selected,disabled])
 return <div ref={host} className="attachment-picker">
 {dragging&&<div className="drop-hint">松开添加图片</div>}
 {selected.length>0&&<div className="attachment-list">{selected.map(a=><div key={a.asset_id}><AttachmentThumb asset={a}/><button disabled={disabled||busy} onClick={()=>onChange(selected.filter(b=>b.asset_id!==a.asset_id))}>移除附件</button></div>)}</div>}
 {busy&&<span role="status">正在处理图片…</span>}
 {open&&<div className="attachment-menu"><p>最多4张，PNG/JPEG/静态WebP；转换为本地PNG，移除附件不删除库图。</p><label>导入并选择图片<input type="file" accept={IMAGE_ACCEPT} aria-label="上传聊天图片" disabled={busy||disabled} onChange={e=>{importFile(e.target.files?.[0]);e.target.value=''}}/></label>
 {page?.items.map(a=><button key={a.id} disabled={disabled||busy||selected.length>=4||selected.some(b=>b.asset_id===a.id)} onClick={()=>{onChange([...selected,{asset_id:a.id,width:a.width,height:a.height,sha256:a.sha256}]);setOpen(false)}}>{a.generated?(a.generation_provider==='comfyui'?'ComfyUI生成图 · ':a.generation_provider==='openai_compatible'?'AI生成图 · ':'Mock生成图 · '):''}{a.width}×{a.height} · {a.id.slice(0,8)}</button>)}
 {page?.next_offset!=null&&<button disabled={disabled||busy} onClick={()=>void action(async signal=>{const p=await api<ImagePage>('/media/images?library_only=true&offset='+page.next_offset,{signal});if(!signal.aborted)setPage({...p,items:[...page.items,...p.items.filter(a=>!page.items.some(b=>b.id===a.id))]})})}>更多图片</button>}
 <button disabled={busy} onClick={()=>setOpen(false)}>关闭图片选择</button></div>}
 {error&&<p role="alert">{error}</p>}
 </div>
}
export function VisionCapability({modelId,provider,revision}:{modelId:string;provider:string;revision:number}){
 const [p,setP]=useState<{enabled:boolean;supported:boolean;revision:number;model_revision:number;protocol:string}|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false)
 useEffect(()=>{const c=new AbortController();setP(null);void api<NonNullable<typeof p>>('/models/'+modelId+'/vision-capability',{signal:c.signal}).then(setP).catch(e=>{if(!c.signal.aborted)setError(errorText(e))});return()=>c.abort()},[modelId,revision])
 async function toggle(){if(!p||busy||!p.supported)return;if(!p.enabled&&!window.confirm(provider==='mock'?'启用本地Mock图片附件？仅模拟接收图片，不识别图片内容，不向外部发送。':'启用当前公网 HTTPS 模型的 Chat Completions 图片输入？请先确认供应商明确支持此协议及视觉输入；每次发送仍需独立确认。图片费用未知，金额硬预算开启时禁止发送。'))return;setBusy(true);setError('');try{setP(await api<NonNullable<typeof p>>('/models/'+modelId+'/vision-capability',{method:'PATCH',body:{enabled:!p.enabled,expected_revision:p.revision,model_revision:p.model_revision,confirm:true}}))}catch(e){setError(errorText(e))}finally{setBusy(false)}}
 return <div className="vision-capability"><p>{provider==='mock'?'本地图片附件（模拟）：'+(p?.enabled?'已启用':'关闭'):(p?.supported?'真实视觉（声明支持，未验证）：'+(p.enabled?'已启用':'关闭'):'视觉仅支持公网HTTPS接口')}</p>{p?.supported&&<button disabled={busy} onClick={()=>void toggle()}>{provider==='mock'?(p.enabled?'关闭Mock视觉':'启用Mock视觉'):(p.enabled?'关闭真实视觉':'启用真实视觉')}</button>}{error&&<p role="alert">{error}</p>}</div>
}
