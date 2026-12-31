import {test} from 'node:test'
import assert from 'node:assert/strict'
import {mock,route,brief,retrieval,validate} from './mock.ts'
const emit=async ()=>{}
test('case sensitive routing, skipped node and literal replacement', async()=>{
  const ticks=[]
  assert.equal(await mock(route,'urgent $&',async t=>ticks.push(t)),'[mock] Alert on-call: urgent $&')
  assert.equal(ticks.find(t=>t.node==='queue').status,'skipped')
  for(const t of ticks) assert.ok(t.status==='running'?t.elapsed_ms===undefined:t.elapsed_ms>=0)
  assert.equal(await mock(route,'URGENT',emit),'Standard queue: URGENT')
})
test('retrieve searches the interpolated query and forwards citations',async()=>{
  const hits=await mock(retrieval,'reset password link',emit)
  assert.match(hits,/^\[1\] .+:\d+-\d+\n/)
  const g=structuredClone(retrieval)
  g.nodes[1].text='reset {{input}} link'
  assert.equal(await mock(g,'password',emit),hits)
  assert.equal(await mock(retrieval,'xyzabcnotfound',emit),'No matching passages.')
})
test('join in edge order',async()=>{
  assert.equal(await mock({...brief,edges:[{source:'ticket',target:'reply'},...brief.edges]},'abc',emit),'abc\n[mock] Write a daily brief about abc')
})
test('reject cycles, missing branches and oversized text',async()=>{
  assert.throws(()=>validate({...route,edges:[...route.edges,{source:'queue',target:'priority'}]}),/cycle/)
  assert.throws(()=>validate({...route,edges:route.edges.filter(e=>e.branch!=='no')}),/Yes/)
  const g=structuredClone(brief)
  g.nodes[1].text='{{input}}'.repeat(4)
  const ticks=[]
  await assert.rejects(mock(g,'x'.repeat(4000),async t=>ticks.push(t)),/Too much/)
  assert.equal(ticks.at(-1).status,'error')
  assert.ok(ticks.at(-1).elapsed_ms>=0)
})
