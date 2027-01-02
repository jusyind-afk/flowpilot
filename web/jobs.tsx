import {useContext,useEffect,useRef,useState} from 'react'
import {ListPlus,Pause,Play,RefreshCw,X} from 'lucide-react'
import {Chinese,Trace} from './inspect.tsx'
import {validate,type Graph} from './mock.ts'
import {states,submitJob,type Job,type Submission} from './submit.ts'
import './jobs.css'

type EditorProps={
  graph:Graph,input:string,write:(value:string)=>void,
  submission:Submission|undefined,setSubmission:(state:Submission|undefined)=>void
}
const labels={
  en:{queued:'Queued',leased:'Running',done:'Done',dead:'Failed',cancelled:'Cancelled'},
  zh:{queued:'排队中',leased:'运行中',done:'完成',dead:'失败',cancelled:'已取消'}
}

export function Jobs({provider,close,...editor}:EditorProps & {provider:string,close:()=>void}){
  const zh=useContext(Chinese)
  const heading=useRef<HTMLHeadingElement>(null)
  useEffect(()=>{
    // Only a cleanup function may be returned from a React effect. Some
    // browsers return a promise from scrolling methods.
    heading.current?.scrollIntoView({block:'nearest'})
  },[])
  return <div className="jobs">
    <h3 ref={heading}>{zh?'任务队列':'Jobs'}<button title={zh?'关闭':'Close'} onClick={close}><X/></button></h3>
    {provider==='mock'?<Queue {...editor}/>:<div data-testid="job-setup">
      <b>{zh?'需要本地模拟服务':'Local mock required'}</b>
      <p>{provider?(zh?'当前服务不允许后台任务。请将服务和执行器都设为模拟模式。':'Background jobs are unavailable with this provider. Set both processes to mock mode.'):
        (zh?'浏览器模拟不保存后台任务。请在本地项目目录中安装依赖，使用默认模拟模式。':'Browser mock cannot store background jobs. Install dependencies in the local project directory and use the default mock mode.')}</p>
      <pre>FLOWPILOT_PROVIDER=mock</pre>
      <p>{zh?'在项目根目录的两个终端分别启动服务和执行器。':'Start the server and worker in separate terminals from the project root.'}</p>
      <pre>python -m uvicorn app:app --host 127.0.0.1 --port 8100 --no-proxy-headers</pre>
      <pre>python worker.py</pre>
      <p>{zh?'打开 http://127.0.0.1:8100/，确认显示「本地 · mock」。':'Open http://127.0.0.1:8100/ and check for “Local · mock”.'}</p>
      <p>{zh?'队列默认使用 SQLite。想用两个执行器试试 PostgreSQL？':'The queue defaults to SQLite. Want to try PostgreSQL with two workers?'}{' '}
        <a style={{color:'var(--green)'}} href={`https://github.com/jusyind-afk/flowpilot/blob/main/README${zh?'.zh-CN':''}.md#postgresql`}>{zh?'部署说明':'Setup guide'} ↗</a></p>
    </div>}
  </div>
}

