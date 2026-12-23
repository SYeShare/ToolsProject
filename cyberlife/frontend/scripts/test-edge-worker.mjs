// Isolated extension worker tests. Never open a real site.
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import vm from 'node:vm'

const source=name=>readFileSync(new URL('../../browser-reader/'+name,import.meta.url),'utf8')
const manifest=JSON.parse(source('manifest.json'))
assert.deepEqual(manifest.optional_host_permissions,['https://www.zhihu.com/*'])
assert.deepEqual(manifest.permissions,['activeTab','scripting'])
const url='https://www.zhihu.com/question/123/answer/456'
for(const mode of ['reuse','create','active','login','denied','invalid','timeout']){
  let listener,created=0,removed=0,now=0
  const tab={id:2,status:'complete',url,active:false}
  const chrome={
    runtime:{id:'ext',onMessage:{addListener:f=>{listener=f}}},
    permissions:{contains:async()=>mode!=='denied'},
    tabs:{
      query:async()=>mode==='reuse'?[tab]:[],
      create:async options=>{
        created++
        assert.equal(options.url,url)
        assert.equal(options.active,false)
        if(mode==='login')tab.url='https://www.zhihu.com/signin'
        if(mode==='active')tab.active=true
        return tab
      },
      get:async()=>tab,
      remove:async id=>{assert.equal(id,2);removed++}
    },
    scripting:{executeScript:async options=>{
      assert.equal(options.args[0],url)
      return [{result:mode==='timeout'?null:{text:'正文'}}]
    }}
  }
  vm.runInNewContext(source('worker.js'),{chrome,importScripts(){},extractPage(){},
    Date:{now:()=>now},setTimeout(fn,ms){now+=ms;fn()}})
  const sender={id:'ext',tab:{windowId:7,id:1},frameId:0,url:'http://127.0.0.1:8765/'}
  const probe=await new Promise(resolve=>listener({action:'probe'},sender,resolve))
  assert.equal(probe.ready,mode!=='denied')
  assert.equal(listener({action:'read',url},{...sender,url:'https://example.org/'},()=>assert.fail()),undefined)
  const result=await new Promise(resolve=>listener({action:'read',url:mode==='invalid'?url+'?secret':url},sender,resolve))
  assert.equal(created,['reuse','denied','invalid'].includes(mode)?0:1)
  assert.equal(removed,['create','timeout'].includes(mode)?1:0)
  if(['reuse','create','active'].includes(mode))assert.equal(result.text,'正文')
  else assert.ok(result.error)
  console.log('PASS',mode)
}

// Simulate a permission prompt that outlives the initiating popup.
const button={},status={},editor={nextElementSibling:{}}
const elements={'#status':status,textarea:editor,button,h2:{}}
let grant,armed=false
const chrome={
  tabs:{query:async()=>[{id:8,url:'http://127.0.0.1:8765/'}]},
  scripting:{executeScript:async options=>{
    if(!options.args)return [{result:true}]
    if(options.args[0]!==null)armed=options.args[0]
    return [{result:armed}]
  }},
  permissions:{contains:async()=>false,request:()=>new Promise(resolve=>{grant=resolve})}
}
vm.runInNewContext(source('popup.js'),{chrome,document:{querySelector:key=>elements[key]}})
await new Promise(resolve=>setImmediate(resolve))
const action=button.onclick()
assert.equal(armed,true)
grant(true)
await action
assert.equal(button.textContent,'断开当前页面')
await button.onclick()
assert.equal(armed,false)
console.log('PASS early binding and disconnect')
