import {Activity,Box,FileText,UserRound} from 'lucide-react'
import type {Character,Run,Usage,ModelProfile} from '../types'
import {active,statusText} from '../types'
import {Avatar,number,percentage} from './Shell'
import {formatCost,CostTotals} from './Billing'
export function Details({role,run,usage,demo,group=false,maxTurns=1,model}:{role?:Character;run:Run|null;usage:Usage|null;demo:boolean;group?:boolean;maxTurns?:number;model?:ModelProfile}){
  const running=active(run)
  const total=run?.max_turns??maxTurns
  const completed=run?.completed_turns??(run?.status==='completed'?total:Math.max(0,(run?.current_turn??0)-1))
  const progress=percentage(completed,total)
  const metric=run?.turn_metrics?.find(t=>t.turn_index===run.current_turn)
  return <>
    <section className="detail-card"><h2><UserRound size={19}/>角色资料</h2>{role?<div className="profile"><Avatar role={role} size="large"/><div><div className="profile-name">{role.name} <span className="ai-badge">AI</span></div><div className="tags">{role.style.split(/[·、，,]/).map(x=>x.trim()).filter(Boolean).slice(0,5).map((x,i)=><span key={i}>{x}</span>)}</div><p>{role.persona||'暂无人格简介'}</p></div></div>:<p className="muted">请选择一个角色。</p>}</section>
    <section className="detail-card"><h2><Activity size={19}/>运行状态</h2><dl><dt>本轮发言者</dt><dd className="accent">{running?role?.name??'—':'—'}</dd><dt>当前轮次</dt><dd>{run?run.current_turn+' / '+total:'—'}</dd><dt>状态</dt><dd><span className={'dot '+(running?'good':'')}/>{run?statusText[run.status]:'等待消息'}</dd>{metric&&<><dt>本轮模型</dt><dd title={metric.base_url}>{metric.provider==="mock"?"Mock":metric.model_label} · {metric.model_name}</dd><dt>本轮输入 / 输出</dt><dd>{metric.input_tokens===null||metric.output_tokens===null?"未上报":number(metric.input_tokens)+" / "+number(metric.output_tokens)+" Token"}</dd><dt>本轮估算费用</dt><dd>{metric.provider==='mock'?'不计费':formatCost(metric.estimated_cost??null,metric.currency??'')}</dd><dt>生成耗时</dt><dd>{metric.elapsed_ms===null?"—":(metric.elapsed_ms/1000).toFixed(2)+" s"}</dd></>}<dt>运行 ID</dt><dd className="run-id" title={run?.id}>{run?.id??'—'}</dd></dl><div className="progress-label"><span>已完成轮次</span><span>{completed} / {total}</span></div><div className="progress big"><i style={{width:progress+'%'}}/></div>{run?.error_code&&<p className="muted">错误码：{run.error_code}</p>}</section>
    <section className="detail-card"><h2><Box size={19}/>模型与预算</h2><dl><dt>当前模型</dt><dd><span className="tag">{model?.label??'Mock'}</span></dd><dt>今日预留</dt><dd>{usage?number(usage.global_daily_reserved??usage.daily_reserved)+' / '+number(usage.daily_limit):'—'}</dd><dt>本月预留</dt><dd>{usage?number(usage.global_monthly_reserved??usage.monthly_reserved)+' / '+number(usage.monthly_limit):'—'}</dd>{usage?.reported_count? <><dt>今日已报输入</dt><dd>{number(usage.input_tokens??0)}</dd><dt>今日已报输出</dt><dd>{number(usage.output_tokens??0)}</dd></>:null}<dt>真实账单</dt><dd>{demo?'演示，不计费':'未接入'}</dd></dl>{!demo&&<><h3>今日本地估算</h3><CostTotals items={usage?.estimated_costs??[]}/></>}<p className="muted">{demo?'以上数字均为界面样例。':'按已配置价格估算；未结算预留不是账单硬上限。'}</p></section>
    <section className="detail-card"><h2><FileText size={19}/>{group?'共享记忆 / 群聊提示':'会话提示'}</h2>{demo&&group?<ul className="memory-list"><li>围绕电影、生活和兴趣自由交流。</li><li>小满：活泼日常；晚星：理性温柔；琥珀：温暖治愈。</li><li>按指定轮次结束，不自动递归。</li><li>这些是演示提示，不是真实共享记忆。</li></ul>:<p className="muted">{demo?'长期记忆仅在本地模式使用。':group?'本群已审核记忆：全 Mock 自动检索，外部群聊支持逐轮确认或会话自动授权。新成员按加入边界过滤，不读取其他会话。':'本私聊已审核记忆可通过会话记忆策略逐次确认或首次授权后自动使用。'}该授权不包含主动任务或外部渠道。</p>}</section>
  </>
}