function Queue({graph,input,write,submission,setSubmission}:EditorProps){
  const zh=useContext(Chinese)
  const [jobs,setJobs]=useState<Job[]>()
  const [backend,setBackend]=useState('')
  const [paused,pause]=useState(false),[refresh,reload]=useState(0)
  const manual=useRef(false)
  const [cancelling,setCancelling]=useState(false),[offline,setOffline]=useState(false)
  const [error,setError]=useState<'conflict'|'request'>()
  const pending=cancelling||submission?.kind==='sending'
  const retry=submission?.kind==='retry'?submission:undefined
  const supported=typeof crypto.randomUUID==='function'&&typeof AbortSignal.timeout==='function'
  const sending=useRef(false)
  const [updated,setUpdated]=useState<Date>()
  const messages=zh?{
    invalid:'请检查工作流、输入和调度参数。',key:'提交标识已用于其他内容。请先核对任务列表。',
    conflict:'任务状态已改变，无法取消。',request:'无法确认是否已取消。请先刷新队列，再重试。'
  }:{
    invalid:'Check the workflow, input and schedule.',key:'This submission key belongs to a different request. Check the job list.',
    conflict:'This job can no longer be cancelled.',request:'Could not confirm cancellation. Refresh the queue before retrying.'
  }

  // Never let an older poll overwrite the result of an enqueue or cancellation.
  useEffect(()=>{
    if(pending||(paused&&!manual.current))return
    manual.current=false
    const controller=new AbortController()
    const {signal}=controller
    let timer:number
    async function read(){
      try{
        const response=await fetch('/api/jobs',{signal,cache:'no-store'})
        if(!response.ok)throw Error()
        const rows:Job[]=await response.json()
        if(!signal.aborted){
          const store=response.headers.get('X-Queue-Backend')
          setBackend(store==='SQLite'||store==='PostgreSQL'?store:'')
          setJobs(rows);setUpdated(new Date());setOffline(false)
        }
      }catch{if(!signal.aborted)setOffline(true)}
      if(!signal.aborted&&!paused)timer=window.setTimeout(read,2000)
    }
    read()
    return ()=>{controller.abort();clearTimeout(timer)}
  },[pending,paused,refresh])

  function update(job:Job){
    setJobs(rows=>[job,...(rows??[]).filter(row=>row.id!==job.id)].sort((a,b)=>b.id-a.id).slice(0,30))
  }

  async function enqueue(request:FormData|NonNullable<typeof retry>){
    if(!supported||pending||sending.current)return
    if(request instanceof FormData){
      if(retry)return
      try{validate(graph)}catch{setSubmission({kind:'invalid'});return}
    }
    sending.current=true
    setSubmission({kind:'sending'});setError(undefined)
    try{
      const result=request instanceof FormData?await submitJob({
        graph,input,priority:Number(request.get('priority')),delay:Number(request.get('delay'))
      }):await request.retry()
      if(result.kind==='accepted'){
        update(result.job)
        setSubmission({kind:'accepted',id:result.job.id,replayed:result.replayed})
      }else setSubmission(result)
    }finally{sending.current=false}
  }

  async function cancel(id:number){
    setCancelling(true);setError(undefined)
    try{
      const response=await fetch(`/api/jobs/${id}`,{method:'DELETE',signal:AbortSignal.timeout(12000)})
      if(response.status===409){manual.current=true;setError('conflict');return}
      if(!response.ok)throw Error()
      update(await response.json())
    }catch{setError('request')}finally{setCancelling(false)}
  }

  return <>
    <form onSubmit={e=>{e.preventDefault();enqueue(new FormData(e.currentTarget))}}>
      <label>{zh?'输入':'Input'}<textarea rows={2} maxLength={4000} value={input} onChange={e=>write(e.target.value)}/></label>
      <div className="schedule">
        <label>{zh?'优先级':'Priority'}<input type="number" name="priority" min={-100} max={100} required defaultValue={0}/></label>
        <label>{zh?'延迟（秒）':'Delay (s)'}<input type="number" name="delay" min={0} max={3600} required defaultValue={0}/></label>
      </div>
      <small>{zh?'−100 至 100，高值优先 · 最多延迟 3600 秒':'−100 to 100, highest first · up to 3600 s'}</small>
      <button className="enqueue" disabled={!supported||pending||!!retry} onClick={e=>{if(e.detail>1)e.preventDefault()}}><ListPlus/>{zh?'加入队列':'Enqueue'}</button>
    </form>
    {!supported&&<p role="alert">{zh?'请在新版浏览器中通过 localhost 或 127.0.0.1 提交。':'Use a current browser on localhost or 127.0.0.1 to submit jobs.'}</p>}
    {submission?.kind==='sending'&&<p role="status">{zh?'正在确认提交…':'Confirming submission…'}</p>}
    {submission?.kind==='accepted'&&<p className="receipt" role="status">{submission.replayed?(zh?'已找到原任务':'Already submitted'):(zh?'已提交':'Submitted')} · #{submission.id}</p>}
    {submission?.kind==='conflict'&&<p role="alert">{messages.key}</p>}
    {submission?.kind==='invalid'&&<p role="alert">{messages.invalid}</p>}
    {retry&&<div className="retry">
      <div role="alert">{zh?'未收到回执，任务可能已入队。':'No receipt. The job may already be queued.'}</div>
      <small>{retry.name} · {zh?'优先级':'Priority'} {retry.priority} · {zh?'延迟':'Delay'} {retry.delay}s</small>
      <p>{zh?'重试会发送原始内容，不含后续修改。刷新页面会丢失重试记录。':'Retry sends the original snapshot, not your edits. Reloading loses this retry.'}</p>
      <button className="enqueue" disabled={pending} onClick={()=>enqueue(retry)}><RefreshCw/>{zh?'重试原提交':'Retry original submission'}</button>
      <button disabled={pending} onClick={()=>setSubmission(undefined)}>{zh?'放弃重试':'Discard retry'}</button>
      <p>{zh?'放弃重试不会取消已提交的任务。':'Discarding does not cancel a submitted job.'}</p>
    </div>}
    <p>{zh?'队列会保存工作流、输入和结果。非 Compose 用户请另开终端运行 ':'The queue stores workflows, inputs and outputs. Outside Compose, also run '}<code>python worker.py</code></p>
    <h4>{zh?'最近 30 个任务':'Latest 30 jobs'}</h4>
    <div className="poll">
      <button onClick={()=>pause(!paused)}>{paused?<Play/>:<Pause/>}{paused?(zh?'恢复更新':'Resume updates'):(zh?'暂停更新':'Pause updates')}</button>
      <button disabled={pending} onClick={()=>{setError(undefined);manual.current=true;reload(n=>n+1)}}><RefreshCw/>{zh?'刷新':'Refresh'}</button>
    </div>
    <small>{backend&&<b data-testid="queue-backend">{backend} · </b>}{paused?(zh?'已暂停更新':'Updates paused'):(zh?'每 2 秒更新':'Every 2 s')}{updated&&` · ${updated.toLocaleTimeString()}`}</small>
    {error&&<p role="alert">{messages[error]}</p>}
    {offline&&<p role="alert">{zh?'无法更新队列。请检查本地服务。':'Cannot refresh jobs. Check the local server.'}</p>}
    {!jobs?!offline&&!paused&&<p>{zh?'加载中…':'Loading…'}</p>:!jobs.length?<p>{zh?'还没有任务。将当前工作流加入队列。':'No jobs yet. Enqueue the current workflow to begin.'}</p>:<>
      <div className="signals" role="status">
        {states.map(state=>{
          const count=jobs.filter(j=>j.state===state).length
          return count>0&&<span key={state} data-state={state}>{labels[zh?'zh':'en'][state]} {count}</span>
        })}
      </div>
      {jobs.map(job=><JobRow key={job.id} job={job} pending={pending} cancel={()=>cancel(job.id)}/>)}
    </>}
  </>
}

function JobRow({job,pending,cancel}:{job:Job,pending:boolean,cancel:()=>void}){
  const zh=useContext(Chinese)
  const {id,state,priority,name,ready_at,attempts,max_attempts,result,last_error}=job
  return <article data-state={state} data-job={id}>
    <div className="job-title"><small>#{id}</small><span>{name}</span><em>{labels[zh?'zh':'en'][state]}</em></div>
    <small>{zh?'优先级':'Priority'} {priority} · {zh?'尝试':'Attempts'} {attempts}/{max_attempts}</small>
    {state==='queued'&&<small>{zh?'可执行时间':'Ready at'} {new Date(ready_at*1000).toLocaleString()}</small>}
    {last_error&&<pre>{last_error}</pre>}
    {(state==='queued'||state==='leased')&&<button disabled={pending} onClick={cancel}>{zh?'取消任务':'Cancel job'} #{id}</button>}
    {result&&<details><summary>{zh?'结果与时间线':'Result & timeline'} · {Number(result.duration_ms.toFixed(2))} ms</summary>
      <pre data-testid="job-output">{result.output}</pre><Trace ticks={result.events}/>
    </details>}
  </article>
}
