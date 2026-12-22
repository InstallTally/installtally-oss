// Server-only Fetch handler. The receiver verifies the signed app ID again.
const paths = new Set(['/.well-known/appattribution/report-attribution/', '/.well-known/skadnetwork/report-attribution/']);
const reply = status => new Response(null, { status, headers: { 'cache-control': 'no-store' } });

export async function relay(request, env, send = fetch) {
  const path = new URL(request.url).pathname;
  if (!paths.has(path)) return reply(404);
  if (request.method !== 'POST') return reply(405);
  if (!request.body) return reply(400);
  const bytes = new Uint8Array(16384);
  const reader = request.body.getReader();
  let length = 0;
  let id;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      if (length + value.length > bytes.length) {
        await reader.cancel();
        return reply(413);
      }
      bytes.set(value, length);
      length += value.length;
    }
    const data = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes.subarray(0, length)));
    if (path.includes('/appattribution/')) {
      if ('app-id' in data) return reply(400);
      const parts = data['jws-string'].split('.');
      if (parts.length !== 3) return reply(400);
      const payload = parts[1].replaceAll('-', '+').replaceAll('_', '/');
      id = JSON.parse(atob(payload))['advertised-item-identifier'];
    } else {
      if ('jws-string' in data) return reply(400);
      id = data['app-id'];
    }
    if (!Number.isSafeInteger(id) || id < 1) return reply(400);
  } catch {
    return reply(400);
  }
  try {
    const route = JSON.parse(env.INSTALLTALLY_ROUTES)[id];
    if (!route) return reply(404);
    if (!/^[a-zA-Z0-9-]+$/.test(route.product) || !route.key) return reply(503);
    const response = await send(new Request('https://api.installtally.com/v1/products/' + route.product + '/ios-postbacks', {
      method: 'POST', redirect: 'error', body: bytes.slice(0, length),
      headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + route.key },
      signal: AbortSignal.timeout(8000)
    }));
    return reply(response.status === 200 ? 200 : response.status === 400 ? 400 : 503);
  } catch {
    return reply(503);
  }
}

export default { fetch: (request, env) => relay(request, env) };
