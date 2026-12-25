importScripts('extract.js')
const site='https://www.zhihu.com/*'
const busy=new Map()
const local=url=>/^http:\/\/(127\.0\.0\.1|localhost):8765\//.test(url)
const allowed=url=>/^https:\/\/www\.zhihu\.com\/question\/[0-9]{1,24}\/answer\/[0-9]{1,24}\/?$/.test(url)
const matches=(current,url)=>current?.split(/[?#]/)[0].replace(/\/$/,'')===url.replace(/\/$/,'')
const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms))

async function readAnswer(url,sender,token,extended){
  const windowId=sender.tab.windowId
  if(!await chrome.permissions.contains({origins:[site]}))return {error:'EDGE_OFF'}
  const tabs=await chrome.tabs.query({windowId,url:site})
  const existing=tabs.find(t=>matches(t.url,url))
  let tab
  const deadline=Date.now()+12000
  try{
    tab=existing||await chrome.tabs.create({windowId,url,active:false})
    let previous=''
    while(Date.now()<deadline){
      if(busy.get(sender.tab.id)!==token)return {error:'EDGE_OFF'}
      const current=await chrome.tabs.get(tab.id)
      if(current.status==='complete'){
        if(!matches(current.url,url))return {error:'EDGE_LOGIN'}
        const [{result}]=await chrome.scripting.executeScript({target:{tabId:tab.id},func:extractPage,args:[url,extended]})
        if(result?.error)return result
        if(result?.text&&result.text===previous)return result
        previous=result?.text||''
      }
      await pause(400)
    }
    return {error:previous?'EDGE_TIMEOUT':'EDGE_MISSING'}
  }finally{
    if(tab&&!existing){
      try{
        const latest=await chrome.tabs.get(tab.id)
        if(!latest.active&&!latest.pinned&&!latest.pendingUrl&&matches(latest.url,url))await chrome.tabs.remove(tab.id)
      }catch{ /* already closed */ }
    }
  }
}

chrome.runtime.onMessage.addListener((m,sender,respond)=>{
  if(sender.id!==chrome.runtime.id||!sender.tab||sender.frameId!==0||!local(sender.url))return
  const key=sender.tab.id
  if(m.action==='probe'){
    chrome.permissions.contains({origins:[site]}).then(ready=>respond({ready}),()=>respond({ready:false}))
    return true
  }
  if(m.action==='stop'){busy.delete(key);return}
  if(m.action!=='read'||typeof m.url!=='string'||!allowed(m.url)||busy.has(key)){
    respond({error:'EDGE_OFF'});return
  }
  const token={}
  busy.set(key,token)
  readAnswer(m.url,sender,token,m.extended===true).catch(()=>({error:'EDGE_OFF'})).then(respond).finally(()=>{
    if(busy.get(key)===token)busy.delete(key)
  })
  return true
})

// The persistent reader never receives a CyberLife UI session.
const endpoint='http://127.0.0.1:8765/api/v1/edge/bridge'
const access={origins:[site,'http://127.0.0.1/*']}
const storage=chrome.storage.local
const bytes=s=>new TextEncoder().encode(s)
const hex=buffer=>Array.from(new Uint8Array(buffer),n=>n.toString(16).padStart(2,'0')).join('')
const storageReady=storage.setAccessLevel({accessLevel:'TRUSTED_CONTEXTS'})
async function exchange(data,key){
  const headers={'Content-Type':'application/json'}
  let signing
  if(key){
    data.time=Math.floor(Date.now()/1000)
    data.nonce=crypto.randomUUID()
    signing=await crypto.subtle.importKey('raw',bytes(key),{name:'HMAC',hash:'SHA-256'},false,['sign'])
    headers['X-Edge-Proof']=hex(await crypto.subtle.sign('HMAC',signing,bytes(JSON.stringify(data))))
  }
  const response=await fetch(endpoint,{method:'POST',headers,body:JSON.stringify(data),
    credentials:'omit',cache:'no-store',redirect:'error',signal:AbortSignal.timeout(9000)})
  if(!response.ok)throw Error(String(response.status))
  const reply=await response.json()
  if(!key)return reply
  if(hex(await crypto.subtle.sign('HMAC',signing,bytes(reply.message)))!==reply.proof)throw Error('proof')
  const message=JSON.parse(reply.message)
  if(message.nonce!==data.nonce)throw Error('nonce')
  return message
}
let running=false
let state='等待连接'
let generation=0
async function listen(){
  if(running)return
  running=true
  const epoch=generation
  try{
    await storageReady
    const {pairKey}=await storage.get('pairKey')
    if(!pairKey){state='未配对';return}
    let delay=1000
    while(epoch===generation){
      if(!await chrome.permissions.contains(access)){state='缺少权限，请恢复授权';return}
      try{
        const job=await exchange({action:'poll'},pairKey)
        if(epoch!==generation)return
        state='已连接'
        delay=1000
        if(!job.id)continue
        if(typeof job.url!=='string'||!allowed(job.url))throw Error('url')
        const token={}
        busy.set('desktop',token)
        let answer
        try{
          const windows=await chrome.windows.getAll({windowTypes:['normal']})
          const win=windows.find(w=>!w.incognito)
          if(!win)throw Error('window')
          answer=await readAnswer(job.url,{tab:{windowId:win.id,id:'desktop'}},token,job.extended===true)
        }catch{answer={error:'EDGE_OFF'}}
        finally{busy.delete('desktop')}
        if(epoch!==generation||!await chrome.permissions.contains(access))return
        const {text,truncated,error}=answer
        await exchange({action:'result',id:job.id,body:{action:'result',url:job.url,ticket:job.ticket,text,truncated,error}},pairKey)
      }catch(e){
        state=e.message==='403'?'配对失效，请核对桌面设置':'等待本地服务，自动重连中'
        await pause(delay)
        delay=Math.min(delay*2,15000)
      }
    }
  }finally{
    running=false
    if(epoch!==generation)void listen()
  }
}
chrome.runtime.onMessage.addListener((m,sender,respond)=>{
  if(sender.id!==chrome.runtime.id||sender.url!==chrome.runtime.getURL('popup.html'))return
  async function manage(){
    await storageReady
    if(m.action==='pair'&&/^[0-9]{8}$/.test(m.code)&&await chrome.permissions.contains(access)){
      const {key}=await exchange({action:'pair',code:m.code})
      if(!/^[a-f0-9]{64}$/.test(key))throw Error()
      await storage.set({pairKey:key})
      generation++
      busy.delete('desktop')
      state='配对成功，正在连接'
    }
    if(m.action==='forget'){
      await storage.remove('pairKey')
      generation++
      busy.delete('desktop')
      state='未配对'
    }
    void listen()
    return {state,paired:!!(await storage.get('pairKey')).pairKey}
  }
  manage().then(respond,()=>respond({state:'配对失败，请核对配对码、权限及服务状态'}))
  return true
})
chrome.alarms.onAlarm.addListener(a=>{if(a.name==='reader')void listen()})
async function resume(){
  if(!await chrome.alarms.get('reader'))await chrome.alarms.create('reader',{periodInMinutes:1})
  void listen()
}
chrome.runtime.onStartup.addListener(resume)
chrome.runtime.onInstalled.addListener(resume)
void resume()
