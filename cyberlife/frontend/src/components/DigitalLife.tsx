import {useEffect,useState} from 'react'
import {api,errorText} from '../api/client'

type Profile={topic:string;revision:number;interests:string[];exclude:string[];enabled:boolean;clock:string}
type PickItem={opinion?:string|null;url?:string;provider?:string;id:string;title:string;hits:string[];status:'pending'|'saved';at:string}
type View={judge_model:string;judge_mock:boolean;judge_scope:string;notice:string;profile:Profile;items:PickItem[];next_due:string|null;added?:number}
type Row={rid:string;name:string;revision:number;item:PickItem}
const path=(rid:string)=>'/characters/'+rid+'/digital-life'
const split=(text:string)=>text.split(/[,，、]/).map(x=>x.trim()).filter(Boolean)
const stamp=(time:string)=>new Date(time).toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'})
const topics=['科技','电影','摄影','游戏','音乐','旅行']

function Opinion({item}:{item:PickItem}){
  if(item.opinion==null)return null
  return item.opinion?<p className="life-thought"><strong>角色看法</strong>　{item.opinion}</p>:<small>本次未选中</small>
}

function Source({item}:{item:PickItem}){
  const [message,setMessage]=useState('')
  if(!item.url)return <small>离线模拟样本</small>
  return <small>B 站 · {item.provider} · 检索于 {stamp(item.at)}<br/>
    <button type="button" onClick={async()=>{
      try{await navigator.clipboard.writeText(item.url!);setMessage('已复制')}
      catch{setMessage(item.url!)}
    }}>复制视频链接</button> {message}</small>
}

export function DigitalLife({rid}:{rid:string}){
  const [view,setView]=useState<View>()
  const [topic,setTopic]=useState('')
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
      const v=run===undefined?await api<View>(path(rid)):await api<View>(path(rid)+'?run='+run,{method:'POST',body:{revision:view!.profile.revision,topic,interests:split(words),exclude:split(exclude),enabled,clock}})
      setView(v);setTopic(v.profile.topic);setWords(v.profile.interests.join('，'));setExclude(v.profile.exclude.join('，'));setEnabled(v.profile.enabled);setClock(v.profile.clock)
    }catch(e){setError(errorText(e))}finally{setBusy(false)}
  }
  async function judge(){
    if(!view||busy)return
    setBusy(true);setError('')
    try{
      setView(await api<View>(path(rid)+'/judge',{method:'POST',body:{revision:view.profile.revision,scope:view.judge_scope}}))
    }catch(e){setError(errorText(e)+' 请重新读取后核对。')}finally{setBusy(false)}
  }
  const count=Math.min(5,view?.items.filter(i=>i.status==='pending'&&i.opinion==null).length??0)
  const selected=split(words)
  return <details className="voice-presets life-panel" onToggle={e=>{if(e.currentTarget.open&&!view)void load()}}>
    <summary>数字生活 · {view?.profile.topic?'B 站公开搜索':'离线样本'}</summary>
    <p>本栏单独保存。切换来源会取消定时勾选，保存后生效。不生成回复或发布内容。</p>
    {error&&<p role="alert">{error}</p>}
    {view&&<fieldset disabled={busy} onKeyDown={e=>{if(e.key==='Enter'&&e.target instanceof HTMLInputElement)e.preventDefault()}}>
      <label>内容来源<select aria-label="数字生活来源" value={topic} onChange={e=>{
        const next=e.target.value
        setTopic(next);setEnabled(false)
        if(next&&!selected.includes(next))setWords([...selected,next].join('，'))
      }}>
        <option value="">离线 · 6 条模拟视频</option>
        {topics.map(t=><option key={t} value={t}>B 站公开搜索 · {t}</option>)}
      </select></label>
      {topic&&<p>通过联网设置中的搜索服务查询「site:www.bilibili.com/video/ {topic} 近期热门视频」。每次最多一次，可能计费。自定义词只在本机匹配，排除词优先。网页结果可能较旧，不代表实时榜单。</p>}
      <div>{topics.map(t=><button type="button" key={t} disabled={topic===t} aria-pressed={selected.includes(t)} onClick={()=>setWords((selected.includes(t)?selected.filter(x=>x!==t):[...selected,t]).join('，'))}>{t}</button>)}</div>
      <label>兴趣词<input value={words} placeholder="点选上方标签或用逗号分隔" onChange={e=>setWords(e.target.value)}/></label>
      <label>排除词<input value={exclude} placeholder="例如手机、评测" onChange={e=>setExclude(e.target.value)}/></label>
      <label className="check-label"><input type="checkbox" checked={enabled} onChange={e=>setEnabled(e.target.checked)}/>{topic?'每天联网搜索一次（可能计费）':'每天自动筛选'}（本机时间，服务运行时）</label>
      {enabled&&<input type="time" aria-label="每日筛选时间" value={clock} onChange={e=>setClock(e.target.value)}/>}
      <div><button type="button" onClick={()=>void load(false)}>保存数字生活</button><button type="button" aria-pressed="true" onClick={()=>void load(true)}>{topic?'保存并联网搜索一次':'保存并筛选一次'}</button></div>
      <small role="status">{view.notice?view.notice+" · ":view.added!==undefined?(view.added===null?'已保存':('新增 '+view.added+' 条候选'))+' · ':''}{view.next_due?'下次 '+stamp(view.next_due):'未安排自动筛选'} · 已保存{view.profile.topic?' · B 站'+view.profile.topic:' · 离线'}</small>
      {count>0&&<section>
        <small>{view.judge_mock?'本地模拟选择第一条，不调用模型。':'将已保存的角色名、人格、说话风格和候选标题、摘要发给 '+view.judge_model+'。每批一次，可能计费。不发送聊天、记忆或自定义兴趣词。'}</small>
        <button type="button" className="life-judge" onClick={()=>void judge()}>让角色挑一挑（{count} 条）</button>
        <small>仅判断已保存的待审候选，可全不选。不会自动留存、发帖或发消息。</small>
      </section>}
      {view.items.map(item=><blockquote key={item.id}>{item.title}<small>{item.hits.join('、')} · {item.status==='saved'?'已留存':'待审核'} · {!item.url&&stamp(item.at)}</small><Opinion item={item}/><Source item={item}/></blockquote>)}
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
    <summary>数字生活 · 候选（{rows.length}）</summary>
    <p>来源和检索时间见各条记录。留存可在角色编辑页查看，忽略后不再推荐。</p>
    {error&&<p role="alert">{error}</p>}
    {rows.map(row=><blockquote key={row.rid+row.item.id}><strong>{row.name}</strong> · {row.item.title}
      <small>命中 {row.item.hits.join('、')} · {!row.item.url&&stamp(row.item.at)}</small><Opinion item={row.item}/><Source item={row.item}/>
      <div><button disabled={busy} onClick={()=>void refresh(row,'saved')}>留存</button><button disabled={busy} onClick={()=>void refresh(row,'ignored')}>忽略</button></div>
    </blockquote>)}
    <button disabled={busy} onClick={()=>void refresh()}>刷新候选</button>
  </details>
}
