import {useEffect,useRef,useState} from 'react'
import {api,errorText} from '../api/client'

type Platform='qq'|'x'|'bilibili'
type Mode='mock'|'manual'|'x_api'
type Config={platform:Platform;mode:Mode;label:string;account_id:string;destination:string;enabled:boolean;allow_read:boolean;allow_write:boolean}
type Account={id:string;platform:Platform;mode:Mode;external_account_id:string;enabled:number;allow_read:number;allow_write:number;daily_read:number;daily_write:number;revision:number;reads:number;writes:number;auth_state:string;credential_ref:string|null}
type Binding={character_id:string;character_revision:number}
type Character={id:string;name:string;enabled:number;archived_at:string|null;revision:number}
type Channel=Omit<Config,'enabled'|'allow_read'|'allow_write'>&{id:string;revision:number;enabled:number;allow_read:number;allow_write:number;account_policy_id:string;binding:Binding|null}
type Event={id:string;external_id:string;actor_id:string;destination:string;content:string;source:string;received_at:string;channel_revision:number;qq_event_type:string|null;qq_message_id:string|null;qq_event_at:string|null;qq_expires_at:string|null}
type Draft={id:string;channel_id:string;channel_revision:number;current_channel_revision:number;platform:Platform;mode:Mode;account_id:string;destination:string;title:string;content:string;send_text:string;source_id:string|null;status:string;revision:number;review_digest:string;approved_until:string|null;external_id:string|null;error_code:string|null;resolution_note:string|null;qq_reply_preview:{simulation:boolean;method:string;path:string;body:{content:string;msg_type:number;msg_id:string;msg_seq:number}}|null;qq_expires_at:string|null}
const platforms={qq:'QQ',x:'X',bilibili:'B站'}
const modes={mock:'本地模拟',manual:'手工草稿',x_api:'官方API（待实网验收）'}
const statuses:Record<string,string>={pending:'待审核',approved:'已批准',rejected:'已拒绝',sending:'发送中',sent:'发送完成',failed:'失败',unknown:'结果未知',confirmed_sent:'人工确认已发送',confirmed_failed:'人工确认失败',manual_done:'手工提交已标记'}
const fresh=():Config=>({platform:'qq',mode:'mock',label:'QQ 模拟渠道',account_id:'mock-bot',destination:'mock-target',enabled:false,allow_read:false,allow_write:false})
const cfg=(c:Channel):Config=>({platform:c.platform,mode:c.mode,label:c.label,account_id:c.account_id,destination:c.destination,enabled:!!c.enabled,allow_read:!!c.allow_read,allow_write:!!c.allow_write})
const date=(v:string|null)=>v?new Date(v).toLocaleString('zh-CN',{hour12:false}):'—'

