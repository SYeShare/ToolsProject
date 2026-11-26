import {useState} from 'react'
import {Demo} from './pages/Demo'
import {Local} from './pages/Local'
export default function App(){
  const [mode,setMode]=useState<'demo'|'local'>(()=>new URLSearchParams(location.search).get('mode')==='local'?'local':'demo')
  function changeMode(next:'demo'|'local'){
    const url=new URL(location.href)
    if(next==='local')url.searchParams.set('mode','local')
    else url.searchParams.delete('mode')
    history.replaceState(null,'',url)
    setMode(next)
  }
  return mode==='demo'?<Demo onMode={changeMode}/>:<Local onMode={changeMode}/>
}
