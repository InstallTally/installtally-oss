import { storePermissionGuidance } from '../store-permission-guidance.js';

/** Read-only onboarding observations. Authorization, links and reports are separate evidence. */

/** @param {Array<{workspace_id:string,workspaces?:Array<{id:string}>,status:string,effective_scopes:string[]}>|null} grants @param {string|null} [workspace] @param {string} [role] */
export function aiStatus(grants, workspace = null, role = 'owner') {
  if (grants === null) return { state: 'unavailable', label: 'Status unavailable', detail: 'AI access could not be checked. Review AI connections or refresh this page.' };
  const matching = grants.filter(grant => workspace === null || grant.workspace_id === workspace || grant.workspaces?.some(item => item.id === workspace));
  const active = matching.filter(grant => grant.status === 'active');
  if (role !== 'viewer' && active.some(grant => ['fpmeasure:read', 'fpmeasure:write'].every(scope => grant.effective_scopes.includes(scope)))) {
    return { state: 'authorized', label: 'AI access authorized', detail: 'An AI client has read and write permission. Open your app repository and run setup; authorization alone does not prove a client is running.' };
  }
  if (active.some(grant => grant.effective_scopes.includes('fpmeasure:read'))) {
    return { state: 'read_only', label: 'Read-only AI access', detail: role === 'viewer' ? 'Your agent can read reports. Ask a workspace owner for editor access to configure apps or links.' : 'Your agent can read reports. Reconnect with read and write access to let it register apps and create test links.' };
  }
  if (matching.some(grant => grant.status === 'pending')) return { state: 'pending', label: 'Finish AI sign-in', detail: 'Authorization is waiting for the AI client. Finish its browser sign-in, then refresh this page.' };
  return { state: 'not_connected', label: 'Connect your AI app', detail: role === 'viewer' ? 'Connect AI to read reports. A workspace owner can grant editor access if you need to configure apps or links.' : 'No active AI authorization was found. Open the connection instructions, or continue manually.' };
}

/** @param {{ios_app_id?:string|null,apple_provider_token?:string|null,android_package?:string|null,web_url?:string|null}} config @param {Array<{archived:boolean,test_mode:boolean}>} links */
export function campaignStatus(config, links) {
  if (!links.some(link => !link.archived)) return { state: 'missing_link', label: 'Create a campaign link', detail: 'No usable campaign link exists yet. Ask your agent to create a test link, or create one below.' };
  if (config.ios_app_id && !config.apple_provider_token) return { state: 'needs_apple_token', label: 'iOS campaign token needed', detail: `${config.android_package ? 'Android links are ready. ' : ''}Add Apple’s public pt tag to enable iOS redirects. Report access is a separate step.` };
  return { state: 'link_ready', label: 'Campaign link ready', detail: 'A link exists for your configured destinations. A working redirect does not establish an installation or connected reports.' };
}

/** @param {string|number} value */
function importedDate(value) {
  const date = new Date(typeof value === 'number' ? value * 1000 : value);
  return Number.isFinite(date.getTime()) ? date.toISOString().slice(0, 16).replace('T', ' ') + ' UTC' : 'time unavailable';
}

/** @typedef {{row_count:number,reported_days?:string[],period_start?:string,period_end?:string,month?:string,imported_at?:string|number}} Report */
/** @param {{enabled:boolean,worker?:{state:string,error_code?:string|null},discovery?:{state:string,error_code?:string|null}}} source @param {Report[]|null} reports @param {Array<{state:string,error_code?:string|null,updated_at?:number}>|null} jobs */
export function reportStatus(source, reports, jobs) {
  if (reports === null || jobs === null) return { state: 'unavailable', label: 'Status unavailable', detail: 'This connection is saved, but its report or import status could not be read. Refresh or inspect the connection.' };
  const report = reports[0];
  const through = report?.reported_days?.slice().sort().at(-1) ?? report?.period_end ?? report?.period_start ?? report?.month;
  const evidence = report ? `Latest report${through ? ` covers through ${through}` : ' received'}${report.imported_at != null ? `; imported ${importedDate(report.imported_at)}` : ''}. ` : '';
  if (!source.enabled) return { state: 'paused', label: 'Imports are turned off', detail: evidence + 'Saved reports are kept. A workspace owner can turn imports on again.' };
  const latestJob = jobs.slice().sort((a, b) => (b.updated_at ?? 0) - (a.updated_at ?? 0))[0];
  const error = source.discovery?.state === 'error' ? source.discovery.error_code
    : source.worker?.state === 'error' ? source.worker.error_code
      : ['failed', 'retry'].includes(latestJob?.state) ? latestJob.error_code : null;
  if (['report_not_ready', 'not_ready'].includes(error ?? '')) return { state: 'waiting_provider', label: 'Waiting for a store report', detail: evidence + 'The last attempt found no available report. Check the next import attempt; waiting is not a measured zero.' };
  if (error || ['stale', 'stopped', 'error'].includes(source.worker?.state ?? '') || source.discovery?.state === 'error') {
    const reason = ['permission', 'permission_denied'].includes(error ?? '') ? storePermissionGuidance
      : ['authentication', 'credential_configuration'].includes(error ?? '') ? 'The report credential needs attention.'
        : ['stale', 'stopped'].includes(source.worker?.state ?? '') ? 'Automatic imports are not observed running.' : 'The last observed import or discovery attempt needs review.';
    return { state: 'needs_attention', label: 'Import needs attention', detail: evidence + `${latestJob?.updated_at != null ? `Last attempt status updated ${importedDate(latestJob.updated_at)}. ` : ''}${reason} Review access and import attempts; older reports do not prove current imports work.` };
  }
  if (source.worker?.state === 'not_configured') return { state: 'worker_missing', label: 'Automatic imports not verified', detail: evidence + 'No automatic worker assignment is observed. Check imports with your workspace owner or the service operator.' };
  if (report?.row_count === 0) return { state: 'empty_report', label: 'Empty report received', detail: evidence + 'The export contains no rows. This does not establish zero acquisitions.' };
  if (report && report.row_count > 0) return { state: 'report_received', label: 'Report received', detail: evidence + 'Review coverage and privacy limits. Download events and store acquisitions are different metrics; report completeness is not asserted.' };
  return { state: 'no_report', label: 'No report received yet', detail: 'The connection is saved, but no reporting period is available. Inspect imports for a provider delay, required access or a failed attempt.' };
}
