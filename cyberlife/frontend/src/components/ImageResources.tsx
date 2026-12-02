import {IMAGE_ACCEPT,normalizeImage} from './imageImport'
import {useEffect,useRef,useState} from 'react'
import {api,apiImage,uploadAvatar,errorText} from '../api/client'
export type ImageAsset={id:string;scope:'library'|'role';scope_id:string|null;width:number;height:number;thumb_side:number;bytes:number;sha256:string;created_at:string;roles:number;messages:number;generated?:number;generation_provider?:string|null}
export type ImagePage={items:ImageAsset[];next_offset:number|null;bytes:number;limit_bytes:number}
export function ImageResources(){
 const [page,setPage]=useState<ImagePage|null>(null),[file,setFile]=useState<File|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState(''),[src,setSrc]=useState(''),[selected,setSelected]=useState('')
 const lock=useRef(false),alive=useRef(true),url=useRef(''),request=useRef<AbortController|null>(null)
 function release(){if(url.current)URL.revokeObjectURL(url.current);url.current=''}
 function clear(){release();setSrc('');setSelected('')}
 async function load(signal?:AbortSignal){const result=await api<ImagePage>('/media/images',{signal});if(!signal?.aborted&&alive.current)setPage(result)}
 useEffect(()=>{alive.current=true;const c=new AbortController();void load(c.signal).catch(e=>{if(!c.signal.aborted)setError(errorText(e))});return()=>{alive.current=false;c.abort();request.current?.abort();release()}},[])
 async function action(fn:(signal:AbortSignal)=>Promise<void>){if(lock.current)return;lock.current=true;setBusy(true);setError('');setNotice('');const c=new AbortController();request.current=c;try{await fn(c.signal)}catch(e){if(!c.signal.aborted&&alive.current)setError(errorText(e))}finally{lock.current=false;if(request.current===c)request.current=null;if(alive.current)setBusy(false)}}
 function add(){if(!file||!window.confirm('导入本地图片？仅保存规范化PNG，不上传给任何模型或外部服务。'))return;void action(async signal=>{
  const normalized=await normalizeImage(file,signal);await uploadAvatar<ImageAsset>('/media/images',normalized,signal);if(signal.aborted)return;setFile(null);await load(signal);setNotice('图片已导入')
 })}
 function show(a:ImageAsset,kind:'original'|'thumbnail'){void action(async signal=>{clear();const blob=await apiImage('/media/images/'+a.id+'/'+kind,signal);if(signal.aborted||!alive.current)return;url.current=URL.createObjectURL(blob);setSrc(url.current);setSelected(a.id)})}
 function remove(a:ImageAsset){if(a.roles||a.messages||!window.confirm('删除此未引用图片？旧备份可能仍保留。'))return;void action(async signal=>{await api('/media/images/'+a.id,{method:'DELETE',body:{confirm:true},signal});if(selected===a.id)clear();await load(signal);setNotice('图片已删除')})}
 const mib=(n:number)=>(n/1048576).toFixed(2)+' MiB'
 return <section className="detail-card image-resources"><h2>图片资源库</h2><p className="muted">本地PNG及头像资源，与数据库一致备份；已被角色或历史消息引用的资源禁止删除。图片库仅本地保存；选作聊天附件后需另行确认才可外发。本地Mock生成图可手动保存到此处；真实生成图须明确保存后入库。</p>
 {page&&<p>图片逻辑容量 {mib(page.bytes)} / {mib(page.limit_bytes)}</p>}
 <label>导入 PNG / JPEG / 静态 WebP（最长边1024，≤5MiB）<input aria-label="导入图片PNG" type="file" accept={IMAGE_ACCEPT} disabled={busy} onChange={e=>{const f=e.target.files?.[0];setFile(f&&['image/png','image/jpeg','image/webp'].includes(f.type)&&f.size<=5*1048576?f:null);setError(f&&(!['image/png','image/jpeg','image/webp'].includes(f.type)||f.size>5*1048576)?'请选择PNG、JPEG或静态WebP，最大5MiB':'');e.target.value=''}}/></label>
 {file&&<p>{file.name} · {mib(file.size)}</p>}
 <div className="modal-actions"><button className="primary" disabled={busy||!file} onClick={add}>导入图片</button><button disabled={busy} onClick={()=>void action(load)}>刷新图片资源</button></div>
 {page&&<details open><summary>已保存图片（当前 {page.items.length} 条）</summary>{page.items.map(a=><div className="speech-clip" key={a.id}><strong>{a.scope==='library'?(a.generated?(a.generation_provider==='comfyui'?'ComfyUI生成图':a.generation_provider==='openai_compatible'?'AI生成图':'Mock生成图'):'图片库'):'角色专属头像'} · {a.width} × {a.height}</strong><p className="muted">{mib(a.bytes)} · 角色引用 {a.roles} · 历史引用 {a.messages} · {new Date(a.created_at).toLocaleString()}</p><div className="modal-actions"><button disabled={busy} onClick={()=>show(a,'original')}>查看原图</button><button disabled={busy} onClick={()=>show(a,'thumbnail')}>查看缩略图</button><button disabled={busy||!!(a.roles||a.messages)} onClick={()=>remove(a)}>删除图片</button></div></div>)}
 {page.next_offset!==null&&<button disabled={busy} onClick={()=>void action(async signal=>{const next=await api<ImagePage>('/media/images?offset='+page.next_offset,{signal});setPage({...next,items:[...page.items,...next.items.filter(a=>!page.items.some(b=>b.id===a.id))]})})}>加载更多图片</button>}</details>}
 {src&&<div className="avatar-preview"><img src={src} alt="图片资源预览"/><button onClick={clear}>关闭图片预览</button></div>}
 {notice&&<p role="status">{notice}</p>}{error&&<p role="alert" className="chat-error">{error}</p>}
 </section>
}
