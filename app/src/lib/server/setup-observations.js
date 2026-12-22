import { api, BackendError } from './api.js';
import { splitSources } from '../store-sources.js';
import { aiStatus, reportStatus } from './setup-status.js';

/** @typedef {import('@sveltejs/kit').RequestEvent} Event */
/** @param {()=>Promise<any>} operation */
async function observe(operation) {
  try { return await operation(); }
  catch (failure) {
    if (!(failure instanceof BackendError) || failure.status === 401) throw failure;
    return null;
  }
}

/** Apps with their data sources, or null when the state cannot be read. @param {Event} event @returns {Promise<Array<any>|null>} */
export async function observeApps(event) {
  return (await observe(() => api.overview(event)))?.workspaces ?? null;
}

/** @param {Event} event @param {string|null} [workspace] @param {string} [role] */
export async function observeAi(event, workspace = null, role = 'owner') {
  return aiStatus(await observe(() => api.grants(event)), workspace, role);
}

/** @param {Event} event @param {{id:string,role:string}} workspace @param {string} product */
export async function observeSetupAutomation(event, workspace, product) {
  if (workspace.role !== 'owner' || !event.locals.me?.capabilities?.background_provider_setup) return [];
  const result = await observe(() => api.providerSetups(event, workspace.id, product));
  if (result === null) return [{ id:'background', title:'Background setup', state:'unavailable', label:'Status unavailable', detail:'Server setup progress could not be checked. Refresh to try again.' }];
  /** @type {Record<string,[string,string]>} */
  const states = {
    waiting_for_credentials:['Reader access needed','Connect an authorized report reader once. It will be stored encrypted on the server.'],
    queued:['Background setup scheduled','The server will continue report setup after your AI session closes. No imported data is verified yet.'],
    processing:['Configuring reports','The server is discovering and binding the selected reports. No imported data is verified yet.'],
    waiting_for_report_definition:['Waiting for Apple reports','Your reader is saved encrypted. The server will check again when Apple generates the report; no new upload or setup prompt is needed.'],
    source_connected:['Report source configured','Background setup has finished. Check the report import status separately; this does not confirm received acquisitions.'],
    needs_admin_bootstrap:['Initial Apple authorization needed','An owner must authorize the first report request. The permanent reader remains separate from Admin access.'],
    needs_report_bucket:['Google report location needed','Provide the verified report location before background setup can continue.'],
    needs_owner_authorization:['Owner approval needed','An owner must review changed access or reader configuration before setup can resume.'],
    paused:['Background setup paused','Pending setup is paused. Existing report imports are controlled separately.'],
    source_paused:['Report source paused','The source remains paused; background setup will not re-enable it.']
  };
  return result.setups.filter((/** @type {any} */ item) => item.background_setup && item.background_setup.state !== 'not_configured').map((/** @type {any} */ item) => {
    const status = item.background_setup;
    const [label,detail] = states[status.state] ?? ['Setup needs attention','Review the provider access and setup status with your AI app. No imported counts are inferred.'];
    return { id:`background:${item.provider}`, title:`${item.provider === 'app_store' ? 'iOS' : 'Android'} background setup`, state:status.state, label, detail };
  });
}

/** @param {Event} event @param {{id:string,role:string}} workspace @param {{id:string,config:{ios_app_id?:string|null,android_package?:string|null}}} product @param {any} playIndex */
export async function observeStores(event, workspace, product, playIndex) {
  const base = `/workspaces/${encodeURIComponent(workspace.id)}/products/${encodeURIComponent(product.id)}`;
  const appleIndex = product.config.ios_app_id
    ? await observe(() => api.appleSources(event, workspace.id, product.id, { limit: '5' })) : null;
  const providers = [
    { provider: 'google_play', name: 'Google Play reports', configured: Boolean(product.config.android_package),
      index: playIndex, connect: 'google-play', view: '#store-reports', capability: event.locals.me?.capabilities?.google_play_connections },
    { provider: 'app_store', name: 'App Store reports', configured: Boolean(product.config.ios_app_id),
      index: appleIndex, connect: 'app-store', view: '/apple-reports', capability: event.locals.me?.capabilities?.app_store_connections }
  ];
  const groups = await Promise.all(providers.filter(provider => provider.configured).map(async provider => {
    const canConnect = workspace.role === 'owner' && provider.capability;
    if (provider.index === null) return [{ id: provider.provider, title: provider.name, state: 'unavailable',
      label: 'Status unavailable', detail: 'Report connections could not be checked. Refresh this page or open the report view.',
      href: base + provider.view, action: 'View reports' }];
    if (!provider.index.sources.length) return [{ id: provider.provider, title: provider.name, state: 'not_connected',
      label: 'Report access needed', detail: 'No native report connection is saved for this platform. App registration and campaign links do not connect store reports.',
      href: canConnect ? `/?${new URLSearchParams({ workspace: workspace.id, platform: provider.provider === 'app_store' ? 'ios' : 'android' })}#agent-setup-title` : null,
      action: canConnect ? `Use ${provider.provider === 'app_store' ? 'App Store' : 'Google Play'} setup skill` : 'Ask your workspace owner to connect reports' }];
    // Bound fan-out independently of account size. Additional connections are
    // explicitly left unassessed; no overall health/completeness claim is made.
    const { shown } = splitSources(/** @type {any[]} */ (provider.index.sources));
    const rows = await Promise.all(shown.slice(0, 4).map(async (/** @type {any} */ source) => {
      const [reports, jobs] = await Promise.all(provider.provider === 'app_store'
        ? [observe(() => api.applePeriods(event, workspace.id, product.id, source.source_id, { limit: '1' })),
          observe(() => api.appleJobs(event, workspace.id, product.id, source.source_id, { limit: '20' }))]
        : [observe(() => api.storeReports(event, workspace.id, product.id, source.source_id, '0', '1')),
          observe(() => api.storeJobs(event, workspace.id, product.id, source.source_id, '0', '20'))]);
      return { id: `${provider.provider}:${source.source_id}`, title: `${provider.name} · ${source.source_id}`,
        ...reportStatus(source, reports ? reports.periods ?? reports.reports : null, jobs?.jobs ?? null),
        href: `${base}/${provider.provider === 'app_store' ? 'apple-reports' : 'sources'}/${encodeURIComponent(source.source_id)}`,
        action: workspace.role === 'viewer' ? 'View import status' : 'Review imports and access' };
    }));
    if (shown.length > 4 || provider.index.next_offset != null || provider.index.next_after != null) {
      rows.push({ id: provider.provider + ':more', title: provider.name, state: 'not_checked',
        label: 'Additional connections', detail: 'This overview checks up to four connections per platform. Open all reports to inspect the remaining sources.',
        href: base + provider.view, action: 'View all connections' });
    }
    return rows;
  }));
  return groups.flat();
}
