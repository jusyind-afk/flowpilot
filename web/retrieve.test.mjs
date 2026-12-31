import {test} from 'node:test'
import assert from 'node:assert/strict'
import {retrieve} from './retrieve.ts'

test('retrieval returns line references and preserves document text',()=>{
  assert.match(retrieve('reset password link'), /^\[1\] reset\.md:1-3\n.*\n.*15 minutes/)
  assert.match(retrieve('退款'), /^\[1\] returns\.md/)
  assert.equal(retrieve('nonsenseword'), 'No matching passages.')
  assert.throws(()=>retrieve(' '.repeat(12)))
  assert.throws(()=>retrieve('a'.repeat(501)))
  assert.throws(()=>retrieve('a'.repeat(500)+' '))
  assert.doesNotThrow(()=>retrieve('🍏'.repeat(500)))
})
