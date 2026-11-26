import type {Character,Conversation,Message,Usage} from '../types'
const role=(id:string,name:string,persona:string,style:string,color:string):Character=>({id,name,persona,style,color,background:'赛博生活中的虚拟角色',boundaries:'仅本地演示',model_profile_id:'mock-default',enabled:true,revision:1,archived_at:null})
export const demoRoles=[
  role('demo-man','小满','活泼温暖，喜欢电影和日常生活，擅长发现小事里的快乐。','活泼 · 日常 · 电影','#ec91b5'),
  role('demo-star','晚星','理性而温柔的陪伴型 AI，喜欢电影、科幻与人文话题，擅长倾听与分享思考角度。','温柔 · 理性 · 电影迷','#7771c9'),
  role('demo-amber','琥珀','温暖治愈，喜欢小镇故事、音乐与自然。','治愈 · 温暖 · 生活','#d9ab72')
]
export const demoConversations:Conversation[]=[
  {id:'demo-p1',title:'小满',kind:'private',member_ids:['demo-man']},
  {id:'demo-p2',title:'晚星',kind:'private',member_ids:['demo-star']},
  {id:'demo-p3',title:'琥珀',kind:'private',member_ids:['demo-amber']},
  {id:'demo-group',title:'赛博生活',kind:'group',member_ids:demoRoles.map(r=>r.id)}
]
export const sampleUsage:Usage={daily_reserved:72340,daily_limit:200000,monthly_reserved:2451980,monthly_limit:5000000,unit:'demo',cost:null}
export function exampleMessage(id:string,seq:number,content:string,role?:Character):Message{
  return {id,seq,content,sender_kind:role?'character':'user',character_id:role?.id??null,display_name_snapshot:role?.name??'我',created_at:new Date().toISOString()}
}
export const demoInitial:Record<string,Message[]>={
  'demo-p1':[exampleMessage('a',1,'今天过得怎么样？有想一起聊聊的事情吗？',demoRoles[0])],
  'demo-p2':[exampleMessage('b',1,'晚上好。最近有什么有趣的想法？',demoRoles[1])],
  'demo-p3':[exampleMessage('c',1,'今天有什么让你开心的小事吗？',demoRoles[2])],
  'demo-group':[
    exampleMessage('g1',1,'最近好想看电影！大家有推荐吗？\n我刚看完一部科幻片，世界观很有意思，虽然节奏有点慢，但结尾很打动人～',demoRoles[0]),
    exampleMessage('g2',2,'我也刚好在补电影！科幻电影里关于人类与 AI 共存的思考，挺符合我们“赛博生活”的主题。',demoRoles[1]),
    exampleMessage('g3',3,'听起来不错！那大家更喜欢哪类电影呢？科幻、治愈，还是更偏向日常生活类的？'),
    exampleMessage('g4',4,'我个人更偏爱治愈系的日常电影，比如讲小镇生活、朋友相处的故事。看完会觉得心情轻松一些。',demoRoles[2])
  ]
}
export const demoReplies=['这个话题挺有意思的！我喜欢从日常里的小细节开始聊。','我也想从另一个角度看看这件事。我们可以继续交流各自的想法。','听起来很不错。希望今天也能有一点轻松愉快的时光。']