export function ChannelsPage({reviewPage,paused,onReview}:{reviewPage:boolean;paused:boolean;onReview:()=>void}){
  const [channels,setChannels]=useState<Channel[]>([])
  const [accounts,setAccounts]=useState<Account[]>([])
  const [characters,setCharacters]=useState<Character[]>([])
  const [accountEdit,setAccountEdit]=useState<Account|null>(null)
  const [bindingEdit,setBindingEdit]=useState<{channel:Channel;role:string}|null>(null)
  const [drafts,setDrafts]=useState<Draft[]>([])
  const [events,setEvents]=useState<Event[]>([])
  const [selected,setSelected]=useState('')
  const [loaded,setLoaded]=useState(false)
  const [tokenConfigured,setTokenConfigured]=useState(false)
  const [editing,setEditing]=useState<Channel|null|undefined>(undefined)
  const [form,setForm]=useState<Config>(fresh)
  const [draftForm,setDraftForm]=useState<{id:string;channel_id:string;title:string;content:string;source_id:string|null;revision?:number}|null>(null)
  const [resolution,setResolution]=useState<{draft:Draft;decision:string;note:string}|null>(null)
  const [actor,setActor]=useState('mock-user')
  const [eventId,setEventId]=useState('sample-1')
  const [eventText,setEventText]=useState('你好，这是本地模拟消息。')
  const [postId,setPostId]=useState('')
  const [qqKind,setQQKind]=useState<'private'|'group'>('group')
  const [qqId,setQQId]=useState<string>(()=>crypto.randomUUID())
  const [qqTime,setQQTime]=useState(()=>new Date().toISOString())
  const [qqScenario,setQQScenario]=useState<'normal'|'tampered'|'stale_signature'>('normal')
  const [error,setError]=useState('')
  const [notice,setNotice]=useState('')
  const [busy,setBusy]=useState(false)
  const lock=useRef(false),alive=useRef(true),key=useRef('')
  const channel=channels.find(c=>c.id===selected)
  async function reload(){
    const [c,d,a,r]=await Promise.all([api<{items:Channel[];x_token_configured:boolean}>('/channels'),api<{items:Draft[]}>('/outbox'),api<{items:Account[]}>('/channel-accounts'),api<{items:Character[]}>('/characters')])
    if(alive.current){setChannels(c.items);setDrafts(d.items);setAccounts(a.items);setCharacters(r.items);setTokenConfigured(c.x_token_configured);setLoaded(true);setSelected(old=>c.items.some(x=>x.id===old)?old:c.items[0]?.id??'')}
  }
  useEffect(()=>{alive.current=true;void reload().catch(e=>{if(alive.current)setError(errorText(e))});return()=>{alive.current=false}},[])
  useEffect(()=>{
    const c=new AbortController()
    setEvents([])
    if(selected)void api<{items:Event[]}>('/channels/'+selected+'/inbox',{signal:c.signal}).then(r=>{if(!c.signal.aborted)setEvents(r.items)}).catch(e=>{if(!c.signal.aborted)setError(errorText(e))})
    return()=>c.abort()
  },[selected,channel?.revision])
  async function action(fn:()=>Promise<void>){
    if(lock.current)return
    lock.current=true;setBusy(true);setError('');setNotice('')
    try{await fn();await reload()}catch(e){if(alive.current)setError(errorText(e));try{await reload()}catch{}}finally{lock.current=false;if(alive.current)setBusy(false)}
  }
  function edit(c:Channel|null){key.current=crypto.randomUUID();setForm(c?cfg(c):fresh());setEditing(c);setError('')}
  function platform(p:Platform){
    setForm({...fresh(),platform:p,mode:p==='bilibili'?'manual':'mock',label:platforms[p]+' 渠道',destination:p==='qq'?'mock-target':'public'})
  }
  function saveChannel(){if(editing===undefined)return;const c=editing;void action(async()=>{
    const row=await api<Channel>('/channels'+(c?'/'+c.id:''),{method:c?'PATCH':'POST',body:c?{expected_revision:c.revision,config:form}:{id:key.current,config:form}})
    setEditing(undefined);setSelected(row.id)
  })}
  function toggle(c:Channel){void action(async()=>{await api('/channels/'+c.id,{method:'PATCH',body:{expected_revision:c.revision,config:{...cfg(c),enabled:!c.enabled}}});setNotice(c.enabled?'渠道已停用，旧批准失效。':'渠道已启用，仍需逐次审核。')})}
  function addEvent(){if(!channel)return;const c=channel;void action(async()=>{
    await api('/channels/'+c.id+'/mock-event',{method:'POST',body:{event_id:eventId,actor_id:actor,destination:c.destination,content:eventText}})
    setEvents((await api<{items:Event[]}>('/channels/'+c.id+'/inbox')).items);setNotice('模拟事件已记录（未连接真实平台）')
  })}
  function freshQQ(){setQQId(crypto.randomUUID());setQQTime(new Date().toISOString())}
  function simulateQQ(){if(!channel)return;const c=channel;void action(async()=>{const result=await api<{duplicate:boolean}>('/channels/'+c.id+'/qq-sandbox',{method:'POST',body:{expected_revision:c.revision,kind:qqKind,message_id:qqId,actor_id:qqKind==='private'?c.destination:actor,destination:c.destination,content:eventText,event_at:qqTime,scenario:qqScenario}});setEvents((await api<{items:Event[]}>('/channels/'+c.id+'/inbox')).items);setNotice(result.duplicate?'协议沙箱重复事件已去重（未联网）':'QQ协议沙箱事件已记录（本地模拟签名，未联网）')})}
  function readPost(){if(!channel||!window.confirm('向 X 官方 API 发起账号核验与单条帖子读取？可能产生费用，内容保存在本地收件箱，不发送至模型。'))return;const c=channel;void action(async()=>{
    await api('/channels/'+c.id+'/read-x',{method:'POST',body:{post_id:postId,expected_revision:c.revision,confirm:true}})
    setEvents((await api<{items:Event[]}>('/channels/'+c.id+'/inbox')).items);setNotice('读取完成')
  })}
  function newDraft(c:Channel,e?:Event){setDraftForm({id:crypto.randomUUID(),channel_id:c.id,title:'',content:'',source_id:e?.id??null});setError('')}
  function saveDraft(){if(!draftForm)return;const d=draftForm;void action(async()=>{
    await api('/outbox'+(d.revision?'/'+d.id:''),{method:d.revision?'PATCH':'POST',body:d.revision?{expected_revision:d.revision,title:d.title,content:d.content}:{id:d.id,channel_id:d.channel_id,title:d.title,content:d.content,source_id:d.source_id}})
    setDraftForm(null);setNotice('草稿已保存，尚未外发。')
  })}
  function review(d:Draft,decision:'approve'|'reject'){
    if(decision==='approve'&&!window.confirm('批准以下内容与目的地（10分钟有效，不会立即发送）：\n'+platforms[d.platform]+' · '+d.account_id+' → '+d.destination+'\n'+d.title+'\n'+d.send_text))return
    void action(async()=>{await api('/outbox/'+d.id+'/review',{method:'POST',body:{expected_revision:d.revision,decision,review_digest:d.review_digest}})})
  }
  function send(d:Draft,outcome:'sent'|'unknown'|'failed'='sent'){
    if(!window.confirm((d.mode==='mock'?'模拟发送（不会联网）':'确认向 X 真实发布？将核对账号，可能产生费用，已发请求无法撤回。')+'\n'+d.account_id+' → '+d.destination+'\n'+d.send_text))return
    void action(async()=>{await api('/outbox/'+d.id+'/send',{method:'POST',body:{expected_revision:d.revision,confirm:true,mock_outcome:outcome}})})
  }
  function resolve(){if(!resolution)return;const {draft,decision,note}=resolution;void action(async()=>{await api('/outbox/'+draft.id+'/resolve',{method:'POST',body:{expected_revision:draft.revision,decision,note}});setResolution(null)})}
  function saveAccount(){if(!accountEdit)return;const a=accountEdit;void action(async()=>{await api('/channel-accounts/'+a.id,{method:'PATCH',body:{expected_revision:a.revision,enabled:!!a.enabled,allow_read:!!a.allow_read,allow_write:!!a.allow_write,daily_read:a.daily_read,daily_write:a.daily_write}});setAccountEdit(null);setNotice('账户策略已保存，关联渠道的旧批准已撤销')})}
  function saveBinding(){if(!bindingEdit)return;const b=bindingEdit;void action(async()=>{await api('/channels/'+b.channel.id+'/binding',{method:'PATCH',body:{expected_revision:b.channel.revision,character_id:b.role||null}});setBindingEdit(null);setNotice('角色绑定已保存，旧批准已撤销')})}
  function permission(c:Channel|undefined,write=false){if(!c||c.mode==='x_api'||!c.enabled||!(write?c.allow_write:c.allow_read))return false;const a=accounts.find(x=>x.id===c.account_policy_id);const b=c.binding,role=b&&characters.find(x=>x.id===b.character_id);return !!a?.enabled&&!!(write?a.allow_write:a.allow_read)&&(!b||!!role?.enabled&&!role.archived_at&&role.revision===b.character_revision)}
  async function copy(d:Draft){try{await navigator.clipboard.writeText((d.title?d.title+'\n\n':'')+d.send_text);setNotice('已复制批准内容；请自行在官方平台提交。')}catch(e){setError(errorText(e))}}
  return <section className={'page '+(reviewPage?'review-page':'channel-page')}>
    <div className="page-heading"><div><h1>{reviewPage?'审核中心':'渠道管理'}</h1><p>{reviewPage?'逐条审核 · 内容与目标绑定 · 不自动外发':'默认关闭 · 本地模拟与官方权限分离'}</p></div>{!reviewPage&&<button className="primary" disabled={busy||!loaded} onClick={()=>edit(null)}>新增渠道</button>}<button className="secondary" disabled={busy} onClick={()=>void action(async()=>{if(selected)setEvents((await api<{items:Event[]}>('/channels/'+selected+'/inbox')).items)})}>刷新</button></div>
    {paused&&<p className="chat-error">全局暂停：禁止读取、批准和发送新动作。</p>}
    {error&&!editing&&!draftForm&&!resolution&&<p role="alert" className="chat-error">{error}</p>}
    {notice&&<p role="status">{notice}</p>}
    {!reviewPage?<><div className="settings-grid channel-capabilities">
      <article className="detail-card"><h2>QQ</h2><p>本地模拟及QQ协议沙箱；官方Ed25519验签依赖及真实机器人资格待核验，主动推送不支持。</p><a href="https://q.qq.com/" target="_blank" rel="noreferrer">QQ开放平台</a></article>
      <article className="detail-card"><h2>X</h2><p>本地模拟可用；官方 API 暂停开放，待独立身份、scope及费用核验。</p><a href="https://developer.x.com/" target="_blank" rel="noreferrer">开发者平台</a><p className="muted">用户令牌环境变量：{tokenConfigured?'已配置（未验证）':'未配置'}</p></article>
      <article className="detail-card"><h2>B站</h2><p>本地文章草稿及人工提交；直接投稿API、动态和视频暂不可用。</p><a href="https://open.bilibili.com/" target="_blank" rel="noreferrer">开放平台</a></article>
    </div><section className="detail-card channel-accounts"><h2>统一渠道账户</h2><p className="muted">同平台、模式和账号共享UTC每日额度。默认关闭；首次明确启用本地渠道时初始化账户权限，后续独立管理。真实渠道暂未开放。</p>{accounts.map(a=><article className="speech-clip" key={a.id}><strong>{platforms[a.platform]} · {a.external_account_id}</strong><p>{modes[a.mode]} · {a.auth_state==='blocked'?'真实能力待开放':a.enabled?'账户已启用':'账户已停用'} · 今日读取 {a.reads}/{a.daily_read} · 写入/手工 {a.writes}/{a.daily_write}</p><button disabled={busy} onClick={()=>setAccountEdit({...a})}>账户策略</button></article>)}</section><div className="role-grid channel-grid">{channels.map(c=><article key={c.id} className="role-card channel-card"><h2>{c.label}</h2><span className="tag">{c.enabled?'已启用':'已停用'}</span><p>{platforms[c.platform]} · {modes[c.mode]}</p><p>{c.account_id} → {c.destination}</p><p>角色绑定：{c.binding?characters.find(x=>x.id===c.binding?.character_id)?.name??"不可用角色":"未绑定（仅手工）"}</p><p>读取 {c.allow_read?'允许':'关闭'} · 写入 {c.allow_write?'允许':'关闭'}</p><div className="role-actions"><button disabled={busy} onClick={()=>setSelected(c.id)}>选择渠道</button><button disabled={busy||c.mode==='x_api'} onClick={()=>toggle(c)}>{c.enabled?'停用渠道':'启用渠道'}</button><button disabled={busy} onClick={()=>edit(c)}>编辑渠道</button><button disabled={busy} onClick={()=>setBindingEdit({channel:c,role:c.binding?.character_id??""})}>绑定角色</button></div></article>)}</div>
    {channel&&<section className="detail-card channel-inbox"><h2>收件箱 · {channel.label}</h2><p className="muted">外部内容独立保存，不自动进入聊天或长期记忆。</p>
    {channel.mode==='mock'&&<div className="channel-fields"><label>模拟事件ID<input aria-label="模拟事件ID" value={eventId} maxLength={128} onChange={e=>setEventId(e.target.value)}/></label><label>发送者ID<input value={actor} maxLength={128} onChange={e=>setActor(e.target.value)}/></label><label>测试内容<textarea value={eventText} maxLength={4000} onChange={e=>setEventText(e.target.value)}/></label><button className="secondary" disabled={busy||paused||!permission(channel)||!eventId||!actor||!eventText.trim()} onClick={addEvent}>模拟接收</button></div>}
    {channel.platform==='qq'&&channel.mode==='mock'&&<details className="qq-sandbox"><summary>QQ协议沙箱（仅本地）</summary><p className="muted">模拟签名使用本机临时HMAC，不是官方Ed25519；无真实连接。复用上方发送者及测试内容，私聊发送者自动使用绑定目标。</p><div className="channel-fields"><label>事件类型<select aria-label="QQ沙箱事件类型" value={qqKind} onChange={e=>{setQQKind(e.target.value as 'private'|'group');freshQQ()}}><option value="group">群@文本</option><option value="private">私聊文本</option></select></label><label>消息ID<input aria-label="QQ沙箱消息ID" value={qqId} maxLength={256} onChange={e=>setQQId(e.target.value)}/></label><label>测试情形<select aria-label="QQ沙箱测试情形" value={qqScenario} onChange={e=>setQQScenario(e.target.value as typeof qqScenario)}><option value="normal">正常</option><option value="tampered">篡改签名</option><option value="stale_signature">签名过期</option></select></label><p>事件时间 {date(qqTime)} · 绑定目标 {channel.destination}</p><button disabled={busy} onClick={freshQQ}>生成新QQ测试事件</button><button disabled={busy||paused||!permission(channel)||!qqId||!eventText.trim()} onClick={simulateQQ}>模拟QQ协议接收</button></div></details>}
    {channel.mode==='x_api'&&<div className="channel-fields"><label>X 帖子ID<input value={postId} onChange={e=>setPostId(e.target.value)}/></label><button className="secondary" disabled={busy||paused||!permission(channel)||!/^\d{1,24}$/.test(postId)} onClick={readPost}>确认读取帖子</button></div>}
    {channel.platform!=='qq'&&<button className="primary" disabled={busy} onClick={()=>newDraft(channel)}>新建内容草稿</button>}
    {events.map(e=><article key={e.id} className="channel-event"><strong>{e.source==='qq_sandbox'?'QQ协议沙箱（模拟）':e.source==='mock'?'模拟事件':'X API读取'} · {e.qq_message_id??e.external_id}</strong><p className="muted">{e.actor_id} → {e.destination} · {date(e.received_at)}</p>{e.qq_event_type&&<p className="muted">{e.qq_event_type} · 回复期限 {date(e.qq_expires_at)}</p>}<pre className="context-preview">{e.content}</pre><button disabled={busy||e.channel_revision!==channel.revision||!!e.qq_expires_at&&Date.parse(e.qq_expires_at)<=Date.now()} className="secondary" onClick={()=>newDraft(channel,e)}>创建回复草稿</button></article>)}
    <button className="secondary" disabled={busy} onClick={onReview}>打开审核中心</button></section>}</>:<section className="outbox-list">{!drafts.length&&<p className="muted">暂无草稿，请在渠道管理页创建。</p>}
    {drafts.map(d=>{const stale=d.current_channel_revision!==d.channel_revision,approved=d.status==='approved'&&!!d.approved_until&&Date.parse(d.approved_until)>Date.now(),mutable=['pending','approved','rejected'].includes(d.status);return <article className="detail-card outbox-card" key={d.id}><h2>{platforms[d.platform]} · {d.title||'文本草稿'}</h2><p>{modes[d.mode]} · {d.account_id} → {d.destination}</p><p className="tag">{statuses[d.status]??d.status}{d.mode==='mock'&&d.status==='sent'?'（模拟）':''}</p>{stale&&<p className="chat-error">渠道绑定已变化，请新建草稿；不能发送旧草稿。</p>}<pre className="context-preview">{d.send_text}</pre>{d.qq_reply_preview&&<details className="qq-reply-preview"><summary>QQ被动回复协议预览（仅模拟）</summary><p>{d.qq_reply_preview.method} {d.qq_reply_preview.path}</p><pre className="context-preview">{JSON.stringify(d.qq_reply_preview.body,null,2)}</pre><p>事件期限 {date(d.qq_expires_at)}</p></details>}{d.approved_until&&<p className="muted">批准有效至 {date(d.approved_until)}</p>}{d.error_code&&<p className="muted">结果：{d.error_code}</p>}{d.external_id&&<p className="muted">回执：{d.external_id}</p>}{d.resolution_note&&<p className="muted">人工核实：{d.resolution_note}</p>}
    <div className="role-actions">{mutable&&!stale&&<button disabled={busy} onClick={()=>setDraftForm({id:d.id,channel_id:d.channel_id,title:d.title,content:d.content,source_id:d.source_id,revision:d.revision})}>编辑草稿</button>}{mutable&&!stale&&<button disabled={busy||paused||!permission(channels.find(c=>c.id===d.channel_id),true)} onClick={()=>review(d,'approve')}>批准草稿</button>}{mutable&&<button disabled={busy} onClick={()=>review(d,'reject')}>拒绝草稿</button>}
    {approved&&!stale&&d.mode!=='manual'&&<button disabled={busy||paused||!permission(channels.find(c=>c.id===d.channel_id),true)} onClick={()=>send(d)}>{d.mode==='mock'?'模拟发送':'确认发布到 X'}</button>}{approved&&!stale&&d.mode==='mock'&&<button disabled={busy||paused||!permission(channels.find(c=>c.id===d.channel_id),true)} onClick={()=>send(d,'unknown')}>模拟未知结果</button>}{approved&&!stale&&d.mode==='manual'&&<><button disabled={busy||paused||!permission(channels.find(c=>c.id===d.channel_id),true)} onClick={()=>void copy(d)}>复制已批准草稿</button><button disabled={busy||paused||!permission(channels.find(c=>c.id===d.channel_id),true)} onClick={()=>setResolution({draft:d,decision:'manual_done',note:''})}>标记手工提交</button></>}
    {d.status==='unknown'&&<><button disabled={busy} onClick={()=>setResolution({draft:d,decision:'confirmed_sent',note:''})}>核实已发送</button><button disabled={busy} onClick={()=>setResolution({draft:d,decision:'confirmed_failed',note:''})}>核实未发送</button></>}</div></article>})}</section>}
    {editing!==undefined&&<div className="modal-backdrop"><form className="modal" onSubmit={e=>{e.preventDefault();saveChannel()}}><h2>{editing?'编辑渠道':'新增渠道'}</h2><label>平台<select aria-label="渠道平台" value={form.platform} onChange={e=>platform(e.target.value as Platform)}><option value="qq">QQ</option><option value="x">X</option><option value="bilibili">B站</option></select></label><label>模式<select value={form.mode} onChange={e=>{const mode=e.target.value as Mode;setForm({...form,mode,account_id:mode==='x_api'?'':form.account_id,destination:mode==='x_api'?'public':form.destination,enabled:false})}}>{form.platform==='bilibili'?<option value="manual">手工草稿</option>:<option value="mock">本地模拟</option>}{form.platform==='x'&&<option value="x_api">官方API（待实网验收）</option>}</select></label><label>渠道名称<input required maxLength={80} value={form.label} onChange={e=>setForm({...form,label:e.target.value})}/></label><label>账号或应用标识<input required maxLength={128} value={form.account_id} onChange={e=>setForm({...form,account_id:e.target.value})}/></label><label>绑定目标<input required maxLength={128} disabled={form.mode==='x_api'} value={form.destination} onChange={e=>setForm({...form,destination:e.target.value})}/></label>{form.mode==='x_api'&&<p className="muted">填写数字账号ID，保留环境变量引用 CYBERLIFE_X_USER_TOKEN；此阶段禁止真实调用，待官方身份及scope核验。</p>}
    <label className="check-label"><input type="checkbox" disabled={form.mode==='x_api'} checked={form.enabled} onChange={e=>setForm({...form,enabled:e.target.checked})}/>启用渠道</label><label className="check-label"><input type="checkbox" disabled={form.platform==='bilibili'} checked={form.allow_read} onChange={e=>setForm({...form,allow_read:e.target.checked})}/>允许读取</label><label className="check-label"><input type="checkbox" checked={form.allow_write} onChange={e=>setForm({...form,allow_write:e.target.checked})}/>允许审核后写入/手工提交</label>{error&&<p className="chat-error">{error}</p>}<div className="modal-actions"><button type="button" disabled={busy} onClick={()=>setEditing(undefined)}>取消</button><button className="primary" disabled={busy}>保存渠道</button></div></form></div>}
    {accountEdit&&<div className="modal-backdrop"><form className="modal" onSubmit={e=>{e.preventDefault();saveAccount()}}><h2>账户策略</h2><p>修改会撤销所有关联渠道的旧批准。真实账号未开放。</p><label><input aria-label="账户启用" type="checkbox" checked={!!accountEdit.enabled} disabled={accountEdit.mode==='x_api'} onChange={e=>setAccountEdit({...accountEdit,enabled:Number(e.target.checked)})}/>启用账户</label><label><input type="checkbox" checked={!!accountEdit.allow_read} disabled={accountEdit.mode==='manual'||accountEdit.mode==='x_api'} onChange={e=>setAccountEdit({...accountEdit,allow_read:Number(e.target.checked)})}/>账户允许读取</label><label><input type="checkbox" checked={!!accountEdit.allow_write} disabled={accountEdit.mode==='x_api'} onChange={e=>setAccountEdit({...accountEdit,allow_write:Number(e.target.checked)})}/>账户允许写入/手工</label><label>每日读取<input aria-label="账户每日读取" type="number" min={0} max={20} required value={accountEdit.daily_read} onChange={e=>setAccountEdit({...accountEdit,daily_read:Number(e.target.value)})}/></label><label>每日写入<input aria-label="账户每日写入" type="number" min={0} max={20} required value={accountEdit.daily_write} onChange={e=>setAccountEdit({...accountEdit,daily_write:Number(e.target.value)})}/></label>{error&&<p className="chat-error">{error}</p>}<div className="modal-actions"><button type="button" disabled={busy} onClick={()=>setAccountEdit(null)}>取消</button><button className="primary" disabled={busy}>保存账户策略</button></div></form></div>}
    {bindingEdit&&<div className="modal-backdrop"><form className="modal" onSubmit={e=>{e.preventDefault();saveBinding()}}><h2>绑定角色</h2><p>仅保存目标角色映射，不自动生成或发送。</p><label>角色<select aria-label="渠道绑定角色" value={bindingEdit.role} onChange={e=>setBindingEdit({...bindingEdit,role:e.target.value})}><option value="">不绑定</option>{characters.filter(c=>c.enabled&&!c.archived_at).map(c=><option key={c.id} value={c.id}>{c.name}</option>)}</select></label>{error&&<p className="chat-error">{error}</p>}<div className="modal-actions"><button type="button" disabled={busy} onClick={()=>setBindingEdit(null)}>取消</button><button className="primary" disabled={busy}>保存角色绑定</button></div></form></div>}
    {draftForm&&<div className="modal-backdrop"><form className="modal" onSubmit={e=>{e.preventDefault();saveDraft()}}><h2>{draftForm.revision?'编辑草稿':'新建草稿'}</h2><p className="muted">正文将带有 [AI辅助] 标识，编辑后需重新审核。</p><label>标题<input maxLength={80} value={draftForm.title} onChange={e=>setDraftForm({...draftForm,title:e.target.value})}/></label><label>正文<textarea aria-label="草稿正文" required maxLength={40000} value={draftForm.content} onChange={e=>setDraftForm({...draftForm,content:e.target.value})}/></label>{error&&<p className="chat-error">{error}</p>}<div className="modal-actions"><button type="button" disabled={busy} onClick={()=>setDraftForm(null)}>取消</button><button className="primary" disabled={busy||!draftForm.content.trim()}>保存草稿</button></div></form></div>}
    {resolution&&<div className="modal-backdrop"><form className="modal" onSubmit={e=>{e.preventDefault();resolve()}}><h2>记录人工核实</h2><p>此操作不会重新发送，也不代表已由平台自动验证。</p><label>核实说明<textarea required maxLength={500} value={resolution.note} onChange={e=>setResolution({...resolution,note:e.target.value})}/></label>{error&&<p className="chat-error">{error}</p>}<div className="modal-actions"><button type="button" disabled={busy} onClick={()=>setResolution(null)}>取消</button><button className="primary" disabled={busy||!resolution.note.trim()}>保存核实结果</button></div></form></div>}
  </section>
}
