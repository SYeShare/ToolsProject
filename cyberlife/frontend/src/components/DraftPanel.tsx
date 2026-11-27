import {useEffect,useRef,useState} from 'react'
import {api,errorText,ApiError} from '../api/client'
import {active,statusText} from '../types'
import type {Run} from '../types'

type Kind='memory'|'diary'
type DraftRun=Run&{draft:{kind:Kind;outcome:string|null;result_id:string|null;created_count?:number;results?:{source_id:string;source_seq:number;outcome:string;result_id:string|null}[]}}
type Preview={approval_token:string;kind:Kind;source_id?:string;source_ids?:string[];source_text:string;source_seq:number;truncated:boolean;instruction:string;base_url:string;model_name:string;max_output_tokens:number}
type Review={request_key:string;preview:Preview}
type Source={id:string;seq:number;excerpt:string;has_draft:boolean}
export function DraftPanel({cid,kind,eligible,disabled,onComplete}:{cid:string;kind:Kind;eligible:boolean;disabled?:boolean;onComplete:()=>void}){
  const root='/conversations/'+cid+'/drafts'
  const [run,setRun]=useState<DraftRun|null>(null)
  const [review,setReview]=useState<Review|null>(null)
  const [uncertain,setUncertain]=useState<Review|null>(null)
  const [busy,setBusy]=useState(false)
  const [loaded,setLoaded]=useState(false)
  const [sources,setSources]=useState<Source[]>([])
  const [sourceId,setSourceId]=useState('')
  const [batch,setBatch]=useState(false)
  const [selected,setSelected]=useState<string[]>([])
  const [cursor,setCursor]=useState<number|null>(null)
  const [error,setError]=useState('')
  const lock=useRef(false)
  const mounted=useRef(true)
  const completed=useRef('')
  const callback=useRef(onComplete)
  callback.current=onComplete
  function update(r:DraftRun|null){
    if(!mounted.current)return
    setRun(r)
    if(r&&!active(r)&&completed.current!==r.id){
      completed.current=r.id
      setSelected([])
      callback.current()
      void loadSources().catch(e=>{if(mounted.current)setError(errorText(e))})
    }
  }
  async function loadSources(before?:number){
    if(!eligible)return
    const r=await api<{items:Source[];next_cursor:number|null}>(root+'/sources?kind='+kind+(before?'&before_seq='+before:''))
    if(mounted.current){setSources(old=>before?[...old,...r.items]:r.items);setCursor(r.next_cursor)}
  }
  async function sync(){
    const r=await api<{run:DraftRun|null}>(root+'?kind='+kind)
    if(mounted.current){update(r.run);setLoaded(true)}
    await loadSources()
  }
  useEffect(()=>{
    mounted.current=true
    void sync().catch(e=>{if(mounted.current)setError(errorText(e))})
    return()=>{mounted.current=false}
  },[root,kind,eligible])
  useEffect(()=>{
    if(!active(run))return
    let alive=true
    const id=run!.id
    let reading=false
    const timer=setInterval(()=>{
      if(reading)return
      reading=true
      void api<DraftRun>('/runs/'+id).then(r=>{if(alive){update(r);setError('')}}).catch(e=>{if(alive)setError(errorText(e))}).finally(()=>{reading=false})
    },700)
    return()=>{alive=false;clearInterval(timer)}
  },[run?.id,run?.status])
  async function action(fn:()=>Promise<void>){
    if(lock.current)return
    lock.current=true;setBusy(true);setError('')
    try{await fn()}catch(e){if(mounted.current)setError(errorText(e))}finally{lock.current=false;if(mounted.current)setBusy(false)}
  }
  function preview(){
    void action(async()=>{
      const request_key=crypto.randomUUID()
      const p=await api<Preview>(root+'/preview',{method:'POST',body:{kind,request_key,...(batch?{source_ids:selected}:{source_id:sourceId||null})}})
      if(mounted.current)setReview({request_key,preview:p})
    })
  }
  function start(r:Review){
    void action(async()=>{
      try{
        const result=await api<DraftRun>(root,{method:'POST',body:{kind,request_key:r.request_key,...(r.preview.source_ids?{source_ids:r.preview.source_ids}:{source_id:r.preview.source_id}),approval_token:r.preview.approval_token}})
        if(mounted.current){setReview(null);setUncertain(null);update(result)}
      }catch(e){
        if(mounted.current){
          setReview(null)
          if(!(e instanceof ApiError&&e.status>=400&&e.status<500))setUncertain(r)
          else setUncertain(null)
        }
        throw e
      }
    })
  }
  return <div className="detail-card draft-panel">
    <h3>{kind==='memory'?'AI 提炼记忆':'AI 生成日记'}</h3>
    <p className="muted">仅当前私聊选中的历史{kind==='memory'?'用户消息':'角色回复'}。先预览并确认，单次模型请求，生成待审核草稿，不自动启用或写入聊天。</p>
    {eligible&&kind==='memory'&&<label className="context-toggle"><input type="checkbox" checked={batch} disabled={busy||active(run)||!!review||!!uncertain} onChange={e=>{setBatch(e.target.checked);setSelected([])}}/>批量提炼（选择2至5条，合并一次请求）</label>}
    {eligible&&batch&&<div className="context-preview batch-sources"><p>已选 {selected.length} / 5 条 · 来源合计最多6000字节（含 JSON）</p>{sources.map(s=><label key={s.id} className="context-toggle"><input type="checkbox" checked={selected.includes(s.id)} disabled={busy||active(run)||!!review||!!uncertain||s.has_draft||selected.length>=5&&!selected.includes(s.id)} onChange={e=>setSelected(old=>e.target.checked?[...old,s.id]:old.filter(x=>x!==s.id))}/>#{s.seq} {s.excerpt}{s.has_draft?'（已有草稿）':''}</label>)}</div>}
    {eligible&&!batch&&<label>历史来源<select aria-label="草稿历史来源" value={sourceId} disabled={busy||active(run)||!!review||!!uncertain} onChange={e=>setSourceId(e.target.value)}><option value="">最近一条（默认）</option>{sources.map(s=><option key={s.id} value={s.id} disabled={s.has_draft}>#{s.seq} {s.excerpt}{s.has_draft?'（已有草稿）':''}</option>)}</select></label>}
    {eligible&&cursor!==null&&<button disabled={busy||active(run)} onClick={()=>void action(()=>loadSources(cursor))}>加载更早来源</button>}
    {!eligible&&<p className="muted">需要当前角色绑定并启用真实模型。</p>}
    {run&&<p className="draft-status" role="status">最近任务：{statusText[run.status]}{run.error_code?' · '+run.error_code:''}{run.status==='completed'?' · '+({created:'已生成待审核草稿',no_candidate:'没有适合的记忆',duplicate:'内容或来源重复，未新增'}[run.draft.outcome??'']??'已结束'):''}</p>}
    {run?.draft.results&&<div className="context-preview"><p>新增 {run.draft.created_count} 条待审核候选</p>{run.draft.results.map(x=><p key={x.source_id}>#{x.source_seq} · {({created:'已生成',duplicate:'重复，跳过',no_candidate:'无候选'}[x.outcome]??x.outcome)}</p>)}</div>}
    {error&&<p className="chat-error" role="alert">{error}</p>}
    <div className="role-actions">
      <button className="secondary" disabled={!loaded||!eligible||disabled||busy||active(run)||!!review||!!uncertain||(batch&&selected.length<2)} onClick={preview}>{kind==='memory'?'AI 提炼记忆':'AI 生成日记'}</button>
      {active(run)&&<button disabled={busy} onClick={()=>void action(async()=>{update(await api<DraftRun>('/runs/'+run!.id+'/cancel',{method:'POST',body:{}}))})}>停止生成</button>}
      <button disabled={busy} onClick={()=>void action(sync)}>刷新任务</button>
      {uncertain&&<button disabled={busy} onClick={()=>start(uncertain)}>确认同一请求状态</button>}
      {uncertain&&<button disabled={busy} onClick={()=>void action(async()=>{if(window.confirm('放弃待确认请求键？先查询现有任务，不会自动重发。')){await sync();setUncertain(null)}})}>放弃重试键</button>}
    </div>
    {uncertain&&<p className="muted">提交结果未知，确认同一请求使用原幂等键，不会重复已受理的调用。</p>}
    {review&&<div className="modal-backdrop"><section className="modal" role="dialog" aria-modal="true" aria-label="AI 草稿确认"><h2>确认 AI 草稿生成</h2><p>目标：{review.preview.base_url} · {review.preview.model_name}</p><p className="muted">单次请求，最多 {review.preview.max_output_tokens} 输出 Token，可能计费；HTTP 明文风险适用于 HTTP 网关。{review.preview.source_ids?'所选 '+review.preview.source_ids.length+' 条来源（完整 JSON）':'来源消息 #'+review.preview.source_seq}{review.preview.truncated?'（仅发送以下截断片段）':''}：</p><pre className="context-preview draft-source">{review.preview.source_text}</pre><p className="muted">{review.preview.instruction}</p><div className="modal-actions"><button disabled={busy} onClick={()=>setReview(null)}>取消</button><button className="primary" disabled={busy} onClick={()=>start(review)}>确认生成草稿</button></div></section></div>}
  </div>
}
