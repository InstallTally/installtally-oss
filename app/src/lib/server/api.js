/** Explicit backend operations. This module must never enter a client bundle. */
export class BackendError extends Error {
  /** @param {number} status @param {string} message */
  constructor(status, message) { super(message); this.status = status; }
}
/** @typedef {import('@sveltejs/kit').RequestEvent} Event */
/** @param {unknown} value */
function id(value) {
  if (typeof value !== 'string' || !/^[a-zA-Z0-9_-]{1,200}$/.test(value)) throw new BackendError(400, 'Invalid identifier');
  return value;
}
/** @param {Event} event @param {string} path @param {string} method @param {unknown} [body] @param {string} [workspace] @param {number} [timeout] @returns {Promise<any>} */
async function call(event, path, method = 'GET', body, workspace, timeout = 15000) {
  const config = event.locals.config;
  const headers = new Headers({ Authorization: `App ${config.key}`, Origin: config.origin, Accept: 'application/json' });
  if (event.locals.session) headers.set('X-Fpmeasure-Session', event.locals.session);
  if (event.locals.csrf) headers.set('X-Fpmeasure-CSRF', event.locals.csrf);
  if (workspace) headers.set('X-Fpmeasure-Workspace', id(workspace));
  if (body !== undefined) headers.set('Content-Type', 'application/json');
  let response;
  try {
    response = await fetch(config.service + '/internal/app' + path, {
      method, headers, body: body === undefined ? undefined : JSON.stringify(body),
      redirect: 'error', signal: AbortSignal.timeout(timeout)
    });
  } catch { throw new BackendError(503, 'The service is temporarily unavailable. Please try again.'); }
  let data;
  try { data = await response.json(); } catch { throw new BackendError(502, 'The service returned an unreadable response.'); }
  if (!response.ok) {
    const message = response.status < 500 && typeof data?.error === 'string' ? data.error : 'The service could not complete this request.';
    throw new BackendError(response.status, message);
  }
  return data;
}

