import {useEffect,useState} from 'react'
import {api,errorText} from '../api/client'

type Profile={revision:number;interests:string[];exclude:string[];enabled:boolean;clock:string}
type PickItem={id:string;title:string;hits:string[];status:'pending'|'saved';at:string}
type View={profile:Profile;items:PickItem[];next_due:string|null;added?:number}
type Row={rid:string;name:string;revision:number;item:PickItem}
const path=(rid:string)=>'/characters/'+rid+'/digital-life'
const split=(text:string)=>text.split(/[,，、]/).map(x=>x.trim()).filter(Boolean)
const stamp=(time:string)=>new Date(time).toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'})
const topics=['科技','电影','摄影','游戏','音乐','旅行']

export function DigitalLife({rid}:{rid:string}){
  const [view,setView]=useState<View>()
  const [words,setWords]=useState('')
  const [exclude,setExclude]=useState('')
  const [enabled,setEnabled]=useState(false)
  const [clock,setClock]=useState('10:00')
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  async function load(run?:boolean){
    if(busy)return
    setBusy(true);setError('')
    try{
      const v=run===undefined?await api<View>(path(rid)):await api<View>(path(rid)+'?run='+run,{method:'POST',body:{revision:view!.profile.revision,interests:split(words),exclude:split(exclude),enabled,clock}})
      setView(v);setWords(v.profile.interests.join('，'));setExclude(v.profile.exclude.join('，'));setEnabled(v.profile.enabled);setClock(v.profile.clock)
    }catch(e){setError(errorText(e))}finally{setBusy(false)}
  }
  const selected=split(words)
  return <details className="voice-presets life-panel" onToggle={e=>{if(e.currentTarget.open&&!view)void load()}}>
    <summary>数字生活 · 离线试点</summary>
    <p>共享 6 条模拟视频样本，按兴趣独立筛选。不会访问 B 站、调用模型或发消息。本栏单独保存。</p>
    {error&&<p role="alert">{error}</p>}
    {view&&<fieldset disabled={busy} onKeyDown={e=>{if(e.key==='Enter'&&e.target instanceof HTMLInputElement)e.preventDefault()}}>
      <div>{topics.map(t=><button type="button" key={t} aria-pressed={selected.includes(t)} onClick={()=>setWords((selected.includes(t)?selected.filter(x=>x!==t):[...selected,t]).join('，'))}>{t}</button>)}</div>
      <label>兴趣词<input value={words} placeholder="点选上方标签或用逗号分隔" onChange={e=>setWords(e.target.value)}/></label>
      <label>排除词<input value={exclude} placeholder="例如手机、评测" onChange={e=>setExclude(e.target.value)}/></label>
      <label className="check-label"><input type="checkbox" checked={enabled} onChange={e=>setEnabled(e.target.checked)}/>每天自动筛选（本机时间，服务运行时）</label>
      {enabled&&<input type="time" aria-label="每日筛选时间" value={clock} onChange={e=>setClock(e.target.value)}/>}
      <div><button type="button" onClick={()=>void load(false)}>保存数字生活</button><button type="button" aria-pressed="true" onClick={()=>void load(true)}>保存并筛选一次</button></div>
      <small role="status">{view.added!==undefined?(view.added===null?'已保存':('新增 '+view.added+' 条候选'))+' · ':''}{view.next_due?'下次 '+stamp(view.next_due):'未安排自动筛选'} · 上次保存的结果</small>
      {view.items.map(item=><blockquote key={item.id}>{item.title}<small>{item.hits.join('、')} · {item.status==='saved'?'已留存':'待审核'} · {stamp(item.at)}</small></blockquote>)}
      <small>每次最多新增 3 条。前往审核中心留存或忽略，不会对外发布。</small>
    </fieldset>}
    <button type="button" disabled={busy} onClick={()=>void load()}>重新读取已保存设置</button>
  </details>
}

export function LifeInbox(){
  const [rows,setRows]=useState<Row[]>([])
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  async function refresh(row?:Row,decision?:'saved'|'ignored'){
    setBusy(true);setError('')
    try{
      if(row)await api(path(row.rid)+'/'+row.item.id+'/'+decision+'?revision='+row.revision,{method:'POST',body:{}})
      setRows(await api<Row[]>('/digital-life/inbox'))
    }catch(e){setError(errorText(e))}finally{setBusy(false)}
  }
  useEffect(()=>{void refresh()},[])
  return <details className="voice-presets life-panel">
    <summary>数字生活 · 离线候选（{rows.length}）</summary>
    <p>仅处理模拟视频样本。留存可在角色编辑页查看，忽略后不再推荐。</p>
    {error&&<p role="alert">{error}</p>}
    {rows.map(row=><blockquote key={row.rid+row.item.id}><strong>{row.name}</strong> · {row.item.title}
      <small>命中 {row.item.hits.join('、')} · {stamp(row.item.at)}</small>
      <div><button disabled={busy} onClick={()=>void refresh(row,'saved')}>留存</button><button disabled={busy} onClick={()=>void refresh(row,'ignored')}>忽略</button></div>
    </blockquote>)}
    <button disabled={busy} onClick={()=>void refresh()}>刷新候选</button>
  </details>
}
