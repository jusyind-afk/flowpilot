import {useState,useEffect,useRef,createContext,useContext} from 'react'
import {createRoot} from 'react-dom/client'
import {ReactFlow,Background,Handle,Position,Controls,ReactFlowProvider,useReactFlow,useNodesState,useEdgesState,addEdge,type Node,type NodeProps} from '@xyflow/react'
import {ArrowRightToLine,ArrowRightFromLine,Split,Braces,Sparkles,Play,Download,Upload,Trash2,Workflow,Plus,X,Save,History,Search,Moon,Sun,ListChecks} from 'lucide-react'
import '@xyflow/react/dist/style.css'
import './style.css'
import {kinds,validate,mock,route,brief,parallel,retrieval,type Graph,type Tick,type Step,type Kind,type Link} from './mock.ts'
import {Chinese,Library,Trace,type RecordRow} from './inspect.tsx'
import {Jobs} from './jobs.tsx'
import type {Submission} from './submit.ts'

const icons={input:ArrowRightFromLine,output:ArrowRightToLine,contains:Split,template:Braces,llm:Sparkles,retrieve:Search}
const labels=(zh:boolean)=>zh?{input:'输入',output:'输出',llm:'大模型',contains:'包含',template:'模板',retrieve:'检索'}:{input:'Input',output:'Output',llm:'LLM',contains:'Contains',template:'Template',retrieve:'Retrieve'}
const examples:Record<string,Graph>={route,brief,parallel,retrieve:retrieval}
const Events=createContext<Tick[]>([])
type CardNode=Node<Step,'card'>
function Card({data:n}:NodeProps<CardNode>){
  const zh=useContext(Chinese),names=labels(zh)
  const Icon=icons[n.type], status=useContext(Events).slice().reverse().find(e=>e.node===n.id)?.status
  return <div className={`card ${n.type} ${status}`}>
    {n.type!=='input'&&<Handle type="target" position={Position.Left}/>}
    <b><i><Icon/></i>{names[n.type]}</b>
    <p>{n.type==='input'?(zh?'用户消息':'User message'):n.type==='output'?(zh?'最终结果':'Final result'):n.text||'{{input}}'}</p>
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
function Editor(){
  const [dark,theme]=useState(false),[zh,translate]=useState(false),names=labels(zh)
  const memory=useRef<{versions:RecordRow[],runs:RecordRow[],counts:Map<string,number>}>({versions:[],runs:[],counts:new Map()}).current
  const [nodes,setNodes,onNodesChange]=useNodesState<CardNode>(route.nodes.map(node))
  const [edges,setEdges,onEdgesChange]=useEdgesState<ReturnType<typeof edge> & {selected?:boolean}>(route.edges.map(edge))
  const [name,title]=useState(route.name), [input,write]=useState('An urgent issue with my account.')
  const [ticks,log]=useState<Tick[]>([]), [result,show]=useState<string>(), [busy,run]=useState(false)
  const [provider,server]=useState(''),[notice,tell]=useState(''),[rows,list]=useState<RecordRow[]|'jobs'>()
  // Keep an unresolved submission across panel changes, never across page loads.
  const [submission,setSubmission]=useState<Submission>()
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
    reset();setNodes([...nodes.map(n=>({...n,selected:false})),{...node({type,id:type+i,text:type==='contains'?'urgent':['llm','template','retrieve'].includes(type)?'{{input}}':'',...pos}),selected:true}]);fit()
  }
  function edit(p:Partial<Step>){reset();setNodes(nodes.map(n=>n.data===selected?{...n,data:{...selected,...p}}:n))}
  function deselect(){setNodes(ns=>ns.map(n=>({...n,selected:false}))) }
  async function save(){
    validate(graph)
    let version:number
    if(provider) version=(await (await api('workflows',graph)).json()).version
    else {
      version=(memory.counts.get(graph.name)??0)+1
      memory.counts.set(graph.name,version)
      memory.versions.unshift({id:JSON.stringify([graph.name,version]),name:graph.name,version,graph})
      if(memory.versions.length>30) memory.versions.pop()
    }
    list(undefined)
    tell((zh?'已保存版本 ':'Saved version ')+version+(provider?'':zh?' · 仅本页':' · this tab only'))
  }
  async function history(){
    const rows=provider?await Promise.all(['workflows','runs'].map(async path=>(await api(path)).json())):[memory.versions,memory.runs]
    deselect();list(rows.flat())
  }
  function execute(){act(async()=>{
    reset();deselect();validate(graph)
    if(provider==='openai'&&!confirm('Send workflow prompts to OpenAI through your local server? Charges may apply.'))return
    run(true)
    const emit=(t:Tick)=>log(ts=>[...ts,t])
    try{
      if(provider){show(await stream(graph,input,emit));return}
      const events:Tick[]=[],start=performance.now(),created_at=new Date().toISOString()
      const row:RecordRow={id:created_at,name:graph.name,status:'failed',created_at,events}
      try{
        row.output=await mock(graph,input,async t=>{
          emit(t);const {value,...metadata}=t;events.push(metadata)
          await new Promise(r=>setTimeout(r,150))
        })
        row.status='complete';show(row.output)
      }finally{
        row.duration_ms=performance.now()-start
        memory.runs.unshift(row);if(memory.runs.length>30) memory.runs.pop()
      }
    }finally{run(false)}
  })}
  return <Chinese.Provider value={zh}><div className={dark?'app night':'app'} lang={zh?'zh-CN':'en'}>
    <header><strong><Workflow/>FlowPilot</strong><input aria-label={zh?'工作流名称':'Workflow name'} value={name} maxLength={80} disabled={busy} onChange={e=>title(e.target.value)}/>
      <select disabled={busy} aria-label={zh?'示例':'Examples'} value="" onChange={e=>{
        const key=e.target.value;load(examples[key]);if(key==='retrieve')write('reset password link')
      }}><option value="" disabled>{zh?'示例':'Examples'}</option>{Object.entries(examples).map(([key,g],i)=><option key={key} value={key}>{zh?['客服分流','每日简报','并行审核','知识检索'][i]:g.name}</option>)}</select>
      <input hidden type="file" ref={file} accept=".json" onChange={e=>{
        const f=e.target.files?.[0];e.target.value=''
        if(f) act(async()=>{
          if(f.size>2*1024*1024) throw Error('Workflow file exceeds 2 MiB')
          load(JSON.parse(await f.text()))
        })
      }}/>
      <button disabled={busy} title={zh?'导入 JSON':'Import JSON'} onClick={()=>file.current?.click()}><Upload/></button>
      <button title={zh?'导出 JSON':'Export JSON'} onClick={()=>{const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([JSON.stringify(graph,null,2)],{type:'application/json'}));a.download='workflow.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000)}}><Download/></button>
      <button title={zh?'保存版本':'Save revision'} disabled={busy} onClick={()=>act(save)}><Save/></button>
      <button title={zh?'版本和运行':'Versions and runs'} disabled={busy} onClick={()=>act(history)}><History/></button>
      <button title={dark?(zh?'浅色主题':'Light theme'):(zh?'深色主题':'Dark theme')} onClick={()=>theme(!dark)}>{dark?<Sun/>:<Moon/>}</button>
      <button title={zh?'English':'中文'} onClick={()=>translate(!zh)}>{zh?'EN':'中文'}</button>
      <div className="actions">
        <button disabled={busy} aria-expanded={rows==='jobs'} onClick={()=>{deselect();tell('');list(rows==='jobs'?undefined:'jobs')}}><ListChecks/>{zh?'任务队列':'Jobs'}</button>
        <button className="run" disabled={busy} onClick={execute}><Play fill="currentColor"/>{busy?(zh?'运行中…':'Running…'):(zh?'运行工作流':'Run workflow')}</button>
      </div>
    </header>
    <main><nav>{kinds.map(k=>{const Icon=icons[k];return <button className={k} key={k} disabled={busy||nodes.length>=32||(['input','output'].includes(k)&&nodes.some(n=>n.data.type===k))} onClick={()=>add(k)}><Icon/>{names[k]}<Plus size={13}/></button>})}
      <button title={zh?'删除选中项':'Delete selection'} disabled={busy||(!selected&&!edges.some(e=>e.selected))} onClick={()=>flow.deleteElements({nodes:nodes.filter(n=>n.selected),edges:edges.filter(e=>e.selected)})}><Trash2/></button></nav>
      <section ref={canvas}><Events.Provider value={ticks}><ReactFlow colorMode={dark?'dark':'light'} nodes={nodes} edges={edges} nodeTypes={types} onNodesChange={onNodesChange} onEdgesChange={onEdgesChange} onDelete={reset}
        onConnect={c=>{reset();setEdges(es=>addEdge(edge({...c,branch:c.sourceHandle as Link['branch']}),es))}}
        isValidConnection={c=>edges.length<100&&c.source!==c.target&&!edges.some(e=>e.source===c.source&&e.target===c.target)}
        onNodeClick={()=>list(undefined)} deleteKeyCode={busy?null:['Backspace','Delete']} nodesConnectable={!busy} elementsSelectable={!busy} minZoom={.08} fitView fitViewOptions={{padding:.12,maxZoom:1.15}}>
        <Background gap={19} color={dark?'#37536c':'#b7c8d8'}/><Controls showInteractive={false} orientation="horizontal"/>
      </ReactFlow></Events.Provider></section>
      <footer>{nodes.length} {zh?'节点':'nodes'} · {edges.length} {zh?'连接':'edges'} <span>{zh?'拖动端口以连接节点':'Drag between ports to connect'}</span></footer>
    </main>
    <aside>
      {notice&&<pre role="status">{notice}</pre>}
      {rows==='jobs'?<Jobs provider={provider} graph={graph} input={input} submission={submission} setSubmission={setSubmission}
        write={value=>{log([]);show(undefined);write(value)}} close={()=>list(undefined)}/>
      :rows?<Library rows={rows} editor={graph} load={g=>act(async()=>load(g))} close={()=>list(undefined)} local={!!provider}/>:selected?<>
        <h3>{names[selected.type]} {zh?'设置':'settings'}<button title={zh?'关闭':'Close'} onClick={deselect}><X/></button></h3><small>{selected.id}</small>
        {['input','output'].includes(selected.type)?<p>{selected.type==='input'?(zh?'从测试输入开始。':'Starts with your test input.'):(zh?'按连接顺序返回有效输入。':'Returns active inputs in connection order.')}</p>:<><label>{selected.type==='contains'?(zh?'匹配文本（区分大小写）':'Match text (case-sensitive)'):selected.type==='retrieve'?(zh?'查询 · 替换 {{input}} 后为 1–500 字符':'Query · 1–500 characters after expanding {{input}}'):(zh?'提示词 · 用 {{input}} 引用上游文本':'Prompt · use {{input}} for upstream text')}<textarea rows={6} value={selected.text} maxLength={4000} onChange={e=>edit({text:e.target.value})}/></label>
        {selected.type==='llm'&&<label>{zh?'重试次数':'Retries'} <select value={selected.retries??0} onChange={e=>edit({retries:+e.target.value})}>{[0,1,2].map(i=><option key={i}>{i}</option>)}</select></label>}</>}
        <button onClick={deselect}>{zh?'完成':'Done'}</button>
      </>:<>
        <h3>{zh?'测试运行':'Test run'} <small>{provider?(zh?'本地 · ':'Local · ')+provider:(zh?'浏览器模拟':'Browser mock')}</small></h3>
        {nodes.some(n=>n.data.type==='retrieve')&&<p>{provider?(zh?'检索需要本地 RAGForge（端口 8200）。':'Search requires local RAGForge on port 8200.'):(zh?'仅搜索内置示例文档。':'Search uses bundled sample documents only.')}</p>}
        <label>{names.input}<textarea disabled={busy} rows={4} maxLength={4000} value={input} onChange={e=>{reset();write(e.target.value)}}/></label>
        <h4>{zh?'时间线':'Timeline'}</h4>
        {ticks.length?<Trace ticks={ticks}/>:<p>{zh?'运行工作流以查看每一步。':'Run the workflow to inspect each step.'}</p>}
        <h4>{names.output}</h4><pre data-testid="output">{result??(busy?(zh?'运行中…':'Running…'):(zh?'暂无结果':'No result yet'))}</pre>
      </>}
    </aside>
  </div></Chinese.Provider>
}
createRoot(document.getElementById('root')!).render(<ReactFlowProvider><Editor/></ReactFlowProvider>)
