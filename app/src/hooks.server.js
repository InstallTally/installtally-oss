import { configuration, cookieNames, contentPolicy } from '#lib/server/security.js';

/** @type {import('@sveltejs/kit/hooks').Handle} */
export const handle = async ({ event, resolve }) => {
  const security = {
    'Cache-Control': 'no-store', 'X-Robots-Tag': 'noindex, nofollow',
    // Preserve Origin for native form POSTs; never send paths or query tokens.
    'Referrer-Policy': 'strict-origin', 'X-Content-Type-Options': 'nosniff',
    'Strict-Transport-Security': 'max-age=31536000',
    'X-Frame-Options': 'DENY', 'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
  };
  try { event.locals.config = configuration(process.env); }
  catch { return new Response('The application is not configured yet.', { status: 503, headers: security }); }
  if (event.url.origin !== event.locals.config.origin) {
    return new Response('The application origin does not match its build.', { status: 503, headers: security });
  }
  security['Content-Security-Policy'] = contentPolicy(event.locals.config, /^\/(login|auth\/start|connections(\/account\/[^/]+)?)$/.test(event.url.pathname));
  if (!['GET', 'HEAD', 'OPTIONS'].includes(event.request.method) && event.request.headers.get('origin') !== event.locals.config.origin) {
    return new Response('A same-origin request is required.', { status: 403, headers: security });
  }
  const names = cookieNames(event.locals.config);
  event.locals.session = event.cookies.get(names.session) ?? null;
  event.locals.csrf = event.cookies.get(names.csrf) ?? null;
  event.locals.me = null;
  const response = await resolve(event);
  if (event.url.pathname === '/oauth/authorize' && event.locals.oauthCallbackOrigin) {
    security['Content-Security-Policy'] = contentPolicy(event.locals.config, true, event.locals.oauthCallbackOrigin);
  }
  if (event.locals.providerLogin) security['Content-Security-Policy'] = contentPolicy(event.locals.config, false, null, event.locals.providerLogin);
  for (const [key, value] of Object.entries(security)) response.headers.set(key, value);
  return response;
};
