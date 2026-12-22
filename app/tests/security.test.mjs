import assert from 'node:assert/strict';
import test from 'node:test';
import { configuration, cookieSettings, cookieNames, LoginLimiter, contentPolicy } from '../src/lib/server/security.js';
import { formData } from '../src/lib/server/session.js';

const valid = {
  ORIGIN: 'https://app.example.test', FPMEASURE_SERVICE_URL: 'https://api.example.test',
  FPMEASURE_IDENTITY_ORIGIN: 'https://identity.example.test',
  FPMEASURE_APP_KEY: 'synthetic-application-key-at-least-32-characters'
};

test('deployment config requires explicit origins and a private application key', () => {
  const config = configuration(valid);
  assert.equal(config.origin, valid.ORIGIN);
  assert.equal(config.service, valid.FPMEASURE_SERVICE_URL);
  assert.equal(config.identity, valid.FPMEASURE_IDENTITY_ORIGIN);
  for (const overrides of [
    { ORIGIN: undefined }, { FPMEASURE_APP_KEY: 'short' },
    { ORIGIN: 'http://app.example.test' }, { FPMEASURE_SERVICE_URL: 'https://evil.example/path' },
    { FPMEASURE_SERVICE_URL: 'https://user:password@api.example.test' },
    { ORIGIN: 'https://app.example.test?evil=yes' },
    { FPMEASURE_IDENTITY_ORIGIN: 'http://identity.example.test' }
  ]) assert.throws(() => configuration({ ...valid, ...overrides }));
  assert.equal(configuration({ ...valid, ORIGIN: 'http://127.0.0.1:4176', FPMEASURE_SERVICE_URL: 'http://127.0.0.1:8767' }).secure, false);
});

test('production cookies are host-only, secure and inaccessible to scripts', () => {
  const config = configuration(valid);
  const settings = cookieSettings(config, 600);
  assert.deepEqual(settings, { path: '/', httpOnly: true, secure: true, sameSite: 'lax', maxAge: 600 });
  assert.equal('domain' in settings, false);
  for (const name of Object.values(cookieNames(config))) assert.match(name, /^__Host-/);
});

test('CSP permits the configured provider redirect only on the login flow', () => {
  const config = configuration(valid);
  assert.match(contentPolicy(config, true), /form-action 'self' https:\/\/identity\.example\.test;/);
  assert.match(contentPolicy(config, false), /form-action 'self';/);
  assert.match(contentPolicy(config, false, null, 'https://accounts.google.com'), /form-action 'self' https:\/\/accounts\.google\.com;/);
  assert.doesNotMatch(contentPolicy(config, false), /identity\.example/);
});

test('login throttling has a global ceiling, per-peer limits, expiry and bounded memory', () => {
  let now = 0;
  const limiter = new LoginLimiter({ now: () => now, perPeer: 2, global: 4, capacity: 3 });
  assert.equal(limiter.allow('a'), true);
  assert.equal(limiter.allow('a'), true);
  assert.equal(limiter.allow('a'), false);
  assert.equal(limiter.allow('b'), true);
  assert.equal(limiter.allow('c'), true);
  assert.equal(limiter.allow('d'), false);
  assert.ok(limiter.size <= 3);
  now += 60_000;
  assert.equal(limiter.allow('a'), true);
  assert.equal(limiter.allow('d'), true);
});

test('malformed Unicode CSRF proof is rejected with 403 instead of an internal error', async () => {
  const event = {
    locals: { session: 'session', csrf: 'a'.repeat(43), me: { account: { id: 'test' }, workspaces: [] } },
    request: new Request('https://app.example.test/', { method: 'POST', body: new URLSearchParams({ _csrf: 'é'.repeat(43) }) })
  };
  await assert.rejects(() => formData(event), error => error.status === 403);
});
