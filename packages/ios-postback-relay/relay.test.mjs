import assert from 'node:assert/strict';
import { test } from 'node:test';
import { relay } from './relay.mjs';

const env = { INSTALLTALLY_ROUTES: JSON.stringify({
  '123456789': { product: 'product-a', key: 'secret-a' },
  '987654321': { product: 'product-b', key: 'secret-b' }
}) };
const req = (obj, path = 'skadnetwork') => new Request('https://example.org/.well-known/' + path + '/report-attribution/', {
  method: 'POST', headers: { Cookie: 'private', Authorization: 'unsafe' }, body: JSON.stringify(obj)
});

test('one domain routes two apps without forwarding caller identity', async () => {
  const token = 'header.' + Buffer.from('{"advertised-item-identifier":987654321}').toString('base64url') + '.signature';
  for (const [request, suffix] of [[req({'app-id':123456789}), 'a'], [req({'jws-string':token}, 'appattribution'), 'b']]) {
    const result = await relay(request, env, async upstream => {
      assert.equal(upstream.url, 'https://api.installtally.com/v1/products/product-' + suffix + '/ios-postbacks');
      assert.equal(upstream.headers.get('authorization'), 'Bearer secret-' + suffix);
      assert.equal(upstream.headers.get('cookie'), null);
      assert.equal(upstream.redirect, 'error');
      return new Response('private');
    });
    assert.equal(result.status, 200);
    assert.equal(await result.text(), '');
  }
});

test('rejects unknown routes, mixed formats, invalid payloads and oversized bodies', async () => {
  for (const request of [req({'app-id':123456780}), req({'app-id':123456789}, 'other'),
    req({'app-id':123456789,'jws-string':'abc'}), req({'app-id':123456789, extra:'x'.repeat(17000)})]) {
    let calls = 0;
    const result = await relay(request, env, () => { calls++; });
    assert.equal(calls, 0);
    assert.ok(result.status >= 400 && result.status < 500);
  }
});
