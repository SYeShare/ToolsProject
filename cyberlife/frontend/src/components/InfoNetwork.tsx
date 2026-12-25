import {useEffect,useRef,useState} from 'react'
import type {ModelProfile} from '../types'
import {PageAttempts,type Attempt} from './PageAttempts'
import {api,errorText} from '../api/client'
type RequestStat={provider:string;operation:string;status:string;count:number;cost_mills:number|null}
type InfoStatus={follow_role:boolean;search_model?:{id:string;revision:number}|null;revision:number;native_limit:number;native_used:number;fetch_preference:boolean;request_stats:RequestStat[];provider:string;provider_name:string;fetch_enabled:boolean;search_max_chars:number;providers:{id:string;name:string;key_env:string}[];limits:{search:number;weather:number};used:{search:number;weather:number};day_utc:string}
type Network={mode:'direct'|'system'|'manual';proxy:string;revision:number}
type ReaderState={paired:boolean;online:boolean;pending:boolean;age:number|null}
function EdgeSettings(){
  const [status,setStatus]=useState<ReaderState>()
  const [code,setCode]=useState('')
  const [error,setError]=useState('')
  const [busy,setBusy]=useState(false)
  const sequence=useRef(0)
  async function refresh(){
    const id=++sequence.current
    try{
      const next=await api<ReaderState>('/edge/status')
      if(id!==sequence.current)return
      setStatus(next)
      if(!next.pending)setCode('')
    }catch{if(id===sequence.current)setStatus(undefined)}
  }
  useEffect(()=>{
    void refresh()
    const timer=setInterval(()=>{if(!document.hidden)void refresh()},4000)
    return ()=>clearInterval(timer)
  },[])
  async function change(action:'pair'|'revoke'){
    setBusy(true);setError('')
    try{
      const result=await api<{code?:string}>('/edge/'+action,{method:'POST',body:{}})
      setCode(result.code||'')
      await refresh()
    }catch(e){setError(errorText(e))}
    finally{setBusy(false)}
  }
  return <section className="detail-card">
    <h3>Edge 浏览器辅助阅读</h3>
    <p aria-live="polite">{!status?'无法确认连接':status.online?'已配对 · 在线':status.paired?'已配对 · 离线，等待 Edge 自动重连':status.pending?'等待配对':'未配对'}
      {status?.age!=null&&' · 上次通信 '+status.age+' 秒前'}</p>
    <p>在常规 Edge 打开 CyberLife 扩展，允许访问知乎和本机服务，输入下方生成的配对码。仅用于已开启联网及回退的私聊。已连接时优先使用登录状态读取指定知乎回答并提交给模型，失败后尝试公开读取，计入阅读额度。配对持续至解除。</p>
    {code&&<p>一次性配对码 <strong style={{letterSpacing:3}}>{code}</strong> · 2 分钟内有效，请勿分享。</p>}
    {!status?.paired&&<button type="button" disabled={busy||!status} onClick={()=>void change('pair')}>{status?.pending?'重新生成配对码':'生成配对码'}</button>}
    <button type="button" className="secondary" onClick={()=>void refresh()}>刷新连接状态</button>
    {(status?.paired||status?.pending)&&<button type="button" disabled={busy} className="secondary" onClick={()=>void change('revoke')}>{status.paired?'解除配对':'取消配对'}</button>}
    {error&&<p role="alert">{error}</p>}
  </section>
}
export function InfoNetwork({models=[]}:{models?:ModelProfile[]}){
  const [source,setSource]=useState('')
  const eligible=models.filter(m=>m.enabled&&!m.archived_at&&m.provider==='openai_compatible'&&
    ['https://api.deepseek.com','https://api.deepseek.com/v1'].includes(m.base_url.replace(/\/$/,''))&&
    (m.credential_status==='available'||m.credential_status==='stored'))
  const selected=eligible.find(m=>m.id+'@'+m.revision===source)
  const sourceOf=(s:InfoStatus)=>s.search_model?s.search_model.id+'@'+s.search_model.revision:''
  const [saved,setSaved]=useState<Network|null>(null),[mode,setMode]=useState<Network['mode']>('direct'),[proxy,setProxy]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('')
  const [status,setStatus]=useState<InfoStatus|null>(null)
  const [provider,setProvider]=useState('auto'),[searchLimit,setSearchLimit]=useState('5'),[weatherLimit,setWeatherLimit]=useState('20'),[nativeLimit,setNativeLimit]=useState('0'),[fetch,setFetch]=useState(false)
  const invalid=provider==='deepseek'&&!!source&&!selected
  const lock=useRef(false)
  function applyStatus(s:InfoStatus){setStatus(s);setSource(sourceOf(s));setProvider(s.follow_role?'auto':s.provider);setSearchLimit(String(s.limits.search));setWeatherLimit(String(s.limits.weather));setNativeLimit(String(s.native_limit));setFetch(s.fetch_preference)}
  function saveConfig(){
    if(!status||invalid)return
    const values=[searchLimit,weatherLimit,nativeLimit]
    if(values.some(v=>!/^\d+$/.test(v))||Number(searchLimit)>1000||Number(weatherLimit)>1000||Number(nativeLimit)>100){setError('请输入范围内的整数额度');return}
    if(!window.confirm((provider==='deepseek'&&selected?'允许使用「'+selected.label+'」的密钥调用 DeepSeek 官方搜索和已启用的网页阅读，可能单独计费。':'')+'保存搜索供应商和额度？保存后请重新开启会话联网。'))return
    void action(async()=>{const r=await api<InfoStatus>('/info/config',{method:'PATCH',body:{provider,search_model:provider==='deepseek'&&selected?{id:selected.id,revision:selected.revision}:null,daily_search_limit:Number(searchLimit),daily_weather_limit:Number(weatherLimit),daily_native_limit:Number(nativeLimit),fetch_enabled:fetch,expected_revision:status.revision,confirm:true}});applyStatus(r);setSaved(await api<Network>('/info/settings'));setNotice('搜索设置已保存，请回到会话重新开启地球开关。')})
  }
  useEffect(()=>{const c=new AbortController();void api<InfoStatus>('/info/status',{signal:c.signal}).then(applyStatus).catch(e=>{if(!c.signal.aborted)setError(errorText(e))});void api<Network>('/info/settings',{signal:c.signal}).then(r=>{setSaved(r);setMode(r.mode);setProxy(r.proxy)}).catch(e=>{if(!c.signal.aborted)setError(errorText(e))});return()=>c.abort()},[])
  async function action(fn:()=>Promise<void>){if(lock.current)return;lock.current=true;setBusy(true);setError('');setNotice('');try{await fn()}catch(e){setError(errorText(e))}finally{lock.current=false;setBusy(false)}}
  function save(){if(!saved||!window.confirm('保存联网查询连接方式？仅影响联网查询，不改变模型 API。代理可观察连接元数据，请仅使用信任的代理。'))return;void action(async()=>{const r=await api<Network>('/info/settings',{method:'PATCH',body:{mode,proxy:mode==='manual'?proxy:'',expected_revision:saved.revision,confirm:true}});setSaved(r);setMode(r.mode);setProxy(r.proxy);setStatus(await api<InfoStatus>('/info/status'));setNotice('联网设置已保存，立即生效。回到会话后请重新开启地球开关。')})}
  const [domain,setDomain]=useState('www.zhihu.com')
  const [dnsNote,setDnsNote]=useState('')
  const [pageUrl,setPageUrl]=useState('https://api-docs.deepseek.com/zh-cn/')
  const [testId,setTestId]=useState('')
  const [report,setReport]=useState<{attempts:Attempt[];source?:string;text?:string;code?:string;truncated?:boolean}>()
  function testPage(){
    if(!status)return
    const model=status.follow_role?eligible.find(m=>m.id===testId):undefined
    if(status.follow_role&&!model){setError('请选择测试使用的官方模型');return}
    if(!window.confirm('使用'+(model?.label??'已保存的密钥来源')+'向 DeepSeek 提交公开网址？失败时本机访问目标站点（暴露出口 IP），再用网址搜索。最多计 3 次额度，抓取和搜索可能分别计费。Fake-IP 时发送域名到 Google 公共 DNS。不会发送给聊天模型。'))return
    setReport(undefined)
    void action(async()=>{
      setReport(await api<NonNullable<typeof report>>('/info/page-test',{method:'POST',body:{url:pageUrl.trim(),expected_provider:'deepseek',confirm:true,expected_revision:status.revision,search_model:model?{id:model.id,revision:model.revision}:null}}))
      setStatus(await api<InfoStatus>('/info/status'))
    })
  }
  function diagnose(){
    const host=domain.trim().toLowerCase()
    if(!/^[a-z0-9.-]+\.[a-z]{2,}$/.test(host)){setDnsNote('只填写公开域名，不含协议或路径');return}
    setDnsNote('')
    void action(async()=>{
      const r=await api<{mode:string}>('/info/page-dns',{method:'POST',body:{url:'https://'+host,expected_provider:'deepseek',confirm:true}})
      setDnsNote(host+' · '+(r.mode==='verified_fake_ip'?'检测到 Fake-IP，公网复核通过':'本机解析为公网地址')+'。尚未请求网页正文。')
    })
  }
  function test(){
    if(!status||!window.confirm('向 '+status.provider_name+' 发送固定公开关键词「DeepSeek API」测试搜索？可能计费。'))return
    void action(async()=>{
      const r=await api<{elapsed_ms:number}>('/info/test',{method:'POST',body:{service:'search',confirm:true,expected_provider:status.provider}})
      setStatus(await api<InfoStatus>('/info/status'))
      setNotice('搜索接口测试成功 · '+(r.elapsed_ms/1000).toFixed(2)+' 秒')
    })
  }
  const dirty=!!saved&&(mode!==saved.mode||(mode==='manual'&&proxy!==saved.proxy))
  const current=status?.follow_role?'auto':status?.provider
  return <section className="detail-card info-network"><h2>联网服务设置</h2>
    <EdgeSettings/>
    <p className="network-summary">{!status?'正在读取…':status.follow_role?'自动跟随角色模型':status.provider==='off'?'已关闭搜索':'固定使用 '+status.provider_name}</p>
    {status?.follow_role&&<p className="muted">开启聊天地球后，官方 DeepSeek 模型自动使用自己的密钥搜索，可能另计费。其他模型使用 {status.provider_name}。群聊按首位发言角色选择。</p>}
    <details className="network-advanced"><summary>高级设置</summary><p className="muted">只影响联网查询，不改变聊天模型的连接。系统代理读取系统/环境的 HTTPS 代理（不支持 PAC、SOCKS 或认证代理）；代理不可用时不会自动直连。</p>{status&&<><dl><dt>{status.follow_role?'其他模型的搜索服务':'搜索供应商'}</dt><dd>{status.provider_name}</dd><dt>公开网页阅读</dt><dd>{status.follow_role&&status.fetch_preference?'已启用 · 跟随官方 DeepSeek 角色（共享搜索额度）':status.fetch_enabled?'已启用（共享搜索额度）':'关闭'}</dd><dt>搜索词上限</dt><dd>{status.search_max_chars} 字符</dd><dt>搜索及阅读次数（UTC日）</dt><dd>{status.used.search} / {status.limits.search}</dd><dt>支持供应商</dt><dd>{status.providers.map(p=>p.name).join(" / ")}</dd></dl><p className="muted">界面保存后覆盖 config.toml 初始值，0 禁用对应功能。{provider!=='auto'&&provider!=='off'&&!(provider==='deepseek'&&source)&&<>搜索密钥环境变量 {status.providers.find(p=>p.id===provider)?.key_env}</>}</p>
      <label>搜索供应商<select aria-label="搜索供应商" disabled={busy} value={provider} onChange={e=>setProvider(e.target.value)}><option value="auto">自动跟随角色模型（推荐）</option>{status.providers.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}<option value="off">关闭</option></select></label>
      {provider==='deepseek'&&<>
        <label>搜索密钥来源<select aria-label="搜索密钥来源" value={source} disabled={busy} onChange={e=>setSource(e.target.value)}>
          <option value="">独立环境变量</option>
          {invalid&&<option disabled value={source}>原模型已变更，请重新选择</option>}
          {eligible.map(m=><option key={m.id} value={m.id+'@'+m.revision}>使用模型 · {m.label}</option>)}
        </select></label>
        <p className="muted">DeepSeek Search 仅接收公开查询词，可能单独计费。天气问题也使用网页搜索，结果以网页发布时间为准。{eligible.length?'只保存模型引用，不复制密钥。':'如需复用密钥，请先启用已配置密钥的 DeepSeek 官方模型。'}</p>
      </>}
      {provider==='auto'&&<p className="muted">保存后，在目标会话发送「搜索：公开关键词」即可验证。无需单独配置官方模型的搜索密钥。</p>}
      <label>每日独立搜索及阅读额度<input aria-label="每日搜索额度" type="number" min={0} max={1000} value={searchLimit} disabled={busy} onChange={e=>setSearchLimit(e.target.value)}/></label>
      {provider!=='deepseek'&&<label>每日天气额度<input aria-label="每日天气额度" type="number" min={0} max={1000} value={weatherLimit} disabled={busy} onChange={e=>setWeatherLimit(e.target.value)}/></label>}
      <div className="detail-card">
        <label>网页域名检测<input aria-label="网页域名检测" maxLength={253} value={domain} disabled={busy} onChange={e=>{setDomain(e.target.value);setDnsNote('')}}/></label>
        <p className="muted">使用已保存的连接方式。仅遇到 Fake-IP 时向 Google 公共 DNS 发送域名，不读取网页，不消耗搜索和模型额度。</p>
        <button type="button" className="secondary" disabled={busy||!domain.trim()} onClick={diagnose}>检测网页域名</button>
        {dnsNote&&<p aria-live="polite">{dnsNote}</p>}
        <label>实际读取测试 · 使用已保存的设置<input value={pageUrl} disabled={busy} maxLength={1000} onChange={e=>{setPageUrl(e.target.value);setReport(undefined)}}/></label>
        {status?.follow_role&&<select aria-label="测试阅读模型" value={testId} disabled={busy} onChange={e=>{setTestId(e.target.value);setReport(undefined)}}>
          <option value="">选择官方模型密钥</option>{eligible.map(m=><option key={m.id} value={m.id}>{m.label}</option>)}
        </select>}
        <button type="button" className="secondary" disabled={busy||!status||!pageUrl.trim()} onClick={testPage}>测试网页读取</button>
        {report&&<div aria-live="polite">{report.source??report.code}{report.truncated?' · 节选':''}
          <PageAttempts items={report.attempts}/>
          {report.text&&<pre style={{maxHeight:300,overflow:'auto',whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{report.text}</pre>}
        </div>}
      </div>
      <label><input type="checkbox" aria-label="允许网页阅读" checked={fetch&&(provider==='auto'||provider==='deepseek')} disabled={busy||(provider!=='deepseek'&&provider!=='auto')} onChange={e=>setFetch(e.target.checked)}/>允许 DeepSeek 阅读公开网页</label>
      <p className="muted">{provider==='auto'?'自动跟随时，官方 DeepSeek 角色使用自己的模型密钥阅读，不需单独配置。':provider==='deepseek'?(selected?'阅读使用上方选定的官方模型密钥。':'使用独立环境变量 CYBERLIFE_SEARCH_DEEPSEEK_KEY。'):'请选择自动跟随或 DeepSeek 后启用网页阅读。'} 保存后重新开启地球开关，粘贴单条公开 HTTPS 链接即可自动尝试阅读。阅读计入搜索额度，可能另计费。</p>
      <label>每日原生联网模型请求额度（默认关闭）<input aria-label="每日原生联网额度" type="number" min={0} max={100} value={nativeLimit} disabled={busy} onChange={e=>setNativeLimit(e.target.value)}/></label>
      <p className="muted">原生请求已用 {status.native_used} / {status.native_limit}。服务端实际搜索次数、Token 和金额不可在客户端精确预限制，金额预算开启时禁止原生模式。</p>
      <button className="primary" disabled={busy||dirty||invalid} onClick={saveConfig}>保存搜索与额度</button>
      <details><summary>今日联网请求及费用估算（UTC）</summary>{status.request_stats.length?status.request_stats.map((a,i)=><p key={i}>{a.provider} · {a.operation} · {a.status} · {a.count} 次 · {a.cost_mills===null?'费用未知':('¥'+(a.cost_mills/1000).toFixed(3)+' 已知估算')}</p>):<p>暂无新请求记录</p>}<p className="muted">仅 DeepSeek 独立有效结果按 ¥0.005/次估算；未确认费用不按零计，原生工具费用不单独收费、模型 Token 另计。</p></details></>}<label>连接方式<select aria-label="联网连接方式" disabled={busy||!saved} value={mode} onChange={e=>setMode(e.target.value as Network['mode'])}><option value="direct">直接连接</option><option value="system">使用系统 / 环境代理</option><option value="manual">手动 HTTP 代理</option></select></label>
      {mode==='manual'&&<label>代理地址<input aria-label="联网代理地址" value={proxy} placeholder="http://127.0.0.1:7890" disabled={busy} onChange={e=>setProxy(e.target.value)}/></label>}<p className="muted">连接15秒 · 读取20秒 · 总计45秒；搜索不自动重试。</p><div className="modal-actions">{provider!=='auto'&&<button className="secondary" disabled={busy||!saved||dirty||!status||status.provider==='off'||provider!==current||invalid||source!==sourceOf(status)} onClick={test}>搜索接口测试</button>}<button className="primary" disabled={busy||!saved} onClick={save}>保存联网设置</button></div></details>{busy&&<p>处理中…</p>}{notice&&<p role="status">{notice}</p>}{error&&<p role="alert" className="chat-error">{error}</p>}</section>
}
