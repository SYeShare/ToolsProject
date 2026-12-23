export type Attempt={edge_skipped?:boolean;channel:string;http?:number;size?:number;ms:number;chars?:number;code?:string;matched?:number;total?:number;query_kind?:string}
const errors:Record<string,string>={
  EDGE_LOGIN:'需要登录或验证',EDGE_OFF:'扩展已断开或无权限',EDGE_TIMEOUT:'等待扩展超时',EDGE_MISSING:'未定位回答或正文未展开',
  PAGE_UNRELATED:'无匹配原页面的摘要，已过滤',
  PAGE_HTTP:'站点拒绝或跳转，未跟随',PAGE_EMPTY:'空正文',PAGE_FORMAT:'格式不支持',PAGE_TOO_LARGE:'响应超过 512 KiB',
  PAGE_RESTRICTED:'登录或验证页',INFO_PROVIDER_ERROR:'服务异常或响应无效',PAGE_QUERY_LONG:'网址超过 128 字，未搜索',
  INFO_NO_RESULTS:'无可用摘要',BUDGET_EXCEEDED:'今日额度不足',INFO_NETWORK_ERROR:'通信失败',NETWORK_TIMEOUT:'请求超时',
  PAGE_NONPUBLIC:'拦截非公网地址',PAGE_DNS_UNVERIFIED:'公网复核失败',APPROVAL_REQUIRED:'授权或配置已变化',
  SEARCH_KEY_REQUIRED:'缺少密钥',INFO_ACCESS_DENIED:'服务拒绝访问',INVALID_ARGUMENT:'请使用单条无参数的公开 HTTPS 网址'
}
const httpReason:Record<number,string>={400:'请求格式错误',401:'密钥无效',402:'余额不足',403:'安全策略拒绝',404:'无法抓取可用内容',408:'请求超时',429:'请求过于频繁',500:'服务异常',504:'下游超时'}
export function PageAttempts({items}:{items?:Attempt[]}){
  if(!items?.length)return null
  return <details open={!!items.at(-1)?.code}>
    <summary>读取过程 · {items.map(a=>a.channel).join(' → ')}</summary>
    {items.map(a=><div key={a.channel}>{a.channel} · {a.ms} ms
      {a.http&&' · HTTP '+a.http}{a.size!==undefined&&' · 已读 '+a.size+' B'}
      {a.chars!==undefined&&' · '+a.chars+' 字'}
      {a.edge_skipped&&' · 已跳过 Edge（本次请求未启用扩展）'}
      {a.query_kind&&(a.query_kind==='title'?' · 标题、作者及回答编号':' · 原网址')}
      {a.total!==undefined&&' · 匹配 '+a.matched+'/'+a.total}
      {a.code&&' · '+((a.channel!=='本地读取'&&a.http&&httpReason[a.http])||errors[a.code]||'未完成')+' · '+a.code}
    </div>)}
  </details>
}
