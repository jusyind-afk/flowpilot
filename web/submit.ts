import type {Graph,Tick} from './mock.ts'

export const states=['queued','leased','done','dead','cancelled'] as const
export type Job={
  id:number,name:string,state:typeof states[number],priority:number,attempts:number,max_attempts:number,
  ready_at:number,last_error:string|null,result:null|{output:string,duration_ms:number,events:Tick[]}
}
type Draft={graph:Graph,input:string,priority:number,delay:number}
type Receipt=
  | {kind:'conflict'|'invalid'}
  | {kind:'accepted',job:Job,replayed:boolean}
  | {kind:'retry',name:string,priority:number,delay:number,retry:()=>Promise<Receipt>}
export type Submission=Exclude<Receipt,{kind:'accepted'}>|{kind:'sending'}|{kind:'accepted',id:number,replayed:boolean}

function readable(job:Job){
  if(!Number.isSafeInteger(job?.id)||job.id<1||!states.includes(job.state)||typeof job.name!=='string'||
    !Number.isInteger(job.attempts)||!Number.isInteger(job.max_attempts)||!Number.isFinite(job.ready_at)||
    (job.last_error!==null&&typeof job.last_error!=='string'))return false
  const result=job.result
  if(job.state!=='done')return result===null
  return result&&typeof result.output==='string'&&Number.isFinite(result.duration_ms)&&Array.isArray(result.events)&&
    result.events.every(t=>typeof t?.node==='string'&&typeof t.status==='string'&&(t.elapsed_ms==null||Number.isFinite(t.elapsed_ms)))
}

// Only an unresolved submission retains its serialized body and key in memory.
export function submitJob(draft:Draft):Promise<Receipt>{
  const key=crypto.randomUUID(), body=JSON.stringify(draft)
  const {graph:{name},priority,delay}=draft
  async function send():Promise<Receipt>{
    try{
      const response=await fetch('/api/jobs',{
        method:'POST',headers:{'Content-Type':'application/json','Idempotency-Key':key},
        body,signal:AbortSignal.timeout(12000)
      })
      if(response.status===409)return {kind:'conflict'}
      if(response.status===422)return {kind:'invalid'}
      if(!response.ok)throw Error()
      const job:Job=await response.json(), replay=response.headers.get('Idempotency-Replayed')
      if((replay!=='true'&&replay!=='false')||!readable(job)||job.priority!==priority)throw Error()
      return {kind:'accepted',job,replayed:replay==='true'}
    }catch{return {kind:'retry',name,priority,delay,retry:send}}
  }
  return send()
}
