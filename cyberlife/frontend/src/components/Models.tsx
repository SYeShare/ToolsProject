import {useEffect,useRef,useState} from 'react'
import {Box,Plus,Edit3} from 'lucide-react'
import type {ModelProfile,ModelDraft} from '../types'
import {api,errorText} from '../api/client'
import {LanSettings,PriceEditor} from './Billing'
const defaults:ModelDraft={label:'',model_name:'',base_url:'https://api.example.com/v1',secret_ref:'CYBERLIFE_API_KEY_DEFAULT',context_tokens:32768,temperature:0.7,max_output_tokens:1024,enabled:false,include_usage:true}
type Preset={id:string;label:string;base_url:string;secret_ref:string;include_usage:boolean}
type Presets={items:Preset[];trusted_lan_base_urls:string[];local_encryption:boolean}
const credentialLabels={stored:'本机加密密钥已保存',available:'环境变量已配置',missing:'密钥尚未配置',none:'未使用密钥'}
export function Models({models,onChange}:{models:ModelProfile[];onChange:(m:ModelProfile)=>void}){
  const [editing,setEditing]=useState<ModelProfile|null|undefined>(undefined)
  const [draft,setDraft]=useState<ModelDraft>(defaults)
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  const [probe,setProbe]=useState<{model:ModelProfile;ids:string[];found:boolean}|null>(null)
  const [picked,setPicked]=useState('')
  const [presets,setPresets]=useState<Presets|null>(null)
  const [credential,setCredential]=useState<ModelProfile|null>(null)
  const [key,setKey]=useState('')
  const [pricing,setPricing]=useState<ModelProfile|null>(null)
  async function refreshLan(){const [p,m]=await Promise.all([api<Presets>('/model-presets'),api<{items:ModelProfile[]}>('/models')]);setPresets(p);m.items.forEach(onChange)}
  const pending=useRef(false)
  useEffect(()=>{const c=new AbortController();void api<Presets>('/model-presets',{signal:c.signal}).then(setPresets).catch(e=>{if(!c.signal.aborted)setError(errorText(e))});return()=>c.abort()},[])
  function template(id:string){
    const p=presets?.items.find(x=>x.id===id)
    if(p)setDraft({...draft,label:p.label,model_name:'',base_url:p.base_url,secret_ref:p.secret_ref,include_usage:p.include_usage,enabled:false})
    else if(id==='lan')setDraft({...draft,label:'局域网模型',model_name:'',base_url:presets?.trusted_lan_base_urls[0]??'',secret_ref:'',include_usage:false,enabled:false})
    else setDraft({...defaults})
  }
  async function changeKey(m:ModelProfile,remove=false){
    if(pending.current||(!remove&&!key))return
    if(remove&&!window.confirm('清除密钥配置并停用该模型？旧备份中的加密密钥不会删除。'))return
    pending.current=true;setBusy(true);setError('')
    try{
      const result=await api<ModelProfile>('/models/'+m.id+'/credential',{method:remove?'DELETE':'POST',body:remove?{expected_revision:m.revision}:{expected_revision:m.revision,key}})
      onChange(result);setCredential(null);setProbe(null)
    }catch(e){setError(errorText(e))}finally{setKey('');pending.current=false;setBusy(false)}
  }
  function edit(m:ModelProfile|null){
    setEditing(m);setError('');setProbe(null)
    setDraft(m?{label:m.label,model_name:m.model_name,base_url:m.base_url,secret_ref:m.secret_ref,context_tokens:m.context_tokens,temperature:m.temperature,max_output_tokens:m.max_output_tokens,enabled:!!m.enabled,include_usage:!!m.include_usage}:{...defaults})
  }
  async function save(){
    if(pending.current)return
    pending.current=true;setBusy(true);setError('')
    try{
      const result=await api<ModelProfile>(editing?'/models/'+editing.id:'/models',{method:editing?'PATCH':'POST',body:editing?{expected_revision:editing.revision,config:draft}:draft})
      onChange(result);setEditing(undefined);setProbe(null)
    }catch(e){setError(errorText(e))}finally{pending.current=false;setBusy(false)}
  }
  async function check(m:ModelProfile){
    if(pending.current||!window.confirm('向 '+m.base_url+' 请求模型列表，可能发送配置的 API Key，不发送聊天历史。'+(m.base_url.startsWith('http:')?'HTTP 明文传输，仅限已信任局域网。':'')+'确认？'))return
    pending.current=true;setBusy(true);setError('');setProbe(null)
    try{
      const result=await api<{model_ids:string[];configured_model_found:boolean}>('/models/'+m.id+'/probe',{method:'POST',body:{approved_revision:m.revision}})
      setProbe({model:m,ids:result.model_ids,found:result.configured_model_found});setPicked(result.model_ids[0]??'')
    }catch(e){setError(errorText(e))}finally{pending.current=false;setBusy(false)}
  }
  function usePicked(){if(!probe||!picked)return;const m=models.find(x=>x.id===probe.model.id);if(!m||m.revision!==probe.model.revision){setError('模型配置已变化，请重新获取列表');setProbe(null);return}edit(m);setDraft(d=>({...d,model_name:picked}))}
  return <section className="detail-card model-manager"><h2><Box size={20}/>模型管理</h2><p className="muted">默认 Mock。新增配置先停用；外部模型发送前会显示授权提示。支持公网 HTTPS OpenAI 兼容文本接口及精确配置的可信局域网接口。</p>
    <LanSettings onChange={refreshLan}/><div className="model-list">{models.map(m=><article className="model-row" key={m.id}><div><strong>{m.label}</strong><p>{m.model_name} · {m.provider==='mock'?'离线 Mock':m.enabled?'已启用':'已停用'}</p>{m.base_url&&<><p className="muted">{m.base_url}</p><p className="muted">{credentialLabels[m.credential_status??'none']} · {m.include_usage?'请求流式用量':'兼容模式（不请求流式用量）'}</p></>}</div>{m.provider!=='mock'&&<div className="role-actions"><button className="secondary" disabled={busy} onClick={()=>edit(m)}><Edit3 size={15}/>编辑</button><button className="secondary" disabled={busy} onClick={()=>setPricing(m)}>计费配置</button><button className="secondary" disabled={busy} onClick={()=>void check(m)}>连接测试 / 模型列表</button><button className="secondary" disabled={busy||!presets?.local_encryption} onClick={()=>{setCredential(m);setKey('');setError('')}}>设置密钥</button>{(m.secret_source==='dpapi'||m.secret_ref)&&<button className="secondary" disabled={busy} onClick={()=>void changeKey(m,true)}>清除密钥配置</button>}</div>}</article>)}</div>
    {editing===undefined&&!credential&&error&&<p className="chat-error" role="alert">{error}</p>}
    {probe&&<div className="probe-results"><strong>{probe.model.label} · 列表请求成功</strong><p>{probe.found?'列表包含已配置的模型。':'返回的列表中未找到已配置的模型。'} 不代表聊天接口已通过验证。</p><select aria-label="返回的模型列表" size={Math.min(6,Math.max(2,probe.ids.length))} value={picked} onChange={e=>setPicked(e.target.value)}>{probe.ids.map(id=><option key={id}>{id}</option>)}</select><button className="secondary" disabled={busy||!picked} onClick={usePicked}>使用选中模型</button></div>}
    <button className="primary" disabled={busy} onClick={()=>edit(null)}><Plus size={16}/>添加模型</button>
    {editing!==undefined&&<div className="modal-backdrop"><form className="modal" onSubmit={e=>{e.preventDefault();void save()}}><h2>{editing?'编辑模型':'添加模型'}</h2>
      {!editing&&<label>供应商预设<select aria-label="供应商预设" defaultValue="custom" disabled={!presets||busy} onChange={e=>template(e.target.value)}><option value="custom">自定义兼容接口</option>{presets?.items.map(p=><option key={p.id} value={p.id}>{p.label}</option>)}<option value="lan">可信局域网网关</option></select></label>}
      <label>显示名称<input required maxLength={64} value={draft.label} onChange={e=>setDraft({...draft,label:e.target.value})}/></label>
      <label>模型名称 / ID<input required={draft.enabled} placeholder="可先留空，保存后获取模型列表" maxLength={160} value={draft.model_name} onChange={e=>setDraft({...draft,model_name:e.target.value})}/></label>
      <label>API Base URL（含 /v1 等前缀）<input required type="url" disabled={busy||editing?.secret_source==='dpapi'} maxLength={512} value={draft.base_url} onChange={e=>setDraft({...draft,base_url:e.target.value})}/></label>
      <label>API Key 环境变量名<input disabled={busy||editing?.secret_source==='dpapi'} maxLength={82} value={draft.secret_ref} onChange={e=>setDraft({...draft,secret_ref:e.target.value})}/></label><p className="muted">这里填 CYBERLIFE_API_KEY_ 开头的变量名，不填真实 Key；也可保存模型后点击“设置密钥”，由 Windows 当前用户加密保存。无密钥留空。已加密密钥需先清除才能修改地址。</p>
      <label>上下文 Token 上限<input required type="number" min={1024} max={2000000} value={draft.context_tokens} onChange={e=>setDraft({...draft,context_tokens:e.target.valueAsNumber})}/></label>
      <label>温度<input required type="number" min={0} max={2} step={0.1} value={draft.temperature} onChange={e=>setDraft({...draft,temperature:e.target.valueAsNumber})}/></label>
      <label>最大输出 Token<input required type="number" min={128} max={2048} value={draft.max_output_tokens} onChange={e=>setDraft({...draft,max_output_tokens:e.target.valueAsNumber})}/></label>
      {editing?<label className="check-label"><input type="checkbox" checked={draft.enabled} onChange={e=>setDraft({...draft,enabled:e.target.checked})}/>启用（发送时仍需授权）</label>:<p className="muted">新增后请编辑确认启用。保存不发送任何请求。</p>}
      <label className="check-label"><input type="checkbox" checked={draft.include_usage} disabled={busy} onChange={e=>setDraft({...draft,include_usage:e.target.checked})}/>请求流式用量（不兼容时关闭，不自动重试）</label>
      <p className="muted">局域网仅允许上方可信白名单的精确地址。HTTP 会明文传输密钥和消息；地址修改需重新授权。</p>
      {error&&<p className="chat-error" role="alert">{error}</p>}
      <div className="modal-actions"><button type="button" disabled={busy} onClick={()=>setEditing(undefined)}>取消</button><button className="primary" disabled={busy}>保存</button></div>
    </form></div>}
    {pricing&&<PriceEditor model={pricing} onClose={()=>setPricing(null)}/>}
    {credential&&<div className="modal-backdrop"><form className="modal" onSubmit={e=>{e.preventDefault();void changeKey(credential)}}><h2>设置 API Key</h2><p className="muted">{credential.label} · {credential.base_url}</p><p>仅 Windows 当前用户可解密。保存后停用模型，需重新启用；不会发送网络请求。现有密钥不会回显。</p><label>API Key<input aria-label="API Key" type="password" autoComplete="off" required maxLength={8192} value={key} onChange={e=>setKey(e.target.value)}/></label>{error&&<p role="alert" className="chat-error">{error}</p>}<div className="modal-actions"><button type="button" disabled={busy} onClick={()=>{setKey('');setCredential(null);setError('')}}>取消</button><button className="primary" disabled={busy||!key}>加密保存</button></div></form></div>}
  </section>
}
