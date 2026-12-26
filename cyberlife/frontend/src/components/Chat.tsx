import type {TurnMetrics} from '../types'
import {useContext} from 'react'
import {WorkView} from './Shell'
import {checkEdge,useEdgeReader} from '../edgeReader'
import {PageAttempts} from './PageAttempts'
import {api} from '../api/client'
import {useEffect,useLayoutEffect,useRef,useState} from 'react'
import {Plus,ImagePlus,Volume2,Globe,Mic,LoaderCircle,AtSign,Send,Square,Users,RefreshCw,Download,ArrowDown,ChevronUp} from 'lucide-react'
import {Avatar,Empty} from './Shell'
import {parts,speeds,useReplyPace} from './replyPace'
import {Markdown} from './Markdown'
import {VoiceInput} from './VoiceInput'
import {SpeechPlayer} from './SpeechPlayer'
import {AutoSpeech} from './AutoSpeech'
import {AttachmentPicker,AttachmentThumb,type Attachment} from './ImageAttachments'
import type {Character,Conversation,Message,Run,MemoryPolicy,MemoryMode} from '../types'
import {active} from '../types'
import type {InfoPolicy,InfoAudit} from '../pages/LocalChat'

const lookupErrors:Record<string,string>={
  PAGE_UNRELATED:'未匹配目标页面，可在「＋」使用浏览器摘录',
  PAGE_OFF:'联网已关闭，点击地球开启',PAGE_GRANT:'当前授权不含自动阅读，请重新开启地球',
  INVALID_ARGUMENT:'仅支持单条公开 HTTPS 链接，不含账号、参数或片段',PAGE_EMPTY:'阅读服务未返回正文',
  PAGE_DISABLED:'请允许网页阅读，自动跟随时请使用官方 DeepSeek 角色或切换到固定 DeepSeek',PAGE_RESTRICTED:'网页要求登录或验证，请粘贴正文或截图',
  INFO_NO_RESULTS:'未找到匹配的资料',INFO_CITY_NOT_FOUND:'未找到城市，请确认名称',
  INFO_LOCATION_AMBIGUOUS:'城市未唯一匹配，请明确城市名称',INFO_DNS_ERROR:'域名解析失败',
  INFO_PROXY_REQUIRED:'未找到可用代理',INFO_PROXY_ERROR:'代理连接失败',INFO_TLS_ERROR:'安全连接失败',
  INFO_NETWORK_ERROR:'网络连接失败',NETWORK_TIMEOUT:'查询超时',SEARCH_KEY_REQUIRED:'未配置搜索密钥',SEARCH_MODEL_INVALID:'请检查角色绑定的官方模型或高级设置中的搜索密钥来源',
  INFO_ACCESS_DENIED:'搜索服务拒绝访问，请检查密钥与权限',INFO_PROVIDER_ERROR:'服务异常或返回无效数据',BUDGET_EXCEEDED:'查询次数已用完或未启用',
  APPROVAL_REQUIRED:'授权已变化，请重新开启地球开关',TOKEN_LIMIT:'剩余 Token 不足以加入资料',
  CONTEXT_LIMIT:'本轮上下文没有足够空间',ENDPOINT_BLOCKED:'联网服务地址未通过检查',
  PAGE_NONPUBLIC:'目标域名包含非公网地址，已阻止阅读',
  PAGE_DNS_UNVERIFIED:'检测到 Fake-IP，公网复核失败。请在联网高级设置检测网页域名'
}
function LookupResult({item,onNetwork}:{onNetwork?:()=>void;item:NonNullable<TurnMetrics['lookup']>}){
  const [preview,setPreview]=useState('')
  const label=item.kind==='page'?'网页阅读':item.kind==='weather'?'天气':'网页搜索'
  const code=item.code??''
  const stage=/DNS|NONPUBLIC|ENDPOINT/.test(code)?'域名检查':/RESTRICTED|PAGE_EMPTY/.test(code)?'正文检查':
    /INVALID_ARGUMENT/.test(code)?'链接识别':/LIMIT|BUDGET/.test(code)?'额度与上下文':
    /APPROVAL|PAGE_OFF|GRANT|KEY|DISABLED|MODEL/.test(code)?'授权与配置':'服务请求'
  async function show(){
    if(preview){setPreview('');return}
    try{setPreview((await api<{text:string}>('/info/page-preview/'+item.preview)).text)}
    catch{setPreview('预览已过期或服务不可用')}
  }
  return <div className={'lookup-result '+item.status}>
    {item.kind==='page'?(item.status==='completed'?(item.summary?'未读到原文，仅有搜索摘要':'网页已读取'):'网页'+(item.status==='skipped'?'未读取':'读取失败')+' · '+stage+' · '+code):item.status==='declined'?'角色选择直接回复，未搜索':item.status==='skipped'?'未联网':label+(item.status==='completed'?'查询成功':'查询失败')}
    <PageAttempts items={item.attempts}/>
    {item.preview&&<> · 保留 {item.received} 字，{item.sections?<>分 {item.sections} 段覆盖 {item.supplied} 字 · 整合前文笔记和末段原文 {item.tail_chars} 字</>:<>模型收到 {item.supplied} 字</>}
      {item.extra_calls&&' · 额外调用 '+item.extra_calls+' 次'}
      {item.split_skip&&' · '+item.split_skip}
      {item.source_cut&&' · 来源截断，已保留前段'}
      {item.cut_reason&&' · 仅发送前段（'+({CONTEXT_LIMIT:'模型上下文不足',TOKEN_LIMIT:'剩余 Token 预算不足',MONEY_BUDGET_EXCEEDED:'金额预算不足',PAGE_LIMIT:'单次阅读上限'} as Record<string,string>)[item.cut_reason]+'）'}
      {!item.sections&&!item.cut_reason&&item.received===item.supplied&&' · 已发送全部保留内容'}
      {!!item.omitted&&' · 本轮少带 '+item.omitted+' 条早期消息，历史已保留'}
      <button className="secondary" onClick={show}>{(preview?'收起':'查看')+(item.summary?'摘要':'正文')+(preview?'':'（15 分钟内）')}</button>
      {preview&&<pre style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere',maxHeight:300,overflow:'auto'}}>{Array.from(preview).slice(0,item.supplied).join('')}{(item.received??0)>(item.supplied??0)&&'\n—— 以下未发给模型 ——\n'+Array.from(preview).slice(item.supplied).join('')}</pre>}</>}
    {item.source&&' · '+item.source}{item.code&&' · '+(item.kind==='page'&&item.code==='SEARCH_KEY_REQUIRED'?'网页阅读需要独立的 CYBERLIFE_SEARCH_DEEPSEEK_KEY':lookupErrors[item.code]??'未获取到实时资料')}
    {onNetwork&&item.code?.startsWith('INFO_PROXY_')&&<button className="secondary" onClick={onNetwork}>检查联网设置</button>}
  </div>
}
type Props={previousText?:string;onNetwork?:()=>void;onBudget?:()=>void;querying?:boolean;onRevokeText?:()=>void;attachments?:Attachment[];onAttachments?:(v:Attachment[])=>void;toolPhase?:string;conversation:Conversation;roles:Character[];messages:Message[];run:Run|null;draft:string;onDraft:(text:string)=>void;onSend:(pageUrl?:string)=>void;onStop:()=>void;busy:boolean;disabled?:boolean;pending?:boolean;partial:string;speaker?:Character;demo?:boolean;error?:string;onRetry?:()=>void;failedImage?:boolean;onReconnect?:()=>void;onExport?:()=>void;onOlder?:()=>void;hasOlder?:boolean;onMention?:(id:string)=>void;mention?:string;maxTurns?:number;onTurns?:(n:number)=>void;external?:boolean;onManageMembers?:()=>void;onExchange?:()=>void;memoryPolicy?:MemoryPolicy;onMemoryPolicy?:(v:MemoryMode)=>void;infoPolicy?:InfoPolicy;infoAudit?:InfoAudit[];onInfoPolicy?:(v:MemoryMode,split?:boolean)=>void}
const time=(date:string)=>new Date(date).toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit',hour12:false})
export function Chat(p:Props){
  const viewport=useRef<HTMLDivElement>(null)
  const follow=useRef(true)
  const prepend=useRef<number|null>(null)
  const [newBelow,setNewBelow]=useState(false)
  const [mentionOpen,setMentionOpen]=useState(false)
  const workLabel=useContext(WorkView)
  const [more,setMore]=useState(false)
  const edgeReady=useEdgeReader()
  const [edgeHint,setEdgeHint]=useState('')
  useEffect(()=>setEdgeHint(''),[edgeReady,p.draft])
  const excerpt=useRef<HTMLDialogElement>(null)
  const [clip,setClip]=useState('')
  const [clipOpen,setClipOpen]=useState(false)
  useLayoutEffect(()=>{
    if(clipOpen)excerpt.current?.showModal()
  },[clipOpen])
  useEffect(()=>{setClipOpen(false);setClip('')},[p.conversation.id])
  const quoted=p.draft.startsWith('【浏览器摘录】')
  const merged=(clip.trim().startsWith('【浏览器摘录】')?clip.trim():'【浏览器摘录】\n'+clip.trim()+'\n【摘录结束】')+'\n'+p.draft
  const [pickerOpen,setPickerOpen]=useState(false)
  const [reading,setReading]=useState(false)
  const [attention,setAttention]=useState('')
  const panel=useRef<HTMLDivElement>(null)
  const toggle=useRef<HTMLButtonElement>(null)
  const editor=useRef<HTMLTextAreaElement>(null)
  useEffect(()=>{
    setMore(false);setSpeechId('');setPickerOpen(false);setReading(false);setAttention('');setMentionOpen(false)
  },[p.conversation.id])
  useEffect(()=>{
    if(!more)return
    panel.current?.querySelector<HTMLElement>('button:not(:disabled),input:not(:disabled)')?.focus({preventScroll:true})
    function outside(e:PointerEvent){
      if(e.target instanceof Node&&!panel.current?.contains(e.target)&&!toggle.current?.contains(e.target))setMore(false)
    }
    function escape(e:KeyboardEvent){
      if(e.key==='Escape'){setMore(false);toggle.current?.focus()}
    }
    document.addEventListener('pointerdown',outside)
    document.addEventListener('keydown',escape)
    return ()=>{document.removeEventListener('pointerdown',outside);document.removeEventListener('keydown',escape)}
  },[more])
  useLayoutEffect(()=>{
    const el=editor.current
    if(!el)return
    function fit(){
      if(!el)return
      el.style.height='auto'
      el.style.height=Math.min(150,el.scrollHeight+2)+'px'
      if(follow.current&&viewport.current)viewport.current.scrollTop=viewport.current.scrollHeight
    }
    fit()
    let width=el.clientWidth
    const observer=new ResizeObserver(()=>{
      if(width!==el.clientWidth){width=el.clientWidth;fit()}
    })
    observer.observe(el)
    return ()=>observer.disconnect()
  },[p.draft])

  const online=!!(p.infoPolicy?.valid&&p.infoPolicy.public_search)
  const hint=p.querying?'正在获取联网资料…':online?'按需联网已开启，点击关闭':p.infoPolicy?.mode==='auto'?'联网授权需更新，点击重新开启':'开启按需联网，角色可查询天气和公开资料'
  const [voiceOpen,setVoiceOpen]=useState(false)
  const [attachmentBusy,setAttachmentBusy]=useState(false)
  const [speechId,setSpeechId]=useState('')
  const spoken=p.messages.filter(m=>m.sender_kind==='character'&&m.character_id).reverse()
  const selectedSpeech=spoken.find(m=>m.id===speechId)??spoken[0]
  const [speech,setSpeech]=useState<{cid:string;mid:string;rid:string}|null>(null)
  const group=p.conversation.kind==='group'
  const members=p.conversation.member_ids.map(id=>p.roles.find(r=>r.id===id)).filter((r):r is Character=>!!r)
  const running=active(p.run)
  const pace=useReplyPace(p.conversation.id,p.run,p.messages.at(-1),p.partial)
  useEffect(()=>setSpeech(null),[p.conversation.id])
  useLayoutEffect(()=>{
    const el=viewport.current
    if(!el)return
    if(prepend.current!==null){el.scrollTop=el.scrollHeight-prepend.current;prepend.current=null}
    else if(follow.current){el.scrollTop=el.scrollHeight;setNewBelow(false)}
    else setNewBelow(true)
  },[p.messages,p.partial,running,pace.shown,pace.speed])
  useEffect(()=>{if(!p.hasOlder)prepend.current=null},[p.hasOlder])
  useEffect(()=>{if(p.disabled||p.busy||p.pending||running)setVoiceOpen(false)},[p.disabled,p.busy,p.pending,running])
  const canSend=!attachmentBusy&&!p.disabled&&!p.busy&&!running&&(p.pending||!!p.draft.trim())
  const links=p.draft.match(/https?:\/\/[^\s<>"'，。！？、；（）【】]+/gi)??[]
  const url=links.length===1&&/^https:\/\/[a-z0-9.-]+\.[a-z]{2,}(:443)?(\/[^?#\\]*)?$/i.test(links[0])&&
    (p.draft.match(/https?:\/\//gi)??[]).length===1?links[0]:''
  const offer=!quoted&&!!(links.length&&p.memoryPolicy&&!group&&!p.attachments?.length&&!p.pending)
  function send(){
    if(canSend&&!voiceOpen&&!speech){
      setMore(false);setMentionOpen(false)
      p.onSend()
    }
  }
  return <section className="chat" onDragOver={e=>{if(e.dataTransfer.types.includes("Files"))e.preventDefault()}} onDrop={e=>{if(e.dataTransfer.types.includes("Files"))e.preventDefault()}}>
    <div className="chat-header">
      <div className="chat-heading"><span className="group-avatar large">{group?<Users size={23}/>:<Avatar role={members[0]} size="small"/>}</span><h1>{workLabel||((group?'群聊':'私聊')+' · '+p.conversation.title)}</h1><div className="member-pills" hidden={!!workLabel}>{members.map(r=><span key={r.id}><Avatar role={r} size="small"/>{r.name}</span>)}</div>
        {group&&<span className="turn-pill">轮次 {p.run?.current_turn??0} / {p.run?.max_turns??p.maxTurns??3}</span>}
        {p.onExchange&&<button className="secondary" disabled={running||p.busy||p.pending||p.disabled} onClick={p.onExchange}>角色交流</button>}
        {p.onManageMembers&&<button className="secondary" disabled={running||p.busy||p.pending} onClick={p.onManageMembers}>管理成员</button>}
        {p.onExport&&<button className="icon-button" title="导出历史" aria-label="导出历史" onClick={p.onExport}><Download size={18}/></button>}
        {!p.demo&&p.memoryPolicy&&<div className="context-toolbar">{p.onRevokeText&&<button className="context-toggle" title="撤销当前会话普通文字授权，下次发送重新确认" disabled={running||p.busy||p.pending} onClick={p.onRevokeText}>撤销文字授权</button>}{p.memoryPolicy?<><label className="context-toggle"><select title="记忆使用策略" aria-label="记忆策略" value={p.memoryPolicy.role_only?'role':p.memoryPolicy.mode} disabled={p.busy||running||p.pending} onChange={e=>p.onMemoryPolicy?.(e.target.value as MemoryMode)}>{p.memoryPolicy.role_only&&<option disabled value="role">{p.external?'仅角色记忆':'本地及角色记忆'}</option>}<option value="off">记忆关闭</option><option value="confirm">记忆确认</option><option value="auto">记忆自动</option></select></label>{p.memoryPolicy.mode==='auto'&&<span>{p.memoryPolicy.valid?'自动授权有效':'发送时确认记忆授权'}</span>}{p.memoryPolicy.mode==='auto'&&!p.memoryPolicy.valid&&<button className="secondary" disabled={p.busy||running||p.pending} onClick={()=>p.onMemoryPolicy?.('auto')}>现在确认</button>}</>:<span>{group?(p.external?'外部群聊记忆需确认':'Mock 群聊自动检索本群记忆'):'Mock 私聊自动检索本会话记忆'}</span>}</div>}
      </div>
      <div className="chat-subtitle">{p.demo?'界面演示 · 对话为本地示例，不使用模型、不写数据库':group?(p.external?(p.memoryPolicy?.mode==='auto'&&p.memoryPolicy.valid?'多模型群聊 · 自动授权 · 有限轮次':p.onRevokeText?'多模型群聊 · 已记住发言计划':p.memoryPolicy?.mode==='confirm'?'多模型群聊 · 逐次确认记忆':'多模型群聊 · 首次确认发言计划'):'本地 Mock 群聊 · 有限轮次 · 历史保存于本机'):p.external?(p.memoryPolicy?.mode==='auto'&&p.memoryPolicy.valid?'外部模型私聊 · 自动授权有效':p.onRevokeText?'外部模型私聊 · 文字已授权':p.memoryPolicy?.mode==='confirm'?'外部模型私聊 · 逐次确认记忆':'外部模型私聊 · 首次发送确认'):'本地 Mock 私聊 · 历史保存于本机'}{p.onTurns&&<label className="turn-setting">回复轮次 <select value={p.maxTurns??3} disabled={running||p.busy||p.pending} onChange={e=>p.onTurns?.(Number(e.target.value))}>{Array.from({length:10},(_,i)=><option key={i+1}>{i+1}</option>)}</select></label>}</div>

    </div>
    <div className="message-area" data-run-status={pace.waiting?undefined:p.run?.status} ref={viewport} onScroll={()=>{const el=viewport.current!;follow.current=el.scrollHeight-el.scrollTop-el.clientHeight<100;if(follow.current)setNewBelow(false)}}>
      {p.hasOlder&&<button className="older" disabled={p.busy} onClick={()=>{prepend.current=viewport.current?viewport.current.scrollHeight-viewport.current.scrollTop:null;p.onOlder?.()}}><ChevronUp size={15}/>加载更早消息</button>}
      {!p.messages.length&&!running&&<Empty title="开始新的对话" description="输入一条消息，与当前角色开始交流。"/>}
      {p.messages.map(m=><div className={'message '+(m.sender_kind==='user'?'user-message':'ai-message')} key={m.id}>
        <Avatar role={p.roles.find(r=>r.id===m.character_id)} name={m.display_name_snapshot} historical snapshotId={m.avatar_asset_id}/>
        <div className="message-body"><div className="message-meta"><strong>{workLabel?(m.sender_kind==='user'?'我':m.sender_kind==='system'?'系统':group?'助手 '+(p.conversation.member_ids.indexOf(m.character_id??'')+1):'助手'):m.display_name_snapshot}</strong>{m.sender_kind==='system'&&<span className="ai-badge">主动任务</span>}{m.sender_kind==='character'&&<span className="ai-badge">{!p.demo&&!m.run_id?"定时":"AI"}</span>}{m.model_source&&<span className="model-source" title={(m.model_source.model_name||m.model_source.model_label)+" · "+(m.model_source.base_url||"本地 Mock")}>{m.model_source.provider==="mock"?"Mock":m.model_source.model_label}</span>}<time>{time(m.created_at)}</time></div>{m.model_source?.lookup&&<LookupResult onNetwork={p.onNetwork} item={m.model_source.lookup}/>}{(()=>{
          const chunks=pace.enabled&&m.sender_kind==='character'&&m.run_id&&!m.model_source?.tool_summary?parts(m.content):[m.content]
          const visible=pace.latestId===m.id?pace.shown:3
          return chunks.slice(0,visible).map((text,i)=><div className="bubble" key={i}>
            {m.sender_kind==="character"?<Markdown text={text}/>:text}
            {i===chunks.length-1&&<>{!!m.attachments?.length&&<div className="attachment-list">{m.attachments.map(a=><AttachmentThumb key={a.asset_id} asset={a}/>)}</div>}{m.model_source?.tool_summary&&<details className="used-context"><summary>{m.model_source.tool_summary.mode.startsWith('native')?'原生联网':'通用联网'} · {m.model_source.tool_summary.counts===null?'次数未知':'搜索 '+(m.model_source.tool_summary.counts.tool_search??0)+' 次 · 抓取 '+(m.model_source.tool_summary.counts.tool_fetch??0)+' 次'}</summary>{m.model_source.tool_summary.sources.map((s,i)=><p key={i}>{s.title} · {s.url}</p>)}<p className="muted">外部资料仅供参考。</p></details>}</>}
          </div>)
        })()}</div>
      </div>)}
      {running&&(p.run?.status==='queued'||p.run?.completed_turns===undefined||p.run.current_turn>p.run.completed_turns)&&<div className="message ai-message"><Avatar role={p.speaker??members[0]}/><div className="message-body"><div className="message-meta"><strong>{workLabel?'助手':p.speaker?.name??members[0]?.name??'角色'}</strong><span className="ai-badge">AI</span></div>{p.partial?(pace.enabled?parts(p.partial):[p.partial]).slice(0,pace.shown).map((text,i)=><div className="bubble typing" key={i}>{text}</div>):<div className="bubble typing"><><span className="typing-dots"><i/><i/><i/></span>{p.run?.status==='queued'?'等待运行…':p.toolPhase||'正在输入…'}</></div>}</div></div>}
      {p.run&&!running&&!pace.waiting&&p.run.status!=='completed'&&<div className="run-note">{p.run.status==='cancelled'?'已停止 · 未完成回复不会保存':p.run.status==='interrupted'?'运行已中断':'运行失败'}{p.run.error_code&&p.run.status!=='cancelled'?' · '+(p.run.error_code==='BUDGET_EXCEEDED'?'本轮预算不足，调整后可手动重试':p.run.error_code):''}{p.run.error_code==='BUDGET_EXCEEDED'&&p.onBudget&&<button className="secondary" disabled={p.busy||p.pending} onClick={p.onBudget}>打开预算设置</button>}{p.failedImage&&' · 请重新选择图片并确认发送'}</div>}
      {!!p.infoAudit?.length&&<details className="used-context info-audit"><summary>联网调用记录（最近 {p.infoAudit.length} 条）</summary>{p.infoAudit.map(a=><p key={a.id}>{a.kind==="weather"?"天气":"搜索"} · {a.query} · {a.source} · {a.status==="completed"?"成功":(a.error_code&&lookupErrors[a.error_code])||a.error_code||a.status} · {a.elapsed_ms===null?"—":(a.elapsed_ms/1000).toFixed(2)+"s"} · {new Date(a.created_at).toLocaleString()}</p>)}</details>}
      {!running&&p.run?.memory_note&&<small className="muted">本轮 · {p.run.memory_note} · 新私聊可召回获准的角色记忆，不继承原聊天全文</small>}
      {!running&&!!p.run?.used_contexts?.length&&<details className="used-context"><summary>查看本次使用记忆与关系</summary>{p.run.used_contexts.map(x=><section key={x.turn_index}><strong>第{x.turn_index}轮 · {x.character_name}</strong>{x.sources?.map((s,i)=><p key={s.id} className="muted">第 {i+1} 条 · {s.scope==='role'?'角色记忆':'会话记忆'} · 来源 {s.title}（{s.conversation.slice(0,8)}）{s.seq?' · 消息 #'+s.seq:''}</p>)}<pre className="context-preview">{[x.text,x.local_memories.join('\n')].filter(Boolean).join('\n\n')||'无额外资料'}</pre></section>)}<p className="muted">已完成轮次的实际资料快照（含虚构状态，如有）；删除原记忆不会删除历史快照。</p></details>}
    </div>
    {newBelow&&<button className="jump" onClick={()=>{follow.current=true;const el=viewport.current;if(el)el.scrollTop=el.scrollHeight;setNewBelow(false)}}><ArrowDown size={14}/>最新消息</button>}
    {p.error&&p.previousText&&<details className="used-context"><summary>{p.pending?'查看待确认的上一条消息':'查看未发送的上一条消息'}</summary><pre className="context-preview">{p.previousText}</pre></details>}
    {p.error&&<div className="chat-error" role="alert"><span>{p.error}</span>{p.onReconnect&&<button onClick={p.onReconnect} disabled={p.busy}><RefreshCw size={14}/>重新同步</button>}</div>}
    <div className="composer-stack">
    {!p.demo&&!group&&clipOpen&&<dialog ref={excerpt} key={p.conversation.id} aria-label="浏览器摘录" onClose={()=>{setClipOpen(false);setClip('')}}
      style={{width:'min(510px,85vw)',maxHeight:'80vh',border:'1px solid #cec8df',borderRadius:16,color:'inherit',background:'Canvas'}}>
      <h3>浏览器摘录</h3>
      <p>直接粘贴网页选区，或在 Edge / Chrome 扩展管理页开启开发者模式，选择「加载解压缩的扩展」，选择 CyberLife 项目中的 browser-reader 文件夹。</p>
      <p>在已打开的文章页点击扩展，核对并复制，再粘贴到下方。选中文字可只摘录指定内容。</p>
      <textarea aria-label="摘录预览" value={clip} rows={9} style={{width:'100%',boxSizing:'border-box'}} onChange={ev=>setClip(ev.target.value)}/>
      <p>合并草稿后 {merged.length} / 8000 字符。发送后会进入聊天记录并提供给当前模型，请先删除私密信息。</p>
      <button className="secondary" onClick={()=>excerpt.current?.close()}>取消</button>
      <button className="secondary" disabled={!clip.trim()||merged.length>8000||p.pending||p.busy||running||p.disabled}
        onClick={()=>{p.onDraft(merged);excerpt.current?.close();editor.current?.focus()}}>加入草稿</button>
    </dialog>}
    {quoted&&<div className="lookup-result" data-browser-quote>浏览器摘录 · 本轮不自动搜索或抓取 · 可在末尾追加问题</div>}
    {!p.demo&&!group&&p.onAttachments&&<AttachmentPicker open={pickerOpen} setOpen={setPickerOpen} key={'attachment-'+p.conversation.id} selected={p.attachments??[]} onChange={p.onAttachments} onBusy={setAttachmentBusy} disabled={!!(p.busy||p.pending||running||p.disabled)}/>}
    {!p.demo&&<div className="more-panel" role="group" aria-label="更多功能" ref={panel} hidden={!more}>
      {!group&&p.onAttachments&&<button className="add-picture" disabled={!!(p.busy||p.pending||running||p.disabled||attachmentBusy||(p.attachments?.length??0)>=4)}
        onClick={()=>{setPickerOpen(true);setMore(false)}}><ImagePlus size={18}/>图片附件</button>}
      {!group&&<button className="secondary" disabled={!!(p.busy||p.pending||running||p.disabled)}
        onClick={()=>{setMore(false);setClip('');setClipOpen(true)}}>浏览器摘录</button>}
      <label className="pace-choice">回复节奏
        <select aria-label="回复节奏" value={pace.speed} onChange={e=>pace.choose(e.target.value as keyof typeof speeds)}>
          {Object.entries(speeds).map(([value,title])=><option key={value} value={value}>{title}</option>)}
        </select>
      </label>
      <button className="speech-message-button" disabled={!selectedSpeech||p.busy||running||!!p.pending||voiceOpen||!!speech}
        title={selectedSpeech?'播放所选角色回复，默认最新一条':'暂无可播放的角色回复'}
        onClick={()=>{
          if(!selectedSpeech?.character_id)return
          setMore(false)
          setSpeech({cid:p.conversation.id,mid:selectedSpeech.id,rid:selectedSpeech.character_id})
          setSpeechId('')
        }}><Volume2 size={18}/>语音播放</button>
      {more&&spoken.length>1&&<label className="pace-choice">播放内容
        <select aria-label="播放内容" value={selectedSpeech.id} onChange={e=>setSpeechId(e.target.value)}>
          {spoken.map((m,i)=><option key={m.id} value={m.id}>{i===0?'最新 · ':''}{m.display_name_snapshot} · {time(m.created_at)} · {m.content.slice(0,32)}</option>)}
        </select>
      </label>}
      <AutoSpeech onActive={setReading} onAttention={setAttention} key={p.conversation.id} cid={p.conversation.id} group={group} disabled={!!p.disabled} blocked={!!(p.busy||running||p.pending||voiceOpen||speech||attachmentBusy)} wake={(p.run?.id??'')+':'+(p.run?.status??'')+':'+(p.messages.at(-1)?.seq??0)} onRecord={()=>{setMore(false);setVoiceOpen(true)}}/>
    </div>}
    {offer&&<div className="lookup-result" style={{overflowWrap:'anywhere'}}>
      {url&&online&&p.infoPolicy?.fallback&&<button type="button" className="secondary" disabled={!!(running||p.busy||p.pending)}
        onClick={()=>p.onInfoPolicy?.('auto',!p.infoPolicy?.split_read)}>{p.infoPolicy.split_read?'自动分段已开启 · 点击关闭':'开启长文自动分段（最多额外 5 次调用）'}</button>}
      {!url?'阅读仅支持一条不带查询参数或片段的公开 HTTPS 链接。':!online?'如需读取链接，请先开启地球开关。':
        !p.infoPolicy?.fallback?<button className="secondary" disabled={p.busy} onClick={()=>p.onInfoPolicy?.('auto')}>{p.infoPolicy?.public_pages?'当前仅 DeepSeek · 启用本地读取和搜索补充':'开启本会话自动阅读'}</button>:
        <span data-auto-page>发送时自动读取网页，可能计费。请勿发送私密链接，点击地球可关闭。{/^https:\/\/www\.zhihu\.com\/question\/\d+\/answer\/\d+\/?$/.test(url)&&(edgeReady?' · Edge 已连接，优先使用登录状态读取，失败后尝试公开读取，最多计 4 次额度':' · 如需登录页，请在联网服务设置中配对 Edge 或连接当前页')}{url.startsWith('https://www.zhihu.com/question/')&&<button type="button" className="secondary" onClick={()=>void checkEdge().then(ok=>setEdgeHint(ok?'扩展已响应':'未收到有效连接，请检查 Edge 是否运行及配对状态'))}>检测 Edge 连接</button>}{edgeHint&&<span role="status"> {edgeHint}</span>}<br/>{url}</span>}
    </div>}
    <div className="composer">
      {!p.demo&&<button ref={toggle} className="icon-button more-toggle" aria-label="更多功能" title="更多功能" aria-expanded={more}
        onClick={()=>{setMentionOpen(false);setMore(v=>!v)}}><Plus size={20}/></button>}
      {!p.demo&&(reading||attention)&&<button className="icon-button reading-status" aria-label={attention||'自动朗读已启用'} title={attention||'自动朗读已启用，点击管理'} onClick={()=>{setMentionOpen(false);setMore(true)}}>
        <Volume2 size={18}/>{attention&&<span aria-hidden="true" data-hint={attention}/>}</button>}
      {group&&<div className="mention-wrap"><button className="icon-button mention-button" title="指定首位发言者" aria-label="指定首位发言者" disabled={!p.onMention||running||p.busy||p.pending} onClick={()=>{setMore(false);setMentionOpen(v=>!v)}}><AtSign size={20}/></button>
        {mentionOpen&&<div className="mention-menu"><button onClick={()=>{p.onMention?.('');setMentionOpen(false)}}>自动轮转</button>{members.map(r=><button key={r.id} onClick={()=>{p.onMention?.(r.id);setMentionOpen(false)}}>{r.name}</button>)}</div>}
      </div>}
      {!p.demo&&<button className="secondary info-button" title={hint} aria-label="联网查询" aria-pressed={online} aria-busy={p.querying}
        disabled={!p.infoPolicy||p.busy||running||p.pending||p.disabled}
        onClick={()=>p.onInfoPolicy?.(online?'off':'auto')}>{p.querying?<LoaderCircle className="query-spin" size={19}/>:<Globe size={19}/>}</button>}
      {!p.demo&&!group&&<button className="secondary voice-button" title="录音转文字" aria-label="录音转文字" disabled={p.busy||running||p.pending||p.disabled} onClick={()=>setVoiceOpen(true)}><Mic size={19}/></button>}
      <textarea ref={editor} rows={1} aria-label="输入消息" placeholder={p.mention?'@'+members.find(r=>r.id===p.mention)?.name+' 输入消息…':'输入消息…（Enter 发送，Shift + Enter 换行）'} value={p.draft} maxLength={8000} onChange={e=>p.onDraft(e.target.value)} onKeyDown={e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.nativeEvent.isComposing&&e.keyCode!==229){e.preventDefault();if(!p.pending&&!e.repeat)send()}}}/>
      {p.onRetry&&<button className="secondary" disabled={p.busy||running} onClick={p.onRetry}><RefreshCw size={14}/>重试</button>}
      {running?<button className="secondary stop" disabled={p.busy} onClick={p.onStop}><Square size={14} fill="currentColor"/>停止</button>:
      <button className="primary" disabled={!canSend} onClick={send}><Send size={16}/>{p.pending?'确认发送':'发送'}</button>}
    </div>
    </div>
    {speech&&speech.cid===p.conversation.id&&<SpeechPlayer key={speech.mid} rid={speech.rid} cid={speech.cid} mid={speech.mid} onClose={()=>setSpeech(null)}/>}
    {voiceOpen&&<VoiceInput key={p.conversation.id} cid={p.conversation.id} onClose={()=>setVoiceOpen(false)} onInsert={value=>{const next=(p.draft?p.draft+"\n":"")+value;if(next.length>8000)return false;p.onDraft(next);return true}}/>}
  </section>
}
