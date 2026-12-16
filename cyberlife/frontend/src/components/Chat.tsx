import {useEffect,useLayoutEffect,useRef,useState} from 'react'
import {Plus,ImagePlus,Volume2,Globe,Mic,LoaderCircle,AtSign,Send,Square,Users,RefreshCw,Download,ArrowDown,ChevronUp} from 'lucide-react'
import {Avatar,Empty} from './Shell'
import {parts,speeds,useReplyPace} from './replyPace'
import {Markdown} from './Markdown'
import {InfoTools} from './InfoTools'
import {VoiceInput} from './VoiceInput'
import {SpeechPlayer} from './SpeechPlayer'
import {AutoSpeech} from './AutoSpeech'
import {AttachmentPicker,AttachmentThumb,type Attachment} from './ImageAttachments'
import type {Character,Conversation,Message,Run,MemoryPolicy,MemoryMode} from '../types'
import {active} from '../types'
import type {InfoPolicy,InfoAudit} from '../pages/LocalChat'

const modes={
  off:['普通聊天 / 规则联网','适合日常陪伴。保留角色、历史和已授权记忆。开启后按规则查天气或公开资料，通常每个角色只请求一次模型。'],
  auto:['自主联网 · 智能选择','只处理识别出的公开查询。官方 DeepSeek Flash 配有原生额度时用原生搜索，否则走通用工具。'],
  native:['DeepSeek 原生联网','由官方 DeepSeek Flash 在服务端搜索。需开启原生额度，实际检索次数和费用可能超出预估。'],
  native_read:['DeepSeek 原生阅读链接','只输入一个公开 HTTPS 网页地址，不带参数或片段。需开启原生额度和网页阅读，每个链接单独确认。'],
  universal:['通用模型工具调用','适合支持工具调用的模型。最多搜索一次、请求模型两次。搜索服务仅接收当前问题的原文片段。']
} as const

