import {useEffect,useRef,useState} from 'react'
import {api,uploadFileAsset,downloadFileAsset,errorText} from '../api/client'
type Asset={id:string;name:string;bytes:number;sha256:string;created_at:string}
type Page={items:Asset[];physical_bytes:number;physical_count:number;limit_bytes:number;max_file_bytes:number;unindexed_bytes:number}
const mib=(n:number)=>(n/1048576).toFixed(2)+' MiB'
export function FileAssets(){
 const [page,setPage]=useState<Page|null>(null),[file,setFile]=useState<File|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('')
 const active=useRef<AbortController|null>(null),alive=useRef(true)
 async function load(signal:AbortSignal){const p=await api<Page>('/media/files',{signal});if(!signal.aborted&&alive.current)setPage(p)}
 useEffect(()=>{alive.current=true;const c=new AbortController();void load(c.signal).catch(e=>{if(!c.signal.aborted)setError(errorText(e))});return()=>{alive.current=false;c.abort();active.current?.abort()}},[])
 async function action(fn:(signal:AbortSignal)=>Promise<void>){if(active.current)return;const c=new AbortController();active.current=c;setBusy(true);setError('');setNotice('');try{await fn(c.signal)}catch(e){if(alive.current&&!c.signal.aborted)setError(errorText(e))}finally{active.current=null;if(alive.current)setBusy(false)}}
 function add(){if(!file||!window.confirm('将文件原样保存到本机资产目录？不解析、不执行、不发送给模型。'))return;const f=file;void action(async signal=>{await uploadFileAsset('/media/files?name='+encodeURIComponent(f.name),f,signal);if(signal.aborted)return;setFile(null);await load(signal);setNotice('文件已导入')})}
 function download(a:Asset){void action(async signal=>{const b=await downloadFileAsset('/media/files/'+a.id,signal);if(signal.aborted||!alive.current)return;const url=URL.createObjectURL(b);try{const link=document.createElement('a');link.href=url;link.download=a.name;link.click()}finally{window.setTimeout(()=>URL.revokeObjectURL(url),1000)}setNotice('已请求下载文件')})}
 return <section className="detail-card file-assets"><h2>通用文件资产</h2><p className="muted">本地原样存储及下载，不解析、不执行、不作为聊天附件。独立于图片/音频库。当前基础版不删除磁盘文件；含文件资产的备份为ZIP。</p>
 {page&&<p>文件占用 {mib(page.physical_bytes)} / {mib(page.limit_bytes)} · {page.items.length} 个已登记 · 未索引占用 {mib(page.unindexed_bytes)}</p>}
 <label>选择本地文件（1字节至32MiB）<input type="file" aria-label="导入通用文件" disabled={busy} onChange={e=>{const f=e.target.files?.[0];setFile(f&&f.size>0&&f.size<=32*1048576?f:null);setError(f&&(f.size===0||f.size>32*1048576)?'文件大小不符合限制':'');e.target.value=''}}/></label>
 {file&&<p>{file.name} · {mib(file.size)}</p>}<div className="modal-actions"><button disabled={busy||!file} onClick={add}>导入通用文件</button><button disabled={busy} onClick={()=>void action(load)}>刷新文件资产</button></div>
 {page&&<details open><summary>文件资产（{page.items.length} 个）</summary>{page.items.map(a=><div className="speech-clip" key={a.id}><strong>{a.name}</strong><p className="muted">{mib(a.bytes)} · {new Date(a.created_at).toLocaleString()} · SHA-256 {a.sha256.slice(0,12)}…</p><button disabled={busy} onClick={()=>download(a)}>下载通用文件</button></div>)}</details>}
 {notice&&<p role="status">{notice}</p>}{error&&<p role="alert" className="chat-error">{error}</p>}</section>
}
