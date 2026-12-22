import assert from 'node:assert/strict';
import { test } from 'node:test';
import { mkdtemp, writeFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { generateKeyPairSync } from 'node:crypto';
import { createReaderPicker } from '../packages/installtally-ai-plugin/scripts/private-reader-picker.mjs';

test('private selection returns opaque handle; only internal consume sees key', async t => {
  const dir=await mkdtemp(join(tmpdir(),'reader-picker-')); t.after(()=>rm(dir,{recursive:true,force:true}));
  const path=join(dir,'reader.json'), {privateKey}=generateKeyPairSync('rsa',{modulusLength:2048});
  const key=privateKey.export({type:'pkcs8',format:'pem'}).toString();
  await writeFile(path,JSON.stringify({type:'service_account',client_email:'reader@project.iam.gserviceaccount.com',private_key:key,token_uri:'https://oauth2.googleapis.com/token'}),{mode:0o600});
  let now=100;
  const picker=createReaderPicker({chooseFile:async()=>path,clock:()=>now});
  const result=await picker.select({provider:'google_play'});
  assert.equal(result.state,'selected'); assert.equal(result.reader_email,'reader@project.iam.gserviceaccount.com');
  assert(!JSON.stringify(result).includes(dir)); assert(!JSON.stringify(result).includes('PRIVATE KEY'));
  assert.equal(picker.consume(result.selection_id,'google_play').private_key,key);
  assert.throws(()=>picker.consume(result.selection_id,'google_play'));
  const expired=await picker.select({provider:'google_play'}); now+=301;
  assert.throws(()=>picker.consume(expired.selection_id,'google_play'));
});

test('cancel and unsafe file failures do not reveal paths', async t=>{
  const cancelled=createReaderPicker({chooseFile:async()=>null});
  assert.deepEqual(await cancelled.select({provider:'google_play'}),{state:'cancelled'});
  const dir=await mkdtemp(join(tmpdir(),'picker-unsafe-')); t.after(()=>rm(dir,{recursive:true,force:true}));
  const path=join(dir,'reader.json'); await writeFile(path,'PRIVATE_CANARY',{mode:0o644});
  const picker=createReaderPicker({chooseFile:async()=>path});
  await assert.rejects(picker.select({provider:'google_play'}),e=>!e.message.includes(path)&&!e.message.includes('CANARY'));
});

test('Apple p8 stays private, selected role is explicitly owner-confirmed',async t=>{
  const dir=await mkdtemp(join(tmpdir(),'picker-apple-')); t.after(()=>rm(dir,{recursive:true,force:true}));
  const path=join(dir,'AuthKey_ABCDEFGHIJ.p8'), {privateKey}=generateKeyPairSync('ec',{namedCurve:'prime256v1'});
  await writeFile(path,privateKey.export({type:'pkcs8',format:'pem'}),{mode:0o600});
  const picker=createReaderPicker({chooseFile:async()=>path});
  await assert.rejects(picker.select({provider:'app_store',issuer_id:'12345678-1234-1234-1234-123456789012',key_id:'ABCDEFGHIJ',acknowledge_sales_reader:false}));
  const selected=await picker.select({provider:'app_store',issuer_id:'12345678-1234-1234-1234-123456789012',key_id:'ABCDEFGHIJ',acknowledge_sales_reader:true});
  assert.equal(selected.role_evidence,'owner_confirmed');
  assert.throws(()=>picker.consume(selected.selection_id,'google_play'));
  assert.equal(picker.consume(selected.selection_id,'app_store').key_id,'ABCDEFGHIJ');
});

test('missing native picker is an explicit capability result, not a missing-file claim',async()=>{
  const picker=createReaderPicker({chooseFile:async()=>undefined});
  assert.deepEqual(await picker.select({provider:'google_play'}),{state:'unavailable',reason:'native_picker_unavailable'});
});
