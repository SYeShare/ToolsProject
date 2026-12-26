import {useCallback,useEffect,useRef,useState} from 'react'
import {Chat} from '../components/Chat'
import {ExchangeDialog} from '../components/ExchangeDialog'
import type {Attachment} from '../components/ImageAttachments'
import {api,ApiError,errorText,streamRun,connect} from '../api/client'
import type {Accepted,Character,Conversation,ConversationDetail,Message,Page,Run,ModelProfile,GroupPreview,ContextPreview,MemoryMode,MemoryPolicy} from '../types'
import {active} from '../types'
export type InfoPolicy={split_read?:boolean;fallback?:boolean;public_pages?:boolean;public_search?:boolean;mode:MemoryMode;revision:number;valid:boolean;expires_at:string|null}
export type InfoAudit={id:string;kind:string;query:string;status:string;source:string;elapsed_ms:number|null;error_code:string|null;created_at:string}
type Approval={attachment_ids?:string[];vision_approval?:string;approved_model_id?:string;approved_model_revision?:number;group_approval?:string;context_approval?:string;include_group_memory?:boolean;auto_context?:boolean}
import {handleEdge,checkEdge} from '../edgeReader'
type Pending=({kind:'send';edge_read?:boolean;page_url?:string;lookup_revision?:number;draftRevision:number;key:string;content:string;maxTurns:number;mention:string}|{kind:'retry';key:string;id:string}) & {approval:Approval}
export function LocalChat({onNetwork,onBudget,input,onDraft,conversation,role,roles,model,groupReady,groupExternal,runtimeBlocked,onManageMembers,onRun,onUsage,onNavLock}:{
  onNetwork:()=>void
  onBudget:()=>void
  input:{text:string;revision:number}
  onDraft:(text:string,submittedRevision?:number)=>void
  conversation:Conversation;role?:Character;roles:Character[];model?:ModelProfile;groupReady?:boolean;groupExternal?:boolean;runtimeBlocked?:boolean;onManageMembers?:()=>void;onRun:(r:Run|null)=>void;onUsage:()=>void;onNavLock:(locked:boolean)=>void}){
  const [messages,setMessages]=useState<Message[]>([])
  const [run,setRun]=useState<Run|null>(null)
  const {text:draft,revision:draftRevision}=input
  const [attachments,setAttachments]=useState<Attachment[]>([])
  useEffect(()=>setAttachments([]),[conversation.id])
  const [toolPhase,setToolPhase]=useState('')
  const probingEdge=useRef(false)
  const edgeRun=useRef('')
  const [infoPolicy,setInfoPolicy]=useState<InfoPolicy|null>(null)
  const [infoAudit,setInfoAudit]=useState<InfoAudit[]>([])
  useEffect(()=>{const c=new AbortController();setInfoPolicy(null);void Promise.all([api<InfoPolicy>('/conversations/'+conversation.id+'/info-policy',{signal:c.signal}),api<{items:InfoAudit[]}>('/conversations/'+conversation.id+'/info-audit',{signal:c.signal})]).then(([p,a])=>{if(!c.signal.aborted){setInfoPolicy(p);setInfoAudit(a.items)}}).catch(()=>{});return()=>c.abort()},[conversation.id])
  useEffect(()=>{
    if(!infoPolicy?.valid||!infoPolicy.expires_at)return
    const timer=window.setTimeout(()=>setInfoPolicy(p=>p===infoPolicy?{...p,valid:false}:p),
      Math.max(0,Date.parse(infoPolicy.expires_at)-Date.now()))
    return ()=>window.clearTimeout(timer)
  },[infoPolicy])
  async function changeInfo(mode:MemoryMode,split=false){
    if(busyRef.current||pendingRef.current||active(run))return
    setWorking(true);onNavLock(true);setError('')
    try{const current=await api<InfoPolicy>(root+'/info-policy');if(mode==='auto'&&!window.confirm((split?'开启长文自动分段，最多保留 40000 字符。超长时前文分段交给当前模型提炼，再结合末段原文回答，每篇最多额外调用 5 次，可能增加费用。':'')+'允许本会话的角色按需联网 7 天？'+(group?'':'私聊发送单条公开 HTTPS 链接时，已连接的 Edge 优先用登录状态读取知乎回答。未连接、读取失败或其他网页由 DeepSeek 阅读，失败后可从本机访问站点（对方可见出口 IP），再用原网址搜索摘要。标准两行知乎分享会改用分享标题、作者和回答编号搜索。最多消耗 4 次额度，抓取和搜索可能分别计费。遇到 Fake-IP 时将域名交给 Google 公共 DNS 复核。正文节选发给角色模型。请勿发送私密链接。')+'搜索仅用当前消息的公开问题（可能含整条）或城市查询公开资料。自动跟随时，官方 DeepSeek 使用发言模型的密钥搜索，群聊取首位发言者。天气也可使用 Open-Meteo。查询可能另计费。角色、历史和记忆不会发给搜索服务。再次点击地球即可关闭。'))return;setInfoPolicy(await api<InfoPolicy>(root+'/info-policy',{method:'PATCH',body:{mode,split_read:!group&&split&&mode==='auto',share_title:!group&&mode==='auto',fallback:!group&&mode==='auto',public_pages:!group&&mode==='auto',public_search:mode==='auto',expected_revision:current.revision,confirm:true}}))}catch(e){setError(errorText(e))}finally{setWorking(false);onNavLock(false)}
  }
  const preferenceKey='cyberlife.memory.preview.'+conversation.id
  const [policy,setPolicy]=useState<MemoryPolicy>({mode:'off',revision:0,valid:false,configured:false})
  const useContext=policy.mode==='confirm'
  const automatic=policy.mode==='auto'&&(conversation.kind==='group'?!!groupExternal:model?.provider==='openai_compatible')
  async function changePolicy(mode:MemoryMode,forSend=false){
    if(busyRef.current||pendingRef.current||active(run))return
    setWorking(true);onNavLock(true);setError('')
    try{
      const current=await api<MemoryPolicy>(root+'/memory-policy')
      if(forSend){
        setPolicy(current)
        if(current.mode!=='auto'){setError('记忆策略已变更，请核对后发送');return false}
        if(current.valid)return true
      }
      let approval_token:string|undefined
      if(mode==='auto'){
        const preview=await api<{approval_token:string;revision:number;targets:{character:string;model:string;base_url:string;provider:string;history_from_seq:number}[]}>(root+'/memory-policy/preview',{method:'POST',body:{}})
        const targets=preview.targets.map(t=>t.character+' → '+t.model+' · '+(t.base_url||'本地 Mock')+' · 历史起点 '+t.history_from_seq).join('\n')
        if(!window.confirm((forSend?'确认后将继续本次发送或重试。\n':'')+'启用本会话自动授权？以后由你点击发送或重试时，无需再次确认。\n'+targets+'\n\n授权包括当前及以后已审核的本会话记忆'+(group?'（按成员可见范围），本次群聊前序回复':'与启用的用户关系设定')+'、角色设定、可见聊天历史及当前消息。回复可能转述资料。每次群聊最多10轮，仍受模型预算限制。HTTP 地址为明文，可能产生费用。授权跨重启保留，可切换策略撤销；本会话会记住已确认的服务地址和群聊组合，切回时无需再次确认。修改角色内容或成员后需重新确认，关闭或切换到逐次确认将清除本会话自动授权，角色记忆可在长期记忆页撤回。不会授权主动任务或外部渠道。'))return
        if(preview.revision!==current.revision)throw new Error('策略已变化，请重试')
        approval_token=preview.approval_token
      }
      const saved=await api<MemoryPolicy>(root+'/memory-policy',{method:'PATCH',body:{mode,expected_revision:current.revision,approval_token}})
      setPolicy(saved)
      try{localStorage.removeItem(preferenceKey)}catch{}
      return saved.valid
    }catch(e){setError(errorText(e))}
    finally{setWorking(false);onNavLock(false)}
  }
  const [contextReview,setContextReview]=useState<{preview:ContextPreview;operation:Pending}|null>(null)
  const [groupReview,setGroupReview]=useState<{preview:GroupPreview;operation:Pending}|null>(null)
  const group=conversation.kind==='group'
  const grantKey='cyberlife.text.v1.'+conversation.id
  const scope=JSON.stringify([policy.revision,conversation.revision,conversation.member_ids.map(id=>[id,roles.find(r=>r.id===id)?.revision]),model?.id,model?.revision])
  function readGrant(){
    try{return localStorage.getItem(grantKey)}catch{return null}
  }
  const [grant,setGrant]=useState(readGrant)
  useEffect(()=>{
    const sync=()=>setGrant(readGrant())
    window.addEventListener('storage',sync)
    return ()=>window.removeEventListener('storage',sync)
  },[grantKey])
  function revokeText(){
    try{localStorage.removeItem(grantKey);setGrant(null)}
    catch{setError('无法清除浏览器授权，请检查浏览器存储设置。')}
  }
  function confirmText(message:string,plan='private'){
    const value=scope+'|'+plan
    if(plan&&readGrant()===value)return true
    const note=plan?'本浏览器会记住此会话的普通文字发送和重试授权，仅切换同服务地址模型且发送范围不变时沿用，角色内容、服务地址或群聊计划改变后重新确认。可在聊天顶部撤销。':'仅确认本次发送。'
    if(!window.confirm(message+'\n\n'+note+'不授权额外记忆、图片或工具。是否继续？'))return false
    if(plan){
      try{localStorage.setItem(grantKey,value);setGrant(value)}
      catch{setGrant(null)}
    }
    return true
  }
  const [exchangeOpen,setExchangeOpen]=useState(false)
  const [maxTurns,setMaxTurns]=useState(group?3:1)
  const [mention,setMention]=useState('')
  const committed=useRef(new Set<string>())
  const [partial,setPartial]=useState('')
  const [error,setError]=useState('')
  const [busy,setBusy]=useState(true)
  const [ready,setReady]=useState(false)
  const [cursor,setCursor]=useState<number|null>(null)
  const [rejected,setRejected]=useState<Extract<Pending,{kind:'send'}>|null>(null)
  const [pending,setPending]=useState<Pending|null>(null)
  const pendingRef=useRef<Pending|null>(null)
  const busyRef=useRef(true)
  const lifecycle=useRef<AbortController|null>(null)
  const stream=useRef<AbortController|null>(null)
  const revision=useRef(0)
  const root='/conversations/'+conversation.id
  const setCurrent=useCallback((r:Run|null)=>{setRun(r);onRun(r)},[onRun])
  const setOperation=(v:Pending|null)=>{pendingRef.current=v;setPending(v);if(v!==null)onNavLock(true)}
  function setWorking(v:boolean){busyRef.current=v;setBusy(v)}
  const loadHistory=useCallback(async(signal?:AbortSignal)=>{
    const result=await api<Page<Message,number>>(root+'/messages?limit=50',{signal})
    if(signal?.aborted)return
    committed.current=new Set(result.items.filter(m=>m.run_id&&m.turn_index).map(m=>m.run_id+':'+m.turn_index))
    setMessages(result.items);setCursor(result.next_cursor)
  },[root])
  const subscribe=useCallback((id:string)=>{
    stream.current?.abort()
    const c=new AbortController();stream.current=c
    const version=++revision.current
    const valid=()=>!c.signal.aborted&&revision.current===version
    setPartial('');setToolPhase('')
    void (async()=>{
      try{
        await streamRun(id,c.signal,event=>{
          if(!valid())return
          const turn=event.turn_index??1
          const key=id+':'+turn
          if(event.name==='tool.progress'){
            if(event.phase==='edge'){
              setToolPhase('正在获取 Edge 中的知乎回答…')
              if(edgeRun.current===id){
                edgeRun.current=''
                void handleEdge(id,c.signal)
              }
              return
            }
            if(event.phase?.startsWith('article:')||event.phase==='integrate'){
              setToolPhase(event.phase==='integrate'?'正在整合分段笔记与末段原文…':'正在分段阅读 '+event.phase.slice(8)+'…')
              return
            }
            const searching=event.phase==='searching'
            setToolPhase(searching?'正在获取联网资料…':event.phase==='failed'?'查询未完成，正在回复…':'已获取资料，正在回复…')
            if(!searching)void api<{items:InfoAudit[]}>(root+'/info-audit',{signal:c.signal})
              .then(a=>{if(valid())setInfoAudit(a.items)}).catch(()=>{})
          }
          if(event.name==='message.delta'&&!committed.current.has(key)){setToolPhase('');setPartial(old=>old+(event.delta??''))}
          if(event.name==='run.started')setRun(old=>{if(!old||old.id!==id)return old;return {...old,status:'running'}})
          if(event.name==='turn.started'&&!committed.current.has(key)){
            setPartial('')
            setRun(old=>{if(!old||old.id!==id)return old;return {...old,current_turn:turn,current_character_id:event.character_id,status:'running'}})
          }
          if(event.name==='message.committed'){
            committed.current.add(key)
            if(event.message&&event.message.run_id===id){
              const message=event.message
              setMessages(old=>old.some(m=>m.id===message.id)?old:[...old,message].sort((a,b)=>a.seq-b.seq))
            }
            setPartial('')
            setRun(old=>{if(!old||old.id!==id)return old;return {...old,completed_turns:Math.max(old.completed_turns??0,turn)}})
            onUsage()
          }
        })
        if(!valid())return
        const snapshot=await api<Run>('/runs/'+id,{signal:c.signal})
        if(!valid())return
        await loadHistory(c.signal)
        if(!valid())return
        setCurrent(snapshot);setPartial('');onUsage()
        if(active(snapshot))setError('事件流提前结束，请重新同步。')
      }catch(e){if(valid()){setPartial('');setError('连接中断：'+errorText(e)+'。请重新同步；不会重复提交消息。')}}
    })()
  },[loadHistory,onUsage,setCurrent])
  const synchronize=useCallback(async()=>{
    stream.current?.abort();revision.current++
    lifecycle.current?.abort()
    const c=new AbortController();lifecycle.current=c
    setWorking(true);setReady(false);setError('');setPartial('')
    try{
      await connect(c.signal)
      const detail=await api<ConversationDetail>(root,{signal:c.signal})
      let loadedPolicy=await api<MemoryPolicy>(root+'/memory-policy',{signal:c.signal})
      let legacy=false
      try{legacy=localStorage.getItem(preferenceKey)==='1'}catch{}
      if(!loadedPolicy.configured&&legacy){
        loadedPolicy=await api<MemoryPolicy>(root+'/memory-policy',{method:'PATCH',body:{mode:'confirm',expected_revision:loadedPolicy.revision},signal:c.signal})
      }
      await loadHistory(c.signal)
      if(c.signal.aborted)return
      setPolicy(loadedPolicy);setCurrent(detail.latest_run);setReady(true);onUsage()
      if(active(detail.latest_run)&&detail.latest_run)subscribe(detail.latest_run.id)
    }catch(e){if(!c.signal.aborted)setError(errorText(e))}
    finally{if(!c.signal.aborted)setWorking(false)}
  },[root,loadHistory,onUsage,setCurrent,subscribe,preferenceKey])
  useEffect(()=>{void synchronize();return()=>{lifecycle.current?.abort();stream.current?.abort();revision.current++;onNavLock(false)}},[synchronize,onNavLock])
  // Scheduled local texts do not have run/SSE events. Poll only new texts, preserving older pages.
  const lastSeq=useRef(0)
  useEffect(()=>{lastSeq.current=messages.length?messages[messages.length-1].seq:0},[messages])
  useEffect(()=>{
    if(!ready||active(run))return
    const c=new AbortController()
    let reading=false
    const timer=setInterval(async()=>{
      if(reading||busyRef.current||pendingRef.current)return
      reading=true
      const version=revision.current
      try{
        const r=await api<{items:Message[]}>(root+'/scheduled-messages?after_seq='+lastSeq.current,{signal:c.signal})
        if(!c.signal.aborted&&!busyRef.current&&version===revision.current&&r.items.length){setMessages(old=>[...old,...r.items.filter(m=>!old.some(x=>x.id===m.id))].sort((a,b)=>a.seq-b.seq));const detail=await api<ConversationDetail>(root,{signal:c.signal});if(!c.signal.aborted&&!busyRef.current&&version===revision.current&&detail.latest_run?.proactive){setCurrent(detail.latest_run);if(active(detail.latest_run))subscribe(detail.latest_run.id);onUsage()}}
      }catch{}finally{reading=false}
    },2000)
    return()=>{c.abort();clearInterval(timer)}
  },[ready,run?.status,root,setCurrent,subscribe,onUsage])
  // Publish live state to the right-hand panel without issuing another request.
  useEffect(()=>{onRun(run)},[run,onRun])
  async function dispatch(operation:Pending){
    if(busyRef.current)return
    setWorking(true);setOperation(operation);setRejected(null);setError('')
    try{
      const result=await api<Accepted>(operation.kind==='send'?root+'/messages':'/runs/'+operation.id+'/retry',{method:'POST',body:operation.kind==='send'?{client_message_id:operation.key,lookup_revision:operation.lookup_revision,edge_read:operation.edge_read,page_url:operation.page_url,content:operation.content,max_turns:operation.maxTurns,mention_ids:operation.mention?[operation.mention]:[],...operation.approval}:{client_request_id:operation.key,...operation.approval}})
      edgeRun.current=operation.kind==='send'&&operation.edge_read?result.run_id:''
      setOperation(null)
      if(operation.kind==='send'){
        // 预览和查询期间仍可编辑。只清空这次实际提交的草稿版本。
        onDraft('',operation.draftRevision)
        setAttachments([])
      }
      setCurrent({id:result.run_id,conversation_id:conversation.id,status:result.status,current_turn:0,max_turns:result.max_turns??1,completed_turns:0,error_code:null})
      // Accepted writes are never repeated merely because a history read failed.
      try{await loadHistory()}catch(e){setError('已受理，但历史读取失败：'+errorText(e))}
      subscribe(result.run_id);onUsage()
    }catch(e){
      if(e instanceof ApiError&&e.status>=400&&e.status<500){setOperation(null);if(operation.kind==='send')setRejected(operation);setError(e.code+'：'+e.message);if(operation.approval.auto_context){try{setPolicy(await api<MemoryPolicy>(root+'/memory-policy'))}catch{}}}
      else setError('请求结果未知：'+errorText(e)+'。确认发送/重试将复用同一幂等键；也可重新同步。')
    }finally{setWorking(false);onNavLock(pendingRef.current!==null)}
  }
  async function approval():Promise<Approval|null>{
    if(automatic){
      if(!policy.valid&&!await changePolicy('auto',true))return null
      return {auto_context:true}
    }
    if(group){if(!groupReady){setError('群成员或模型不可用，请管理成员');return null}return {}}
    if(!model||!model.enabled){setError('当前模型不可用，请在设置中启用或更换模型');return null}
    if(model.provider==='mock')return {}
    if(!useContext&&!confirmText('将角色设定、本会话历史及当前消息发送至 '+model.base_url+'（'+model.model_name+'）。可能产生费用，停止后也可能计费。'+(model.base_url.startsWith('http:')?'HTTP 明文传输，仅限已信任局域网。':'')))return null
    return {approved_model_id:model.id,approved_model_revision:model.revision}
  }
  async function confirmGroup(operation:Pending){
    if(!groupReady){setError('群成员或模型不可用，请管理成员');return}
    setWorking(true);onNavLock(true);setError('')
    let approved=false,reviewing=false
    try{
      const preview=await api<GroupPreview>(operation.kind==='send'?root+'/preview':'/runs/'+operation.id+'/retry/preview',{
        method:'POST',body:operation.kind==='send'?{client_message_id:operation.key,content:operation.content,max_turns:operation.maxTurns,mention_ids:operation.mention?[operation.mention]:[],include_group_memory:useContext}:{client_request_id:operation.key,include_group_memory:useContext}
      })
      if(useContext&&preview.requires_confirmation){setGroupReview({preview,operation});reviewing=true;return}
      const lines=preview.turns.map((t,i)=>(i+1)+'. '+t.character_name+' → '+t.model_label+' / '+t.model_name+(t.provider==='mock'?'（本地）':' · '+t.base_url+(t.base_url.startsWith('http:')?'（HTTP 明文）':'')+' · 版本 '+t.model_revision+' · 历史起点 '+t.history_from_seq+(useContext?'\n本轮记忆 '+t.memory_count+' 条\n'+(t.context_text||'无额外资料'):'')))
      if(preview.requires_confirmation&&!confirmText('确认本次群聊发言计划？\n'+lines.join('\n')+'\n\n外部请求最多 '+preview.external_requests+' 次，最大输出合计 '+preview.max_external_output_tokens+' Token。将发送对应角色设定、可见群聊历史、当前消息及前序角色回复；不同供应商可能收到彼此回复。不读取其他私聊。新成员直接历史受限，但其他角色可能转述旧消息。输入量和真实金额未知；预算不足可能提前停止，取消也可能计费。',preview.text_scope??'')){
        return
      }
      operation.approval={group_approval:preview.approval_token,include_group_memory:useContext}
      approved=true
    }catch(e){setError('群聊计划获取失败：'+errorText(e)+'，请重新同步或刷新配置。')}
    finally{if(!reviewing){setWorking(false);if(!approved)onNavLock(false)}}
    if(approved)await dispatch(operation)
  }
  function closeGroup(approved:boolean){
    const review=groupReview
    setGroupReview(null);setWorking(false)
    if(approved&&review){
      review.operation.approval={group_approval:review.preview.approval_token,include_group_memory:true}
      void dispatch(review.operation)
    }else onNavLock(false)
  }
  async function previewContext(operation:Pending){
    setWorking(true);onNavLock(true);setError('')
    let reviewing=false
    try{
      const preview=await api<ContextPreview>(operation.kind==='send'?root+'/preview':'/runs/'+operation.id+'/retry/preview',{
        method:'POST',body:operation.kind==='send'?{client_message_id:operation.key,content:operation.content,max_turns:1,mention_ids:[]}:{client_request_id:operation.key}
      })
      if(preview.model_id!==operation.approval.approved_model_id||preview.model_revision!==operation.approval.approved_model_revision){
        setError('模型配置已变化，请重新同步并确认。');return
      }
      setContextReview({preview,operation});reviewing=true
    }catch(e){setError('额外上下文预览失败：'+errorText(e))}
    finally{if(!reviewing){setWorking(false);onNavLock(false)}}
  }
  function closeContext(approved:boolean){
    const review=contextReview
    setContextReview(null);setWorking(false)
    if(approved&&review){
      review.operation.approval={...review.operation.approval,context_approval:review.preview.context_approval}
      void dispatch(review.operation)
    }else onNavLock(false)
  }
  async function sendPrepared(content:string,page_url?:string){
    const a=await approval();if(!a)return
    const eligible=!group&&infoPolicy?.valid&&infoPolicy.fallback&&/https:\/\/www\.zhihu\.com\/question\/\d+\/answer\/\d+/.test(content)&&!content.startsWith('【浏览器摘录】')
    let connected=false
    if(eligible){
      if(probingEdge.current)return
      probingEdge.current=true
      setWorking(true);onNavLock(true)
      try{connected=await checkEdge()}
      finally{probingEdge.current=false;setWorking(false);onNavLock(false)}
    }
    const op:Pending={kind:'send',edge_read:connected,draftRevision,page_url,lookup_revision:!content.startsWith('【浏览器摘录】')&&infoPolicy?.valid&&infoPolicy.public_search?infoPolicy.revision:undefined,key:crypto.randomUUID(),content,maxTurns:group?maxTurns:1,mention:group?mention:'',approval:a}
    if(a.auto_context)void dispatch(op)
    else if(group)void confirmGroup(op)
    else if(useContext&&model?.provider==='openai_compatible')void previewContext(op)
    else void dispatch(op)
  }
  async function sendImages(){
    if(group){setError('图片附件仅支持私聊');return}
    if(!model){setError('当前模型不可用，请检查配置');return}
    const ids=attachments.map(a=>a.asset_id),key=crypto.randomUUID(),content=draft
    setWorking(true);onNavLock(true);setError('')
    let op:Pending|null=null
    try{
      const p=await api<{approval_token:string;local_only:boolean;endpoint?:string;model_name?:string;token_reservation?:number;output_limit?:number;assets:{asset_id:string;width:number;height:number;sha256:string;bytes:number}[]}>(root+'/preview',{method:'POST',body:{client_message_id:key,content,attachment_ids:ids,max_turns:1}})
      const scope='本条不使用历史消息、历史图片、额外记忆或联网查询，会话策略保持不变。'
      const target=p.local_only
        ?'确认本地 Mock 附件消息？仅模拟接收，不识别图像，不外发。'
        :'确认向 '+p.endpoint+'（'+p.model_name+'）发送当前角色设定、当前文字及下列图片？图片费用未知。按配置上下文预留 '+p.token_reservation+' Token，最大输出 '+p.output_limit+' Token，实际收费由供应商决定。停止后也可能计费。'
      const images=p.assets.map(a=>a.width+'×'+a.height+' · '+a.bytes+' 字节 · '+a.sha256.slice(0,12))
      if(!window.confirm([target,scope,...images].join('\n')))return
      op={kind:'send',draftRevision,key,content,maxTurns:1,mention:'',approval:{attachment_ids:ids,vision_approval:p.approval_token}}
    }catch(e){setError(errorText(e))}finally{setWorking(false);if(!op)onNavLock(false)}
    if(op)await dispatch(op)
  }
  function send(pageUrl?:string){
    if(busyRef.current||active(run)||!ready||runtimeBlocked)return
    if(pendingRef.current){if(pendingRef.current.kind==='send')void dispatch(pendingRef.current);return}
    if(draft.trim()){if(attachments.length)void sendImages();else void sendPrepared(draft,pageUrl)}
  }
  async function retry(){
    if(busyRef.current||active(run)||!ready||runtimeBlocked)return
    if(pendingRef.current){if(pendingRef.current.kind==='retry')void dispatch(pendingRef.current);return}
    if(run&&(run.status==='failed'||run.status==='interrupted')){const a=await approval();if(a){const op:Pending={kind:'retry',key:crypto.randomUUID(),id:run.id,approval:a};if(a.auto_context)void dispatch(op);else if(group)void confirmGroup(op);else if(useContext&&model?.provider==='openai_compatible')void previewContext(op);else void dispatch(op)}}
  }
  async function stop(){
    if(!run||!active(run)||busyRef.current)return
    setWorking(true);onNavLock(true)
    try{
      const result=await api<Run>('/runs/'+run.id+'/cancel',{method:'POST',body:{}})
      stream.current?.abort();revision.current++;setPartial('');setCurrent(result)
      await loadHistory();onUsage()
    }catch(e){setError('停止结果未确认：'+errorText(e)+'，请重新同步。')}
    finally{setWorking(false);onNavLock(pendingRef.current!==null)}
  }
  async function older(){
    if(cursor===null||busyRef.current)return
    setWorking(true)
    try{
      const result=await api<Page<Message,number>>(root+'/messages?limit=50&before_seq='+cursor)
      setMessages(old=>{const ids=new Set(old.map(x=>x.id));return [...result.items.filter(x=>!ids.has(x.id)),...old]})
      setCursor(result.next_cursor)
    }catch(e){setError(errorText(e))}finally{setWorking(false)}
  }
  async function exportHistory(){
    try{
      const data=await api<unknown>(root+'/export')
      const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}))
      const a=document.createElement('a');a.href=url;a.download='cyberlife-'+conversation.id+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)
    }catch(e){setError(errorText(e))}
  }
  function openExchange(){if(busyRef.current||pendingRef.current||active(run)||!ready||!groupReady||groupExternal||runtimeBlocked)return;setExchangeOpen(true);onNavLock(true)}
  function closeExchange(){setExchangeOpen(false);onNavLock(false);void synchronize()}
  async function acceptExchange(result:Accepted){setWorking(true);setExchangeOpen(false);setCurrent({id:result.run_id,conversation_id:conversation.id,status:result.status,current_turn:0,max_turns:result.max_turns??3,completed_turns:0,error_code:null,role_exchange:true});try{await loadHistory()}catch(e){setError("交流已受理，历史读取失败："+errorText(e))}subscribe(result.run_id);onUsage();setWorking(false);onNavLock(false)}
  const failed=run?.status==='failed'||run?.status==='interrupted'
  const failedImage=failed&&!!run&&(run.vision??messages.some(m=>m.id===run.trigger_message_id&&!!m.attachments?.length))
  const canRetry=ready&&(pending?.kind==='retry'||(
    !pending&&failed&&run&&!failedImage&&!run.proactive&&!run.role_exchange&&
    !run.turn_metrics?.some(t=>t.tool_mode&&t.tool_mode!=='off')
  ))
  // Hide only the submitted revision. The first edit creates a separate draft.
  const composingNext=pending?.kind==='send'&&busy&&pending.draftRevision===draftRevision
  const previous=pending?.kind==='send'&&!busy?pending:rejected
  return <><Chat onNetwork={onNetwork} onBudget={onBudget} querying={active(run)&&toolPhase.includes("正在获取")} onRevokeText={policy.mode==='off'&&grant?.startsWith(scope+'|')?revokeText:undefined} onExchange={group&&!groupExternal?openExchange:undefined} attachments={attachments} onAttachments={setAttachments} toolPhase={toolPhase} infoPolicy={infoPolicy??undefined} infoAudit={infoAudit} onInfoPolicy={(mode,split)=>void changeInfo(mode,split)} memoryPolicy={(group?groupExternal:model?.provider==='openai_compatible')?policy:undefined} onMemoryPolicy={mode=>void changePolicy(mode)} maxTurns={maxTurns} onTurns={group?setMaxTurns:undefined} mention={mention} onMention={group?setMention:undefined}
    onManageMembers={onManageMembers} external={group?groupExternal:model?.provider==='openai_compatible'} conversation={conversation} roles={roles} messages={messages} run={run} draft={composingNext?'':draft} onDraft={onDraft} onSend={send} onStop={()=>void stop()} busy={busy||exchangeOpen} disabled={!ready||runtimeBlocked||(group?!groupReady:!model?.enabled||!role?.enabled||!!role.archived_at)||pending?.kind==='retry'} pending={pending!==null} partial={partial} speaker={roles.find(r=>r.id===run?.current_character_id)??role} error={error}
    previousText={previous&&previous.draftRevision!==draftRevision?previous.content:undefined}
    onReconnect={()=>{if(pendingRef.current){if(!window.confirm('重新读取服务端状态，不会自动重发。确认放弃当前待确认请求的重试键？'))return;setOperation(null);onNavLock(false)}void synchronize()}}
    onRetry={canRetry?retry:undefined} failedImage={failedImage} onExport={()=>void exportHistory()} onOlder={()=>void older()} hasOlder={cursor!==null}/>
    {exchangeOpen&&<ExchangeDialog root={root} roles={conversation.member_ids.map(id=>roles.find(r=>r.id===id)).filter((r):r is Character=>!!r)} policyOff={policy.configured&&policy.mode==='off'} onClose={closeExchange} onAccepted={acceptExchange}/>}
    {groupReview&&<div className="modal-backdrop"><section className="modal" role="dialog" aria-modal="true" aria-label="群聊记忆确认"><h2>确认群聊发言与记忆</h2><p>外部请求最多 {groupReview.preview.external_requests} 次，输出合计最多 {groupReview.preview.max_external_output_tokens} Token。</p><p className="muted">发送角色设定、可见群聊历史、当前消息和前序角色回复，以及下列逐轮资料。供应商可能收到彼此回复；新成员仍可能通过转述间接获知旧内容。可能计费；HTTP 为明文。取消不发送。</p><div className="context-preview">{groupReview.preview.turns.map((t,i)=><section key={i}><strong>{i+1}. {t.character_name} → {t.model_label} / {t.model_name}</strong><p>{t.base_url||'本地 Mock'} · 历史起点 {t.history_from_seq}</p><p>记忆 {t.memory_count} 条</p><pre className="context-preview">{t.context_text||'无额外资料'}</pre></section>)}</div><div className="modal-actions"><button onClick={()=>closeGroup(false)}>取消</button><button className="primary" onClick={()=>closeGroup(true)}>确认群聊并发送</button></div></section></div>}
    {contextReview&&<div className="modal-backdrop"><section className="modal" role="dialog" aria-modal="true" aria-label="额外上下文确认"><h2>确认本次记忆与关系资料</h2><p>发送至 {contextReview.preview.base_url} · {contextReview.preview.model_name}</p><p>匹配记忆：{contextReview.preview.memory_count} 条 · 关系：{contextReview.preview.relation_included?"已包含":"无"}</p><p className="muted">本次将发送角色设定、本会话历史、当前消息及以下额外资料。可能产生费用，取消已发请求也可能计费；HTTP 网关为明文传输。取消此预览不会发送消息。模型回复可能转述资料并保留在历史中。</p><pre className="context-preview">{contextReview.preview.context_text||"本次没有匹配的记忆或启用的关系，不增加资料。请检查是否选中同一私聊、记忆是否已启用，也可尝试直接询问记忆中的主题。"}</pre><div className="modal-actions"><button onClick={()=>closeContext(false)}>取消</button><button className="primary" onClick={()=>closeContext(true)}>确认上下文并发送</button></div></section></div>}
  </>
}
