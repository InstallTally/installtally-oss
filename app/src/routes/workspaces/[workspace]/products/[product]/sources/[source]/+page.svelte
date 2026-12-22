<script>
  import { storePermissionGuidance } from '#lib/store-permission-guidance.js';
  let { data, form } = $props();
  const number = (/** @type {number|null|undefined} */ value) => value == null ? 'Not reported' : new Intl.NumberFormat('en').format(value);
  const timestamp = (/** @type {number|null|undefined} */ value) => {
    if (value == null) return 'Not yet';
    const date = new Date(value * 1000);
    return Number.isFinite(date.getTime()) ? date.toISOString() : 'Unknown timestamp';
  };
  const breakdown = (/** @type {string} */ value) => value === 'country' ? 'Country' : 'Traffic source';
  const worker = $derived(data.source.worker ?? { state: 'unknown', last_heartbeat_at: null, next_run_at: null, error_code: null });
  const workerState = (/** @type {string} */ value) => (/** @type {Record<string,string>} */ ({ not_configured: 'Not configured', running: 'Processing reports', waiting: 'Waiting for next check', stopping: 'Stopping after current attempt', stopped: 'Stopped', error: 'Needs attention', stale: 'Heartbeat expired' })[value] ?? 'Observation unavailable');
  const state = (/** @type {string} */ value) => ({ queued: 'Queued', running: 'Running', retry: 'Waiting to retry', failed: 'Failed', succeeded: 'Succeeded', cancelled: 'Cancelled', lease_expired: 'Worker lease expired' }[value] ?? value);
  const reason = (/** @type {string|null} */ code) => {
    if (!code) return 'None';
    return /** @type {Record<string,string>} */ ({ permission_denied: storePermissionGuidance, authentication: 'Google authentication failed. Repair credentials before retrying.', report_not_ready: 'Google has not made this report available.', invalid_report: 'Report format could not be verified.', integrity: 'Downloaded report failed integrity checks.', source_disabled: 'Source disabled or its authorization changed.', source_changed: 'The report or source changed; a fresh attempt is required.', network: 'Network request failed.', timeout: 'Request timed out.', provider_unavailable: 'Google was unavailable or limited requests.', lease_expired: 'A worker did not finish before its lease expired.' })[code] ?? `Attempt could not finish (${code}).`;
  };
</script>

