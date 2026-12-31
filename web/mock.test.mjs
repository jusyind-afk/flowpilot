import {test} from 'node:test'
import assert from 'node:assert/strict'
import {mock,route,brief,validate} from './mock.ts'
const emit=async ()=>{}
test('case sensitive routing, skipped node and literal replacement', async()=>{
  const ticks=[]
  assert.equal(await mock(route,'urgent $&',async t=>ticks.push(t)),'[mock] Alert on-call: urgent $&')
  assert.deepEqual(ticks.find(t=>t.node==='queue'),{node:'queue',attempt:1,status:'skipped'})
  assert.equal(await mock(route,'URGENT',emit),'Standard queue: URGENT')
})
test('join in edge order',async()=>{
  assert.equal(await mock({...brief,edges:[{source:'ticket',target:'reply'},...brief.edges]},'abc',emit),'abc\n[mock] Write a daily brief about abc')
})
test('reject cycles, missing branches and oversized text',async()=>{
  assert.throws(()=>validate({...route,edges:[...route.edges,{source:'queue',target:'priority'}]}),/cycle/)
  assert.throws(()=>validate({...route,edges:route.edges.filter(e=>e.branch!=='no')}),/Yes/)
  const g=structuredClone(brief)
  g.nodes[1].text='{{input}}'.repeat(4)
  await assert.rejects(mock(g,'x'.repeat(4000),emit),/Too much/)
})
