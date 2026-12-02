import {IMAGE_ACCEPT,normalizeImage} from './imageImport'
import {useEffect,useRef,useState} from 'react'
import {api,apiImage,uploadAvatar,errorText} from '../api/client'
import type {ImagePage} from './ImageResources'
type Info={character_id:string;revision:number;asset:{id:string;width:number;height:number;thumb_side:number;bytes:number;sha256:string}|null}
export function RoleAvatar({rid,onChange,onClose}:{rid:string;onChange:(revision:number,assetId:string|null)=>void;onClose:()=>void}){
 const [library,setLibrary]=useState<ImagePage|null>(null),[assetId,setAssetId]=useState('')
 const [info,setInfo]=useState<Info|null>(null),[file,setFile]=useState<File|null>(null),[w,setW]=useState(0),[h,setH]=useState(0)
 const [x,setX]=useState(0),[y,setY]=useState(0),[size,setSize]=useState(0),[src,setSrc]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('')
 const image=useRef<HTMLImageElement|null>(null),canvas=useRef<HTMLCanvasElement>(null),url=useRef(''),alive=useRef(true),lock=useRef(false),request=useRef<AbortController|null>(null)
 function release(){if(url.current)URL.revokeObjectURL(url.current);url.current='';image.current=null}
 function display(blob:Blob){release();url.current=URL.createObjectURL(blob);setSrc(url.current)}
 async function load(signal?:AbortSignal){const v=await api<Info>('/characters/'+rid+'/avatar',{signal});if(signal?.aborted||!alive.current)return;setInfo(v);setFile(null);setAssetId('');setW(0);setH(0);if(v.asset){const blob=await apiImage('/characters/'+rid+'/avatar/thumbnail',signal);if(!signal?.aborted&&alive.current)display(blob)}else{release();setSrc('')}}
 useEffect(()=>{alive.current=true;const c=new AbortController();void Promise.all([load(c.signal),api<ImagePage>('/media/images?library_only=true',{signal:c.signal}).then(p=>{if(!c.signal.aborted)setLibrary(p)})]).catch(e=>{if(!c.signal.aborted)setError(errorText(e))});return()=>{alive.current=false;c.abort();request.current?.abort();release()}},[rid])
 async function act(fn:(signal:AbortSignal)=>Promise<void>){if(lock.current)return;lock.current=true;setBusy(true);setError('');setNotice('');const c=new AbortController();request.current=c;try{await fn(c.signal)}catch(e){if(alive.current&&!c.signal.aborted)setError(errorText(e))}finally{lock.current=false;if(request.current===c)request.current=null;if(alive.current)setBusy(false)}}
 function choose(input:File|undefined){if(!input)return;void act(async signal=>{
   setFile(null);setAssetId('');release();setSrc('');setW(0);setH(0)
   const f=await normalizeImage(input,signal)
   if(f.size<33)throw Error('PNG头无效')
   const a=new Uint8Array(await f.slice(0,33).arrayBuffer()),v=new DataView(a.buffer)
   if(![137,80,78,71,13,10,26,10].every((n,i)=>a[i]===n)||v.getUint32(8)!==13||String.fromCharCode(...a.slice(12,16))!=='IHDR')throw Error('PNG头无效')
   const width=v.getUint32(16),height=v.getUint32(20)
   if(!width||!height||width>1024||height>1024||a[24]!==8||![2,6].includes(a[25])||a[26]||a[27]||a[28])throw Error('仅支持最长边1024、8位RGB/RGBA非交错PNG')
   if(signal.aborted)return
   display(f);setFile(f);setW(width);setH(height);const s=Math.min(width,height);setSize(s);setX(Math.floor((width-s)/2));setY(Math.floor((height-s)/2))
 })}
 const valid=!!file&&Number.isInteger(x)&&Number.isInteger(y)&&Number.isInteger(size)&&size>=1&&x>=0&&y>=0&&x+size<=w&&y+size<=h
 function draw(){if(!valid||!image.current?.complete||!image.current.naturalWidth||!canvas.current)return;const ctx=canvas.current.getContext('2d');if(!ctx)return;ctx.clearRect(0,0,128,128);ctx.drawImage(image.current,x,y,size,size,0,0,128,128)}
 useEffect(()=>{draw()},[x,y,size,src,valid])
 function save(){if(!file||!info||!valid||!window.confirm('保存裁剪头像？仅本地显示，不发送给模型。旧头像若仍被历史消息引用会保留，否则释放角色专属资源。'))return;void act(async signal=>{
   const v=await uploadAvatar<Info>('/characters/'+rid+'/avatar?expected_revision='+info.revision+'&x='+x+'&y='+y+'&size='+size,file,signal)
   if(signal.aborted)return;onChange(v.revision,v.asset?.id??null);await load(signal);setNotice('头像已保存')
 })}
 function remove(){if(!info?.asset||!window.confirm('恢复默认头像？历史引用和图片库资源保留，未引用角色专属图可释放。'))return;void act(async signal=>{
   const v=await api<Info>('/characters/'+rid+'/avatar',{method:'DELETE',body:{expected_revision:info.revision},signal})
   if(signal.aborted)return;onChange(v.revision,null);await load(signal);setNotice('已恢复默认头像')
 })}
 function select(){if(!assetId||!info||!window.confirm('使用图片库资源的方形缩略图作为当前角色头像？仅本地显示。'))return;void act(async signal=>{
   const v=await api<Info>('/characters/'+rid+'/avatar-select',{method:'POST',body:{asset_id:assetId,expected_revision:info.revision},signal})
   if(signal.aborted)return;onChange(v.revision,v.asset?.id??null);await load(signal);setNotice('已使用图片库头像')
 })}
 return <div className="modal-backdrop"><section className="modal role-avatar-modal" role="dialog" aria-modal="true" aria-label="角色头像设置"><h2>角色头像</h2><p className="muted">本地 PNG / JPEG / 静态 WebP（最长边1024、5MiB），JPEG/WebP在浏览器内转换为PNG，服务端严格校验并移除元数据。新提交角色消息保留当时头像快照；旧无快照消息仍显示文字头像，不发送到模型。</p>
 {src&&<div className="avatar-preview"><img ref={image} src={src} alt={file?'待裁剪图片':'当前头像'} onLoad={draw} onError={()=>setError('图片无法显示')}/>{file&&<canvas ref={canvas} width={128} height={128} aria-label="方形头像预览"/>}</div>}
 {library&&<><label>从图片库选择<select aria-label="选择已有图片头像" value={assetId} disabled={busy} onChange={e=>{setAssetId(e.target.value);setFile(null);setW(0);setH(0)}}><option value="">请选择图片</option>{library.items.map(a=><option key={a.id} value={a.id}>{a.generated?(a.generation_provider==='comfyui'?'ComfyUI生成图 · ':a.generation_provider==='openai_compatible'?'AI生成图 · ':'Mock生成图 · '):''}{a.width}×{a.height} · {a.id.slice(0,8)}</option>)}</select></label>{library.next_offset!==null&&<button disabled={busy} onClick={()=>void act(async signal=>{const p=await api<ImagePage>('/media/images?library_only=true&offset='+library.next_offset,{signal});setLibrary({...p,items:[...library.items,...p.items.filter(a=>!library.items.some(b=>b.id===a.id))]})})}>加载更多头像图片</button>}<div className="modal-actions"><button disabled={busy||!assetId||!info} onClick={select}>使用图片库头像</button><button disabled={busy||!assetId} onClick={()=>void act(async signal=>{const b=await apiImage('/media/images/'+assetId+'/thumbnail',signal);if(!signal.aborted)display(b)})}>预览已有图片</button></div></>}
 <label>选择图片<input aria-label="选择头像PNG" type="file" accept={IMAGE_ACCEPT} disabled={busy||!info} onChange={e=>{choose(e.target.files?.[0]);e.target.value=''}}/></label>
 {file&&<div className="media-fields"><label>裁剪 X<input aria-label="头像裁剪X" type="number" min={0} max={w-1} value={x} onChange={e=>setX(Number(e.target.value))} disabled={busy}/></label><label>裁剪 Y<input aria-label="头像裁剪Y" type="number" min={0} max={h-1} value={y} onChange={e=>setY(Number(e.target.value))} disabled={busy}/></label><label>方形边长<input aria-label="头像裁剪边长" type="number" min={1} max={Math.min(w,h)} value={size} onChange={e=>setSize(Number(e.target.value))} disabled={busy}/></label></div>}
 <div className="modal-actions"><button className="primary" disabled={busy||!valid||!info} onClick={save}>保存头像</button><button disabled={busy||!info?.asset} onClick={remove}>恢复默认头像</button><button disabled={busy} onClick={onClose}>关闭头像设置</button></div>
 {notice&&<p role="status">{notice}</p>}{error&&<p role="alert" className="chat-error">{error}</p>}
 </section></div>
}
