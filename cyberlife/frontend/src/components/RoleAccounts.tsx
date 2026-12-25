import {useEffect,useState} from 'react'
import {api,errorText} from '../api/client'
import type {Character} from '../types'

type Fields={platform:string;identifier:string;label:string;note:string;homepage:string;status:string;ownership:string}
type Entry=Fields&{id?:string}
type List={revision:number;items:Entry[]}
type Channel={id:string;label:string;platform:string;account_id:string;mode:string;revision:number;binding:{character_id:string;character_revision:number}|null}
const blank:Fields={platform:'',identifier:'',label:'',note:'',homepage:'',status:'unverified',ownership:'mine'}
const statuses:Record<string,string>={unverified:'未核对',confirmed:'本人已核对',disabled:'已停用'}
const platforms=['邮箱','Google','Microsoft','知乎','B站','QQ','X']
export function RoleAccounts({role,close}:{role:Character;close:()=>void}){
  const root='/characters/'+role.id+'/accounts'
  const [list,setList]=useState<List>()
  const [channels,setChannels]=useState<Channel[]>([])
  const [edit,setEdit]=useState<Entry>()
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  const [notice,setNotice]=useState('')
  const archived=!!role.archived_at
  async function load(){
    const [records,ch]=await Promise.all([api<List>(root),api<{items:Channel[]}>('/channels')])
    setList(records);setChannels(ch.items)
  }
  useEffect(()=>{void load().catch(e=>setError(errorText(e)))},[root])
  function start(item:Entry){
    setNotice('');setError('');setEdit(item)
  }
  async function act(task:()=>Promise<void>){
    setBusy(true);setError('');setNotice('')
    try{await task()}catch(e){setError(errorText(e))}finally{setBusy(false)}
  }
  function save(item:Entry,remove=false){
    if(!list||busy)return
    if(remove&&!window.confirm('解除「'+item.identifier+'」并移除本角色的本地备注？不会注销平台账号或改变渠道绑定。'))return
    const record=remove?null:Object.fromEntries(Object.keys(blank).map(k=>[k,item[k as keyof Fields]]))
    void act(async()=>{
      setList(await api<List>(root,{method:'PATCH',body:{revision:list.revision,id:item.id,record}}))
      setEdit(undefined);setNotice(remove?'已解除本地关联':'账号资料已保存')
    })
  }
  function bind(c:Channel){
    if(busy||!window.confirm((c.binding?'解除':'建立')+'渠道「'+c.label+'」与 '+role.name+' 的绑定？此渠道已批准的待发内容将回到待审核状态。'))return
    void act(async()=>{
      await api('/channels/'+c.id+'/binding',{method:'PATCH',body:{expected_revision:c.revision,character_id:c.binding?null:role.id}})
      await load();setNotice(c.binding?'已解除渠道绑定':'渠道已绑定')
    })
  }
  return <div className="modal-backdrop"><section className="modal role-accounts" role="dialog" aria-modal="true" aria-label="关联账号" style={{width:'min(610px,94vw)',overflowWrap:'anywhere'}}>
    <h2>{role.name} · 关联账号</h2>
    <p className="muted">资料仅保存在本机，不自动登录，不发送给模型。请勿填写密码、验证码或密钥。</p>
    {error&&<p role="alert" className="chat-error">{error}</p>}
    {notice&&<p role="status">{notice}</p>}
    {edit?<form onSubmit={ev=>{ev.preventDefault();save(edit)}} autoComplete="off">
      <fieldset disabled={busy} style={{border:0,padding:0,display:'grid',gap:10,minWidth:0}}>
        <label>账号归属<select value={edit.ownership} onChange={ev=>setEdit({...edit,ownership:ev.target.value})}>
          <option value="mine">我的账号 · 可关联多个角色</option><option value="role">角色专属 · 仅限 {role.name}</option>
        </select></label>
        <label>平台<input required aria-label="账号平台" list="role-platforms" maxLength={40} placeholder="选择或输入其他平台" value={edit.platform} onChange={ev=>setEdit({...edit,platform:ev.target.value})}/></label>
        <datalist id="role-platforms">{platforms.map(p=><option key={p} value={p}/>)}</datalist>
        <label>账号标识<input required aria-label="账号标识" maxLength={160} placeholder="邮箱、用户名或 UID" value={edit.identifier} onChange={ev=>setEdit({...edit,identifier:ev.target.value})}/></label>
        <label>账号名称<input maxLength={60} placeholder="可选，便于区分" value={edit.label} onChange={ev=>setEdit({...edit,label:ev.target.value})}/></label>
        <label>个人主页<input type="url" pattern="https://.+" placeholder="https://…" maxLength={500} value={edit.homepage} onChange={ev=>setEdit({...edit,homepage:ev.target.value})}/></label>
        <label>状态（手动标记）<select value={edit.status} onChange={ev=>setEdit({...edit,status:ev.target.value})}>{Object.entries(statuses).map(([k,v])=><option value={k} key={k}>{v}</option>)}</select></label>
        <label>备注<textarea rows={2} maxLength={300} value={edit.note} onChange={ev=>setEdit({...edit,note:ev.target.value})}/></label>
        <div className="modal-actions"><button type="button" onClick={()=>{setEdit(undefined);setError('')}}>取消</button><button className="primary" disabled={!edit.platform.trim()||!edit.identifier.trim()}>保存账号</button></div>
      </fieldset>
    </form>:<>
      <h3>本地账号资料</h3>
      {list&&!list.items.length&&<p className="muted">暂无关联。可新增账号，或从下方已有渠道填入资料。</p>}
      {list?.items.map(item=><article key={item.id} className="detail-card">
        <strong>{item.platform} · {item.label||item.identifier}</strong> · {item.ownership==='mine'?'我的账号':'角色专属'} · {statuses[item.status]}
        {item.label&&<div>{item.identifier}</div>}
        {item.homepage&&<a href={item.homepage} target="_blank" rel="noopener noreferrer">打开个人主页</a>}
        {item.note&&<p>{item.note}</p>}
        <div className="role-actions"><button disabled={busy||archived} onClick={()=>start(item)}>编辑账号</button><button disabled={busy} onClick={()=>save(item,true)}>解除关联</button></div>
      </article>)}
      <button className="secondary" disabled={!list||busy||archived} onClick={()=>start(blank)}>新增账号</button>
      <h3>已有渠道</h3>
      <p className="muted">填入资料只复制平台和标识。渠道绑定单独管理，沿用渠道中心的读写权限。{!channels.length&&'暂无渠道。'}</p>
      {channels.map(c=>{
        const own=c.binding?.character_id===role.id
        const other=!!c.binding&&!own
        return <article className="detail-card" key={c.id}>
          <strong>{c.label}</strong> · {c.platform} / {c.mode} · {c.account_id}
          <p>{own?'已绑定本角色':other?'已绑定其他角色':'未绑定'}</p>
          <div className="role-actions">
            {!other&&<button disabled={busy||archived} onClick={()=>start({...blank,platform:c.platform,identifier:c.account_id})}>填入资料</button>}
            {!other&&<button disabled={busy||(!own&&(archived||!role.enabled))} onClick={()=>bind(c)}>{own?'解除渠道绑定':'绑定此渠道'}</button>}
          </div>
        </article>
      })}
      <div className="modal-actions"><button disabled={busy} onClick={close}>关闭账号管理</button></div>
    </>}
  </section></div>
}
