import {useEffect,useState} from 'react'
import {api,errorText} from '../api/client'
import type {MemoryMode} from '../types'
import {Box,Database,ShieldCheck,RefreshCw} from 'lucide-react'
import type {Usage,ModelProfile,RuntimeState,Conversation} from '../types'
import {Models} from './Models'
import {InfoNetwork} from './InfoNetwork'
import {MediaSettings} from './MediaSettings'
import {STTSettings} from './STTSettings'
import {TTSSettings} from './TTSSettings'
import {AudioResources} from './AudioResources'
import {ImageResources} from './ImageResources'
import {FileAssets} from './FileAssets'
import {PrivacyPanel} from './PrivacyPanel'
import {ImageGenerationPanel} from './ImageGeneration'
import {number} from './Shell'
export function Settings({onBudget,demo,connected,usage,onConnect,busy=false,error,models,onModelChange,runtime,runtimeBusy,runtimeError,stopped,onStop,onConversations}:{onBudget?:(u:Usage)=>void;demo:boolean;connected:boolean;usage:Usage|null;onConnect?:()=>void;busy?:boolean;error?:string;models?:ModelProfile[];onModelChange?:(m:ModelProfile)=>void;runtime?:RuntimeState|null;runtimeBusy?:boolean;runtimeError?:string;stopped?:boolean;onStop?:()=>void;onConversations?:(items:Conversation[])=>void}){
  const [imagesRevision,setImagesRevision]=useState(0)
  const [backups,setBackups]=useState<{count:number;bytes:number;protected_count:number;candidate_count:number;candidate_bytes:number}|null>(null)
  const [backupError,setBackupError]=useState('')
  useEffect(()=>{if(demo||!connected)return;const c=new AbortController();setBackups(null);setBackupError('');void api<NonNullable<typeof backups>>('/storage/backups',{signal:c.signal}).then(r=>{if(!c.signal.aborted)setBackups(r)}).catch(e=>{if(!c.signal.aborted)setBackupError(errorText(e))});return()=>c.abort()},[demo,connected])
  const [memoryDefault,setMemoryDefault]=useState<MemoryMode>('off')
  const [defaultLoaded,setDefaultLoaded]=useState(false)
  const [defaultBusy,setDefaultBusy]=useState(false)
  const [defaultError,setDefaultError]=useState('')
  useEffect(()=>{if(demo||!connected)return;const c=new AbortController();setDefaultLoaded(false);void api<{mode:MemoryMode}>('/memory-policy-default',{signal:c.signal}).then(r=>{if(!c.signal.aborted){setMemoryDefault(r.mode);setDefaultLoaded(true)}}).catch(e=>{if(!c.signal.aborted)setDefaultError(errorText(e))});return()=>c.abort()},[demo,connected])
  async function changeDefault(mode:MemoryMode){setDefaultBusy(true);setDefaultError('');try{setMemoryDefault((await api<{mode:MemoryMode}>('/memory-policy-default',{method:'PATCH',body:{mode}})).mode)}catch(e){setDefaultError(errorText(e))}finally{setDefaultBusy(false)}}
  return <section className="page"><div className="page-heading"><div><h1>系统设置</h1><p>本地优先 · 数据与模型管理</p></div></div><div className="settings-grid">{!demo&&connected&&usage&&onBudget&&<TokenBudget usage={usage} saved={onBudget}/>}{!demo&&connected&&models&&onModelChange?<Models models={models} onChange={onModelChange}/>:<section className="detail-card"><h2><Box size={20}/>模型设置</h2><dl><dt>提供商</dt><dd>Mock</dd><dt>真实 API</dt><dd>尚未开放</dd><dt>API Key</dt><dd>不需要</dd></dl><p className="muted">演示模式不调用外部模型。本地模式连接后可配置模型。</p></section>}{!demo&&connected&&<><InfoNetwork models={models}/><MediaSettings/><STTSettings/><TTSSettings/><AudioResources/><ImageGenerationPanel onSaved={()=>setImagesRevision(v=>v+1)}/><ImageResources key={imagesRevision}/><FileAssets/><PrivacyPanel onConversations={onConversations}/></>}<section className="detail-card"><h2><Database size={20}/>本地服务与预算</h2><dl><dt>模式</dt><dd>{demo?'独立演示':'本地私聊'}</dd><dt>连接</dt><dd>{demo?'无需连接':connected?'已连接':stopped?'已退出':'未连接'}</dd><dt>每日预留</dt><dd>{usage?number(usage.global_daily_reserved??usage.daily_reserved)+' / '+(usage.token_budget_enabled===false?'不限':number(usage.daily_limit)):'—'}</dd><dt>每月预留</dt><dd>{usage?number(usage.global_monthly_reserved??usage.monthly_reserved)+' / '+(usage.token_budget_enabled===false?'不限':number(usage.monthly_limit)):'—'}</dd></dl>
      {usage?.channel_monthly_reserved?<p className="muted">总预留已包含渠道模型草稿，今日 {number(usage.channel_daily_reserved??0)}，本月 {number(usage.channel_monthly_reserved)} Token。</p>:null}
      {onConnect&&<button className="secondary" disabled={busy} onClick={onConnect}><RefreshCw size={15}/>{busy?'检查中…':stopped?'启动后重新连接':'重新连接'}</button>}{error&&!stopped&&<p role="alert" className="chat-error">{error}</p>}{stopped&&error&&<p className="muted">服务尚未连接，请确认启动脚本已运行成功。</p>}</section>{!demo&&<section className="detail-card"><h2>调度与服务</h2>{runtime?<><dl><dt>执行中</dt><dd>{runtime.executing} / {runtime.max_parallel_runs}</dd><dt>等待队列</dt><dd>{runtime.queued}（配置容量 {runtime.queue_capacity}）</dd><dt>排队超时</dt><dd>{runtime.queue_timeout_sec} 秒</dd><dt>运行超时</dt><dd>{runtime.run_timeout_sec} 秒</dd><dt>状态</dt><dd>{runtime.storage_fault?'存储异常，请重启':runtime.closing?'退出中':runtime.disk?.low?'磁盘空间不足或不可用':runtime.paused?'暂停新任务':'正常'}</dd>{runtime.disk&&<><dt>数据盘剩余</dt><dd>{runtime.disk.free_bytes===null?'不可用':number(Math.floor(runtime.disk.free_bytes/1048576))+' MiB'}</dd><dt>空间预留</dt><dd>{number(runtime.disk.reserve_bytes/1048576)} MiB</dd></>}</dl>{runtime.scheduler_clock_blocked&&<p role="alert" className="chat-error">检测到系统时间回拨：定时任务暂停，校准时间后自动恢复，不补发过期任务。手动聊天仍可使用。</p>}{runtime.disk?.low&&<p role="alert" className="chat-error">请释放数据盘空间后重试；历史仍可读取，实际写满需安全重启。</p>}{backups&&<><dl><dt>备份占用</dt><dd>{backups.count} 份 / {(backups.bytes/1048576).toFixed(1)} MiB</dd><dt>保留建议外</dt><dd>{backups.candidate_count} 份 / {(backups.candidate_bytes/1048576).toFixed(1)} MiB</dd><dt>迁移/恢复前备份</dt><dd>{backups.protected_count} 份（保护）</dd></dl><p className="muted">建议保留最近7个日历日和3份手工备份；不会自动删除任何备份。</p></>}{backupError&&<p className="muted">备份统计不可用：{backupError}</p>}<p className="muted">全局暂停拒绝新任务、停止主动运行并阻止新渠道动作，已有普通聊天继续。已发外部请求可能仍计费。</p></>:<p className="muted">{stopped?'已请求安全退出，已完成的聊天记录保留。':'调度状态暂不可用。'}</p>}{!connected&&<div className="detail-card"><p>打开方式：在 CyberLife 项目目录双击 <strong>Start-CyberLife.bat</strong>。启动成功后点击“启动后重新连接”或打开新网页。</p><p>需要重启时双击 <strong>Restart-CyberLife.bat</strong>。这两个是本机脚本，不是网页按钮；浏览器不能自行运行它们。</p></div>}{onStop&&<button className="secondary" disabled={runtimeBusy} onClick={onStop}>退出软件</button>}{runtimeError&&<p className="chat-error">{runtimeError}</p>}</section>}{!demo&&connected&&<section className="detail-card"><h2>新会话记忆默认策略</h2><select aria-label="新会话记忆默认策略" value={memoryDefault} disabled={!defaultLoaded||defaultBusy} onChange={e=>void changeDefault(e.target.value as MemoryMode)}><option value="off">不使用记忆</option><option value="confirm">使用记忆，每次确认</option><option value="auto">优先自动使用（新会话仍需首次授权）</option></select><p className="muted">只影响新建会话的偏好，不改变已有会话，不自动授予外发权限。本地 Mock 保留原本地检索行为。</p>{defaultError&&<p className="chat-error">{defaultError}</p>}</section>}<section className="detail-card"><h2><ShieldCheck size={20}/>隐私与权限</h2><p>{demo?'演示记录只在当前页面内存中。':'聊天数据库默认保存在 %LOCALAPPDATA%\\CyberLife\\data。'}</p><p>主动任务需有限授权；渠道默认关闭，真实X读写逐次确认，QQ模拟与B站手工草稿不连接真实平台。普通记忆按会话策略发送，分类记忆仅本地使用。外部模型调用需单次确认或有效会话自动授权，费用为按用户价格配置的本地估算，不是实际账单。</p></section></div></section>
}

