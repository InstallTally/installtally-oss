import assert from 'node:assert/strict';
import { test } from 'node:test';
import { api, BackendError } from '../src/lib/server/api.js';
import { observeAi, observeStores } from '../src/lib/server/setup-observations.js';

const event = { locals: { me: { capabilities: { google_play_connections: true, app_store_connections: true } } } };
const workspace = { id: 'studio', role: 'owner' };

test('status read failures remain unknown and expired sessions propagate to normal logout handling', async t => {
  t.mock.method(api, 'grants', async () => { throw new BackendError(503, 'unavailable'); });
  assert.equal((await observeAi(event, 'studio')).state, 'unavailable');
  api.grants.mock.mockImplementation(async () => { throw new BackendError(401, 'expired'); });
  await assert.rejects(observeAi(event, 'studio'), error => error.status === 401);
});

test('store observations bound fan-out and disclose unassessed sources instead of overall completion', async t => {
  const reports = t.mock.method(api, 'storeReports', async (...args) => {
    assert.equal(args[1], 'studio'); assert.equal(args[2], 'orbit'); assert.equal(args[5], '1');
    return { reports: [] };
  });
  const jobs = t.mock.method(api, 'storeJobs', async () => ({ jobs: [] }));
  t.mock.method(api, 'appleSources', async () => assert.fail('Android-only app must not read Apple sources'));
  const rows = await observeStores(event, workspace, { id: 'orbit', config: { android_package: 'com.example.orbit' } }, {
    sources: Array.from({ length: 6 }, (_, i) => ({ source_id: `source-${i}`, enabled: true })), next_offset: null
  });
  assert.equal(reports.mock.callCount(), 4);
  assert.equal(jobs.mock.callCount(), 4);
  assert.equal(rows.at(-1).state, 'not_checked');
  assert.equal(rows.length, 5);
});

test('a turned-off connection is not a setup step while another one imports the same store', async t => {
  const source = (source_id, enabled) => ({ source_id, enabled });
  const index = { sources: [source('app-store', true), source('app-store-monthly', false), source('app-store-weekly', false)], next_after: null };
  t.mock.method(api, 'appleSources', async () => index);
  const periods = t.mock.method(api, 'applePeriods', async () => ({ periods: [] }));
  t.mock.method(api, 'appleJobs', async () => ({ jobs: [] }));
  const app = { id: 'orbit', config: { ios_app_id: '1234567890' } };
  let rows = await observeStores(event, workspace, app, { sources: [] });
  assert.deepEqual(rows.map(row => row.id), ['app_store:app-store']);
  assert.equal(periods.mock.callCount(), 1);

  index.sources = [source('app-store', false), source('app-store-weekly', false)];
  rows = await observeStores(event, workspace, app, { sources: [] });
  assert.deepEqual(rows.map(row => [row.id, row.state, row.label]), [
    ['app_store:app-store', 'paused', 'Imports are turned off'], ['app_store:app-store-weekly', 'paused', 'Imports are turned off']]);
});

test('provider failures are not shown as missing credentials and viewer next actions preserve roles', async t => {
  t.mock.method(api, 'appleSources', async () => { throw new BackendError(503, 'unavailable'); });
  let rows = await observeStores(event, workspace, { id: 'orbit', config: { ios_app_id: '1234567890' } }, { sources: [] });
  assert.equal(rows[0].state, 'unavailable');
  api.appleSources.mock.mockImplementation(async () => ({ sources: [], next_after: null }));
  rows = await observeStores(event, { ...workspace, role: 'viewer' }, { id: 'orbit', config: { ios_app_id: '1234567890' } }, { sources: [] });
  assert.equal(rows[0].state, 'not_connected');
  assert.equal(rows[0].href, null);
  assert.match(rows[0].action, /workspace owner/);
});

test('missing store connections send owners through the selected provider skill', async t => {
  t.mock.method(api, 'appleSources', async () => ({ sources: [], next_after: null }));
  const rows = await observeStores(event, workspace, { id: 'orbit', config: { ios_app_id: '1234567890', android_package: 'com.example.orbit' } }, { sources: [] });
  assert.equal(rows.length, 2);
  const play = rows.find(row => row.id === 'google_play'), apple = rows.find(row => row.id === 'app_store');
  assert.match(play.href, /^\/\?workspace=studio&platform=android#agent-setup-title$/);
  assert.match(apple.href, /^\/\?workspace=studio&platform=ios#agent-setup-title$/);
  assert.match(play.action, /setup skill/);
  assert.match(apple.action, /setup skill/);
});

test('background setup is owner-only and never upgrades a configured source to imported evidence', async t => {
  const { observeSetupAutomation } = await import('../src/lib/server/setup-observations.js');
  const read = t.mock.method(api, 'providerSetups', async () => ({ setups: [
    { provider: 'app_store', background_setup: { state:'waiting_for_report_definition', enabled:true } },
    { provider: 'google_play', background_setup: { state:'source_connected', enabled:false } }
  ] }));
  const capable = { locals: { me: { capabilities: { background_provider_setup:true } } } };
  const rows = await observeSetupAutomation(capable, workspace, 'orbit');
  assert.equal(rows[0].state, 'waiting_for_report_definition');
  assert.equal(rows[1].state, 'source_connected');
  assert.ok(rows.every(row => row.state !== 'report_received'));
  assert.equal((await observeSetupAutomation(capable,{...workspace,role:'viewer'},'orbit')).length,0);
  assert.equal((await observeSetupAutomation(event,workspace,'orbit')).length,0);
  assert.equal(read.mock.callCount(),1);
  api.providerSetups.mock.mockImplementation(async()=>{throw new BackendError(503,'unavailable');});
  assert.equal((await observeSetupAutomation(capable,workspace,'orbit'))[0].state,'unavailable');
});
