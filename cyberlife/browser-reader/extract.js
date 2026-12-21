// Executed only in the active tab's isolated world. No network or storage access.
function extractPage(){
  const u=new URL(location.href)
  if(!['https:','http:'].includes(u.protocol))return null
  const selection=window.getSelection()?.toString().trim()
  let body=selection
  if(!body){
    const id=/\/answer\/(\d+)\/?$/.exec(u.pathname)?.[1]
    const visible=el=>el.getClientRects().length>0&&getComputedStyle(el).visibility==='visible'
    let root
    if(id&&['www.zhihu.com','m.zhihu.com','zhihu.com'].includes(u.hostname)){
      const answer=[...document.querySelectorAll('.AnswerItem')].find(el=>
        el.dataset.zop?.includes('"itemId":'+id+',')||el.dataset.zop?.includes('"itemId":'+id+'}')||
        [...el.querySelectorAll('a[href],meta[itemprop=url]')].some(a=>{
          try{return new URL(a.href||a.content,u).pathname.replace(/\/$/,'').endsWith('/answer/'+id)}
          catch{return false}
        }))
      root=answer?.querySelector('.RichContent-inner,.RichText')
      if(!root||!visible(root))return null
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
  const source=u.origin+u.pathname
  return {selected:!!selection,cut:body.length>6500,
    text:'【浏览器摘录】\n'+document.title.slice(0,160)+'\n'+source.slice(0,600)+'\n\n'+body.slice(0,6500)+'\n【摘录结束】\n'}
}