function TokenBudget({usage,saved}:{usage:Usage;saved:(u:Usage)=>void}){
  const [enabled,setEnabled]=useState(usage.token_budget_enabled!==false)
  const [day,setDay]=useState(String(usage.daily_limit))
  const [month,setMonth]=useState(String(usage.monthly_limit))
  const [revision,setRevision]=useState(usage.token_budget_revision)
  const [saving,setSaving]=useState(false)
  const [notice,setNotice]=useState('')
  const [error,setError]=useState('')
  const valid=[day,month].every(n=>/^[0-9]+$/.test(n)&&Number(n)>=1&&Number(n)<=1e9)
  const dirty=enabled!==(usage.token_budget_enabled!==false)||Number(day)!==usage.daily_limit||Number(month)!==usage.monthly_limit
  async function save(){
    setSaving(true);setError('');setNotice('')
    try{
      const next=await api<Usage>('/token-budget',{method:'PATCH',body:{
        enabled,daily_limit:Number(day),monthly_limit:Number(month),expected_revision:revision}})
      saved(next);setRevision(next.token_budget_revision);setNotice('已保存，新请求立即生效')
    }catch(e){setError(errorText(e))}finally{setSaving(false)}
  }
  return <section className="detail-card token-budget">
    <h2>Token 预算</h2>
    <p>今日已占用 {number(usage.global_daily_reserved??usage.daily_reserved)} · 本月已占用 {number(usage.global_monthly_reserved??usage.monthly_reserved)}</p>
    <fieldset disabled={saving} onChange={()=>{setNotice('');setError('')}}>
      <label><input type="checkbox" checked={enabled} onChange={e=>setEnabled(e.target.checked)}/> 启用 Token 预算保护</label>
      <label>每日上限<input disabled={!enabled&&valid} type="number" min="1" max="1000000000" value={day} onChange={e=>setDay(e.target.value)}/></label>
      <label>每月上限<input disabled={!enabled&&valid} type="number" min="1" max="1000000000" value={month} onChange={e=>setMonth(e.target.value)}/></label>
      {enabled&&<button className="secondary" onClick={()=>{setDay('500000');setMonth('10000000');setNotice('');setError('')}}>填入测试额度 · 每日 50 万 / 每月 1000 万</button>}
      <p className="muted">按 UTC 日、月统计。{enabled?'提高上限可能增加模型费用。':'关闭后仍统计用量，Token 用量将不受此项限制，可能增加费用。'}金额和联网次数限制单独生效。</p>
      {!valid&&<p role="alert">请输入 1 到 10 亿之间的整数。</p>}
      <button className="primary" disabled={!dirty||!valid||revision===undefined} onClick={()=>void save()}>保存 Token 预算</button>
    </fieldset>
    {error&&<p role="alert">{error}</p>}{notice&&!dirty&&<p role="status">{notice}</p>}
  </section>
}