<svelte:head><title>{data.source.source_id} · Google Play reports · InstallTally</title></svelte:head>
<nav class="breadcrumbs" aria-label="Breadcrumb"><a href="/">Workspaces</a><span aria-hidden="true">/</span><a href={`/workspaces/${data.workspace.id}/products/${data.product.id}`}>{data.product.name}</a><span aria-hidden="true">/</span><span>{data.source.source_id}</span></nav>
<div class="page-heading"><div><p class="eyebrow">Google Play · {data.source.package_name}</p><h1>Store-listing acquisitions</h1><p>Reported acquisition counts, their source and what is still unknown.</p></div><span class="tag">{data.source.enabled ? 'Source enabled' : 'Source disabled'}</span></div>
{#if data.notice}<p class="notice" role="status">{data.notice}</p>{/if}
{#if form?.message}<p class="notice error" role="alert">{form.message}</p>{/if}
{#if data.workspace.role === 'viewer'}<p class="small muted access-note">Read-only access. A workspace owner can change your role.</p>{/if}
{#if !data.source.enabled}<p class="notice">Source disabled. New imports are blocked; existing reports remain available. Google account permissions are unchanged.</p>{/if}
<nav class="section-nav" aria-label="Source sections"><a href="#rows">Reported rows</a><a href="#available">Available reports</a><a href="#jobs">Sync status</a>{#if data.workspace.role !== 'viewer'}<a href="#controls">Source controls</a>{/if}</nav>

<section id="rows" class="report-section">
  <div class="section-heading"><div><h2>One report at a time</h2><p class="small muted">Country and traffic-source views overlap. Their counts are never added together.</p></div>
    <form method="GET" class="date-filter"><label>Report month<input type="month" name="month" value={data.defaultMonth} required /></label><label>Breakdown<select name="breakdown" value={data.selection.breakdown}><option value="country">Country</option><option value="traffic_source">Traffic source</option></select></label><button class="secondary">View report</button></form>
  </div>
  {#if data.report}
    <dl class="report-summary"><div><dt>Report</dt><dd class="date-value">{data.report.snapshot.month} · {breakdown(data.report.snapshot.breakdown)}</dd></div><div><dt>Reported rows</dt><dd>{number(data.report.snapshot.row_count)}</dd></div><div><dt>Retrieved (UTC)</dt><dd class="date-value">{timestamp(data.report.snapshot.retrieved_at)}</dd></div></dl>
    <p class="small muted">Provider object updated: {data.report.snapshot.object_updated_at}. Revision {data.report.snapshot.revision}. Completeness is not asserted; missing dates do not mean zero acquisitions.</p>
    {#if data.report.rows.length}
      <!-- svelte-ignore a11y_no_noninteractive_tabindex (Keyboard users need to focus and scroll wide tables.) -->
      <div class="table-scroll" role="region" aria-label="Store report rows" tabindex="0"><table><caption class="sr-only">{data.report.snapshot.month}, {breakdown(data.report.snapshot.breakdown)}: separate acquisition report</caption><thead><tr><th>Visit date</th>{#if data.report.snapshot.breakdown === 'country'}<th>Country</th>{:else}<th>Traffic source</th><th>Search term</th><th>UTM source</th><th>UTM campaign</th>{/if}<th class="numeric">Visitors</th><th class="numeric">Acquisitions</th><th class="numeric">Conversion rate (0–1)</th></tr></thead><tbody>
        {#each data.report.rows as row}<tr><td class="nowrap">{row.day}</td>{#if data.report.snapshot.breakdown === 'country'}<td>{row.country ?? 'Not reported'}</td>{:else}<td>{row.traffic_source ?? 'Not reported'}</td><td>{row.search_term ?? 'Not reported'}</td><td>{row.utm_source ?? 'Not reported'}</td><td>{row.utm_campaign ?? 'Not reported'}</td>{/if}<td class="numeric">{number(row.visitors)}</td><td class="numeric emphasis">{number(row.acquisitions)}</td><td class="numeric">{row.conversion_rate ?? 'Not reported'}</td></tr>{/each}
      </tbody></table></div>
    {:else}<p class="notice">This page contains no reported rows. An empty report does not mean zero acquisitions.</p>{/if}
    <nav class="form-actions" aria-label="Report row pages">{#if data.page.offset && data.page.offset !== '0'}<a href={data.firstRows}>First rows</a>{/if}{#if data.nextRows}<a href={data.nextRows}>Next rows</a>{/if}</nav>
    <p class="table-footnote">Dates refer to store-listing visits, not exact installation timestamps. “Not reported” stays unknown; zero is an actual reported zero. No spend, revenue or campaign ROAS is inferred.</p>
  {:else}<div class="empty-state"><h3>{data.index.reports.length ? 'Selected report not available yet' : 'No store reports yet'}</h3><p>A configured worker must fetch an authorized report. Missing data does not mean zero acquisitions.</p></div>{/if}
</section>

<section id="available" class="report-section"><h2>Available reports</h2>
  {#if data.index.reports.length}<ul>{#each data.index.reports as report}<li><a href={`?${new URLSearchParams({ month: report.month, breakdown: report.breakdown })}`}>{report.month} · {breakdown(report.breakdown)}</a> — {report.row_count} reported rows; retrieved {timestamp(report.retrieved_at)}</li>{/each}</ul>{:else}<p class="muted">No stored snapshots.</p>{/if}
  {#if data.index.next_offset !== null}<a href={`?${new URLSearchParams({ ...data.selection, reports_offset: String(data.index.next_offset) })}#available`}>More reports</a>{/if}
</section>

<section id="jobs" class="report-section"><div class="section-heading"><div><h2>Sync status</h2><p class="small muted">A queued job does not prove that a worker is running. Attempt times are separate from report freshness.</p></div><a href={`?${new URLSearchParams(data.selection)}#jobs`}>Reload status</a></div>
  <dl class="report-summary"><div><dt>Automatic worker</dt><dd class="date-value">{workerState(worker.state)}</dd></div><div><dt>Last heartbeat (UTC)</dt><dd class="date-value">{timestamp(worker.last_heartbeat_at)}</dd></div><div><dt>Next check (UTC)</dt><dd class="date-value">{worker.next_run_at == null ? 'Not scheduled' : timestamp(worker.next_run_at)}</dd></div></dl>
  <p class="small muted">Worker state does not prove report freshness or Google access. Each report shows when it was retrieved.</p>
  {#if worker.state === 'stale'}<p class="notice">No recent worker heartbeat. Automatic imports may have stopped; contact the service operator.</p>{:else if worker.state === 'error'}<p class="notice">Automatic sync needs attention. Contact the service operator. Existing reports remain available.</p>{:else if worker.state === 'not_configured'}<p class="notice">{data.connection?.credential_state === 'configured' ? 'Credentials are saved; this source has no worker observation yet. Check again after the next cycle.' : 'No automatic worker is assigned to this source. Ask your workspace owner or the service operator to check the connection.'} Queued refresh requests wait for a worker.</p>{/if}
  {#if data.jobs.jobs.length}
    <!-- svelte-ignore a11y_no_noninteractive_tabindex (Keyboard users need to focus and scroll wide tables.) -->
    <div class="table-scroll" role="region" aria-label="Sync jobs" tabindex="0"><table><thead><tr><th>Month / breakdown</th><th>Status</th><th>Attempts</th><th>Last attempt (UTC)</th><th>Last success (UTC)</th><th>Detail</th></tr></thead><tbody>{#each data.jobs.jobs as job}<tr><td>{job.month}<small>{breakdown(job.breakdown)}</small></td><td>{state(job.state)}{#if job.state === 'retry'}<small>Eligible from {timestamp(job.due_at)}</small>{/if}</td><td>{job.attempts} / {job.max_attempts}</td><td>{timestamp(job.last_started_at)}</td><td>{timestamp(job.last_success_at)}</td><td>{reason(job.error_code)}</td></tr>{/each}</tbody></table></div>
  {:else}<p class="muted">No sync attempts recorded.</p>{/if}
  {#if data.jobs.next_offset !== null}<a href={`?${new URLSearchParams({ ...data.selection, jobs_offset: String(data.jobs.next_offset) })}#jobs`}>More jobs</a>{/if}
</section>

{#if data.workspace.role !== 'viewer'}<section id="controls" class="report-section"><h2>Source controls</h2>
  {#if data.connection}<p><a href={`/workspaces/${data.workspace.id}/products/${data.product.id}/google-play?${new URLSearchParams({ source: data.source.source_id })}`}>Manage Google Play credentials</a></p>{/if}
  {#if data.source.enabled}<form method="POST" action="?/sync" class="form-grid"><input type="hidden" name="_csrf" value={data.csrf} /><label>Month to refresh<input type="month" name="month" value={data.defaultMonth} required /></label><label>Breakdown<select name="breakdown" value={data.selection.breakdown}><option value="country">Country</option><option value="traffic_source">Traffic source</option></select></label><label class="checkbox"><input type="checkbox" name="force" />Retry failed jobs or refresh completed reports</label><button class="button">Request refresh</button></form><p class="small muted">Verify reported access or credential problems before retrying. Recently granted permissions may need time to become effective. Active attempts and retry delays are retained. A request does not fetch data immediately.</p>{/if}
  <form method="POST" action="?/setEnabled" class="form-actions"><input type="hidden" name="_csrf" value={data.csrf} /><input type="hidden" name="enabled" value={data.source.enabled ? 'false' : 'true'} /><button class="secondary">{data.source.enabled ? 'Disable source' : 'Enable source'}</button></form><p class="small muted">Disabling stops new report commits and retains history. Enabling permits future requests; it does not restore Google permissions or start a worker.</p>
</section>{/if}