export const api = {
  /** @param {Event} e @param {string} ws @param {string} product @param {string} setup @param {object} body */
  providerBackground: (e, ws, product, setup, body) => call(e, `/products/${id(product)}/provider-setups/${id(setup)}/background`, 'POST', body, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} setup */
  providerSetup: (e, ws, product, setup) => call(e, `/products/${id(product)}/provider-setups/${id(setup)}`, 'GET', undefined, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} setup @param {number} revision */
  providerHandoff: (e, ws, product, setup, revision) => call(e, `/products/${id(product)}/provider-setups/${id(setup)}/handoff`, 'POST', { acknowledge_provider_access:true, expected_revision:revision }, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} setup @param {object} body */
  uploadProviderReader: (e, ws, product, setup, body) => call(e, `/products/${id(product)}/provider-setups/${id(setup)}/credentials`, 'PUT', body, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} provider */
  startProviderSetup: (e, ws, product, provider) => call(e, `/products/${id(product)}/provider-setups`, 'POST', { provider }, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} setup @param {object} body */
  selectProviderMethod: (e, ws, product, setup, body) => call(e, `/products/${id(product)}/provider-setups/${id(setup)}/method`, 'POST', body, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} setup */
  providerGuide: (e, ws, product, setup) => call(e, `/products/${id(product)}/provider-setups/${id(setup)}/guide`, 'GET', undefined, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} setup @param {object} body */
  confirmProviderStep: (e, ws, product, setup, body) => call(e, `/products/${id(product)}/provider-setups/${id(setup)}/guide`, 'POST', body, ws),
  /** @param {Event} e @param {string} ws @param {string} product */
  providerSetups: (e, ws, product) => call(e, `/products/${id(product)}/provider-setups`, 'GET', undefined, ws),
  /** @param {Event} e @param {string} ws @param {string} product */
  metaConnection: (e, ws, product) => call(e, `/products/${id(product)}/meta-connection`, 'GET', undefined, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {object} data */
  saveMetaConnection: (e, ws, product, data) => call(e, `/products/${id(product)}/meta-connection`, 'PUT', data, ws, 40000),
  /** @param {Event} e @param {string} ws @param {string} product */
  startMetaLogin: (e, ws, product) => call(e, `/products/${id(product)}/meta-connection/login`, 'POST', {}, ws),
  /** @param {Event} e @param {{state:string, code:string|null}} data */
  completeMetaLogin: (e, data) => call(e, '/meta-login/complete', 'POST', data, undefined, 65000),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} request */
  metaLoginAccounts: (e, ws, product, request) => call(e, `/products/${id(product)}/meta-connection/login/${id(request)}`, 'GET', undefined, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} request @param {object} data */
  chooseMetaAccount: (e, ws, product, request, data) => call(e, `/products/${id(product)}/meta-connection/login/${id(request)}`, 'POST', data, ws, 40000),
  /** @param {Event} e @param {string} ws @param {string} product @param {number} revision */
  disconnectMeta: (e, ws, product, revision) => call(e, `/products/${id(product)}/meta-connection`, 'DELETE', { expected_revision: revision }, ws),
  /** @param {Event} e @param {string} ws @param {string} product */
  revenuecatConnection: (e, ws, product) => call(e, `/products/${id(product)}/revenuecat-connection`, 'GET', undefined, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {object} data */
  saveRevenueCatConnection: (e, ws, product, data) => call(e, `/products/${id(product)}/revenuecat-connection`, 'PUT', data, ws, 40000),
  /** @param {Event} e @param {string} ws @param {string} product @param {number} revision */
  disconnectRevenueCat: (e, ws, product, revision) => call(e, `/products/${id(product)}/revenuecat-connection`, 'DELETE', { expected_revision: revision }, ws),
  /** @param {Event} e @param {string} ws @param {string} product */
  analyticsConnection: (e, ws, product) => call(e, `/products/${id(product)}/analytics-connection`, 'GET', undefined, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {object} data */
  saveAnalyticsConnection: (e, ws, product, data) => call(e, `/products/${id(product)}/analytics-connection`, 'PUT', data, ws, 65000),
  /** @param {Event} e @param {string} ws @param {string} product */
  startAnalyticsLogin: (e, ws, product) => call(e, `/products/${id(product)}/analytics-connection/login`, 'POST', {}, ws),
  /** @param {Event} e @param {{state:string, code:string|null}} data */
  completeAnalyticsLogin: (e, data) => call(e, '/analytics-login/complete', 'POST', data, undefined, 65000),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} request */
  analyticsLoginProperties: (e, ws, product, request) => call(e, `/products/${id(product)}/analytics-connection/login/${id(request)}`, 'GET', undefined, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} request @param {object} data */
  chooseAnalyticsProperty: (e, ws, product, request, data) => call(e, `/products/${id(product)}/analytics-connection/login/${id(request)}`, 'POST', data, ws, 65000),
  /** @param {Event} e @param {string} ws @param {string} product @param {number} revision */
  disconnectAnalytics: (e, ws, product, revision) => call(e, `/products/${id(product)}/analytics-connection`, 'DELETE', { expected_revision: revision }, ws),
  /** @param {Event} e @param {string} ws @param {string} product */
  playSales: (e, ws, product) => call(e, `/products/${id(product)}/google-play-sales`, 'GET', undefined, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {number} revision */
  turnOnPlaySales: (e, ws, product, revision) => call(e, `/products/${id(product)}/google-play-sales`, 'PUT', { expected_revision: revision }, ws, 65000),
  /** @param {Event} e @param {string} ws @param {string} product @param {number} revision */
  turnOffPlaySales: (e, ws, product, revision) => call(e, `/products/${id(product)}/google-play-sales`, 'DELETE', { expected_revision: revision }, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} token */
  setAppleProviderToken: (e, ws, product, token) => call(e, `/products/${id(product)}/apple-provider-token`, "PUT", { apple_provider_token: token }, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {Record<string,string>} query */
  appleSources: (e, ws, product, query = {}) => call(e, `/products/${id(product)}/app-store-sources?${new URLSearchParams({ limit: '20', ...query })}`, 'GET', undefined, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} source */
  appleSource: (e, ws, product, source) => call(e, `/products/${id(product)}/app-store-sources/${id(source)}`, 'GET', undefined, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} source @param {Record<string,string>} query */
  applePeriods: (e, ws, product, source, query = {}) => call(e, `/products/${id(product)}/app-store-sources/${id(source)}/periods?${new URLSearchParams({ limit: '20', ...query })}`, 'GET', undefined, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} source @param {Record<string,string>} query */
  appleJobs: (e, ws, product, source, query = {}) => call(e, `/products/${id(product)}/app-store-sources/${id(source)}/jobs?${new URLSearchParams({ limit: '20', ...query })}`, 'GET', undefined, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} source @param {string} period @param {Record<string,string>} query */
  applePeriod: (e, ws, product, source, period, query) => call(e, `/products/${id(product)}/app-store-sources/${id(source)}/periods/${id(period)}?${new URLSearchParams(query)}`, 'GET', undefined, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string|null} after */
  appleConnections: (e, ws, product, after = null) => call(e, `/products/${id(product)}/apple-connections?${new URLSearchParams({ limit: '20', ...(after ? { after: id(after) } : {}) })}`, 'GET', undefined, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} source */
  appleConnection: (e, ws, product, source) => call(e, `/products/${id(product)}/apple-connections/${id(source)}`, 'GET', undefined, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {'requests'|'reports'} stage @param {object} body */
  discoverApple: (e, ws, product, stage, body) => {
    if (!['requests', 'reports'].includes(stage)) throw new BackendError(400, 'Choose a discovery step.');
    return call(e, `/products/${id(product)}/apple-connections/discover-${stage}`, 'POST', body, ws, 65000);
  },
  /** @param {Event} e @param {string} ws @param {string} product @param {string} source @param {object} body */
  saveApple: (e, ws, product, source, body) => call(e, `/products/${id(product)}/apple-connections/${id(source)}`, 'PUT', body, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} source @param {object} body */
  setAppleEnabled: (e, ws, product, source, body) => call(e, `/products/${id(product)}/apple-connections/${id(source)}/enabled`, 'PUT', body, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} source @param {number} revision */
  disconnectApple: (e, ws, product, source, revision) => call(e, `/products/${id(product)}/apple-connections/${id(source)}`, 'DELETE', { expected_revision: revision }, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} source */
  playConnection: (e, ws, product, source) => call(e, `/products/${id(product)}/play-connections/${id(source)}`, 'GET', undefined, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} source @param {object} data */
  savePlayConnection: (e, ws, product, source, data) => call(e, `/products/${id(product)}/play-connections/${id(source)}`, 'PUT', data, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} source @param {number} revision */
  disconnectPlay: (e, ws, product, source, revision) => call(e, `/products/${id(product)}/play-connections/${id(source)}`, 'DELETE', { expected_revision: revision }, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} [offset] */
  storeSources: (e, ws, product, offset = '0') => call(e, `/products/${id(product)}/store-sources?${new URLSearchParams({ offset })}`, 'GET', undefined, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} source */
  storeSource: (e, ws, product, source) => call(e, `/products/${id(product)}/store-sources/${id(source)}`, 'GET', undefined, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} source @param {string} [offset] @param {string} [limit] */
  storeReports: (e, ws, product, source, offset = '0', limit = '100') => call(e, `/products/${id(product)}/store-sources/${id(source)}/reports?${new URLSearchParams({ offset, limit })}`, 'GET', undefined, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} source @param {string} [offset] @param {string} [limit] */
  storeJobs: (e, ws, product, source, offset = '0', limit = '100') => call(e, `/products/${id(product)}/store-sources/${id(source)}/jobs?${new URLSearchParams({ offset, limit })}`, 'GET', undefined, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} source @param {string} month @param {string} breakdown @param {Record<string,string>} query */
  storeReport: (e, ws, product, source, month, breakdown, query) => call(e, `/products/${id(product)}/store-sources/${id(source)}/reports/${id(month)}/${id(breakdown)}?${new URLSearchParams(query)}`, 'GET', undefined, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} source @param {object} data */
  requestStoreSync: (e, ws, product, source, data) => call(e, `/products/${id(product)}/store-sources/${id(source)}/sync`, 'POST', data, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} source @param {boolean} enabled */
  setStoreSourceEnabled: (e, ws, product, source, enabled) => call(e, `/products/${id(product)}/store-sources/${id(source)}`, 'PUT', { enabled }, ws),
  /** @param {Event} e */ me: (e) => call(e, '/me', 'GET'),
  /** @param {Event} e */ overview: (e) => call(e, '/overview', 'GET'),
  /** @param {Event} e @param {boolean} granted */ chooseNews: (e, granted) => call(e, '/me/news', 'POST', { granted }),
  /** @param {Event} e */ start: (e) => call(e, '/login/start', 'POST', {}),
  /** @param {Event} e @param {object} data */ complete: (e, data) => call(e, '/login/complete', 'POST', data),
  /** @param {Event} e @param {boolean} [all] */ logout: (e, all = false) => call(e, all ? '/logout-all' : '/logout', 'POST', {}),
  /** @param {Event} e @param {string} name */ createWorkspace: (e, name) => call(e, '/workspaces', 'POST', { name }),
  /** @param {Event} e @param {string} ws */ products: (e, ws) => call(e, '/products', 'GET', undefined, ws),
  /** @param {Event} e @param {string} ws @param {object} data */ createProduct: (e, ws, data) => call(e, '/products', 'POST', data, ws),
  /** @param {Event} e @param {string} ws @param {string} product */ product: (e, ws, product) => call(e, `/products/${id(product)}`, 'GET', undefined, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {{since?:string,until?:string}} dates */
  report: (e, ws, product, dates) => call(e, `/products/${id(product)}/report?${new URLSearchParams(dates)}`, 'GET', undefined, ws),
  /** @param {Event} e @param {string} ws @param {string} product */ links: (e, ws, product) => call(e, `/products/${id(product)}/links`, 'GET', undefined, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {object} data */ createLink: (e, ws, product, data) => call(e, `/products/${id(product)}/links`, 'POST', data, ws),
  /** @param {Event} e @param {string} ws @param {string} product @returns {Promise<Record<string,string>>} */ linkLabels: (e, ws, product) => call(e, `/products/${id(product)}/link-labels`, 'GET', undefined, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} link @param {string} label */ labelLink: (e, ws, product, link, label) => call(e, `/products/${id(product)}/links/${id(link)}/label`, 'PUT', { label }, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} text @returns {Promise<{start_day:string,end_day:string,matched:number,without_downloads:number,not_matched:number}>} */ addAppStoreCampaigns: (e, ws, product, text) => call(e, `/products/${id(product)}/app-store-campaigns`, 'POST', { text }, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} link */ archiveLink: (e, ws, product, link) => call(e, `/products/${id(product)}/links/${id(link)}`, 'DELETE', undefined, ws),
  /** @param {Event} e @param {string} ws @param {string} product @param {string} kind @param {object} data */
  importReport: (e, ws, product, kind, data) => {
    if (!['spend', 'outcomes'].includes(kind)) throw new BackendError(400, 'Choose acquisition or spend data.');
    return call(e, `/products/${id(product)}/imports/${kind}`, 'POST', data, ws);
  },
  /** @param {Event} e @param {string} ws */ members: (e, ws) => call(e, `/workspaces/${id(ws)}/members`, 'GET'),
  /** @param {Event} e @param {string} ws @param {string} account @param {string} role */ setMember: (e, ws, account, role) => call(e, `/workspaces/${id(ws)}/members/${id(account)}`, 'PUT', { role }),
  /** @param {Event} e @param {string} ws @param {string} account */ removeMember: (e, ws, account) => call(e, `/workspaces/${id(ws)}/members/${id(account)}`, 'DELETE'),
  /** @param {Event} e @param {string} ws */ apiKeys: (e, ws) => call(e, `/workspaces/${id(ws)}/api-keys`, 'GET'),
  /** @param {Event} e @param {string} ws @param {{name:string, access:string, request_id:string}} data */ createApiKey: (e, ws, data) => call(e, `/workspaces/${id(ws)}/api-keys`, 'POST', data),
  /** @param {Event} e @param {string} ws @param {string} key */ revokeApiKey: (e, ws, key) => call(e, `/workspaces/${id(ws)}/api-keys/${id(key)}`, 'DELETE'),
  /** @param {Event} e @param {object} data */ oauthStart: (e, data) => call(e, '/oauth/start', 'POST', data),
  /** @param {Event} e @param {object} data */ oauthConsent: (e, data) => call(e, '/oauth/consent', 'POST', data),
  /** @param {Event} e @param {object} data */ oauthApprove: (e, data) => call(e, '/oauth/approve', 'POST', data),
  /** @param {Event} e @param {object} data */ oauthDeny: (e, data) => call(e, '/oauth/deny', 'POST', data),
  /** @param {Event} e */ grants: (e) => call(e, '/oauth/grants', 'GET'),
  /** @param {Event} e */ startAccountLink: (e) => call(e, '/account-links/start', 'POST', {}),
  /** @param {Event} e @param {{state:string, binding:string, code:string}} data */ completeAccountLink: (e, data) => call(e, '/account-links/complete', 'POST', data),
  /** @param {Event} e @param {string} link */ accountLink: (e, link) => call(e, `/account-links/${id(link)}`, 'GET'),
  /** @param {Event} e @param {string} link @param {{workspace_ids:string[], grant_ids:string[]}} data */ shareWorkspaces: (e, link, data) => call(e, `/account-links/${id(link)}`, 'POST', data),
  /** @param {Event} e @param {string} grant */ revokeGrant: (e, grant) => call(e, `/oauth/grants/${id(grant)}/revoke`, 'POST', {}),
  /** @param {Event} e @param {string} grant @param {string} ws */ addGrantWorkspace: (e, grant, ws) => call(e, `/oauth/grants/${id(grant)}/workspaces`, 'POST', { workspace_id: ws }),
  /** @param {Event} e @param {string} grant @param {string} ws */ removeGrantWorkspace: (e, grant, ws) => call(e, `/oauth/grants/${id(grant)}/workspaces/${id(ws)}`, 'DELETE')
};
