import {useEffect,useRef,useState} from 'react'
import {api,errorText} from '../api/client'
import type {ModelProfile,CostGroup} from '../types'

const currencies=['CNY','USD','JPY','EUR','HKD'] as const
type Currency=typeof currencies[number]
type Rate={currency:Currency;input_mills:number;output_mills:number;cache_mills:number|null}
type Price={revision:number;price:Rate|null;target:string[]}
type Lan={revision:number;urls:string[];managed:boolean}
type Budget={currency:Currency;daily:string|null;monthly:string|null;revision:number}
type Report={today:CostGroup[];month:CostGroup[];all:CostGroup[];groups:CostGroup[];rows:number}
function scaled(value:string,decimals:number,max:number):number{
  const v=value.trim()
  if(!new RegExp('^\\d+(?:\\.\\d{1,'+decimals+'})?$').test(v))throw new Error('请输入非负金额（最多 '+decimals+' 位小数）')
  const [a,b='']=v.split('.')
  const n=Number(a)*10**decimals+Number(b.padEnd(decimals,'0'))
  if(!Number.isSafeInteger(n)||n>max)throw new Error('金额超过范围')
  return n
}
const rateText=(n:number|null)=>n===null?'':(n/1000).toString()
export const formatCost=(value:string|null,currency:string)=>value===null?'未知':currency+' '+value.replace(/0+$/,'').replace(/\.$/,'')
export function CostTotals({items}:{items:CostGroup[]}){return items.length?<div>{items.map(x=><div key={x.currency}><strong>{formatCost(x.cost,x.currency)}</strong><p className="muted">已估算 {x.known} 次 · 未知/未结算 {x.unknown} 次{x.currency!=='unknown'&&x.unknown>0?' · 预留 '+formatCost(x.reserved,x.currency):''}</p></div>)}</div>:<p className="muted">暂无外部请求记录</p>}
export function LanSettings({onChange}:{onChange:()=>Promise<void>}){
  const [state,setState]=useState<Lan|null>(null),[draft,setDraft]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState('')
  const lock=useRef(false)
  useEffect(()=>{const c=new AbortController();void api<Lan>('/lan-settings',{signal:c.signal}).then(r=>{setState(r);setDraft(r.urls.join('\n'))}).catch(e=>{if(!c.signal.aborted)setError(errorText(e))});return()=>c.abort()},[])
  async function save(){
    if(!state||lock.current)return
    const urls=draft.split(/\r?\n/).map(x=>x.trim()).filter(Boolean)
    if(!window.confirm('保存可信局域网 API 地址？仅添加你信任的私有 IPv4 服务。HTTP 会明文传输密钥和消息；移除地址会停用相关模型并撤销旧授权。保存不会联网。'))return
    lock.current=true;setBusy(true);setError('')
    try{const r=await api<Lan>('/lan-settings',{method:'PATCH',body:{urls,expected_revision:state.revision,confirm:true}});setState(r);setDraft(r.urls.join('\n'));await onChange()}catch(e){setError(errorText(e))}finally{lock.current=false;setBusy(false)}
  }
  return <section className="lan-settings"><h3>可信局域网 API 地址</h3><p className="muted">每行一个精确 Base URL（例如 http://192.168.1.10:3000/v1），不是 /keys 管理页。首次保存后以界面配置为准，替代 TOML 白名单，无需重启。</p><textarea aria-label="局域网白名单" rows={3} value={draft} disabled={!state||busy} onChange={e=>setDraft(e.target.value)}/><p className="muted">{state?.managed?'界面配置已生效':'当前沿用配置文件（未保存界面配置）'}</p><button className="secondary" disabled={!state||busy} onClick={()=>void save()}>保存局域网白名单</button>{error&&<p className="chat-error" role="alert">{error}</p>}</section>
}
export function PriceEditor({model,onClose}:{model:ModelProfile;onClose:()=>void}){
  const [state,setState]=useState<Price|null>(null),[currency,setCurrency]=useState<Currency>('CNY'),[input,setInput]=useState(''),[output,setOutput]=useState(''),[cache,setCache]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('')
  const lock=useRef(false)
  useEffect(()=>{const c=new AbortController();void api<Price>('/models/'+model.id+'/price',{signal:c.signal}).then(r=>{setState(r);if(r.price){setCurrency(r.price.currency);setInput(rateText(r.price.input_mills));setOutput(rateText(r.price.output_mills));setCache(rateText(r.price.cache_mills))}}).catch(e=>{if(!c.signal.aborted)setError(errorText(e))});return()=>c.abort()},[model.id])
  async function action(fn:()=>Promise<void>){if(lock.current)return;lock.current=true;setBusy(true);setError('');setNotice('');try{await fn()}catch(e){setError(errorText(e))}finally{lock.current=false;setBusy(false)}}
  function save(clear=false){if(!state)return;void action(async()=>{
    if(clear&&!window.confirm('关闭该模型计价？历史估算保留，未来费用未知；启用金额预算时可能拒绝请求。'))return
    const price=clear?null:{currency,input_mills:scaled(input,3,100000000),output_mills:scaled(output,3,100000000),cache_mills:cache.trim()?scaled(cache,3,100000000):null}
    const r=await api<Price>('/models/'+model.id+'/price',{method:'PATCH',body:{expected_revision:state.revision,model_revision:model.revision,price}})
    setState(r);setNotice(clear?'已关闭计价':'价格已保存，仅影响之后的请求。')
    if(clear){setInput('');setOutput('');setCache('')}
  })}
  function backfill(){if(!state?.price)return;void action(async()=>{
    const path='/models/'+model.id+'/price/backfill'
    const body={expected_revision:state.revision,model_revision:model.revision,confirm:false}
    const preview=await api<{count:number;cost:string;currency:string;preview_token:string}>(path,{method:'POST',body})
    if(!preview.count){setNotice('没有可补算的已上报历史记录。');return}
    if(!window.confirm('按当前已保存的统一输入/输出单价补算同一模型及地址的 '+preview.count+' 次未计价请求？预计 '+formatCost(preview.cost,preview.currency)+'。不是历史真实价格或账单；不覆盖已计价记录。'))return
    const result=await api<{count:number;cost:string;currency:string}>(path,{method:'POST',body:{...body,confirm:true,preview_token:preview.preview_token}})
    setNotice('补算 '+result.count+' 次：'+formatCost(result.cost,result.currency))
  })}
  return <div className="modal-backdrop"><section className="modal" role="dialog" aria-label="模型计费配置"><h2>模型计费配置</h2><p>{model.label} · {model.model_name||'未填写模型ID'}</p><p className="muted">{model.base_url}。填写供应商实际结算单价，全部单位为每百万 Token；不自动获取报价或账单。</p><label>币种<select aria-label="计费币种" value={currency} disabled={busy||!state} onChange={e=>setCurrency(e.target.value as Currency)}>{currencies.map(c=><option key={c}>{c}</option>)}</select></label><label>输入价格（未命中缓存）<input aria-label="输入价格" inputMode="decimal" value={input} disabled={busy||!state} onChange={e=>setInput(e.target.value)}/></label><label>输出价格<input aria-label="输出价格" inputMode="decimal" value={output} disabled={busy||!state} onChange={e=>setOutput(e.target.value)}/></label><label>缓存命中输入价格（可空）<input aria-label="缓存命中价格" inputMode="decimal" value={cache} disabled={busy||!state} onChange={e=>setCache(e.target.value)}/></label><p className="muted">空缓存价格 = 所有输入统一计价；不同缓存价但缺缓存量时费用未知。零价格请填 0。保存价格不改变已结算记录，换模型ID或地址时价格失效。</p>{error&&<p role="alert" className="chat-error">{error}</p>}{notice&&<p role="status">{notice}</p>}<div className="modal-actions"><button disabled={busy} onClick={onClose}>关闭</button><button disabled={busy||!state?.price} onClick={backfill}>历史补算</button><button disabled={busy||!state?.price} onClick={()=>save(true)}>关闭计价</button><button className="primary" disabled={busy||!state} onClick={()=>save()}>保存价格</button></div></section></div>
}
export function BillingPage(){
  const [period,setPeriod]=useState('month'),[dimension,setDimension]=useState('model'),[report,setReport]=useState<Report|null>(null),[budgets,setBudgets]=useState<Budget[]>([]),[currency,setCurrency]=useState<Currency>('CNY'),[daily,setDaily]=useState(''),[monthly,setMonthly]=useState(''),[busy,setBusy]=useState(false),[loaded,setLoaded]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('')
  const lock=useRef(false)
  const selected=budgets.find(b=>b.currency===currency)
  useEffect(()=>{setDaily(selected?.daily??'');setMonthly(selected?.monthly??'')},[currency,selected])
  useEffect(()=>{const c=new AbortController();setReport(null);void api<Report>('/billing/report?period='+period+'&dimension='+dimension,{signal:c.signal}).then(setReport).catch(e=>{if(!c.signal.aborted)setError(errorText(e))});return()=>c.abort()},[period,dimension])
  useEffect(()=>{const c=new AbortController();void api<{items:Budget[]}>('/money-budgets',{signal:c.signal}).then(r=>{setBudgets(r.items);setLoaded(true)}).catch(e=>{if(!c.signal.aborted)setError(errorText(e))});return()=>c.abort()},[])
  async function action(fn:()=>Promise<void>){if(lock.current)return;lock.current=true;setBusy(true);setError('');setNotice('');try{await fn()}catch(e){setError(errorText(e))}finally{lock.current=false;setBusy(false)}}
  function refresh(){void action(async()=>{setReport(await api<Report>('/billing/report?period='+period+'&dimension='+dimension));setBudgets((await api<{items:Budget[]}>('/money-budgets')).items)})}
  function budget(){void action(async()=>{
    const body={expected_revision:selected?.revision??0,daily_nanos:daily.trim()?scaled(daily,9,1000000000000000):null,monthly_nanos:monthly.trim()?scaled(monthly,9,1000000000000000):null}
    if(!window.confirm('保存 '+currency+' 的本地估算金额预算？空为不限、0 为零预算。已有金额未知的请求不等于免费；任何已启用金额预算会拒绝未来未定价的外部模型。'))return
    setBudgets((await api<{items:Budget[]}>('/money-budgets/'+currency,{method:'PATCH',body})).items);setNotice('金额预算已保存。')
  })}
  function download(){void action(async()=>{const r=await api<{csv:string}>('/billing/export?period='+period);const url=URL.createObjectURL(new Blob([r.csv],{type:'text/csv;charset=utf-8'}));const a=document.createElement('a');a.href=url;a.download='CyberLife-usage-'+period+'.csv';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)})}
  return <section className="page billing-page"><div className="page-heading"><div><h1>用量与费用</h1><p>本地估算 · UTC 日期 · 不同币种独立统计</p></div><button className="secondary" disabled={busy} onClick={refresh}>刷新统计</button></div><p className="muted">已知金额依据请求时的价格快照；未上报用量或缺少价格的费用未知。Mock 不计费。不是供应商账单或硬金额上限。</p>{error&&<p className="chat-error" role="alert">{error}</p>}{notice&&<p role="status">{notice}</p>}<div className="billing-totals">{(['today','month','all'] as const).map((k,i)=><section className="detail-card" key={k}><h2>{['今日估算','本月估算','累计估算'][i]}</h2>{report?<CostTotals items={report[k]}/>:<p>加载中…</p>}</section>)}</div>
  <section className="detail-card"><h2>金额预算</h2><p className="muted">独立按币种限制，每次请求先预留，未知结果保留预留。空表示不限，0 表示零预算；真实扣费可能超出预估。</p><div className="billing-fields"><label>预算币种<select value={currency} disabled={busy} onChange={e=>setCurrency(e.target.value as Currency)}>{currencies.map(c=><option key={c}>{c}</option>)}</select></label><label>每日金额<input aria-label="每日金额预算" value={daily} placeholder="不限" disabled={busy||!loaded} onChange={e=>setDaily(e.target.value)}/></label><label>每月金额<input aria-label="每月金额预算" value={monthly} placeholder="不限" disabled={busy||!loaded} onChange={e=>setMonthly(e.target.value)}/></label><button className="primary" disabled={busy||!loaded} onClick={budget}>保存金额预算</button></div><p className="muted">{budgets.filter(b=>b.daily!==null||b.monthly!==null).map(b=>b.currency+' 日 '+(b.daily??'不限')+' / 月 '+(b.monthly??'不限')).join('；')||'尚未设置金额限制'}</p></section>
  <section className="detail-card"><h2>用量明细汇总</h2><div className="billing-fields"><label>统计周期<select aria-label="费用统计周期" value={period} disabled={busy} onChange={e=>setPeriod(e.target.value)}><option value="today">今日</option><option value="month">本月</option><option value="all">累计</option></select></label><label>分组<select aria-label="费用统计维度" value={dimension} disabled={busy} onChange={e=>setDimension(e.target.value)}><option value="model">模型</option><option value="supplier">供应商地址</option><option value="character">角色</option><option value="date">日期</option></select></label><button className="secondary" disabled={busy||!report} onClick={download}>导出 CSV</button></div><div className="billing-table"><table><thead><tr><th>分组</th><th>币种</th><th>输入 / 输出 Token</th><th>已估算 / 未知次数</th><th>估算费用</th><th>未结算预留</th></tr></thead><tbody>{report?.groups.map((r,i)=><tr key={i}><td title={r.key.join(' · ')}>{dimension==='model'?r.key.slice(1).join(' · '):dimension==='character'?r.key[1]:r.key.join(' · ')}</td><td>{r.currency==='unknown'?'未知':r.currency}</td><td>{r.input_tokens.toLocaleString()} / {r.output_tokens.toLocaleString()}</td><td>{r.known} / {r.unknown}</td><td>{formatCost(r.cost,r.currency)}</td><td>{r.currency==='unknown'?'—':formatCost(r.reserved,r.currency)}</td></tr>)}</tbody></table></div>{!report?.groups.length&&<p className="muted">暂无外部费用记录。</p>}</section></section>
}
