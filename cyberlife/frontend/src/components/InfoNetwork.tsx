import {useEffect,useRef,useState} from 'react'
import {api,errorText} from '../api/client'
type RequestStat={provider:string;operation:string;status:string;count:number;cost_mills:number|null}
type InfoStatus={weather_proxy_issue?:string|null;revision:number;native_limit:number;native_used:number;fetch_preference:boolean;request_stats:RequestStat[];provider:string;provider_name:string;fetch_enabled:boolean;search_max_chars:number;providers:{id:string;name:string;key_env:string}[];limits:{search:number;weather:number};used:{search:number;weather:number};day_utc:string}
type Network={mode:'direct'|'system'|'manual';proxy:string;revision:number}
export function InfoNetwork(){
  const [saved,setSaved]=useState<Network|null>(null),[mode,setMode]=useState<Network['mode']>('direct'),[proxy,setProxy]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('')
  const [status,setStatus]=useState<InfoStatus|null>(null)
  const [provider,setProvider]=useState('brave'),[searchLimit,setSearchLimit]=useState('5'),[weatherLimit,setWeatherLimit]=useState('20'),[nativeLimit,setNativeLimit]=useState('0'),[fetch,setFetch]=useState(false)
  const lock=useRef(false)
  function applyStatus(s:InfoStatus){setStatus(s);setProvider(s.provider);setSearchLimit(String(s.limits.search));setWeatherLimit(String(s.limits.weather));setNativeLimit(String(s.native_limit));setFetch(s.fetch_preference)}
  function saveConfig(){
    if(!status)return
    const values=[searchLimit,weatherLimit,nativeLimit]
    if(values.some(v=>!/^\d+$/.test(v))||Number(searchLimit)>1000||Number(weatherLimit)>1000||Number(nativeLimit)>100){setError('请输入范围内的整数额度');return}
    if(!window.confirm('保存搜索供应商及额度？旧联网授权将失效。原生联网额度是模型请求次数，非服务端搜索次数或 Token 硬上限。'))return
    void action(async()=>{const r=await api<InfoStatus>('/info/config',{method:'PATCH',body:{provider,daily_search_limit:Number(searchLimit),daily_weather_limit:Number(weatherLimit),daily_native_limit:Number(nativeLimit),fetch_enabled:fetch,expected_revision:status.revision,confirm:true}});applyStatus(r);setSaved(await api<Network>('/info/settings'));setNotice('搜索设置已保存，立即生效。')})
  }
  useEffect(()=>{const c=new AbortController();void api<InfoStatus>('/info/status',{signal:c.signal}).then(applyStatus).catch(e=>{if(!c.signal.aborted)setError(errorText(e))});void api<Network>('/info/settings',{signal:c.signal}).then(r=>{setSaved(r);setMode(r.mode);setProxy(r.proxy)}).catch(e=>{if(!c.signal.aborted)setError(errorText(e))});return()=>c.abort()},[])
  async function action(fn:()=>Promise<void>){if(lock.current)return;lock.current=true;setBusy(true);setError('');setNotice('');try{await fn()}catch(e){setError(errorText(e))}finally{lock.current=false;setBusy(false)}}
  function save(){if(!saved||!window.confirm('保存联网查询连接方式？仅影响天气和网页搜索，不改变模型 API。代理可观察连接元数据，请仅使用信任的代理。'))return;void action(async()=>{const r=await api<Network>('/info/settings',{method:'PATCH',body:{mode,proxy:mode==='manual'?proxy:'',expected_revision:saved.revision,confirm:true}});setSaved(r);setMode(r.mode);setProxy(r.proxy);applyStatus(await api<InfoStatus>('/info/status'));setNotice('联网设置已保存，立即生效。回到会话后请重新开启地球开关。')})}
  function test(service:'weather'|'search'){if(!window.confirm(service==='weather'?'向 Open-Meteo 发送固定常州坐标进行测试？仅限个人非商业用途。':'向 '+status?.provider_name+' 发送固定公开关键词 Open-Meteo 测试？需要独立 Key，可能收费。'))return;void action(async()=>{const r=await api<{ok:boolean;elapsed_ms:number}>('/info/test',{method:'POST',body:{service,confirm:true,expected_provider:status?.provider}});applyStatus(await api<InfoStatus>('/info/status'));setNotice((service==='weather'?'天气':'搜索')+'接口测试成功 · '+(r.elapsed_ms/1000).toFixed(2)+' 秒')})}
  const dirty=!!saved&&(mode!==saved.mode||(mode==='manual'&&proxy!==saved.proxy))
  return <section className="detail-card info-network"><h2>联网服务设置</h2><p className="muted">仅影响 Open-Meteo 天气和当前网页搜索供应商。系统代理读取系统/环境的 HTTPS 代理（不支持 PAC、SOCKS 或认证代理）；代理不可用时不会自动直连。</p>{status&&<><dl><dt>搜索供应商</dt><dd>{status.provider_name}</dd><dt>公开网页阅读</dt><dd>{status.fetch_enabled?'已启用（共享搜索额度）':'关闭'}</dd><dt>搜索词上限</dt><dd>{status.search_max_chars} 字符</dd><dt>搜索及阅读次数（UTC日）</dt><dd>{status.used.search} / {status.limits.search}</dd><dt>天气请求次数（UTC日）</dt><dd>{status.used.weather} / {status.limits.weather}</dd><dt>支持供应商</dt><dd>{status.providers.map(p=>p.name).join(" / ")}</dd></dl><p className="muted">界面保存后覆盖 config.toml 初始值，0 禁用对应功能。独立搜索 Key 仍使用环境变量：{status.providers.find(p=>p.id===provider)?.key_env}</p>
      <label>搜索供应商<select aria-label="搜索供应商" disabled={busy} value={provider} onChange={e=>setProvider(e.target.value)}>{status.providers.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}<option value="off">关闭</option></select></label>
      <label>每日独立搜索及阅读额度<input aria-label="每日搜索额度" type="number" min={0} max={1000} value={searchLimit} disabled={busy} onChange={e=>setSearchLimit(e.target.value)}/></label>
      <label>每日天气额度<input aria-label="每日天气额度" type="number" min={0} max={1000} value={weatherLimit} disabled={busy} onChange={e=>setWeatherLimit(e.target.value)}/></label>
      <label><input type="checkbox" checked={fetch} disabled={busy||provider!=='deepseek'} onChange={e=>setFetch(e.target.checked)}/>允许 DeepSeek 手动阅读公开网页</label>
      <label>每日原生联网模型请求额度（默认关闭）<input aria-label="每日原生联网额度" type="number" min={0} max={100} value={nativeLimit} disabled={busy} onChange={e=>setNativeLimit(e.target.value)}/></label>
      <p className="muted">原生请求已用 {status.native_used} / {status.native_limit}。服务端实际搜索次数、Token 和金额不可在客户端精确预限制，金额预算开启时禁止原生模式。</p>
      <button className="primary" disabled={busy||dirty} onClick={saveConfig}>保存搜索与额度</button>
      <details><summary>今日联网请求及费用估算（UTC）</summary>{status.request_stats.length?status.request_stats.map((a,i)=><p key={i}>{a.provider} · {a.operation} · {a.status} · {a.count} 次 · {a.cost_mills===null?'费用未知':('¥'+(a.cost_mills/1000).toFixed(3)+' 已知估算')}</p>):<p>暂无新请求记录</p>}<p className="muted">仅 DeepSeek 独立有效结果按 ¥0.005/次估算；未确认费用不按零计，原生工具费用不单独收费、模型 Token 另计。</p></details></>}<label>连接方式<select aria-label="联网连接方式" disabled={busy||!saved} value={mode} onChange={e=>setMode(e.target.value as Network['mode'])}><option value="direct">直接连接</option><option value="system">使用系统 / 环境代理</option><option value="manual">手动 HTTP 代理</option></select></label>
      {mode==='system'&&status?.weather_proxy_issue&&<p role="alert" className="chat-error">
        天气服务缺少可用的系统代理，聊天模型的连接不受影响。若网络允许直连，请选「直接连接」并保存。需要代理时，请选「手动 HTTP 代理」并填写可信地址。
      </p>}
      {mode==='manual'&&<label>代理地址<input aria-label="联网代理地址" value={proxy} placeholder="http://127.0.0.1:7890" disabled={busy} onChange={e=>setProxy(e.target.value)}/></label>}<p className="muted">连接15秒 · 读取20秒 · 总计45秒；天气临时异常最多重试1次，搜索不自动重试。天气缓存5分钟。</p><div className="modal-actions"><button className="secondary" disabled={busy||!saved||dirty} onClick={()=>test('weather')}>天气接口测试</button><button className="secondary" disabled={busy||!saved||dirty||!status||status.provider==='off'} onClick={()=>test('search')}>搜索接口测试</button><button className="primary" disabled={busy||!saved} onClick={save}>保存联网设置</button></div>{busy&&<p>处理中…</p>}{notice&&<p role="status">{notice}</p>}{error&&<p role="alert" className="chat-error">{error}</p>}</section>
}
