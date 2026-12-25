// Run with node. Only the temporary copy has pre-granted origins and a synthetic key.
import assert from 'node:assert/strict'
import {spawn} from 'node:child_process'
import {createHmac,randomBytes} from 'node:crypto'
import {existsSync} from 'node:fs'
import {mkdtemp,readFile,writeFile,rm,cp} from 'node:fs/promises'
import {createServer} from 'node:http'
import {tmpdir} from 'node:os'
import {join,resolve} from 'node:path'
import {setTimeout as sleep} from 'node:timers/promises'

const edge=process.env.CYBERLIFE_EDGE || [
  join(process.env['ProgramFiles(x86)']||'C:/Program Files (x86)','Microsoft/Edge/Application/msedge.exe'),
  join(process.env.ProgramFiles||'C:/Program Files','Microsoft/Edge/Application/msedge.exe')
].find(existsSync)
assert(edge&&existsSync(edge),'Microsoft Edge executable not found')
const home=await mkdtemp(join(tmpdir(),'cyberlife-reader-'))
const extension=join(home,'reader')
const key=randomBytes(32).toString('hex')
const sign=value=>createHmac('sha256',key).update(value).digest('hex')
let count=0,browser
const server=createServer(async(req,res)=>{
  let raw=''
  for await(const chunk of req)raw+=chunk
  if(req.url!=='/api/v1/edge/bridge'){res.writeHead(404).end();return}
  assert.equal(req.method,'POST')
  assert.match(req.headers.origin||'',/^chrome-extension:\/\/[a-p]{32}$/)
  assert.equal(req.headers['x-edge-proof'],sign(raw))
  const data=JSON.parse(raw)
  assert.equal(data.action,'poll')
  const message=JSON.stringify({nonce:data.nonce})
  count++
  await sleep(300)
  res.setHeader('Content-Type','application/json')
  res.end(JSON.stringify({message,proof:sign(message)}))
})
try{
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve))
  await cp(resolve(import.meta.dirname,'../../browser-reader'),extension,{recursive:true})
  const manifest=join(extension,'manifest.json')
  const config=JSON.parse(await readFile(manifest,'utf8'))
  config.host_permissions=config.optional_host_permissions
  delete config.optional_host_permissions
  await writeFile(manifest,JSON.stringify(config))
  const worker=join(extension,'worker.js')
  const source=(await readFile(worker,'utf8')).replace('127.0.0.1:8765/api','127.0.0.1:'+server.address().port+'/api')
  assert(!source.includes('127.0.0.1:8765/api'))
  await writeFile(worker,source.replace("const {pairKey}=await storage.get('pairKey')","const pairKey='"+key+"'"))
  browser=spawn(edge,['--headless=new','--disable-background-networking','--disable-sync','--disable-component-update','--no-first-run','--no-default-browser-check','--user-data-dir='+join(home,'profile'),'--disable-extensions-except='+extension,'--load-extension='+extension,'about:blank'],{stdio:'ignore',windowsHide:true})
  for(let i=0;i<100&&count<2;i++)await sleep(150)
  assert(count>=2,'Expected two authenticated worker polls, got '+count)
  console.log('PASS isolated Edge worker origin and signed polling')
}finally{
  browser?.kill()
  server.close()
  await sleep(800)
  await rm(home,{recursive:true,force:true,maxRetries:6})
}
