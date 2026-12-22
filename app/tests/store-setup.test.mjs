import assert from 'node:assert/strict';
import { test } from 'node:test';
import { setupForm } from '../src/lib/server/store-setup.js';

test('setup form accepts only exact methods and positive current revisions', () => {
  const form = new FormData(); form.set('setup_id','setup-1'); form.set('expected_revision','2'); form.set('method','guided');
  assert.deepEqual(setupForm(form,'method'), { setup_id:'setup-1', expected_revision:2, method:'guided' });
  for (const invalid of ['0','-1','1.2','9007199254740993']) {
    form.set('expected_revision',invalid); assert.throws(()=>setupForm(form,'method'));
  }
  form.set('expected_revision','2'); form.append('method','assisted'); assert.throws(()=>setupForm(form,'method'));
});

test('guided acknowledgment rejects paths and arbitrary payloads', () => {
  const form = new FormData(); form.set('setup_id','setup-1'); form.set('expected_revision','1'); form.set('step_id','account');
  assert.equal(setupForm(form,'step').step_id,'account');
  form.set('step_id','../private_key'); assert.throws(()=>setupForm(form,'step'));
});

test('private intake normalizes provider files without exposing malformed content',async()=>{
  const { readerInput }=await import('../src/lib/server/store-setup.js');
  const form=new FormData(); form.set('acknowledge_access','on');
  form.set('reader',new File(['{"private_key":"CANARY"}'],'reader.json'));
  assert.equal((await readerInput(form,'google_play')).private_key,'CANARY');
  form.set('reader',new File(['PRIVATE_CANARY_INVALID'],'reader.json'));
  await assert.rejects(readerInput(form,'google_play'),e=>!e.message.includes('CANARY'));
  form.set('acknowledge_access',''); await assert.rejects(readerInput(form,'google_play'));
});

test('report URI intake accepts only exact Play buckets and safe GCS paths',async()=>{
  const { reportBucket }=await import('../src/lib/server/store-setup.js');
  assert.equal(reportBucket('gs://pubsite_prod_rev_123/stats/installs/'),'pubsite_prod_rev_123');
  assert.equal(reportBucket('pubsite_prod_rev_123'),'pubsite_prod_rev_123');
  for(const value of ['https://evil.test/pubsite_prod_rev_123','gs://pubsite_prod_rev_123.evil','gs://pubsite_prod_rev_123/?token=bad','gs://pubsite_prod_rev_123/../other']) assert.throws(()=>reportBucket(value));
});
