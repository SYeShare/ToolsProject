import {useEffect,useState} from 'react'
import {api,errorText} from '../api/client'

type Profile={auto_judge:boolean;judge_binding:string;topic:string;revision:number;interests:string[];exclude:string[];enabled:boolean;clock:string}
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

type Destination={content:string;chats:{id:string;title:string}[]}
function Remember({rid,item,revision}:{rid:string;item:PickItem;revision:number}){
  const [preview,setPreview]=useState<Destination>()
  const [cid,setCid]=useState('')
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  const [done,setDone]=useState(false)
  const route=path(rid)+'/'+item.id+'/memory?revision='+revision
  async function open(){
    setBusy(true);setError('')
    try{
      const data=await api<Destination>(route)
      setPreview(data)
      setCid(data.chats.length===1?data.chats[0].id:'')
    }catch(e){setError(errorText(e))}finally{setBusy(false)}
  }
  async function remember(){
    setBusy(true);setError('')
    try{
      await api(route+'&conversation_id='+cid,{method:'POST',body:{}})
      setDone(true)
    }catch(e){setError(errorText(e))}finally{setBusy(false)}
  }
  if(item.status!=='saved'||!item.url||!item.opinion||item.opinion.startsWith('模拟选择，'))return null
  if(done)return <small role="status">已记入「{preview?.chats.find(x=>x.id===cid)?.title}」，可在该会话的记忆管理中修改或删除。</small>
  return <section className="life-memory">
    {!preview?<button type="button" disabled={busy} onClick={()=>void open()}>记入私聊</button>:<>
      <small>{preview.content}</small>
      {preview.chats.length?<><label>选择这名角色的私聊
        <select value={cid} aria-label="生活记忆目标私聊" disabled={busy} onChange={e=>setCid(e.target.value)}>
          <option value="">请选择会话</option>
          {preview.chats.map(chat=><option key={chat.id} value={chat.id}>{chat.title} · {chat.id.slice(0,6)}</option>)}
        </select>
      </label>
      <small>保存为启用记忆。相关聊天按此会话的记忆设置提供给模型，不会发送新消息。</small>
      <button type="button" disabled={busy||!cid} onClick={()=>void remember()}>保存到所选私聊</button></>:<small>请先与此角色建立私聊。</small>}
      <button type="button" disabled={busy} onClick={()=>{setPreview(undefined);setError('')}}>收起</button>
    </>}
    {error&&<small role="alert">{error}</small>}
  </section>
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
  const [autoJudge,setAutoJudge]=useState(false)
  const [enabled,setEnabled]=useState(false)
  const [clock,setClock]=useState('10:00')
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  async function load(run?:boolean){
    if(busy)return
    setBusy(true);setError('')
    try{
      const v=run===undefined?await api<View>(path(rid)):await api<View>(path(rid)+'?run='+run,{method:'POST',body:{revision:view!.profile.revision,auto_judge:autoJudge,judge_binding:autoJudge?view!.judge_scope:"",topic,interests:split(words),exclude:split(exclude),enabled,clock}})
      setView(v);setAutoJudge(v.profile.auto_judge&&v.profile.judge_binding===v.judge_scope);setTopic(v.profile.topic);setWords(v.profile.interests.join('，'));setExclude(v.profile.exclude.join('，'));setEnabled(v.profile.enabled);setClock(v.profile.clock)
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
    <p>本栏单独保存。切换来源会取消定时勾选，保存后生效。分享和记忆另在任务中心设置。</p>
    {error&&<p role="alert">{error}</p>}
    {view&&<fieldset disabled={busy} onKeyDown={e=>{if(e.key==='Enter'&&e.target instanceof HTMLInputElement)e.preventDefault()}}>
      <label>内容来源<select aria-label="数字生活来源" value={topic} onChange={e=>{
        const next=e.target.value
        setTopic(next);setEnabled(false);setAutoJudge(false)
        if(next&&!selected.includes(next))setWords([...selected,next].join('，'))
      }}>
        <option value="">离线 · 6 条模拟视频</option>
        {topics.map(t=><option key={t} value={t}>B 站公开搜索 · {t}</option>)}
      </select></label>
      {topic&&<p>通过联网设置中的搜索服务查询「site:www.bilibili.com/video/ {topic} 近期热门视频」。每次最多一次，可能计费。自定义词只在本机匹配，排除词优先。网页结果可能较旧，不代表实时榜单。</p>}
      <div>{topics.map(t=><button type="button" key={t} disabled={topic===t} aria-pressed={selected.includes(t)} onClick={()=>setWords((selected.includes(t)?selected.filter(x=>x!==t):[...selected,t]).join('，'))}>{t}</button>)}</div>
      <label>兴趣词<input value={words} placeholder="点选上方标签或用逗号分隔" onChange={e=>setWords(e.target.value)}/></label>
      <label>排除词<input value={exclude} placeholder="例如手机、评测" onChange={e=>setExclude(e.target.value)}/></label>
      <label className="check-label"><input type="checkbox" checked={enabled} onChange={e=>{setEnabled(e.target.checked);if(!e.target.checked)setAutoJudge(false)}}/>{topic?'每天联网搜索一次（可能计费）':'每天自动筛选'}（本机时间，服务运行时）</label>
      {enabled&&<input type="time" aria-label="每日筛选时间" value={clock} onChange={e=>setClock(e.target.value)}/>}
      {enabled&&topic&&!view.judge_mock&&<>
        <label className="check-label"><input type="checkbox" checked={autoJudge} onChange={e=>setAutoJudge(e.target.checked)}/>定时搜索后让角色自动挑选</label>
        <small>仅有新增时调用 {view.judge_model} 一次，可能计费。发送角色名、人格、说话风格及本批新增标题和摘要。默认进入待审核，不自动留存。</small>
        {view.profile.auto_judge&&view.profile.judge_binding!==view.judge_scope&&<small>模型或角色已变化，请重新选择并保存。</small>}
      </>}
      <div><button type="button" onClick={()=>void load(false)}>保存数字生活</button><button type="button" aria-pressed="true" onClick={()=>void load(true)}>{topic?'保存并联网搜索一次':'保存并筛选一次'}</button></div>
      <small role="status">{view.notice?view.notice+" · ":view.added!==undefined?(view.added===null?'已保存':('新增 '+view.added+' 条候选'))+' · ':''}{view.next_due?'下次 '+stamp(view.next_due):'未安排自动筛选'} · 已保存{view.profile.topic?' · B 站'+view.profile.topic:' · 离线'}</small>
      {count>0&&<section>
        <small>{view.judge_mock?'本地模拟选择第一条，不调用模型。':'将已保存的角色名、人格、说话风格和候选标题、摘要发给 '+view.judge_model+'。每批一次，可能计费。不发送聊天、记忆或自定义兴趣词。'}</small>
        <button type="button" className="life-judge" onClick={()=>void judge()}>让角色挑一挑（{count} 条）</button>
        <small>仅判断已保存的待审候选，可全不选。不会自动留存、发帖或发消息。</small>
      </section>}
      {view.items.map(item=><blockquote key={item.id}>{item.title}<small>{item.hits.join('、')} · {item.status==='saved'?'已留存':'待审核'} · {!item.url&&stamp(item.at)}</small><Opinion item={item}/><Source item={item}/><Remember key={view.profile.revision} rid={rid} item={item} revision={view.profile.revision}/></blockquote>)}
      <small>每次最多新增 3 条。前往审核中心留存或忽略，不会对外发布。</small>
    </fieldset>}
    <button type="button" disabled={busy} onClick={()=>void load()}>重新读取已保存设置</button>
  </details>
}

export function LifeInbox(){
  const [rows,setRows]=useState<Row[]>([])
  const [recent,setRecent]=useState<Row>()
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  async function refresh(row?:Row,decision?:'saved'|'ignored'){
    setBusy(true);setError('')
    try{
      if(row){
        const v=await api<View>(path(row.rid)+'/'+row.item.id+'/'+decision+'?revision='+row.revision,{method:'POST',body:{}})
        const item=v.items.find(i=>i.id===row.item.id)
        setRecent(item?.status==='saved'&&item.url&&item.opinion?{...row,item,revision:v.profile.revision}:undefined)
      }
      setRows(await api<Row[]>('/digital-life/inbox'))
    }catch(e){setError(errorText(e))}finally{setBusy(false)}
  }
  useEffect(()=>{void refresh()},[])
  return <details className="voice-presets life-panel">
    <summary>数字生活 · 候选（{rows.length}）</summary>
    <p>来源和检索时间见各条记录。留存可在角色编辑页查看，忽略后不再推荐。</p>
    {error&&<p role="alert">{error}</p>}
    {recent&&<section><strong>{recent.name} · 已留存</strong> {recent.item.title}
      <Remember key={recent.rid+recent.item.id+recent.revision} {...recent}/></section>}
    {rows.map(row=><blockquote key={row.rid+row.item.id}><strong>{row.name}</strong> · {row.item.title}
      <small>命中 {row.item.hits.join('、')} · {!row.item.url&&stamp(row.item.at)}</small><Opinion item={row.item}/><Source item={row.item}/>
      <div><button disabled={busy} onClick={()=>void refresh(row,'saved')}>留存</button><button disabled={busy} onClick={()=>void refresh(row,'ignored')}>忽略</button></div>
    </blockquote>)}
    <button disabled={busy} onClick={()=>void refresh()}>刷新候选</button>
  </details>
}
