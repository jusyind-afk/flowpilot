import {test} from 'node:test'
import assert from 'node:assert/strict'
import {route} from './mock.ts'
import {submitJob} from './submit.ts'

const payload=()=>({graph:structuredClone(route),input:'Original',priority:17,delay:120})
const receipt=(id,replayed)=>Response.json({
  id,name:route.name,state:'queued',priority:17,attempts:0,max_attempts:3,ready_at:200,last_error:null,result:null
},{headers:{'Idempotency-Replayed':String(replayed)}})

test('lost response: retry the original snapshot and use a new key only for a new submission',async t=>{
  const calls=[]
  t.mock.method(globalThis,'fetch',async (path,options)=>{
    calls.push({path,method:options.method,key:new Headers(options.headers).get('Idempotency-Key'),body:options.body})
    if(calls.length===1)throw new TypeError('Connection lost')
    return calls.length===2?receipt(7,true):receipt(8,false)
  })
  const draft=payload()
  const lost=await submitJob(draft)
  assert.equal(lost.kind,'retry')
  draft.graph.name='Edited';draft.input='Edited';draft.delay=0
  const confirmed=await lost.retry()
  assert.equal(confirmed.job.id,7)
  assert.equal(confirmed.replayed,true)
  assert.match(calls[0].key,/^[0-9a-f-]{36}$/)
  assert.deepEqual(calls[0],{path:'/api/jobs',method:'POST',key:calls[0].key,body:JSON.stringify(payload())})
  assert.deepEqual(calls[1],calls[0])
  const fresh=await submitJob(payload())
  assert.equal(fresh.job.id,8)
  assert.equal(fresh.replayed,false)
  assert.notEqual(calls[2].key,calls[0].key)
})

test('timeouts, server errors and unreadable receipts keep the same retry available',async t=>{
  const attempts=[],responses=[
    new DOMException('Timed out','TimeoutError'),Response.json({},{status:503}),new Response('{'),
    Response.json({id:9},{headers:{'Idempotency-Replayed':'false'}}),receipt(9,true)
  ]
  t.mock.method(globalThis,'fetch',async (_,options)=>{
    attempts.push(options)
    const response=responses.shift()
    if(response instanceof DOMException)throw response
    return response
  })
  let result=await submitJob(payload())
  for(let i=0;i<4;i++){
    assert.equal(result.kind,'retry')
    result=await result.retry()
  }
  assert.equal(result.job.id,9)
  assert.equal(new Set(attempts.map(a=>new Headers(a.headers).get('Idempotency-Key'))).size,1)
  assert.equal(new Set(attempts.map(a=>a.signal)).size,5)
})

test('submission conflicts and validation errors are distinct, definitive rejections',async t=>{
  let status=409
  t.mock.method(globalThis,'fetch',async ()=>Response.json({detail:'private'},{status}))
  assert.deepEqual(await submitJob(payload()),{kind:'conflict'})
  status=422
  assert.deepEqual(await submitJob(payload()),{kind:'invalid'})
})

test('do not display an incomplete completed-job receipt',async t=>{
  const done={...await receipt(9,true).json(),state:'done',result:{output:'ok',events:[]}}
  t.mock.method(globalThis,'fetch',async ()=>Response.json(done,{headers:{'Idempotency-Replayed':'true'}}))
  const lost=await submitJob(payload())
  assert.equal(lost.kind,'retry')
  done.result.duration_ms=0
  assert.equal((await lost.retry()).job.result.output,'ok')
})
