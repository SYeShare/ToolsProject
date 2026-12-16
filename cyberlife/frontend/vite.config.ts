import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import {execFileSync} from 'node:child_process'
import {fileURLToPath} from 'node:url'
import {readFileSync} from 'node:fs'

const proxy = { '/api': { target: 'http://127.0.0.1:8765', changeOrigin: false } }
export default defineConfig(({command})=>{
  const version=JSON.parse(readFileSync(new URL('../version.json',import.meta.url),'utf8'))
  const root=fileURLToPath(new URL('../',import.meta.url))
  const changes=readFileSync(new URL('../CHANGELOG.md',import.meta.url),'utf8')
  const git=(...args:string[])=>execFileSync('git',args,{cwd:root,encoding:'utf8',stdio:['ignore','pipe','ignore'],timeout:4000}).trim()
  let revision:string|null=null
  try{
    const hash=git('log','-1','--format=%h','--','.')
    if(hash)revision=hash+(git('status','--porcelain','--','.')?'-dirty':'')
  }catch{ /* Source archives can be built without Git. */ }
  const info={revision,version:version.version,stage:version.stage,built_at:new Date().toISOString(),kind:command==='build'?'build':'dev'}
  return {
  plugins: [react(),{name:'cyberlife-build-info',generateBundle(){this.emitFile({type:'asset',fileName:'build-info.json',source:JSON.stringify(info,null,2)})}}],
  define:{__CYBERLIFE_CHANGES__:JSON.stringify(changes),__CYBERLIFE_BUILD__:JSON.stringify(info)},
  build: { outDir: 'dist-v46-v100-rc1', rollupOptions:{output:{manualChunks(id){if(id.includes('/node_modules/react/')||id.includes('/node_modules/react-dom/')||id.includes('/node_modules/scheduler/'))return 'react-runtime'}}} },
  server: { host: '127.0.0.1', port: 5173, strictPort: true, cors: false, proxy },
  preview: { host: '127.0.0.1', port: 4173, strictPort: true, cors: false, proxy }
  }
})
