import {useEffect,useRef,useState} from 'react'
import {Box,Plus,Edit3} from 'lucide-react'
import type {ModelProfile,ModelDraft,Run,Accepted} from '../types'
import {active} from '../types'
import {api,errorText} from '../api/client'
import {LanSettings,PriceEditor} from './Billing'
import {VisionCapability} from './ImageAttachments'
const defaults:ModelDraft={label:'',model_name:'',base_url:'https://api.example.com/v1',secret_ref:'CYBERLIFE_API_KEY_DEFAULT',context_tokens:32768,temperature:0.7,max_output_tokens:1024,enabled:false,include_usage:true}
type Preset={id:string;label:string;base_url:string;secret_ref:string;include_usage:boolean}
type Presets={items:Preset[];trusted_lan_base_urls:string[];local_encryption:boolean}
const credentialLabels={stored:'本机加密密钥已保存',available:'环境变量已配置',missing:'密钥尚未配置',none:'未使用密钥'}
export function Models({models,onChange}:{models:ModelProfile[];onChange:(m:ModelProfile)=>void}){
  const [editing,setEditing]=useState<ModelProfile|null|undefined>(undefined)
  const [draft,setDraft]=useState<ModelDraft>(defaults)
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  const [notice,setNotice]=useState('')
  const [diagnostic,setDiagnostic]=useState<{model:ModelProfile;run:Run}|null>(null)
  const [probe,setProbe]=useState<{model:ModelProfile;ids:string[];found:boolean}|null>(null)
  const [picked,setPicked]=useState('')
  const [presets,setPresets]=useState<Presets|null>(null)
  const [credential,setCredential]=useState<ModelProfile|null>(null)
  const [key,setKey]=useState('')
  const [pricing,setPricing]=useState<ModelProfile|null>(null)
  async function refreshLan(){const [p,m]=await Promise.all([api<Presets>('/model-presets'),api<{items:ModelProfile[]}>('/models')]);setPresets(p);m.items.forEach(onChange)}
  const pending=useRef(false)
  useEffect(()=>{const c=new AbortController();void api<Presets>('/model-presets',{signal:c.signal}).then(setPresets).catch(e=>{if(!c.signal.aborted)setError(errorText(e))});return()=>c.abort()},[])
  useEffect(()=>{
    if(!diagnostic||!active(diagnostic.run))return
    const c=new AbortController()
    const poll=()=>void api<Run>('/runs/'+diagnostic.run.id,{signal:c.signal}).then(run=>{if(!c.signal.aborted)setDiagnostic(x=>x?.run.id===run.id?{...x,run}:x)}).catch(e=>{if(!c.signal.aborted)setError(errorText(e))})
    const t=setInterval(poll,1000);poll();return()=>{clearInterval(t);c.abort()}
  },[diagnostic?.run.id,diagnostic?.run.status])
  async function removeModel(m:ModelProfile){
    if(pending.current||!window.confirm('删除模型 '+m.label+'？将停用并清除当前密钥配置；历史聊天及费用仍保留。若角色仍绑定此模型，需先更换绑定。旧备份不会删除。'))return
    pending.current=true;setBusy(true);setError('');setNotice('')
    try{await api('/models/'+m.id,{method:'DELETE',body:{expected_revision:m.revision}});onChange({...m,enabled:false,archived_at:new Date().toISOString()});setProbe(null);setNotice('模型已删除，历史记录保留。')}catch(e){setError(errorText(e))}finally{pending.current=false;setBusy(false)}
  }
  async function enableModel(m:ModelProfile){
    if(pending.current||!m.model_name||!window.confirm('启用 '+m.label+'？启用不会联网；首次发送或聊天测试仍需要授权。'))return
    pending.current=true;setBusy(true);setError('');setNotice('')
    try{const config:ModelDraft={label:m.label,model_name:m.model_name,base_url:m.base_url,secret_ref:m.secret_ref,context_tokens:m.context_tokens,temperature:m.temperature,max_output_tokens:m.max_output_tokens,include_usage:!!m.include_usage,enabled:true};onChange(await api<ModelProfile>('/models/'+m.id,{method:'PATCH',body:{expected_revision:m.revision,config}}));setProbe(null);setNotice('模型已启用，可进行聊天测试。')}catch(e){setError(errorText(e))}finally{pending.current=false;setBusy(false)}
  }
  async function testChat(m:ModelProfile){
    if(pending.current||active(diagnostic?.run??null)||!window.confirm('向 '+m.base_url+'/chat/completions 发送固定短消息（模型 '+m.model_name+'，最多128输出Token）？会使用已配置密钥、计入用量和费用，不发送个人角色、历史或记忆。'))return
    pending.current=true;setBusy(true);setError('');setNotice('')
    try{const a=await api<Accepted>('/models/'+m.id+'/chat-test',{method:'POST',body:{approved_revision:m.revision}});setDiagnostic({model:m,run:{id:a.run_id,conversation_id:'',status:a.status,max_turns:1,current_turn:0,error_code:null}})}catch(e){setError(errorText(e))}finally{pending.current=false;setBusy(false)}
  }
  async function cancelTest(){
    if(!diagnostic||pending.current)return
    pending.current=true;setBusy(true)
    try{const run=await api<Run>('/runs/'+diagnostic.run.id+'/cancel',{method:'POST',body:{}});setDiagnostic(x=>x&&x.run.id===run.id?{...x,run}:x)}catch(e){setError(errorText(e))}finally{pending.current=false;setBusy(false)}
  }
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
      onChange(result);setCredential(null);setProbe(null);setNotice(remove?'密钥已清除。':'密钥已加密保存。请先获取模型列表，填写模型 ID，然后点击启用和聊天测试。')
    }catch(e){setError(errorText(e))}finally{setKey('');pending.current=false;setBusy(false)}
  }
  function edit(m:ModelProfile|null){
    setEditing(m);setKey('');setError('');setProbe(null)
    setDraft(m?{label:m.label,model_name:m.model_name,base_url:m.base_url,secret_ref:m.secret_ref,context_tokens:m.context_tokens,temperature:m.temperature,max_output_tokens:m.max_output_tokens,enabled:!!m.enabled,include_usage:!!m.include_usage}:{...defaults})
  }
  const clearKey=!key&&editing?.secret_source==='dpapi'&&(
    draft.base_url.trim().replace(/\/$/,'')!==editing.base_url.replace(/\/$/,'')||!!draft.secret_ref
  )
  async function save(){
    if(pending.current)return
    if(draft.max_output_tokens>=draft.context_tokens){setError('最大输出 Token 必须小于上下文上限');return}
    pending.current=true;setBusy(true);setError('')
    try{
      const result=await api<ModelProfile>(editing?'/models/'+editing.id:'/models',{method:editing?'PATCH':'POST',body:editing?{expected_revision:editing.revision,config:key?{...draft,secret_ref:'',enabled:false}:clearKey?{...draft,enabled:false}:draft,...(key?{new_key:key}:clearKey?{clear_stored_key:true}:{})}:draft})
      onChange(result);setEditing(undefined);setProbe(null);setKey('');setNotice(key?'新密钥已加密保存，模型已停用，请核对后启用。':clearKey?'模型已保存并停用，旧密钥已清除。请核对新配置后再启用。':result.enabled?'模型已保存，可聊天测试。':'模型已保存，填写密钥并获取模型列表后启用。')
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
    <LanSettings onChange={refreshLan}/><div className="model-list">{models.map(m=><article className="model-row" key={m.id}><div><strong>{m.label}</strong><p>{m.model_name} · {m.provider==='mock'?'离线 Mock':m.enabled?'已启用':'已停用'}</p>{m.base_url&&<><p className="muted">{m.base_url}</p><p className="muted">{credentialLabels[m.credential_status??'none']} · {m.include_usage?'请求流式用量':'兼容模式（不请求流式用量）'}</p></>}<VisionCapability modelId={m.id} provider={m.provider} revision={m.revision}/></div>{m.provider!=='mock'&&<div className="role-actions"><button className="secondary" disabled={busy} onClick={()=>edit(m)}><Edit3 size={15}/>编辑</button>{!m.enabled&&<button className="secondary" disabled={busy||!m.model_name} onClick={()=>void enableModel(m)}>启用</button>}<button className="secondary" disabled={busy||!m.enabled||!m.model_name||active(diagnostic?.run??null)} onClick={()=>void testChat(m)}>聊天测试</button><button className="secondary danger-action" disabled={busy} onClick={()=>void removeModel(m)}>删除模型</button><button className="secondary" disabled={busy} onClick={()=>setPricing(m)}>计费配置</button><button className="secondary" disabled={busy} onClick={()=>void check(m)}>连接测试 / 模型列表</button><button className="secondary" disabled={busy||!presets?.local_encryption} onClick={()=>{setCredential(m);setKey('');setError('')}}>设置密钥</button>{(m.secret_source==='dpapi'||m.secret_ref)&&<button className="secondary" disabled={busy} onClick={()=>void changeKey(m,true)}>清除密钥配置</button>}</div>}</article>)}</div>
    {notice&&<p role="status">{notice}</p>}{diagnostic&&<section className="probe-results"><strong>{diagnostic.model.label} · 聊天测试</strong><p className="muted">{diagnostic.model.base_url}/chat/completions</p><p role="status">{active(diagnostic.run)?"测试中…":diagnostic.run.status==="completed"?"聊天接口测试成功":"聊天测试结束："+diagnostic.run.status+(diagnostic.run.error_code?" · "+diagnostic.run.error_code:"")}</p>{diagnostic.run.diagnostic?.detail&&<p className="chat-error">{diagnostic.run.diagnostic.detail}</p>}{diagnostic.run.diagnostic?.reply&&<p className="diagnostic-reply">{diagnostic.run.diagnostic.reply}</p>}{diagnostic.run.turn_metrics?.map(t=><p key={t.turn_index}>输入 / 输出：{t.input_tokens??"未上报"} / {t.output_tokens??"未上报"} · 估算：{t.estimated_cost===null||t.estimated_cost===undefined?"未知":t.currency+" "+t.estimated_cost}</p>)}{active(diagnostic.run)?<button disabled={busy} onClick={()=>void cancelTest()}>停止测试</button>:<button onClick={()=>setDiagnostic(null)}>关闭测试结果</button>}</section>}{editing===undefined&&!credential&&error&&<p className="chat-error" role="alert">{error}</p>}
    {probe&&<div className="probe-results"><strong>{probe.model.label} · 列表请求成功</strong><p>{probe.found?'列表包含已配置的模型。':'返回的列表中未找到已配置的模型。'} 不代表聊天接口已通过验证。</p><select aria-label="返回的模型列表" size={Math.min(6,Math.max(2,probe.ids.length))} value={picked} onChange={e=>setPicked(e.target.value)}>{probe.ids.map(id=><option key={id}>{id}</option>)}</select><button className="secondary" disabled={busy||!picked} onClick={usePicked}>使用选中模型</button></div>}
    <button className="primary" disabled={busy} onClick={()=>edit(null)}><Plus size={16}/>添加模型</button>
    {editing!==undefined&&<div className="modal-backdrop"><form className="modal model-editor" onSubmit={e=>{e.preventDefault();void save()}}><h2>{editing?'编辑模型':'添加模型'}</h2>
      {!editing&&<label>供应商预设<select aria-label="供应商预设" defaultValue="custom" disabled={!presets||busy} onChange={e=>template(e.target.value)}><option value="custom">自定义兼容接口</option>{presets?.items.map(p=><option key={p.id} value={p.id}>{p.label}</option>)}<option value="lan">可信局域网网关</option></select></label>}
      <label>显示名称<input required maxLength={64} value={draft.label} onChange={e=>setDraft({...draft,label:e.target.value})}/></label>
      <label>模型名称 / ID<input required={draft.enabled} placeholder="可先留空，保存后获取模型列表" maxLength={160} value={draft.model_name} onChange={e=>setDraft({...draft,model_name:e.target.value})}/></label>
      <label>API Base URL（含 /v1 等前缀）<input required type="url" disabled={busy} maxLength={512} value={draft.base_url} onChange={e=>setDraft({...draft,base_url:e.target.value})}/></label>
      <p className="muted">实际列表请求：{draft.base_url.replace(/\/$/,"")}/models；聊天：{draft.base_url.replace(/\/$/,"")}/chat/completions。常见 OpenAI 兼容服务需要 /v1 前缀，请以供应商说明为准。</p>{/^https?:\/\/[^/]+\/?$/.test(draft.base_url)&&<p className="muted">当前仅填写服务根地址，若供应商使用 /v1，请先添加对应精确白名单。<button type="button" disabled={busy} className="secondary" onClick={()=>setDraft({...draft,base_url:draft.base_url.replace(/\/$/,"")+"/v1"})}>补充 /v1</button></p>}{editing&&<label>新 API Key（留空不替换）<input type="password" aria-label="新 API Key" disabled={busy||!presets?.local_encryption} autoComplete="new-password" maxLength={8192} value={key} onChange={e=>setKey(e.target.value)} placeholder={editing.secret_source==='dpapi'?'已加密保存，不显示原密钥':'输入新的本机密钥'}/></label>}
      {editing&&!presets?.local_encryption&&<p className="muted">本机加密暂不可用，可使用环境变量。</p>}
      <label>API Key 环境变量名<input disabled={busy||!!key} maxLength={82} value={key?'':draft.secret_ref} onChange={e=>setDraft({...draft,secret_ref:e.target.value})}/></label><p className="muted">这里填 CYBERLIFE_API_KEY_ 开头的变量名，不填真实 Key；也可保存模型后点击“设置密钥”，由 Windows 当前用户加密保存。无密钥留空。</p>
      <label>上下文 Token 上限<input required type="number" min={1024} max={2000000} value={draft.context_tokens} onChange={e=>setDraft({...draft,context_tokens:e.target.valueAsNumber})}/></label>
      <label>温度<input required type="number" min={0} max={2} step="any" value={draft.temperature} onChange={e=>setDraft({...draft,temperature:e.target.valueAsNumber})}/></label>
      <label>最大输出 Token<input required type="number" min={128} max={2048} value={draft.max_output_tokens} onChange={e=>setDraft({...draft,max_output_tokens:e.target.valueAsNumber})}/></label>
      {editing?<label className="check-label"><input type="checkbox" disabled={busy||clearKey||!!key} checked={!key&&!clearKey&&draft.enabled} onChange={e=>setDraft({...draft,enabled:e.target.checked})}/>启用（发送时仍需授权）</label>:<p className="muted">新增后请编辑确认启用。保存不发送任何请求。</p>}
      <label className="check-label"><input type="checkbox" checked={draft.include_usage} disabled={busy} onChange={e=>setDraft({...draft,include_usage:e.target.checked})}/>请求流式用量（不兼容时关闭，不自动重试）</label>
      <p className="muted">局域网仅允许上方可信白名单的精确地址。HTTP 会明文传输密钥和消息；地址修改需重新授权。</p>
      {error&&<p className="chat-error" role="alert">{error}</p>}
      <div className="model-save">
        {key&&<p className="muted">将使用本机加密的新密钥，移除原密钥配置并停用模型，需重新启用。</p>}
        {clearKey&&<p className="chat-error" role="status">更换地址或密钥来源将清除本机旧密钥并停用模型。旧备份不变，取消可保留原配置。</p>}
        <div className="modal-actions"><button type="button" disabled={busy} onClick={()=>{setKey('');setEditing(undefined)}}>取消</button><button className="primary" disabled={busy}>{key?'保存配置和新密钥':clearKey?'清除旧密钥并保存':'保存'}</button></div>
      </div>
    </form></div>}
    {pricing&&<PriceEditor model={pricing} onClose={()=>setPricing(null)}/>}
    {credential&&<div className="modal-backdrop"><form className="modal" onSubmit={e=>{e.preventDefault();void changeKey(credential)}}><h2>设置 API Key</h2><p className="muted">{credential.label} · {credential.base_url}</p><p>仅 Windows 当前用户可解密。保存后停用模型，需重新启用；不会发送网络请求。现有密钥不会回显。</p><label>API Key<input aria-label="API Key" type="password" autoComplete="off" required maxLength={8192} value={key} onChange={e=>setKey(e.target.value)}/></label>{error&&<p role="alert" className="chat-error">{error}</p>}<div className="modal-actions"><button type="button" disabled={busy} onClick={()=>{setKey('');setCredential(null);setError('')}}>取消</button><button className="primary" disabled={busy||!key}>加密保存</button></div></form></div>}
  </section>
}
