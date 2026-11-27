import assert from 'node:assert/strict'
import {spawn} from 'node:child_process'
import {mkdtemp,readFile,rm,mkdir,writeFile} from 'node:fs/promises'
import {existsSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {join,resolve} from 'node:path'
import {setTimeout as sleep} from 'node:timers/promises'
import {createServer} from 'node:net'

const root=resolve(import.meta.dirname,'..')
const local=process.argv.includes('--local')
const edge=process.env.CYBERLIFE_EDGE || [
  join(process.env['ProgramFiles(x86)']||'C:/Program Files (x86)','Microsoft/Edge/Application/msedge.exe'),
  join(process.env.ProgramFiles||'C:/Program Files','Microsoft/Edge/Application/msedge.exe')
].find(existsSync)
assert(edge&&existsSync(edge),'Microsoft Edge executable not found')
assert(existsSync(join(root,'dist-v4-memory/index.html')),'Run npm run build first')
const profile=await mkdtemp(join(tmpdir(),'cyberlife-ui-'))
const testHome=local?await mkdtemp(join(tmpdir(),'cyberlife-backend-')):null
const evidence=join(root,'logs','ui-smoke')
await mkdir(evidence,{recursive:true})
let server,browser,ws
const issues=[]
let nextId=0
const pending=new Map()
async function eventually(fn,label,ms=10000){
  const end=Date.now()+ms
  let last
  while(Date.now()<end){
    try{const result=await fn();if(result)return result}catch(e){last=e}
    await sleep(100)
  }
  throw new Error(label+' timed out'+(last?': '+last.message:''))
}
async function freePort(){
  const listener=createServer()
  await new Promise((ok,fail)=>{listener.once('error',fail);listener.listen(0,'127.0.0.1',ok)})
  const port=listener.address().port
  await new Promise(ok=>listener.close(ok))
  return port
}
function call(method,params={}){
  const id=++nextId
  return new Promise((ok,fail)=>{
    const timer=setTimeout(()=>{pending.delete(id);fail(new Error(method+' timeout'))},10000)
    pending.set(id,{ok,fail,timer})
    ws.send(JSON.stringify({id,method,params}))
  })
}
async function evaluate(expression){
  const result=await call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true})
  if(result.exceptionDetails)throw new Error(result.exceptionDetails.exception?.description||result.exceptionDetails.text)
  return result.result.value
}
const check=async(expr,label)=>{await eventually(()=>evaluate(expr),label);console.log('PASS '+label)}
const click=async(expr)=>evaluate('(()=>{const e='+expr+';if(!e||e.disabled)throw Error("button unavailable");e.click();return true})()')
const button=(text)=>'Array.from(document.querySelectorAll("button")).find(e=>e.textContent.trim()==='+JSON.stringify(text)+')'
async function input(text){
  await evaluate('(()=>{const e=document.querySelector("textarea[aria-label=\\\"输入消息\\\"]");Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,"value").set.call(e,'+JSON.stringify(text)+');e.dispatchEvent(new Event("input",{bubbles:true}));return true})()')
}
async function screenshot(name){
  const result=await call('Page.captureScreenshot',{format:'png',captureBeyondViewport:false})
  await writeFile(join(evidence,name),Buffer.from(result.data,'base64'))
}
async function size(width,height){
  await call('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile:false})
}
try{
  const port=await freePort()
  if(local){
    const python=join(root,'..','.venv','Scripts','python.exe')
    assert(existsSync(python),'Run Prepare-CyberLife.bat first')
    await writeFile(join(testHome,'config.toml'),'[server]\nport = '+port+'\n')
    server=spawn(python,['-m','cyberlife','--ui'],{cwd:join(root,'..'),env:{...process.env,CYBERLIFE_HOME:testHome},stdio:'ignore',windowsHide:true})
  }else{
    server=spawn(process.execPath,[join(root,'node_modules/vite/bin/vite.js'),'preview','--host','127.0.0.1','--port',String(port),'--strictPort'],{cwd:root,stdio:'ignore',windowsHide:true})
  }
  server.on('error',e=>issues.push(e.message))
  const url='http://127.0.0.1:'+port
  await eventually(async()=>{const r=await fetch(url,{signal:AbortSignal.timeout(1000)});return r.ok},'local preview HTTP')
  browser=spawn(edge,['--headless=new','--disable-gpu','--disable-background-networking','--disable-sync','--disable-extensions','--disable-component-update','--no-first-run','--no-default-browser-check','--remote-debugging-port=0','--user-data-dir='+profile,'about:blank'],{stdio:'ignore',windowsHide:true})
  browser.on('error',e=>issues.push(e.message))
  const devPort=await eventually(async()=>Number((await readFile(join(profile,'DevToolsActivePort'),'utf8')).split(/\r?\n/)[0]),'Edge DevTools')
  const target=await eventually(async()=>{const list=await fetch('http://127.0.0.1:'+devPort+'/json/list').then(r=>r.json());return list.find(t=>t.type==='page'&&t.webSocketDebuggerUrl)},'page target')
  ws=new WebSocket(target.webSocketDebuggerUrl)
  await new Promise((ok,fail)=>{ws.addEventListener('open',ok,{once:true});ws.addEventListener('error',fail,{once:true})})
  ws.addEventListener('message',e=>{
    const data=JSON.parse(e.data)
    if(data.id&&pending.has(data.id)){
      const p=pending.get(data.id);pending.delete(data.id);clearTimeout(p.timer)
      data.error?p.fail(new Error(data.error.message)):p.ok(data.result)
    }else if(data.method==='Runtime.exceptionThrown')issues.push(data.params.exceptionDetails.exception?.description||data.params.exceptionDetails.text)
  })
  await call('Runtime.enable');await call('Page.enable')
  await size(1280,800);await call('Page.navigate',{url})
  await check('document.querySelector(".chat-heading h1")?.textContent.includes("赛博生活")','group demo renders')
  await check('document.querySelector(".chat-subtitle")?.textContent.includes("不写数据库")','demo explicitly isolated')
  await check('document.querySelectorAll(".message").length===4&&getComputedStyle(document.querySelector(".details")).display!=="none"','desktop three columns and four messages')
  await screenshot('desktop-1280x800.png')
  await evaluate('(()=>{const e=document.querySelector(".turn-setting select");e.value="1";e.dispatchEvent(new Event("change",{bubbles:true}));return true})()')
  await click('document.querySelector(".mention-button")')
  await click('Array.from(document.querySelectorAll(".mention-menu button")).find(e=>e.textContent==="晚星")')
  await input('界面自动检查：单轮')
  await click(button('发送'))
  await check('document.querySelector(".typing")!==null','streaming placeholder')
  await check('document.querySelector(".run-note")?.textContent.includes("本轮交流结束")','one turn finishes')
  await check('document.querySelectorAll(".message").length===6&&Array.from(document.querySelectorAll(".message-meta strong")).at(-1).textContent==="晚星"','mention selects speaker and one reply')
  await input('界面自动检查：停止')
  await click(button('发送'))
  await check('document.querySelector(".typing")!==null','second run starts')
  await click(button('停止'))
  await sleep(1300)
  await check('document.querySelector(".run-note")?.textContent.includes("已停止")&&document.querySelectorAll(".message").length===7&&!document.querySelector(".typing")','stop prevents late replies')
  await click('document.querySelector(".pause-button")')
  await input('暂停验证')
  await check('Array.from(document.querySelectorAll("button")).find(e=>e.textContent.trim()==="发送").disabled','pause disables send')
  await click('document.querySelector(".pause-button")')
  await click('Array.from(document.querySelectorAll(".session")).find(e=>e.textContent.includes("私聊 · 小满"))')
  await check('document.querySelector(".chat-heading h1")?.textContent.includes("小满")&&document.querySelectorAll(".message").length===1','private chat isolation')
  await click(button('角色库'))
  await check('document.querySelectorAll(".role-card").length===3','role library')
  await click(button('系统设置'))
  await check('document.querySelector(".page-heading h1")?.textContent==="系统设置"','settings')
  await click('Array.from(document.querySelectorAll(".session")).find(e=>e.textContent.includes("群聊"))')
  await size(960,640)
  await check('getComputedStyle(document.querySelector(".details")).display==="none"&&document.querySelector(".composer").getBoundingClientRect().right<=innerWidth','narrow layout')
  await screenshot('narrow-960x640.png')
  if(local){
    await size(1280,800)
    await click('document.querySelector(".mode-switch")')
    await check('document.querySelector(".connection")?.textContent.includes("本地服务已连接")','local backend connected')
    await check('document.querySelectorAll(".session").length===0','demo data did not enter database')
    await click(button('角色库'))
    await click(button('新建角色'))
    await evaluate('(()=>{const e=document.querySelector(".modal input");Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value").set.call(e,"联调角色");e.dispatchEvent(new Event("input",{bubbles:true}));return true})()')
    await click(button('保存'))
    await check('document.querySelector(".role-card h2")?.textContent.includes("联调角色")&&!document.querySelector(".modal")','local character created')
    await click(button('新建会话'))
    await click(button('创建'))
    await check('document.querySelector(".chat-heading h1")?.textContent.includes("联调角色")','local private conversation created')
    await input('联调：第一条消息')
    await check('!'+button('发送')+'?.disabled','local composer ready')
    await click(button('发送'))
    await check('document.querySelector(".typing")!==null','local SSE active')
    await check('document.querySelector(".run-note")?.textContent.includes("本轮交流结束")&&document.querySelectorAll(".message").length===2','local SSE committed')
    await check('document.querySelector(".ai-message .bubble")?.textContent.includes("Mock")','real local mock response')
    await screenshot('local-private-1280x800.png')
    await call('Page.reload')
    await check('document.querySelector(".connection")?.textContent.includes("本地服务已连接")&&document.querySelectorAll(".message").length===2','reload restores local history')
    await input('联调：取消消息')
    await check('!'+button('发送')+'?.disabled','local composer ready after reload')
    await click(button('发送'))
    await check('document.querySelector(".typing")!==null&&!'+button('停止')+'?.disabled','local cancel ready')
    await click(button('停止'))
    await sleep(1500)
    await check('document.querySelector(".run-note")?.textContent.includes("已停止")&&document.querySelectorAll(".message").length===3&&!document.querySelector(".typing")','local cancel no late commit')
    const snapshot=await evaluate('(async()=>{const {token}=await fetch("/api/v1/session").then(r=>r.json());const headers={"X-Session-Token":token};const cs=await fetch("/api/v1/conversations",{headers}).then(r=>r.json());const c=cs.items[0];const history=await fetch("/api/v1/conversations/"+c.id+"/messages",{headers}).then(r=>r.json());const usage=await fetch("/api/v1/usage",{headers}).then(r=>r.json());return {count:history.items.length,cost:usage.cost,unit:usage.unit}})()')
    assert.deepEqual(snapshot,{count:3,cost:null,unit:'mock_utf8_estimate'})
    console.log('PASS database history and mock budget')
    await click(button('系统设置'))
    await check('document.querySelector(".model-manager")?.textContent.includes("本地 Mock")','model settings loaded')
    await click(button('添加模型'))
    await evaluate('(()=>{const es=document.querySelectorAll(".modal input");for(const [i,v] of [[0,"界面测试模型"],[1,"test-model"]]){Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value").set.call(es[i],v);es[i].dispatchEvent(new Event("input",{bubbles:true}));}return true})()')
    await click(button('保存'))
    await check('Array.from(document.querySelectorAll(".model-row")).some(e=>e.textContent.includes("界面测试模型")&&e.textContent.includes("已停用"))&&!document.querySelector(".modal")','external profile saved disabled without network')
    await click('Array.from(document.querySelectorAll(".model-row")).find(e=>e.textContent.includes("界面测试模型")).querySelector("button")')
    await click('document.querySelector(".modal input[type=checkbox]")')
    await click(button('保存'))
    await check('Array.from(document.querySelectorAll(".model-row")).some(e=>e.textContent.includes("界面测试模型")&&e.textContent.includes("已启用"))&&!document.querySelector(".modal")','external profile enabled explicitly')
    await screenshot('model-settings-1280x800.png')
    await click(button('角色库'))
    await click(button('编辑'))
    await check('Array.from(document.querySelectorAll(".modal select option")).some(e=>e.textContent==="界面测试模型"&&!e.disabled)','role model dropdown available')
    await evaluate('(()=>{const e=document.querySelector(".modal select");e.value=Array.from(e.options).find(o=>o.textContent==="界面测试模型").value;e.dispatchEvent(new Event("change",{bubbles:true}));return true})()')
    await click(button('保存'))
    await check('document.querySelector(".role-card")?.textContent.includes("界面测试模型")&&!document.querySelector(".modal")','role model assignment saved')
    await click('document.querySelector(".session")')
    await check('document.querySelector(".chat-subtitle")?.textContent.includes("外部模型私聊")','external model shown in chat')
    await evaluate('window.confirm=()=>false')
    await input('此消息不应发送')
    await check('!'+button('发送')+'?.disabled','external composer ready')
    await click(button('发送'))
    await sleep(300)
    await check('document.querySelectorAll(".message").length===3&&!document.querySelector(".typing")','declining consent sends no message')
    await click(button('角色库'))
    for(const name of ['群聊角色A','群聊角色B','群聊角色C']){
      await click(button('新建角色'))
      await evaluate('(()=>{const e=document.querySelector(".modal input");Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value").set.call(e,'+JSON.stringify(name)+');e.dispatchEvent(new Event("input",{bubbles:true}));return true})()')
      await click(button('保存'))
      await eventually(()=>evaluate('!document.querySelector(".modal")&&Array.from(document.querySelectorAll(".role-card h2")).some(e=>e.textContent.includes('+JSON.stringify(name)+'))'),'create group role '+name)
    }
    console.log('PASS three local Mock roles created')
    await click(button('新建会话'))
    await evaluate('(()=>{const e=document.querySelector(".modal select");e.value="group";e.dispatchEvent(new Event("change",{bubbles:true}));return true})()')
    await check('document.querySelectorAll(".member-select input").length===4','group lists enabled Mock and external roles')
    for(const name of ['群聊角色A','群聊角色B','群聊角色C']){
      await click('Array.from(document.querySelectorAll(".member-select label")).find(e=>e.textContent.trim().startsWith('+JSON.stringify(name)+')).querySelector("input")')
    }
    await evaluate('(()=>{const e=document.querySelector(".modal input[maxlength]");Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value").set.call(e,"真实本地群聊测试");e.dispatchEvent(new Event("input",{bubbles:true}));return true})()')
    await click(button('创建'))
    await check('document.querySelector(".chat-heading h1")?.textContent.includes("真实本地群聊测试")&&document.querySelector(".chat-subtitle")?.textContent.includes("本地 Mock 群聊")','persistent group created')
    await click('document.querySelector(".mention-button")')
    await click('Array.from(document.querySelectorAll(".mention-menu button")).find(e=>e.textContent==="群聊角色B")')
    await input('群聊验证：三轮')
    await check('!'+button('发送')+'?.disabled','group composer ready')
    await click(button('发送'))
    await check('document.querySelector(".typing")?.parentElement.querySelector("strong")?.textContent==="群聊角色B"','group SSE speaker B')
    await check('Array.from(document.querySelectorAll(".message-meta strong")).some(e=>e.textContent==="群聊角色B")&&document.querySelector(".typing")?.parentElement.querySelector("strong")?.textContent==="群聊角色C"','next speaker after committed first turn')
    await check('document.querySelector(".run-note")?.textContent.includes("本轮交流结束")&&document.querySelectorAll(".message").length===4','group three turns committed')
    await check('Array.from(document.querySelectorAll(".message-meta strong")).map(e=>e.textContent).join(",")==="我,群聊角色B,群聊角色C,群聊角色A"','ordered group history')
    await screenshot('local-group-1280x800.png')
    await input('群聊验证：部分停止')
    await click(button('发送'))
    await check('document.querySelector(".typing")?.parentElement.querySelector("strong")?.textContent==="群聊角色C"&&document.querySelectorAll(".message:not(:has(.typing))").length===6','second group run first reply committed')
    await click(button('停止'))
    await sleep(1500)
    await check('document.querySelector(".run-note")?.textContent.includes("已停止")&&document.querySelectorAll(".message").length===6&&!document.querySelector(".typing")','group stop preserves first reply only')
    await click(button('管理成员'))
    await check('document.querySelectorAll(".member-order-row").length===3','group members editor')
    await click('Array.from(document.querySelectorAll(".member-select label")).find(e=>e.textContent.trim().startsWith("群聊角色C")).querySelector("input")')
    await click(button('保存成员'))
    await check('!document.querySelector(".modal")&&document.querySelectorAll(".member-pills>span").length===2','group member removal persisted')
    await call('Page.reload')
    await check('document.querySelector(".chat-heading h1")?.textContent.includes("真实本地群聊测试")&&document.querySelectorAll(".message").length===6&&document.querySelectorAll(".member-pills>span").length===2','reload restores selected group and history')
    await check('!document.querySelector(".pause-button").disabled','local pause available')
    await click('document.querySelector(".pause-button")')
    await check('document.querySelector(".pause-button").getAttribute("aria-checked")==="true"','local global pause')
    await input('暂停验证不发送')
    await check(button('发送')+'?.disabled','pause blocks local send')
    await click('document.querySelector(".pause-button")')
    await check('document.querySelector(".pause-button").getAttribute("aria-checked")==="false"','local resume')
    await click(button('系统设置'))
    await check('document.body.textContent.includes("调度与服务")&&document.body.textContent.includes("排队超时")','runtime status visible')
    await screenshot('runtime-settings-1280x800.png')
    await evaluate('window.confirm=()=>true')
    await click(button('退出软件'))
    await check('document.body.textContent.includes("已请求安全退出")','safe shutdown acknowledged')
    await eventually(async()=>{try{await fetch(url+'/api/v1/health',{signal:AbortSignal.timeout(500)});return false}catch{return true}},'managed server exited',15000)
    console.log('PASS managed server exited')
    await check('document.body.textContent.includes("Start-CyberLife.bat")&&document.body.textContent.includes("Restart-CyberLife.bat")','offline launch instructions visible')
    await click(button('启动后重新连接'))
    await check('document.body.textContent.includes("服务尚未连接，请确认启动脚本已运行成功")&&!document.body.textContent.includes("Failed to fetch")','offline reconnect stays friendly')
    await screenshot('offline-reconnect-1280x800.png')
    server=spawn(join(root,'..','.venv','Scripts','python.exe'),['-m','cyberlife','--ui'],{cwd:join(root,'..'),env:{...process.env,CYBERLIFE_HOME:testHome},stdio:'ignore',windowsHide:true})
    await eventually(async()=>{const r=await fetch(url+'/api/v1/health',{signal:AbortSignal.timeout(1000)});return r.ok},'restarted isolated service')
    await click(button('启动后重新连接'))
    await check('document.body.textContent.includes("本地服务已连接")&&!document.body.textContent.includes("服务尚未连接")','reconnect after external start')
    await click('Array.from(document.querySelectorAll(".session")).find(e=>e.textContent.includes("真实本地群聊测试"))')
    await check('document.querySelectorAll(".message").length===6','group history retained after restart')
    await click(button('管理成员'))
    await click('Array.from(document.querySelectorAll(".member-select label")).find(e=>e.textContent.includes("界面测试模型")).querySelector("input")')
    await click(button('保存成员'))
    await check('document.querySelector(".chat-subtitle")?.textContent.includes("多模型群聊")&&!document.querySelector(".modal")','mixed group enabled without request')
    await evaluate('window.confirm=(message)=>{window.lastApproval=message;return false}')
    await input('多模型群聊拒绝测试')
    await click(button('发送'))
    await check('window.lastApproval?.includes("确认本次群聊发言计划")&&window.lastApproval.includes("api.example.com")&&window.lastApproval.includes("不同供应商")','group approval shows destination and data scope')
    await check('document.querySelectorAll(".message").length===6&&!document.querySelector(".typing")','declining group approval does not send')
    await click(button('记忆'))
    await check('document.querySelector(".memory-page h1")?.textContent==="长期记忆"','memory page available')
    await click(button('新增记忆'))
    await evaluate('(()=>{const e=document.querySelector(".modal textarea");Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,"value").set.call(e,"我喜欢电影");e.dispatchEvent(new Event("input",{bubbles:true}));return true})()')
    await click(button('保存'))
    await check('document.querySelector(".memory-card")?.textContent.includes("我喜欢电影")','manual memory saved')
    await click(button('从聊天提炼'))
    await check('document.querySelector("[role=status]")?.textContent.includes("待审核候选")','local extraction completes')
    await evaluate('window.confirm=()=>true')
    await click(button('删除'))
    await check('!document.querySelector(".memory-card")','memory deleted')
  }
  assert.deepEqual(issues,[],'browser exceptions')
  console.log('PASS no uncaught browser exceptions')
  console.log('Screenshots: '+evidence)
}finally{
  ws?.close()
  if(browser&&!browser.killed)browser.kill()
  if(server&&!server.killed)server.kill()
  await sleep(400)
  await rm(profile,{recursive:true,force:true,maxRetries:3,retryDelay:200}).catch(()=>console.warn('Temporary browser profile cleanup incomplete'))
  if(testHome)await rm(testHome,{recursive:true,force:true,maxRetries:5,retryDelay:300}).catch(()=>console.warn('Temporary backend data cleanup incomplete'))
}
