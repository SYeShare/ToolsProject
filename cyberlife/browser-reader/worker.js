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