type Props={toolReview?:React.ReactNode;nativeCapable?:boolean;remembered?:boolean;onForget?:()=>void;querying?:boolean;onRevokeText?:()=>void;attachments?:Attachment[];onAttachments?:(v:Attachment[])=>void;toolPhase?:string;toolMode?:import("../pages/LocalChat").ToolMode;onToolMode?:(v:import("../pages/LocalChat").ToolMode)=>void;conversation:Conversation;roles:Character[];messages:Message[];run:Run|null;draft:string;onDraft:(text:string)=>void;onSend:()=>void;onStop:()=>void;busy:boolean;disabled?:boolean;pending?:boolean;partial:string;speaker?:Character;demo?:boolean;error?:string;onRetry?:()=>void;failedImage?:boolean;onReconnect?:()=>void;onExport?:()=>void;onOlder?:()=>void;hasOlder?:boolean;onMention?:(id:string)=>void;mention?:string;maxTurns?:number;onTurns?:(n:number)=>void;external?:boolean;onManageMembers?:()=>void;onExchange?:()=>void;memoryPolicy?:MemoryPolicy;onMemoryPolicy?:(v:MemoryMode)=>void;infoPolicy?:InfoPolicy;infoAudit?:InfoAudit[];onInfoPolicy?:(v:MemoryMode)=>void}
const time=(date:string)=>new Date(date).toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit',hour12:false})
export function Chat(p:Props){
  const viewport=useRef<HTMLDivElement>(null)
  const follow=useRef(true)
  const prepend=useRef<number|null>(null)
  const [newBelow,setNewBelow]=useState(false)
  const [mentionOpen,setMentionOpen]=useState(false)
  const [more,setMore]=useState(false)
  const [pickerOpen,setPickerOpen]=useState(false)
  const [reading,setReading]=useState(false)
  const [attention,setAttention]=useState('')
  const panel=useRef<HTMLDivElement>(null)
  const toggle=useRef<HTMLButtonElement>(null)
  const editor=useRef<HTMLTextAreaElement>(null)
  useEffect(()=>{
    setMore(false);setPickerOpen(false);setReading(false);setAttention('');setMentionOpen(false)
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

  const mode=p.toolMode??'off'
  const toolsOn=!!p.toolMode&&p.toolMode!=='off'
  const online=toolsOn||p.infoPolicy?.mode==='confirm'||!!p.infoPolicy?.valid
  const hint=p.querying?'正在联网查询':online?'关闭联网查询':'开启联网查询'
  const [infoOpen,setInfoOpen]=useState(false)
  const [voiceOpen,setVoiceOpen]=useState(false)
  const [attachmentBusy,setAttachmentBusy]=useState(false)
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
  const canSend=!p.toolReview&&!attachmentBusy&&!p.disabled&&!p.busy&&!running&&(p.pending||!!p.draft.trim())
  function send(){if(canSend&&!voiceOpen&&!speech){setMore(false);setMentionOpen(false);p.onSend()}}
  return <section className="chat" onDragOver={e=>{if(e.dataTransfer.types.includes("Files"))e.preventDefault()}} onDrop={e=>{if(e.dataTransfer.types.includes("Files"))e.preventDefault()}}>
    <div className="chat-header">
      <div className="chat-heading"><span className="group-avatar large">{group?<Users size={23}/>:<Avatar role={members[0]} size="small"/>}</span><h1>{group?'群聊':'私聊'} · {p.conversation.title}</h1><div className="member-pills">{members.map(r=><span key={r.id}><Avatar role={r} size="small"/>{r.name}</span>)}</div>
        {group&&<span className="turn-pill">轮次 {p.run?.current_turn??0} / {p.run?.max_turns??p.maxTurns??3}</span>}
        {p.onExchange&&<button className="secondary" disabled={running||p.busy||p.pending||p.disabled} onClick={p.onExchange}>角色交流</button>}
        {p.onManageMembers&&<button className="secondary" disabled={running||p.busy||p.pending} onClick={p.onManageMembers}>管理成员</button>}
        {p.onExport&&<button className="icon-button" title="导出历史" aria-label="导出历史" onClick={p.onExport}><Download size={18}/></button>}
        {!p.demo&&p.memoryPolicy&&<div className="context-toolbar">{p.onRevokeText&&<button className="context-toggle" title="撤销当前会话普通文字授权，下次发送重新确认" disabled={running||p.busy||p.pending} onClick={p.onRevokeText}>撤销文字授权</button>}{p.memoryPolicy?<><label className="context-toggle"><select title="记忆使用策略" aria-label="记忆策略" value={p.memoryPolicy.mode} disabled={p.busy||running||p.pending} onChange={e=>p.onMemoryPolicy?.(e.target.value as MemoryMode)}><option value="off">记忆关闭</option><option value="confirm">记忆确认</option><option value="auto">记忆自动</option></select></label>{p.memoryPolicy.mode==='auto'&&<span>{p.memoryPolicy.valid?'自动授权有效':'发送时确认记忆授权'}</span>}{p.memoryPolicy.mode==='auto'&&!p.memoryPolicy.valid&&<button className="secondary" disabled={p.busy||running||p.pending} onClick={()=>p.onMemoryPolicy?.('auto')}>现在确认</button>}</>:<span>{group?(p.external?'外部群聊记忆需确认':'Mock 群聊自动检索本群记忆'):'Mock 私聊自动检索本会话记忆'}</span>}</div>}
        {!p.demo&&<details className="network-settings">
          <summary>联网设置{toolsOn?' · '+modes[mode][0]:''}{p.remembered?' · 已记住':''}</summary>
          <div className="network-options">
            {p.toolMode!==undefined&&<label>联网方式
              <select aria-label="自主联网方式" aria-describedby="network-tip" value={mode}
                disabled={running||p.busy||p.pending||p.disabled}
                onChange={e=>p.onToolMode?.(e.target.value as keyof typeof modes)}>
                {(Object.keys(modes) as (keyof typeof modes)[]).map(k=>{
                  const unavailable=(k==='native'||k==='native_read')&&!p.nativeCapable
                  return <option key={k} value={k} disabled={unavailable} title={modes[k][1]}>{modes[k][0]}{unavailable?'（需官方 Flash）':''}</option>
                })}
              </select>
            </label>}
            <p id="network-tip" aria-live="polite">{modes[mode][1]}</p>
            {!toolsOn&&p.infoPolicy&&<>
              <label>本会话策略<select aria-label="联网策略" disabled={p.busy||running||p.pending||p.disabled} value={p.infoPolicy.mode} onChange={e=>p.onInfoPolicy?.(e.target.value as MemoryMode)}>
                <option value="off">联网关闭</option><option value="confirm">查询前确认</option><option value="auto">自动联网 · 7 天</option>
              </select></label>
              <p>{p.infoPolicy.mode==='off'?'当前不自动查询。点击地球可开启。':p.infoPolicy.mode==='confirm'?'只有需要查询时才确认，闲聊不搜索。':p.infoPolicy.valid?(p.infoPolicy.public_search?'已授权按需查询。':'旧授权下自然语言搜索仍需确认。')+' 有效至 '+new Date(p.infoPolicy.expires_at!).toLocaleString():'授权已失效，当前不自动联网。'}</p>
              {p.infoPolicy.mode==='auto'&&(!p.infoPolicy.valid||!p.infoPolicy.public_search)&&<button className="secondary" disabled={p.busy||running||p.pending||p.disabled} onClick={()=>p.onInfoPolicy?.('auto')}>重新授权联网</button>}
            </>}
            {toolsOn&&<p>{mode==='native_read'?'仅阅读模式。':'闲聊按普通对话发送。可用「搜索：关键词」明确发起查询。'}工具查询只发本条，不附角色、历史和记忆。普通联网策略暂不生效。</p>}
            {p.remembered&&<button className="secondary" onClick={p.onForget}>撤销本次联网授权</button>}
            {p.toolMode!==undefined&&<details><summary>五种方式有什么区别？</summary>{Object.entries(modes).map(([k,[name,tip]])=><p key={k}><strong>{name}</strong><br/>{tip}</p>)}</details>}
            <button className="secondary" disabled={p.busy||running||p.pending||p.disabled} onClick={()=>setInfoOpen(true)}>手动查询</button>
          </div>
        </details>}
      </div>
      <div className="chat-subtitle">{p.demo?'界面演示 · 对话为本地示例，不使用模型、不写数据库':group?(p.external?(p.memoryPolicy?.mode==='auto'&&p.memoryPolicy.valid?'多模型群聊 · 自动授权 · 有限轮次':p.onRevokeText?'多模型群聊 · 已记住发言计划':p.memoryPolicy?.mode==='confirm'?'多模型群聊 · 逐次确认记忆':'多模型群聊 · 首次确认发言计划'):'本地 Mock 群聊 · 有限轮次 · 历史保存于本机'):p.external?(p.memoryPolicy?.mode==='auto'&&p.memoryPolicy.valid?'外部模型私聊 · 自动授权有效':p.onRevokeText?'外部模型私聊 · 文字已授权':p.memoryPolicy?.mode==='confirm'?'外部模型私聊 · 逐次确认记忆':'外部模型私聊 · 首次发送确认'):'本地 Mock 私聊 · 历史保存于本机'}{p.onTurns&&<label className="turn-setting">回复轮次 <select value={p.maxTurns??3} disabled={running||p.busy||p.pending} onChange={e=>p.onTurns?.(Number(e.target.value))}>{Array.from({length:10},(_,i)=><option key={i+1}>{i+1}</option>)}</select></label>}</div>

    </div>
    <div className="message-area" ref={viewport} onScroll={()=>{const el=viewport.current!;follow.current=el.scrollHeight-el.scrollTop-el.clientHeight<100;if(follow.current)setNewBelow(false)}}>
      {p.hasOlder&&<button className="older" disabled={p.busy} onClick={()=>{prepend.current=viewport.current?viewport.current.scrollHeight-viewport.current.scrollTop:null;p.onOlder?.()}}><ChevronUp size={15}/>加载更早消息</button>}
      {!p.messages.length&&!running&&<Empty title="开始新的对话" description="输入一条消息，与当前角色开始交流。"/>}
      {p.messages.map(m=><div className={'message '+(m.sender_kind==='user'?'user-message':'ai-message')} key={m.id}>
        <Avatar role={p.roles.find(r=>r.id===m.character_id)} name={m.display_name_snapshot} historical snapshotId={m.avatar_asset_id}/>
        <div className="message-body"><div className="message-meta"><strong>{m.display_name_snapshot}</strong>{m.sender_kind==='system'&&<span className="ai-badge">主动任务</span>}{m.sender_kind==='character'&&<span className="ai-badge">{!p.demo&&!m.run_id?"定时":"AI"}</span>}{m.model_source&&<span className="model-source" title={(m.model_source.model_name||m.model_source.model_label)+" · "+(m.model_source.base_url||"本地 Mock")}>{m.model_source.provider==="mock"?"Mock":m.model_source.model_label}</span>}<time>{time(m.created_at)}</time></div>{(()=>{
          const chunks=pace.enabled&&m.sender_kind==='character'&&m.run_id&&!m.model_source?.tool_summary?parts(m.content):[m.content]
          const visible=pace.latestId===m.id?pace.shown:3
          return chunks.slice(0,visible).map((text,i)=><div className="bubble" key={i}>
            {m.sender_kind==="character"?<Markdown text={text}/>:text}
            {i===chunks.length-1&&<>{!!m.attachments?.length&&<div className="attachment-list">{m.attachments.map(a=><AttachmentThumb key={a.asset_id} asset={a}/>)}</div>}{!p.demo&&m.sender_kind==="character"&&m.character_id&&<button className="secondary speech-message-button" disabled={p.busy||running||!!p.pending||voiceOpen} onClick={()=>setSpeech({cid:p.conversation.id,mid:m.id,rid:m.character_id!})}>语音播放</button>}{m.model_source?.tool_summary&&<details className="used-context"><summary>{m.model_source.tool_summary.mode.startsWith('native')?'原生联网':'通用联网'} · {m.model_source.tool_summary.counts===null?'次数未知':'搜索 '+(m.model_source.tool_summary.counts.tool_search??0)+' 次 · 抓取 '+(m.model_source.tool_summary.counts.tool_fetch??0)+' 次'}</summary>{m.model_source.tool_summary.sources.map((s,i)=><p key={i}>{s.title} · {s.url}</p>)}<p className="muted">外部资料仅供参考。</p></details>}</>}
          </div>)
        })()}</div>
      </div>)}
      {running&&(p.run?.status==='queued'||p.run?.completed_turns===undefined||p.run.current_turn>p.run.completed_turns)&&<div className="message ai-message"><Avatar role={p.speaker??members[0]}/><div className="message-body"><div className="message-meta"><strong>{p.speaker?.name??members[0]?.name??'角色'}</strong><span className="ai-badge">AI</span></div>{p.partial?(pace.enabled?parts(p.partial):[p.partial]).slice(0,pace.shown).map((text,i)=><div className="bubble typing" key={i}>{text}</div>):<div className="bubble typing"><><span className="typing-dots"><i/><i/><i/></span>{p.run?.status==='queued'?'等待运行…':p.toolPhase||'正在输入…'}</></div>}</div></div>}
      {p.run&&!running&&!pace.waiting&&<div className="run-note">{p.run.status==='completed'?'本轮交流结束':p.run.status==='cancelled'?'已停止 · 未完成回复不会保存':p.run.status==='interrupted'?'运行已中断':'运行失败'}{p.run.error_code&&p.run.status!=='cancelled'?' · '+p.run.error_code:''}{p.run.status==='completed'&&p.run.context_memory_count!==undefined?' · 已发送记忆 '+p.run.context_memory_count+' 条'+(p.run.context_relation_included?'、关系设定':''):''}{p.run.status==='completed'&&p.run.group_memory_deliveries!==undefined?' · 记忆发送合计 '+p.run.group_memory_deliveries+' 条次':''}{p.failedImage&&' · 请重新选择图片并确认发送'}</div>}
      {!!p.infoAudit?.length&&<details className="used-context info-audit"><summary>联网调用记录（最近 {p.infoAudit.length} 条）</summary>{p.infoAudit.map(a=><p key={a.id}>{a.kind==="weather"?"天气":"搜索"} · {a.query} · {a.source} · {a.status==="completed"?"成功":a.error_code||a.status} · {a.elapsed_ms===null?"—":(a.elapsed_ms/1000).toFixed(2)+"s"} · {new Date(a.created_at).toLocaleString()}</p>)}</details>}
      {!running&&!!p.run?.used_contexts?.length&&<details className="used-context"><summary>查看本次使用记忆与关系</summary>{p.run.used_contexts.map(x=><section key={x.turn_index}><strong>第{x.turn_index}轮 · {x.character_name}</strong><pre className="context-preview">{[x.text,x.local_memories.join('\n')].filter(Boolean).join('\n\n')||'无额外资料'}</pre></section>)}<p className="muted">已完成轮次的实际资料快照（含虚构状态，如有）；删除原记忆不会删除历史快照。</p></details>}
    </div>
    {newBelow&&<button className="jump" onClick={()=>{follow.current=true;const el=viewport.current;if(el)el.scrollTop=el.scrollHeight;setNewBelow(false)}}><ArrowDown size={14}/>最新消息</button>}
    {p.error&&<div className="chat-error" role="alert"><span>{p.error}</span>{p.onReconnect&&<button onClick={p.onReconnect} disabled={p.busy}><RefreshCw size={14}/>重新同步</button>}</div>}
    {p.toolReview}
    <div className="composer-stack">
    {!p.demo&&!group&&p.onAttachments&&<AttachmentPicker open={pickerOpen} setOpen={setPickerOpen} key={'attachment-'+p.conversation.id} selected={p.attachments??[]} onChange={p.onAttachments} onBusy={setAttachmentBusy} disabled={!!(p.busy||p.pending||running||p.disabled)}/>}
    {!p.demo&&<div className="more-panel" role="group" aria-label="更多功能" ref={panel} hidden={!more}>
      {!group&&p.onAttachments&&<button className="add-picture" disabled={!!(p.busy||p.pending||running||p.disabled||attachmentBusy||(p.attachments?.length??0)>=4)}
        onClick={()=>{setPickerOpen(true);setMore(false)}}><ImagePlus size={18}/>图片附件</button>}
      <label className="pace-choice">回复节奏
        <select aria-label="回复节奏" value={pace.speed} onChange={e=>pace.choose(e.target.value as keyof typeof speeds)}>
          {Object.entries(speeds).map(([value,title])=><option key={value} value={value}>{title}</option>)}
        </select>
      </label>
      <AutoSpeech onActive={setReading} onAttention={setAttention} key={p.conversation.id} cid={p.conversation.id} group={group} disabled={!!p.disabled} blocked={!!(p.busy||running||p.pending||voiceOpen||speech||infoOpen||attachmentBusy)} wake={(p.run?.id??'')+':'+(p.run?.status??'')+':'+(p.messages.at(-1)?.seq??0)} onRecord={()=>{setMore(false);setVoiceOpen(true)}}/>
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
        onClick={()=>{
          if(toolsOn)p.onToolMode?.('off')
          if(!toolsOn||p.infoPolicy?.mode!=='off')p.onInfoPolicy?.(online?'off':'auto')
        }}>{p.querying?<LoaderCircle className="query-spin" size={19}/>:<Globe size={19}/>}</button>}
      {!p.demo&&!group&&<button className="secondary voice-button" title="录音转文字" aria-label="录音转文字" disabled={p.busy||running||p.pending||p.disabled} onClick={()=>setVoiceOpen(true)}><Mic size={19}/></button>}
      <textarea ref={editor} rows={1} aria-label="输入消息" placeholder={p.mention?'@'+members.find(r=>r.id===p.mention)?.name+' 输入消息…':'输入消息…（Enter 发送，Shift + Enter 换行）'} value={p.draft} maxLength={8000} disabled={p.pending} onChange={e=>p.onDraft(e.target.value)} onKeyDown={e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.nativeEvent.isComposing&&e.keyCode!==229){e.preventDefault();send()}}}/>
      {p.onRetry&&<button className="secondary" disabled={p.busy||running} onClick={p.onRetry}><RefreshCw size={14}/>重试</button>}
      {running?<button className="secondary stop" disabled={p.busy} onClick={p.onStop}><Square size={14} fill="currentColor"/>停止</button>:
      <button className="primary" disabled={!canSend} onClick={send}><Send size={16}/>{p.pending?'确认发送':'发送'}</button>}
    </div>
    </div>
    {speech&&speech.cid===p.conversation.id&&<SpeechPlayer key={speech.mid} rid={speech.rid} cid={speech.cid} mid={speech.mid} onClose={()=>setSpeech(null)}/>}
    {voiceOpen&&<VoiceInput key={p.conversation.id} cid={p.conversation.id} onClose={()=>setVoiceOpen(false)} onInsert={value=>{const next=(p.draft?p.draft+"\n":"")+value;if(next.length>8000)return false;p.onDraft(next);return true}}/>}
    {infoOpen&&<InfoTools onClose={()=>setInfoOpen(false)} onInsert={value=>{const next=(p.draft?p.draft+"\n\n":"")+value;if(next.length>8000){window.alert("插入后超过输入长度限制，请先缩短消息。");return}p.onDraft(next);setInfoOpen(false)}}/>}
  </section>
}
