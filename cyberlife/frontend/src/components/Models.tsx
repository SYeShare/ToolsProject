import {useState} from 'react'
import {Box,Plus,Edit3} from 'lucide-react'
import type {ModelProfile,ModelDraft} from '../types'
import {api,errorText} from '../api/client'
const defaults:ModelDraft={label:'',model_name:'',base_url:'https://api.example.com/v1',secret_ref:'CYBERLIFE_API_KEY_DEFAULT',context_tokens:32768,temperature:0.7,max_output_tokens:1024,enabled:false}
export function Models({models,onChange}:{models:ModelProfile[];onChange:(m:ModelProfile)=>void}){
  const [editing,setEditing]=useState<ModelProfile|null|undefined>(undefined)
  const [draft,setDraft]=useState<ModelDraft>(defaults)
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  const [probe,setProbe]=useState<{label:string;ids:string[];found:boolean}|null>(null)
  function edit(m:ModelProfile|null){
    setEditing(m);setError('')
    setDraft(m?{label:m.label,model_name:m.model_name,base_url:m.base_url,secret_ref:m.secret_ref,context_tokens:m.context_tokens,temperature:m.temperature,max_output_tokens:m.max_output_tokens,enabled:!!m.enabled}:{...defaults})
  }
  async function save(){
    if(busy)return
    setBusy(true);setError('')
    try{
      const result=await api<ModelProfile>(editing?'/models/'+editing.id:'/models',{method:editing?'PATCH':'POST',body:editing?{expected_revision:editing.revision,config:draft}:draft})
      onChange(result);setEditing(undefined)
    }catch(e){setError(errorText(e))}finally{setBusy(false)}
  }
  async function check(m:ModelProfile){
    if(busy||!window.confirm('向 '+m.base_url+' 请求模型列表，可能发送配置的 API Key，不发送聊天历史。确认？'))return
    setBusy(true);setError('');setProbe(null)
    try{
      const result=await api<{model_ids:string[];configured_model_found:boolean}>('/models/'+m.id+'/probe',{method:'POST',body:{approved_revision:m.revision}})
      setProbe({label:m.label,ids:result.model_ids,found:result.configured_model_found})
    }catch(e){setError(errorText(e))}finally{setBusy(false)}
  }
  return <section className="detail-card model-manager"><h2><Box size={20}/>模型管理</h2><p className="muted">默认 Mock。新增配置先停用；外部模型发送前会显示授权提示。当前仅支持 HTTPS 公网 OpenAI-compatible 文本接口。</p>
    <div className="model-list">{models.map(m=><article className="model-row" key={m.id}><div><strong>{m.label}</strong><p>{m.model_name} · {m.provider==='mock'?'离线 Mock':m.enabled?'已启用':'已停用'}</p>{m.base_url&&<p className="muted">{m.base_url}</p>}</div>{m.provider!=='mock'&&<div className="role-actions"><button className="secondary" disabled={busy} onClick={()=>edit(m)}><Edit3 size={15}/>编辑</button><button className="secondary" disabled={busy} onClick={()=>void check(m)}>获取模型列表</button></div>}</article>)}</div>
    {editing===undefined&&error&&<p className="chat-error" role="alert">{error}</p>}
    {probe&&<div className="probe-results"><strong>{probe.label} · 列表请求成功</strong><p>{probe.found?'列表包含已配置的模型。':'返回的列表中未找到已配置的模型。'} 不代表聊天接口已通过验证。</p><select aria-label="返回的模型列表" size={Math.min(6,Math.max(2,probe.ids.length))}>{probe.ids.map(id=><option key={id}>{id}</option>)}</select></div>}
    <button className="primary" disabled={busy} onClick={()=>edit(null)}><Plus size={16}/>添加模型</button>
    {editing!==undefined&&<div className="modal-backdrop"><form className="modal" onSubmit={e=>{e.preventDefault();void save()}}><h2>{editing?'编辑模型':'添加模型'}</h2>
      <label>显示名称<input required maxLength={64} value={draft.label} onChange={e=>setDraft({...draft,label:e.target.value})}/></label>
      <label>模型名称 / ID<input required maxLength={160} value={draft.model_name} onChange={e=>setDraft({...draft,model_name:e.target.value})}/></label>
      <label>API Base URL（含 /v1 等前缀）<input required type="url" maxLength={512} value={draft.base_url} onChange={e=>setDraft({...draft,base_url:e.target.value})}/></label>
      <label>API Key 环境变量名<input maxLength={82} value={draft.secret_ref} onChange={e=>setDraft({...draft,secret_ref:e.target.value})}/></label><p className="muted">这里只填 CYBERLIFE_API_KEY_ 开头的变量名，不填真实 Key；无密钥服务留空。密钥在启动软件前设置。</p>
      <label>上下文 Token 上限<input required type="number" min={1024} max={2000000} value={draft.context_tokens} onChange={e=>setDraft({...draft,context_tokens:e.target.valueAsNumber})}/></label>
      <label>温度<input required type="number" min={0} max={2} step={0.1} value={draft.temperature} onChange={e=>setDraft({...draft,temperature:e.target.valueAsNumber})}/></label>
      <label>最大输出 Token<input required type="number" min={128} max={2048} value={draft.max_output_tokens} onChange={e=>setDraft({...draft,max_output_tokens:e.target.valueAsNumber})}/></label>
      {editing?<label className="check-label"><input type="checkbox" checked={draft.enabled} onChange={e=>setDraft({...draft,enabled:e.target.checked})}/>启用（发送时仍需授权）</label>:<p className="muted">新增后请编辑确认启用。保存不发送任何请求。</p>}
      {error&&<p className="chat-error" role="alert">{error}</p>}
      <div className="modal-actions"><button type="button" disabled={busy} onClick={()=>setEditing(undefined)}>取消</button><button className="primary" disabled={busy}>保存</button></div>
    </form></div>}
  </section>
}
