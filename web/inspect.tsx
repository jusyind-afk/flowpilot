import {createContext,useContext,useState} from 'react'
import {Copy,GitCompare,X} from 'lucide-react'
import type {Graph,Tick} from './mock.ts'

export const Chinese=createContext(false)
export type RecordRow={id:string,name:string,graph?:Graph,version?:number,output?:string,status?:string,created_at?:string,events?:Tick[],duration_ms?:number}
const ms=(n:number)=>`${Number(n.toFixed(2))} ms`
const statuses:Record<string,string>={running:'运行中',done:'完成',skipped:'跳过',retry:'重试',error:'错误',failed:'失败',complete:'完成'}
export function Trace({ticks}:{ticks:Tick[]}){
  const zh=useContext(Chinese)
  const max=Math.max(...ticks.map(t=>t.elapsed_ms??0),.001)
  return <div className="trace">{ticks.map((t,i)=>{
    const label=<>{t.node} <span>{zh?statuses[t.status]??t.status:t.status}{t.attempt>1?' #'+t.attempt:''}</span>
      {t.elapsed_ms!=null&&<time style={{backgroundSize:`${100*t.elapsed_ms/max}% 2px`}}>{ms(t.elapsed_ms)}</time>}</>
    return <details key={i}><summary className={t.status}>{label}</summary>
      {t.value===undefined?<small>{zh?'尝试次数':'Attempt'} {t.attempt}</small>:<pre>{t.value}</pre>}
    </details>
  })}</div>
}

// Connection order controls joined output; node identity survives a canvas move.
function fields(g:Graph){
  const data=new Map([['name',g.name]])
  for(const n of g.nodes){
    data.set(n.id+'.type',n.type)
    data.set(n.id+'.text',n.text)
    data.set(n.id+'.position',`${n.x}, ${n.y}`)
    data.set(n.id+'.retries',String(n.retries??0))
  }
  g.edges.forEach((e,i)=>data.set(`edge ${i+1}`,`${e.source}${e.branch?' · '+e.branch:''} → ${e.target}`))
  return data
}
function Diff({saved,editor}:{saved:Graph,editor:Graph}){
  const zh=useContext(Chinese)
  const a=fields(saved),b=fields(editor)
  const changes=[...new Set([...a.keys(),...b.keys()])].filter(k=>a.get(k)!==b.get(k))
  return <pre data-testid="diff">{changes.length?(zh?'− 已保存 / + 编辑器':'− Saved / + Editor'):(zh?'内容一致':'No differences')}
    {changes.map(k=><span key={k}>{'\n\n'+k}{a.has(k)&&<del>{'\n− '+JSON.stringify(a.get(k))}</del>}{b.has(k)&&<ins>{'\n+ '+JSON.stringify(b.get(k))}</ins>}</span>)}</pre>
}

export function Library({rows,editor,load,close,local}:{rows:RecordRow[],editor:Graph,load:(g:Graph)=>void,close:()=>void,local:boolean}){
  const zh=useContext(Chinese)
  const [filter,setFilter]=useState(''),[compare,setCompare]=useState('')
  const visible=rows.filter(r=>r.name.toLowerCase().includes(filter.toLowerCase()))
  const versions=visible.filter(r=>r.graph),runs=visible.filter(r=>!r.graph)
  return <>
    <h3>{zh?'版本和运行':'Versions & runs'}<button title={zh?'关闭':'Close'} onClick={close}><X/></button></h3>
    <p>{local?(zh?'本地数据库 · 各显示最近 30 条':'Local database · latest 30 of each'):(zh?'仅本页有效，刷新即清空。':'This tab only. Reloading clears history.')}</p>
    <input type="search" placeholder={zh?'按名称筛选':'Filter by workflow'} value={filter} onChange={e=>setFilter(e.target.value)}/>
    <h4>{zh?'打开版本':'Open revision'} · {versions.length}</h4>
    {versions.map(({id,name,version,graph})=><div key={id}>
      <div className="revision"><button onClick={()=>load(graph!)}>{name} · v{version}</button>
        <button title={zh?'与编辑器对比':'Compare with editor'} aria-pressed={compare===id} onClick={()=>setCompare(compare===id?'':id)}><GitCompare/></button>
        <button title={zh?'打开副本':'Open a copy'} onClick={()=>load({...graph!,name:(zh?'副本 · ':'Copy · ')+name.slice(0,72)})}><Copy/></button></div>
      {compare===id&&<Diff saved={graph!} editor={editor}/>}
    </div>)}
    <h4>{zh?'运行记录':'Runs'} · {runs.length}</h4>
    {runs.map(r=><details key={r.id}><summary>{r.name} · {zh?statuses[r.status!]??r.status:r.status} {r.duration_ms!=null&&<time>{ms(r.duration_ms)}</time>}</summary>
      <small>{r.created_at}</small>{!!r.events?.length&&<Trace ticks={r.events}/>}<pre>{r.output}</pre></details>)}
  </>
}
