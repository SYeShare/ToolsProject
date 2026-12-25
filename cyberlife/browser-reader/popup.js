const statusLine=document.querySelector('#status')
const editor=document.querySelector('textarea')
const copyButton=document.querySelector('button')
async function preview(){
  const [tab]=await chrome.tabs.query({active:true,currentWindow:true})
  const [{result}]=await chrome.scripting.executeScript({target:{tabId:tab.id},func:extractPage})
  if(!result)throw Error()
  editor.value=result.text
  statusLine.textContent=(result.selected?'已选文字':'网页正文')+(result.cut?' · 已截取前 6500 个字符':'')+' · 可编辑'
  copyButton.disabled=false
}
// Installed in the isolated world of this CyberLife document only.
function connectPage(enable){
  if(!['http://127.0.0.1:8765','http://localhost:8765'].includes(location.origin))return false
  if(enable===null)return !!globalThis.cyberReader&&!globalThis.cyberReader.signal.aborted
  globalThis.cyberReader?.abort()
  const send=data=>window.postMessage({type:'cyber-edge-result',...data},location.origin)
  if(!enable){
    globalThis.cyberReader=null
    send({ready:false})
    return false
  }
  const controller=new AbortController()
  globalThis.cyberReader=controller
  const signal=controller.signal
  signal.addEventListener('abort',()=>{chrome.runtime.sendMessage({action:'stop'}).catch(()=>{})})
  window.addEventListener('pagehide',()=>controller.abort(),{once:true,signal})
  window.addEventListener('message',async e=>{
    if(e.source!==window||e.origin!==location.origin||e.data?.type!=='cyber-edge-request')return
    const {id,url}=e.data
    if(!id){
      try{
        const reply=await chrome.runtime.sendMessage({action:'probe'})
        if(!signal.aborted)send({ready:reply?.ready===true,probe:e.data.probe})
      }catch{if(!signal.aborted)send({ready:false,probe:e.data.probe})}
      return
    }
    if(!/^[a-f0-9-]{36}$/.test(id))return
    try{
      const result=await chrome.runtime.sendMessage({action:'read',url,extended:e.data.extended===true})
      if(!signal.aborted)send({id,result})
    }catch{send({id,result:{error:'EDGE_OFF'},ready:false})}
  },{signal})
  // The permission prompt may outlive the popup. The page checks the worker itself.
  const ping=()=>window.postMessage({type:'cyber-edge-request'},location.origin)
  window.addEventListener('focus',ping,{signal})
  for(const delay of [0,600,1800,4500,9000])setTimeout(()=>{if(!signal.aborted)ping()},delay)
  return true
}

async function init(){
  const [tab]=await chrome.tabs.query({active:true,currentWindow:true})
  if(!/^http:\/\/(127\.0\.0\.1|localhost):8765\//.test(tab.url))return preview()
  editor.hidden=true
  document.querySelector('h2').textContent='CyberLife · 知乎辅助阅读'
  editor.nextElementSibling.textContent='仅连接当前页面，刷新或关闭后失效。已开启联网的私聊发送知乎回答链接时，公开读取失败后可使用当前登录状态读取正文并交给聊天模型。优先使用本窗口现有回答页，否则打开后台页。每次计 1 次阅读额度。无需复制。'
  const [{result:app}]=await chrome.scripting.executeScript({target:{tabId:tab.id},func:async()=>{
    const health=await fetch('/api/v1/health',{cache:'no-store',redirect:'error'}).then(r=>r.json())
    return health.private_context===true&&!!health.ui_contract&&health.edge_reader===true
  }})
  if(!app){statusLine.textContent='当前页面不支持连接，请先启动新版 CyberLife';return}
  const run=async enable=>(await chrome.scripting.executeScript({target:{tabId:tab.id},func:connectPage,args:[enable]}))[0].result
  const access={origins:['https://www.zhihu.com/*']}
  let enabled=await run(null)&&await chrome.permissions.contains(access)
  function render(){
    statusLine.textContent=enabled?'此页面已连接':'此页面未连接'
    copyButton.textContent=enabled?'断开当前页面':'授权并连接当前页面'
    copyButton.disabled=false
  }
  copyButton.onclick=async()=>{
    copyButton.disabled=true
    try{
      if(enabled)enabled=await run(false)
      else{
        const binding=run(true)
        const [bound,granted]=await Promise.all([binding,chrome.permissions.request(access)])
        enabled=bound&&granted
        if(!enabled){
          await run(false)
          render();statusLine.textContent='未连接，请核对知乎访问权限';return
        }
        await run(true)
      }
      render()
    }catch{render();statusLine.textContent='连接失败，请刷新 CyberLife 后重试'}
  }
  render()
}
init().catch(()=>{statusLine.textContent='未能确定当前正文。请展开目标回答并滚到屏幕中央，或选中文字后重新点击扩展。'})
copyButton.onclick=async()=>{
  if(!editor.value.startsWith('【浏览器摘录】')||editor.value.length>8000){
    statusLine.textContent='请保留开头的【浏览器摘录】，总长度不超过 8000。'
    return
  }
  try{
    await navigator.clipboard.writeText(editor.value)
    statusLine.textContent='已复制，请在 CyberLife 私聊中粘贴。'
  }catch{
    editor.focus()
    editor.select()
    statusLine.textContent='请按 Ctrl+C 手动复制。'
  }
}

const origins=['https://www.zhihu.com/*','http://127.0.0.1/*']
const label=document.querySelector('#pairState')
const grant=document.querySelector('#grant')
const bind=document.querySelector('#bind')
const forget=document.querySelector('#forget')
async function manage(action='status'){
  try{
    const code=bind.querySelector('input').value.trim()
    if(action==='pair'&&!/^\d{8}$/.test(code)){label.textContent='请输入 8 位配对码';return}
    const result=await chrome.runtime.sendMessage({action,code})
    label.textContent=result.state
    grant.hidden=await chrome.permissions.contains({origins})
    bind.hidden=!grant.hidden||!!result.paired
    forget.hidden=!result.paired
    if(result.paired)bind.querySelector('input').value=''
  }catch{label.textContent='扩展未响应，请重新加载'}
}
grant.onclick=async()=>{await chrome.permissions.request({origins});await manage()}
document.querySelector('#pair').onclick=()=>manage('pair')
forget.onclick=()=>manage('forget')
void manage()
