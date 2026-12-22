import { createHmac, randomBytes } from 'node:crypto';

/** @typedef {{origin:string, service:string, identity:string, key:string, website:string|null, secure:boolean}} AppConfig */
/** @param {unknown} input */
export function origin(input) {
  if (typeof input !== 'string' || input !== input.trim()) throw new Error('Configure an explicit origin');
  const url = new URL(input);
  if (url.username || url.password || url.search || url.hash || url.pathname !== '/' ||
      (!/^[a-z0-9.-]+$/i.test(url.hostname) && url.hostname !== '[::1]') ||
      !(url.protocol === 'https:' || (url.protocol === 'http:' && ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)))) {
    throw new Error('Configure an HTTPS origin (loopback HTTP is allowed locally)');
  }
  return url.origin;
}

/** @param {Record<string,string|undefined>} env @returns {AppConfig} */
export function configuration(env) {
  if (!env.FPMEASURE_APP_KEY || env.FPMEASURE_APP_KEY.length < 32) throw new Error('Configure the private application key');
  const appOrigin = origin(env.ORIGIN);
  const identity = origin(env.FPMEASURE_IDENTITY_ORIGIN);
  if (!identity.startsWith('https://')) throw new Error('Configure an HTTPS identity-provider origin');
  return {
    origin: appOrigin, service: origin(env.FPMEASURE_SERVICE_URL), identity, key: env.FPMEASURE_APP_KEY,
    website: env.FPMEASURE_WEBSITE_URL ? origin(env.FPMEASURE_WEBSITE_URL) : null,
    secure: appOrigin.startsWith('https:')
  };
}
/** @param {AppConfig} config @param {boolean} identity The page can send a form on to the sign-in provider. @param {string|null} [callbackOrigin] @param {string|null} [provider] Hosts of a provider’s sign-in, from our code only. */
export function contentPolicy(config, identity, callbackOrigin = null, provider = null) {
  // Browsers apply form-action to every redirect after a form.
  const forms = ["'self'", ...(provider ? [provider] : [...(callbackOrigin ? [origin(callbackOrigin)] : []), ...(identity ? [config.identity] : [])])].join(' ');
  return `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; form-action ${forms}; frame-ancestors 'none'; base-uri 'none'`;
}
/** @param {AppConfig} config @param {number} maxAge */
export function cookieSettings(config, maxAge) {
  return { path: '/', httpOnly: true, secure: config.secure, sameSite: /** @type {const} */ ('lax'), maxAge };
}
/** @param {AppConfig} config */
export function cookieNames(config) {
  const name = (/** @type {string} */ kind) => config.secure ? `__Host-fpmeasure_${kind}` : `fpmeasure_${kind}_dev`;
  return { session: name('session'), csrf: name('csrf'), login: name('login'), oauth: name('oauth'), link: name('link') };
}

export class LoginLimiter {
  #salt = randomBytes(32);
  /** @type {Map<string, number>} */ #peers = new Map();
  #minute = -1;
  #used = 0;
  /** @param {{now?:()=>number,perPeer?:number,global?:number,capacity?:number}} options */
  constructor(options = {}) {
    this.now = options.now ?? Date.now; this.perPeer = options.perPeer ?? 10;
    this.global = options.global ?? 100; this.capacity = options.capacity ?? 10000;
  }
  get size() { return this.#peers.size; }
  /** @param {string} peer */
  allow(peer) {
    const minute = Math.floor(this.now() / 60000);
    if (minute !== this.#minute) { this.#peers.clear(); this.#minute = minute; this.#used = 0; }
    const key = createHmac('sha256', this.#salt).update(peer).digest('hex');
    const count = this.#peers.get(key) ?? 0;
    if (count >= this.perPeer || this.#used >= this.global) return false;
    this.#used++; this.#peers.set(key, count + 1);
    while (this.#peers.size > this.capacity) this.#peers.delete(/** @type {string} */ (this.#peers.keys().next().value));
    return true;
  }
}
