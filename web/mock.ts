import {retrieve} from './retrieve.ts'
export const kinds = ['input','contains','template','retrieve','llm','output'] as const
export type Kind = typeof kinds[number]
export type Step = {id:string,type:Kind,text:string,x:number,y:number,retries?:number}
export type Link = {source:string,target:string,branch?:'yes'|'no'}
export type Graph = {name:string,nodes:Step[],edges:Link[]}
export type Tick = {node:string,status:string,value?:string,attempt:number,elapsed_ms?:number}
export const route:Graph = {
  name:'Support triage',
  nodes:[
    {id:'ticket',type:'input',text:'',x:0,y:130},
    {id:'priority',type:'contains',text:'urgent',x:235,y:130},
    {id:'escalate',type:'llm',text:'Alert on-call: {{input}}',x:492,y:0},
    {id:'queue',type:'template',text:'Standard queue: {{input}}',x:492,y:260},
    {id:'reply',type:'output',text:'',x:740,y:130}
  ],edges:[{source:'ticket',target:'priority'},{source:'priority',target:'escalate',branch:'yes'},{source:'priority',target:'queue',branch:'no'},{source:'escalate',target:'reply'},{source:'queue',target:'reply'}]
}
export const brief:Graph = {
  name:'Daily brief',nodes:[route.nodes[0],{id:'brief',type:'llm',text:'Write a daily brief about {{input}}',x:290,y:130},{...route.nodes[4],x:580}],
  edges:[{source:'ticket',target:'brief'},{source:'brief',target:'reply'}]
}
export const retrieval:Graph = {
  name:'Knowledge search',
  nodes:[route.nodes[0],{id:'search',type:'retrieve',text:'{{input}}',x:290,y:130},{...route.nodes[4],x:580}],
  edges:[{source:'ticket',target:'search'},{source:'search',target:'reply'}]
}
export const parallel:Graph = {
  name:'Parallel review',
  nodes:[
    route.nodes[0],
    {id:'risks',type:'llm',text:'Find risks: {{input}}',x:300,y:0},
    {id:'actions',type:'llm',text:'Next actions: {{input}}',x:300,y:260},
    {...route.nodes[4],x:600}
  ],
  edges:[{source:'ticket',target:'risks'},{source:'ticket',target:'actions'},
    {source:'risks',target:'reply'},{source:'actions',target:'reply'}]
}
function check(ok:unknown,msg:string){if(!ok) throw Error(msg)}
const length=(s:string)=>typeof s==='string'?[...s].length:Infinity
function fields(obj:object, keys:string[]){check(Object.keys(obj).every(k=>keys.includes(k)),'Unexpected field in workflow')}
export function validate(g:Graph){
  fields(g,['nodes','edges','name'])
  check(length(g.name)<=80 && g.name.trim(),'Enter a workflow name (1–80 characters)')
  check(Array.isArray(g.nodes)&&g.nodes.length<=32&&Array.isArray(g.edges)&&g.edges.length<=100,'Expected up to 32 nodes and 100 edges')
  const byId=new Map<string,Step>()
  for(const n of g.nodes){
    fields(n,['id','type','text','x','y','retries'])
    check(typeof n.id==='string'&&/^[a-zA-Z][a-zA-Z0-9_-]{0,31}$/.test(n.id)&&!byId.has(n.id),'Invalid or duplicate node ID')
    check(kinds.includes(n.type)&&length(n.text)<=4000&&[n.x,n.y].every(c=>Number.isFinite(c)&&Math.abs(c)<=10000)&&(!('retries' in n)||[0,1,2].includes(n.retries!)),`Invalid settings: ${n.id}`)
    check(n.type!=='contains'||n.text,`Enter a match for ${n.id}`)
    byId.set(n.id,n)
  }
  for(const t of ['input','output']) check(g.nodes.filter(n=>n.type===t).length===1,`Use exactly one ${t}`)
  const seen=new Set<string>()
  for(const e of g.edges){
    fields(e,['source','target','branch'])
    const key=e.source+':'+e.target
    check(byId.has(e.source)&&byId.has(e.target)&&!seen.has(key),'Use distinct, existing connections')
    seen.add(key)
    check(byId.get(e.source)?.type==='contains'?e.branch==='yes'||e.branch==='no':!('branch' in e),'Invalid branch')
  }
  const order:Step[]=[]
  for(const n of g.nodes){
    const out=g.edges.filter(e=>e.source===n.id)
    check(g.edges.some(e=>e.target===n.id)===(n.type!=='input') && !!out.length===(n.type!=='output'),`Check connections at ${n.id}`)
    if(n.type==='contains') check(new Set(out.map(e=>e.branch)).size===2,`Connect Yes and No at ${n.id}`)
  }
  while(order.length<g.nodes.length){
    const next=g.nodes.find(n=>!order.includes(n)&&g.edges.every(e=>e.target!==n.id||order.includes(byId.get(e.source)!)))
    if(!next) throw Error('Remove the cycle before running')
    order.push(next)
  }
  return order
}
export async function mock(g:Graph,input:string,emit:(t:Tick)=>Promise<void>){
  check(length(input)<=4000,'Input exceeds 4000 characters')
  const results=new Map<string,{value:string,branch?:string}>()
  for(const n of validate(g)){
    let start=performance.now()
    const tick=(status:string,value?:string)=>emit({node:n.id,status,attempt:1,
      ...(status==='running'?{}:{elapsed_ms:performance.now()-start}),...(value===undefined?{}:{value})})
    const values=g.edges.filter(e=>e.target===n.id&&results.has(e.source)&&results.get(e.source)?.branch===e.branch).map(e=>results.get(e.source)!.value)
    if(!values.length&&n.type!=='input'){await tick('skipped');continue}
    await tick('running')
    start=performance.now() // exclude playback delay
    try{
      let value=n.type==='input'?input:values.join('\n')
      const limit=()=>check(length(value)<=16000,`Too much text at ${n.id}`)
      limit()
      if(n.type==='llm'||n.type==='template'||n.type==='retrieve'){
        const parts=(n.text||'{{input}}').split('{{input}}')
        check((parts.length-1)*length(value)<=16000,`Too much text at ${n.id}`)
        value=(n.type==='llm'?'[mock] ':'')+parts.join(value)
        limit()
        if(n.type==='retrieve'){value=retrieve(value);limit()}
      }
      results.set(n.id,{value,branch:n.type==='contains'?(value.includes(n.text)?'yes':'no'):undefined})
      await tick('done',value)
      if(n.type==='output') return value
    }catch(error){await tick('error');throw error}
  }
  throw Error('Output not reached')
}
