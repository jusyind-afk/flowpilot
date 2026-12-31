import {useState,useEffect,useRef,createContext,useContext} from 'react'
import {createRoot} from 'react-dom/client'
import {ReactFlow,Background,Handle,Position,Controls,ReactFlowProvider,useReactFlow,useNodesState,useEdgesState,addEdge,type Node,type NodeProps} from '@xyflow/react'
import {ArrowRightToLine,ArrowRightFromLine,Split,Braces,Sparkles,Play,Download,Upload,Trash2,Workflow,Plus,X,Save,History} from 'lucide-react'
import '@xyflow/react/dist/style.css'
import './style.css'
import {kinds,validate,mock,route,brief,parallel,type Graph,type Tick,type Step,type Kind,type Link} from './mock.ts'

const icons={input:ArrowRightFromLine,output:ArrowRightToLine,contains:Split,template:Braces,llm:Sparkles}
const names={input:'Input',output:'Output',llm:'LLM',contains:'Contains',template:'Template'}
const Events=createContext<Tick[]>([])
type CardNode=Node<Step,'card'>
function Card({data:n}:NodeProps<CardNode>){
  const Icon=icons[n.type], status=useContext(Events).slice().reverse().find(e=>e.node===n.id)?.status
  return <div className={`card ${n.type} ${status}`}>
    {n.type!=='input'&&<Handle type="target" position={Position.Left}/>}
    <b><i><Icon/></i>{names[n.type]}</b>
    <p>{n.type==='input'?'User message':n.type==='output'?'Final result':n.text||'{{input}}'}</p>
    <small>{n.id} {status}</small>
    {n.type==='contains'?['yes','no'].map((id,i)=><Handle key={id} id={id} type="source" position={Position.Right} style={{top:i?'76%':'24%'}}><span>{id}</span></Handle>):n.type!=='output'&&<Handle type="source" position={Position.Right}/>}
  </div>
}
const types={card:Card}
const node=(data:Step):CardNode=>({id:data.id,type:'card',data,position:{x:data.x,y:data.y}})
const edge=({source,target,branch}:Link)=>({source,target,id:source+':'+target,sourceHandle:branch,style:{stroke:branch==='no'?'#c16a28':branch?'#00897f':'#7890ac',strokeWidth:2.5}})
async function api(path:string,body?:unknown){
  const res=await fetch('/api/'+path,body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{})
  if(!res.ok) throw Error(`Request failed (${res.status}). Check the local server and workflow.`)
  return res
}
async function stream(graph:Graph,input:string,emit:(t:Tick)=>void){
  const reader=(await api('run',{graph,input})).body!.pipeThrough(new TextDecoderStream()).getReader()
  let tail=''
  while(true){
    const {value,done}=await reader.read()
    if(done) throw Error('Stream interrupted')
    const lines=(tail+value).split('\n'); tail=lines.pop()!
    for(const line of lines) if(line.startsWith('data:')){
      const e=JSON.parse(line.slice(5))
      if(e.status==='complete') return e.value as string
      if(e.status==='failed') throw Error(e.message)
      emit(e)
    }
  }
}
type RecordRow={id:string,name:string,graph?:Graph,version?:number,output?:string,status?:string,created_at?:string}
function Editor(){
  const [nodes,setNodes,onNodesChange]=useNodesState<CardNode>(route.nodes.map(node))
  const [edges,setEdges,onEdgesChange]=useEdgesState<ReturnType<typeof edge> & {selected?:boolean}>(route.edges.map(edge))
  const [name,title]=useState(route.name), [input,write]=useState('An urgent issue with my account.')
  const [ticks,log]=useState<Tick[]>([]), [result,show]=useState<string>(), [busy,run]=useState(false)
  const [provider,server]=useState(''),[notice,tell]=useState(''),[rows,list]=useState<RecordRow[]>()
  const file=useRef<HTMLInputElement>(null), flow=useReactFlow()
  const canvas=useRef<HTMLElement>(null)
  const selected=nodes.find(n=>n.selected)?.data
  useEffect(()=>{
    if(['localhost','127.0.0.1'].includes(location.hostname)) api('info').then(r=>r.json()).then(r=>{if(['mock','ollama','openai'].includes(r.provider)) server(r.provider)}).catch(()=>{})
  },[])
  const graph:Graph={name:name.trim(),nodes:nodes.map(n=>({...n.data,...n.position})),edges:edges.map(({source,target,sourceHandle})=>({source,target,...(sourceHandle?{branch:sourceHandle}:{})}))}
  function reset(){log([]);show(undefined);tell('');list(undefined)}
  async function act(fn:()=>Promise<void>){
    tell('');try{await fn()}catch(e){tell(String(e))}
  }
  function fit(){requestAnimationFrame(()=>requestAnimationFrame(()=>flow.fitView({padding:.12,maxZoom:1.15})))}
  useEffect(()=>{
    // React Flow fits the initial graph once. Refit after a responsive layout change,
    // but leave user zoom and pan alone on ordinary node updates.
    const observer=new ResizeObserver(fit)
    observer.observe(canvas.current!)
    return ()=>observer.disconnect()
  },[flow])
  function load(g:Graph){
    validate(g);reset();title(g.name);setNodes(g.nodes.map(node));setEdges(g.edges.map(edge));fit()
  }
  function add(type:Kind){
    let i=1;while(nodes.some(n=>n.id===type+i))i++
    const pos={x:0,y:0}
    while(nodes.some(n=>Math.abs(n.position.x-pos.x)<200&&Math.abs(n.position.y-pos.y)<135)){
      pos.x+=235;if(pos.x>940){pos.x=0;pos.y+=155}
    }
    reset();setNodes([...nodes.map(n=>({...n,selected:false})),{...node({type,id:type+i,text:type==='contains'?'urgent':['llm','template'].includes(type)?'{{input}}':'',...pos}),selected:true}]);fit()
  }
  function edit(p:Partial<Step>){reset();setNodes(nodes.map(n=>n.data===selected?{...n,data:{...selected,...p}}:n))}
  function deselect(){setNodes(ns=>ns.map(n=>({...n,selected:false}))) }
  function execute(){act(async()=>{
    reset();deselect();validate(graph)
    if(provider==='openai'&&!confirm('Send workflow prompts to OpenAI through your local server? Charges may apply.'))return
    run(true)
    const emit=(t:Tick)=>log(ts=>[...ts,t])
    try{show(provider?await stream(graph,input,emit):await mock(graph,input,async t=>{emit(t);await new Promise(r=>setTimeout(r,150))}))}finally{run(false)}
  })}
  return <div className="app">
    <header><strong><Workflow/>FlowPilot</strong><input aria-label="Workflow name" value={name} maxLength={80} disabled={busy} onChange={e=>title(e.target.value)}/>
      <select disabled={busy} aria-label="Examples" value="" onChange={e=>load(e.target.value==='route'?route:e.target.value==='parallel'?parallel:brief)}><option value="" disabled>Examples</option><option value="route">Support triage</option><option value="brief">Daily brief</option><option value="parallel">Parallel review</option></select>
      <input hidden type="file" ref={file} accept=".json" onChange={e=>{
        const f=e.target.files?.[0];e.target.value=''
        if(f) act(async()=>{
          if(f.size>2*1024*1024) throw Error('Workflow file exceeds 2 MiB')
          load(JSON.parse(await f.text()))
        })
      }}/>
      <button disabled={busy} title="Import JSON" onClick={()=>file.current?.click()}><Upload/></button>
      <button title="Export JSON" onClick={()=>{const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([JSON.stringify(graph,null,2)],{type:'application/json'}));a.download='workflow.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000)}}><Download/></button>
      {provider&&<><button title="Save revision" disabled={busy} onClick={()=>act(async()=>{validate(graph);tell('Saved version '+(await (await api('workflows',graph)).json()).version)})}><Save/></button>
      <button title="Versions and runs" disabled={busy} onClick={()=>act(async()=>{deselect();list([...(await (await api('workflows')).json()),...(await (await api('runs')).json())])})}><History/></button></>}
      <button className="run" disabled={busy} onClick={execute}><Play fill="currentColor"/>{busy?'Running…':'Run workflow'}</button>
    </header>
    <main><nav>{kinds.map(k=>{const Icon=icons[k];return <button className={k} key={k} disabled={busy||nodes.length>=32||(['input','output'].includes(k)&&nodes.some(n=>n.data.type===k))} onClick={()=>add(k)}><Icon/>{names[k]}<Plus size={13}/></button>})}
      <button title="Delete selection" disabled={busy||(!selected&&!edges.some(e=>e.selected))} onClick={()=>flow.deleteElements({nodes:nodes.filter(n=>n.selected),edges:edges.filter(e=>e.selected)})}><Trash2/></button></nav>
      <section ref={canvas}><Events.Provider value={ticks}><ReactFlow nodes={nodes} edges={edges} nodeTypes={types} onNodesChange={onNodesChange} onEdgesChange={onEdgesChange} onDelete={reset}
        onConnect={c=>{reset();setEdges(es=>addEdge(edge({...c,branch:c.sourceHandle as Link['branch']}),es))}}
        isValidConnection={c=>edges.length<100&&c.source!==c.target&&!edges.some(e=>e.source===c.source&&e.target===c.target)}
        onNodeClick={()=>list(undefined)} deleteKeyCode={busy?null:['Backspace','Delete']} nodesConnectable={!busy} elementsSelectable={!busy} minZoom={.08} fitView fitViewOptions={{padding:.12,maxZoom:1.15}}>
        <Background gap={19} color="#b7c8d8"/><Controls showInteractive={false} orientation="horizontal"/>
      </ReactFlow></Events.Provider></section>
      <footer>{nodes.length} nodes · {edges.length} edges <span>Drag between ports to connect</span></footer>
    </main>
    <aside>
      {notice&&<pre role="status">{notice}</pre>}
      {rows?<><h3>Versions & runs<button onClick={()=>list(undefined)}><X/></button></h3>{!rows.length&&'No history yet.'}{rows.map(r=>r.graph?<button key={r.id} onClick={()=>act(async()=>load(r.graph!))}>{r.name} · v{r.version}</button>:<details key={r.id}><summary>{r.name} · {r.status}</summary>{r.created_at}<pre>{r.output}</pre></details>)}</>:selected?<>
        <h3>{names[selected.type]} settings<button onClick={deselect}><X/></button></h3><small>{selected.id}</small>
        {['input','output'].includes(selected.type)?<p>{selected.type==='input'?'Starts with your test input.':'Returns active inputs in connection order.'}</p>:<><label>{selected.type==='contains'?'Match text (case-sensitive)':'Prompt · use {{input}} for upstream text'}<textarea rows={6} value={selected.text} maxLength={4000} onChange={e=>edit({text:e.target.value})}/></label>
        {selected.type==='llm'&&<label>Retries <select value={selected.retries??0} onChange={e=>edit({retries:+e.target.value})}>{[0,1,2].map(i=><option key={i}>{i}</option>)}</select></label>}</>}
        <button onClick={deselect}>Done</button>
      </>:<>
        <h3>Test run <small>{provider?'Local · '+provider:'Browser mock'}</small></h3>
        <label>Input<textarea disabled={busy} rows={4} maxLength={4000} value={input} onChange={e=>{reset();write(e.target.value)}}/></label>
        <h4>Timeline</h4>
        {ticks.length?ticks.map((t,i)=><details key={i}><summary className={t.status}>{t.node} <span>{t.status}{t.attempt>1?' #'+t.attempt:''}</span></summary><pre>{t.value??`Attempt ${t.attempt}`}</pre></details>):<p>Run the workflow to inspect each step.</p>}
        <h4>Output</h4><pre data-testid="output">{result??(busy?'Running…':'No result yet')}</pre>
      </>}
    </aside>
  </div>
}
createRoot(document.getElementById('root')!).render(<ReactFlowProvider><Editor/></ReactFlowProvider>)
