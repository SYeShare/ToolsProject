import {createContext,useRef,useState,useEffect,type ReactNode} from 'react'
import {BriefcaseBusiness,FileText} from 'lucide-react'
import {apiImage} from '../api/client'
import {Box,Database,Settings,MessageCircle,Users,Layers,ListTodo,Link2,ShieldCheck,Plus,ChevronDown,UserRound,PanelRight,Power} from 'lucide-react'
import type {Character,Conversation,Usage} from '../types'
import {Markdown} from './Markdown'
declare const __CYBERLIFE_CHANGES__:string
declare const __CYBERLIFE_BUILD__:{revision:string|null;version:string;stage:string;built_at:string;kind:string}
const build=__CYBERLIFE_BUILD__
const buildDate=new Date(build.built_at)
const dateTime=new Intl.DateTimeFormat('zh-CN',{year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false,timeZoneName:'short'}).format(buildDate)

export const number=(n:number)=>n.toLocaleString('zh-CN')
export const percentage=(used:number,limit:number)=>limit>0?Math.max(0,Math.min(100,Math.round(used/limit*100))):0
export const navItems=[{id:'roles',label:'角色库',Icon:Users},{id:'memory',label:'记忆',Icon:Layers},{id:'social',label:'关系与日记',Icon:MessageCircle},{id:'tasks',label:'任务',Icon:ListTodo},{id:'channels',label:'渠道',Icon:Link2},{id:'review',label:'审核中心',Icon:ShieldCheck},{id:'billing',label:'用量与费用',Icon:Database},{id:'settings',label:'系统设置',Icon:Settings}] as const
export function Avatar({role,name,size='normal',historical=false,snapshotId}:{role?:Character;name?:string;size?:'small'|'normal'|'large';historical?:boolean;snapshotId?:string|null}){
  const label=name??role?.name??'我'
  const color=role?.color??'#8a83df'
  const [src,setSrc]=useState<{id:string;url:string}|null>(null)
  const id=historical?snapshotId:role?.avatar_asset_id
  useEffect(()=>{
    if(!id)return
    const c=new AbortController();let url=''
    void apiImage('/media/images/'+id+'/thumbnail',c.signal).then(blob=>{if(c.signal.aborted)return;url=URL.createObjectURL(blob);setSrc({id,url})}).catch(()=>{})
    return()=>{c.abort();if(url)URL.revokeObjectURL(url)}
  },[id])
  return <span className={'avatar avatar-'+size} style={{background:'linear-gradient(145deg,'+color+',#d8d3ff)'}} aria-label={label}>{id&&src?.id===id?<img className="role-avatar-image" src={src.url} alt="" onError={()=>setSrc(null)}/>:<span>{Array.from(label).slice(-1).join('')}</span>}</span>
}
function BuildDetails(){
  const dialog=useRef<HTMLDialogElement>(null)
  const revision=build.revision?.replace('-dirty',' · 未提交')??'无提交信息'
  return <footer className="side-footer">
    <button className="version-open" aria-haspopup="dialog" title="查看版本与更新日志" onClick={()=>dialog.current?.showModal()}>
      <strong className="version-number">CyberLife v{build.version}</strong>
      <span className="version-revision">{revision}</span>
      <span className="version-date">{build.kind==='build'?'构建时间':'开发启动时间'}：<time dateTime={build.built_at}>{dateTime}</time></span>
      <span className="version-stage">{build.stage.includes('candidate')?'候选版':build.stage} · 查看更新日志 ›</span>
    </button>
    <dialog className="version-dialog" ref={dialog} aria-labelledby="version-title">
      <header><h2 id="version-title">版本与更新日志</h2>
        <button className="secondary" onClick={()=>dialog.current?.close()}>关闭日志</button>
      </header>
      <div className="version-summary">
        <strong>CyberLife v{build.version} · {revision}</strong>
        <div>{dateTime} · {build.stage}</div>
      </div>
      <Markdown text={__CYBERLIFE_CHANGES__.replace(/^# 更新日志\s*/,'')}/>
    </dialog>
  </footer>
}
function City(){
  return <svg className="city" viewBox="0 0 240 150" aria-hidden="true"><defs><linearGradient id="city" x2="0" y2="1"><stop stopColor="#c9c8ff" stopOpacity=".15"/><stop offset="1" stopColor="#a59cfa" stopOpacity=".6"/></linearGradient></defs><g fill="url(#city)" stroke="#e3dfff"><path d="M0 150V85h20v-34h18v99M41 150V31l15-12 17 11v120M77 150V67h27v83M112 150V44h22v106M140 150V72h27v78M179 150V22l18-10 12 10v128M215 150V50h25v100"/><path d="M0 137Q120 80 240 81V93Q120 99 0 147Z" fill="#d9d6ff" stroke="#f6f3ff" strokeWidth="3"/></g><g stroke="#fff" opacity=".7"><path d="M48 38v74m8-70v75m8-70v70M184 29v60m7-65v64m9-60v63M27 62v45"/></g></svg>
}
type Props={mode:'demo'|'local';onMode:(m:'demo'|'local')=>void;connected:boolean;usage:Usage|null;paused?:boolean;onPause?:()=>void;conversations:Conversation[];roles:Character[];selected:string;page:string;onSelect:(id:string)=>void;onPage:(id:string)=>void;onNew:()=>void;children:ReactNode;details?:ReactNode;modelLabel?:string}
export const WorkView=createContext('')
const appearanceKey='cyberlife.appearance'
const sessionLabel=(index:number)=>'会话 '+String(index+1).padStart(2,'0')
export function Shell(p:Props){
  const [work,setWork]=useState(()=>{try{return localStorage.getItem(appearanceKey)==='work'}catch{return false}})
  const [expanded,setExpanded]=useState(false)
  const compact=work&&!expanded
  const index=p.conversations.findIndex(c=>c.id===p.selected)
  useEffect(()=>{
    const original=document.title
    if(work)document.title='工作台 · 会话记录'
    return ()=>{document.title=original}
  },[work])
  function changeAppearance(){
    try{localStorage.setItem(appearanceKey,work?'default':'work')}catch{/* Session-only when browser storage is unavailable. */}
    setExpanded(false)
    setWork(!work)
  }
  const today=p.usage?.global_daily_reserved??p.usage?.daily_reserved??0
  const rate=p.usage&&p.usage.token_budget_enabled!==false?percentage(today,p.usage.daily_limit):0
  return <div className={work?'app work-view':'app'}>
    <header className="topbar">
      <div className="brand">
        {work?<><BriefcaseBusiness size={19}/><strong>工作台</strong></>:<><span className="brand-mark"><i/><i/><i/></span><strong>CyberLife <span>赛博生活</span></strong></>}
        <button className="appearance" aria-label="工作模式" aria-pressed={work} onClick={changeAppearance}
          title="仅切换界面风格，消息正文仍会显示">{work?'恢复默认':<><BriefcaseBusiness size={14}/>工作模式</>}</button>
      </div>
      <div className="top-controls">
        <button className={'mode-switch '+(p.mode==='local'?'is-local':'')} onClick={()=>p.onMode(p.mode==='demo'?'local':'demo')} title="切换独立工作模式"><Power size={15}/>{p.mode==='demo'?'演示模式':'本地私聊'}<ChevronDown size={13}/></button>
        <span className="top-chip model-chip"><Box size={17}/>模型：{p.modelLabel??'Mock'}</span>
        <div className="top-chip budget-chip"><Database size={17}/><div><span>{p.mode==='demo'?'演示预算':'今日占用 / 预算'}：{p.usage?number(today)+' / '+(p.usage.token_budget_enabled===false?'不限':number(p.usage.daily_limit)):'—'}{p.usage&&p.usage.token_budget_enabled!==false?'（'+rate+'%）':''}</span><div className="progress"><i style={{width:rate+'%'}}/></div></div></div>
        <button className="pause-button" role="switch" aria-checked={!!p.paused} disabled={!p.onPause} onClick={p.onPause} title={p.onPause?(p.mode==='demo'?'仅暂停演示':'暂停新任务并停止主动运行，普通聊天继续'):'暂停暂不可用'}>全局暂停 <span className={'switch '+(p.paused?'on':'')}/></button>
        <button className="top-chip" onClick={()=>p.onPage('settings')}><Settings size={17}/>设置</button>
      </div>
    </header>
    <div className={'workspace '+(!p.details||compact?'without-details':'')}>
      <aside className="sidebar">
        <div className="section-title"><MessageCircle size={19}/>会话 <ChevronDown className="push" size={15}/></div>
        <div className="connection"><span className={'dot '+(p.mode==='demo'||p.connected?'good':'')}/>{p.mode==='demo'?'独立界面演示':p.connected?'本地服务已连接':'本地服务未连接'}</div>
        <div className="session-list">{p.conversations.map((c,i)=><button key={c.id} className={'session '+(p.page==='chat'&&p.selected===c.id?'selected':'')} onClick={()=>p.onSelect(c.id)}>{compact?<FileText size={16}/>:c.kind==='group'?<span className="group-avatar"><Users size={20}/></span>:<Avatar role={p.roles.find(r=>r.id===c.member_ids[0])} name={p.roles.find(r=>r.id===c.member_ids[0])?.name??c.title} size="small"/>}<span>{compact?sessionLabel(i):((c.kind==='group'?'群聊':'私聊')+' · '+c.title)}</span></button>)}</div>
        <button className="new-session" onClick={p.onNew}><Plus size={19}/>新建会话</button>
        {work&&<button className="appearance reveal-info" aria-expanded={expanded} onClick={()=>setExpanded(v=>!v)}><PanelRight size={15}/>{expanded?'收起名称与资料':'显示名称与资料'}</button>}
        <div className="side-divider"/>
        <nav>{navItems.map(({id,label,Icon})=><button key={id} className={'nav-item '+(p.page===id?'selected':'')} onClick={()=>p.onPage(id)}><Icon size={19}/>{label}</button>)}</nav>
        <City/><BuildDetails/>
      </aside>
      <main className="main-panel"><WorkView.Provider value={compact?(index<0?'会话记录':sessionLabel(index)):''}>{p.children}</WorkView.Provider></main>
      {p.details&&<aside className="details" hidden={compact}>{p.details}</aside>}
    </div>
  </div>
}
export function Empty({title,description,action}:{title:string;description:string;action?:ReactNode}){
  return <div className="empty"><div className="empty-icon"><MessageCircle size={34}/></div><h2>{title}</h2><p>{description}</p>{action}</div>
}
export function Reserved({page}:{page:string}){
  const label=navItems.find(n=>n.id===page)?.label??'功能'
  return <Empty title={label+' · 暂未开放'} description="此模块属于后续开发阶段。当前不读取外部账号、不启动主动任务、不执行外发。"/>
}
