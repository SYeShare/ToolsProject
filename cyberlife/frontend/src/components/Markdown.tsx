import type {ReactNode} from 'react'

// A bounded display-only subset. React escapes every fragment; raw HTML, images
// and executable links are deliberately not interpreted.
function inline(text:string):ReactNode[]{
  const tokens=text.split(/(`[^`\n]+`|\*\*[^*\n]+\*\*|__[^_\n]+__|\*[^*\n]+\*|~~[^~\n]+~~)/g)
  return tokens.map((t,i)=>{
    if(t.startsWith('`')&&t.endsWith('`')&&t.length>2)return <code key={i}>{t.slice(1,-1)}</code>
    if((t.startsWith('**')&&t.endsWith('**')||t.startsWith('__')&&t.endsWith('__'))&&t.length>4)return <strong key={i}>{t.slice(2,-2)}</strong>
    if(t.startsWith('~~')&&t.endsWith('~~')&&t.length>4)return <s key={i}>{t.slice(2,-2)}</s>
    if(t.startsWith('*')&&t.endsWith('*')&&t.length>2)return <em key={i}>{t.slice(1,-1)}</em>
    return t
  })
}
export function Markdown({text}:{text:string}){
  const lines=text.replace(/\r\n?/g,'\n').split('\n')
  const blocks:ReactNode[]=[]
  let i=0
  while(i<lines.length){
    const line=lines[i],key=i
    if(!line.trim()){i++;continue}
    if(/^\s*```/.test(line)){
      const lang=line.trim().slice(3).trim(),code:string[]=[]
      i++
      while(i<lines.length&&!/^\s*```\s*$/.test(lines[i]))code.push(lines[i++])
      if(i<lines.length)i++
      blocks.push(<pre key={key}>{lang&&<span className="code-language">{lang}</span>}<code>{code.join('\n')}</code></pre>);continue
    }
    const heading=/^(#{1,6})\s+(.+)$/.exec(line)
    if(heading){blocks.push(<div className="md-heading" role="heading" aria-level={Math.min(6,heading[1].length+2)} key={key}>{inline(heading[2])}</div>);i++;continue}
    const item=/^\s*(?:[-+*]|\d+[.)])\s+(.+)$/.exec(line)
    if(item){
      const ordered=/^\s*\d+[.)]\s+/.test(line),items:ReactNode[]=[]
      while(i<lines.length){
        const m=(ordered?/^\s*\d+[.)]\s+(.+)$/:/^\s*[-+*]\s+(.+)$/).exec(lines[i])
        if(!m)break
        items.push(<li key={i}>{inline(m[1])}</li>);i++
      }
      blocks.push(ordered?<ol key={key}>{items}</ol>:<ul key={key}>{items}</ul>);continue
    }
    if(/^>\s?/.test(line)){
      const quote:string[]=[]
      while(i<lines.length&&/^>\s?/.test(lines[i]))quote.push(lines[i++].replace(/^>\s?/,''))
      blocks.push(<blockquote key={key}>{inline(quote.join('\n'))}</blockquote>);continue
    }
    const para:string[]=[line];i++
    while(i<lines.length&&lines[i].trim()&&!/^\s*(?:```|#{1,6}\s|[-+*]\s|\d+[.)]\s|>)/.test(lines[i]))para.push(lines[i++])
    blocks.push(<p key={key}>{inline(para.join('\n'))}</p>)
  }
  return <div className="message-markdown">{blocks}</div>
}
