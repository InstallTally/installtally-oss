import { json, isHttpError, isRedirect } from '@sveltejs/kit';
import { BackendError } from '#lib/server/api.js';
import { clearSession } from '#lib/server/session.js';
import { discoverApple } from '#lib/server/apple-connections.js';

/** @type {import('@sveltejs/kit').RequestHandler} */
export async function POST(event) {
  try {
    const stage = event.url.searchParams.get('stage');
    if ((stage !== 'requests' && stage !== 'reports') || event.url.searchParams.size !== 1) throw new BackendError(400, 'Choose a discovery step.');
    return json(await discoverApple(event, stage));
  } catch (failure) {
    if (isRedirect(failure) || (failure instanceof BackendError && failure.status === 401)) {
      clearSession(event);
      return json({ message: 'Your session expired. Sign in again.' }, { status: 401 });
    }
    if (failure instanceof BackendError) return json({ message: failure.message }, { status: failure.status });
    if (isHttpError(failure)) return json({ message: failure.body.message }, { status: failure.status });
    throw failure;
  }
}
