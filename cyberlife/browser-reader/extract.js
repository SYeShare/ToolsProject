// Executed only in the active tab's isolated world. No network or storage access.
function extractPage(expected=null,extended=false){
  const u=new URL(location.href)
  if(!['https:','http:'].includes(u.protocol))return null
  if(expected){
    if(u.origin!=='https://www.zhihu.com'||(u.origin+u.pathname).replace(/\/$/,'')!==expected.replace(/\/$/,''))return {error:'EDGE_LOGIN'}
    if(document.querySelector('iframe[src*="captcha"],.Captcha,.SignFlow')||/安全验证|访问受限/.test(document.title))return {error:'EDGE_LOGIN'}
  }
  const range=expected?null:window.getSelection()
  const selection=range?.toString().trim()
  const zhihu=['www.zhihu.com','m.zhihu.com','zhihu.com'].includes(u.hostname)
  const id=/\/answer\/(\d+)\/?$/.exec(u.pathname)?.[1]
  const feed=zhihu&&!id
  let title=feed?'知乎 · 网页摘录':document.title
  let source=u.origin+u.pathname
  let card
  const cards='.AnswerItem,.ArticleItem,.ContentItem,.TopstoryItem,article'
  if(feed&&selection){
    const node=range.anchorNode
    card=(node?.parentElement)?.closest(cards)
  }
  let body=selection
  if(!body){
    // A rendered element can be far outside the current viewport.
    const visible=el=>el.getClientRects().length>0&&getComputedStyle(el).visibility==='visible'
    let root
    if(id&&zhihu){
      const answer=[...document.querySelectorAll('.AnswerItem')].find(el=>
        /"itemId"\s*:\s*"?(\d+)"?\s*[,}]/.exec(el.dataset.zop||'')?.[1]===id||
        [...el.querySelectorAll(expected?'meta[itemprop=url],.ContentItem-time a[href],.ContentItem-title a[href]':'a[href],meta[itemprop=url]')].some(a=>{
          try{return new URL(a.href||a.content,u).pathname.replace(/\/$/,'').endsWith('/answer/'+id)}
          catch{return false}
        }))
      root=answer?.querySelector('.RichContent-inner')||answer?.querySelector('.RichText')
      if(expected&&root?.closest('.is-collapsed'))return {error:'EDGE_MISSING'}
      if(!root||!visible(root))return null
    }else if(feed){
      const choices=new Set()
      for(const el of document.querySelectorAll('.RichContent-inner,.RichText,article [itemprop=articleBody]')){
        const content=el.closest('.RichContent-inner')||el
        if(!content.closest(cards)||content.closest('aside,nav,footer,.Comments-container,.CommentItem,.advertisement,.Pc-adContainer,[aria-hidden=true],[hidden],.is-collapsed'))continue
        if(content.matches('.RichText')&&content.querySelector('.RichContent-inner'))continue
        if(!visible(content))continue
        const r=content.getBoundingClientRect()
        const top=Math.max(0,r.top),bottom=Math.min(innerHeight,r.bottom)
        const left=Math.max(0,r.left),right=Math.min(innerWidth,r.right)
        if(bottom<=top||right<=left)continue
        const hit=document.elementFromPoint((left+right)/2,(top+bottom)/2)
        if(hit&&content.contains(hit))choices.add(content)
      }
      const candidates=[...choices]
      const middle=candidates.filter(el=>{
        const r=el.getBoundingClientRect()
        return r.top<=innerHeight/2&&r.bottom>innerHeight/2
      })
      root=middle.length===1?middle[0]:candidates.length===1?candidates[0]:null
      if(!root)return null
      card=root.closest(cards)
    }else{
      for(const selector of ['article','[itemprop=articleBody],#js_content,.article-content','main,[role=main]','body']){
        root=[...document.querySelectorAll(selector)].filter(visible).sort((a,b)=>b.innerText.length-a.innerText.length)[0]
        if(root)break
      }
    }
    if(!root)return null
    const skip='script,style,nav,footer,aside,form,input,button,textarea,select,[hidden],[aria-hidden=true],[contenteditable],.comments,.recommend,.advertisement'
    const lines=[]
    const walk=node=>{
      if(node.nodeType===3){lines.push(node.nodeValue);return}
      if(node.nodeType!==1||node.matches(skip)||!visible(node))return
      const block=/^(P|DIV|BR|LI|SECTION|H[1-6]|TR|PRE|BLOCKQUOTE)$/.test(node.tagName)
      if(block)lines.push('\n')
      for(const child of node.childNodes)walk(child)
      if(block)lines.push('\n')
    }
    walk(root)
    body=lines.join('').replace(/[ \t]+/g,' ').replace(/\s*\n\s*/g,'\n').trim()
  }
  if(!body)return null
  if(expected){
    const chars=Array.from(body)
    const limit=extended?40000:16000
    return {text:chars.slice(0,limit).join(''),truncated:chars.length>limit}
  }
  if(card){
    const heading=card.querySelector('.ContentItem-title,h1,h2')||card.closest('.TopstoryItem')?.querySelector('.ContentItem-title')
    title=heading?.innerText?.trim()||'知乎 · 网页摘录'
    const links=card.querySelectorAll('meta[itemprop=url],.ContentItem-title a[href],.ContentItem-time a[href],a[data-za-detail-view-element_name=Title]')
    for(const a of links){
      try{
        const link=new URL(a.content||a.getAttribute('href'),u)
        if(link.protocol!=='https:')continue
        if((['www.zhihu.com','m.zhihu.com','zhihu.com'].includes(link.hostname)&&/^\/(?:question\/\d+\/)?answer\/\d+\/?$/.test(link.pathname))||
           (link.hostname==='zhuanlan.zhihu.com'&&/^\/p\/\d+\/?$/.test(link.pathname))){
          source=link.origin+link.pathname
          break
        }
      }catch{continue}
    }
  }
  return {selected:!!selection,cut:body.length>6500,
    text:'【浏览器摘录】\n'+title.slice(0,160)+'\n'+source.slice(0,600)+'\n\n'+body.slice(0,6500)+'\n【摘录结束】\n'}
}
