const statusLine=document.querySelector('#status')
const editor=document.querySelector('textarea')
const copyButton=document.querySelector('button')
async function preview(){
  const [tab]=await chrome.tabs.query({active:true,currentWindow:true})
  const [{result}]=await chrome.scripting.executeScript({target:{tabId:tab.id},func:extractPage})
  if(!result)throw Error()
  editor.value=result.text
  statusLine.textContent=(result.selected?'已选文字':'网页正文')+(result.cut?' · 已截取前 6500 个字符':'')+' · 可编辑'
  copyButton.disabled=false
}
preview().catch(()=>{statusLine.textContent='未能确定当前正文。请展开目标回答并滚到屏幕中央，或选中文字后重新点击扩展。'})
copyButton.onclick=async()=>{
  if(!editor.value.startsWith('【浏览器摘录】')||editor.value.length>8000){
    statusLine.textContent='请保留开头的【浏览器摘录】，总长度不超过 8000。'
    return
  }
  try{
    await navigator.clipboard.writeText(editor.value)
    statusLine.textContent='已复制，请在 CyberLife 私聊中粘贴。'
  }catch{
    editor.focus()
    editor.select()
    statusLine.textContent='请按 Ctrl+C 手动复制。'
  }
}
