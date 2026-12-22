<script>
  let { data } = $props();
  const productPath = $derived(`/workspaces/${data.workspace.id}/products/${data.product.id}`);
  const number = (/** @type {number|null|undefined} */ value) => value == null ? 'Not reported' : new Intl.NumberFormat('en').format(value);
  const timestamp = (/** @type {number|null|undefined} */ value) => value == null ? 'Not yet' : new Date(value * 1000).toISOString();
  const label = (/** @type {string} */ value) => (/** @type {Record<string,string>} */ ({
    first_time_download: 'First-time download', redownload: 'Redownload', manual_update: 'Manual update', auto_update: 'Automatic update', restore: 'Restore',
    not_configured: 'Not configured', running: 'Processing reports', waiting: 'Waiting for next check', stopping: 'Stopping', stopped: 'Stopped', stale: 'Heartbeat expired',
    error: 'Needs attention', pending: 'Waiting for discovery', disconnected: 'Disconnected', paused: 'Turned off', discovering: 'Reading available instances', ready: 'Discovery completed', interrupted: 'Interrupted',
    queued: 'Queued', retry: 'Waiting to retry', succeeded: 'Succeeded', failed: 'Failed', cancelled: 'Cancelled', lease_expired: 'Attempt lease expired'
  })[value] ?? value);
  const reason = (/** @type {string|null} */ code) => !code ? 'None' : (/** @type {Record<string,string>} */ ({
    permission: 'Apple denied report access. Ask your workspace owner to check permissions.', authentication: 'Apple authentication failed. Ask your workspace owner to check the key.',
    not_ready: 'Apple has not made this report available.', network: 'Network request failed.', timeout: 'Request timed out.', rate_limited: 'Apple limited requests; the worker will respect its retry delay.',
    integrity: 'Report integrity could not be verified.', invalid_report: 'Report format could not be verified.', source_disabled: 'Source disabled or its authorization changed.',
    source_changed: 'Source authority changed; a fresh discovery is required.', request_unavailable: 'The selected analytics request is unavailable.', report_unavailable: 'The selected report is unavailable.'
  })[code] ?? `Attempt could not finish (${code}).`);
</script>
<svelte:head><title>{data.source.source_id} · App Store reports · InstallTally</title></svelte:head>
<nav class="breadcrumbs" aria-label="Breadcrumb"><a href={productPath}>{data.product.name}</a><span aria-hidden="true">/</span><a href={`${productPath}/apple-reports`}>App Store reports</a><span aria-hidden="true">/</span><span>{data.source.source_id}</span></nav>
<div class="page-heading"><div><p class="eyebrow">App Store · {data.source.app_id}</p><h1>App Store download events</h1><p>{data.source.source_id} · {data.source.variant === 'detailed' ? 'Detailed' : 'Standard'} · {data.source.granularity.toLowerCase()}</p></div><span class="tag">{data.source.enabled ? 'Enabled for imports' : 'Turned off'}</span></div>
{#if data.workspace.role === 'viewer'}<p class="small muted access-note">Read-only access. A workspace owner manages source connections.</p>{/if}
{#if !data.source.enabled}<p class="notice">Imports from this connection are turned off. Saved reports are kept.</p>{/if}
<nav class="section-nav" aria-label="Apple report sections"><a href="#rows">Reported rows</a><a href="#available">Available periods</a><a href="#jobs">Sync status</a>{#if data.canManage}<a href={`${productPath}/app-store`}>Manage App Store connections</a>{/if}</nav>
<p class="notice">{data.source.variant === 'detailed' ? 'Privacy thresholds and noise apply. Negative counts are retained; missing rows and null counts are unknown.' : 'Standard aggregate report. Missing rows are unknown.'} Standard/detailed and daily/weekly/monthly sources overlap. Do not add their totals.</p>

<section id="rows" class="report-section">
  <div class="section-heading"><div><h2>One period at a time</h2><p class="small muted">First-time downloads, redownloads, updates and restores stay separate.</p></div><form method="GET" class="date-filter"><label>Period start<input type="date" name="period" value={data.period} required /></label><button class="secondary">View period</button></form></div>
  {#if data.report}
    <dl class="report-summary"><div><dt>Event period</dt><dd class="date-value">{data.report.snapshot.period_start}{#if data.report.snapshot.period_end !== data.report.snapshot.period_start}<small>through {data.report.snapshot.period_end}</small>{/if}</dd></div><div><dt>Reported rows</dt><dd>{number(data.report.snapshot.row_count)}</dd></div><div><dt>Retrieved (UTC)</dt><dd class="date-value">{timestamp(data.report.snapshot.retrieved_at)}</dd></div></dl>
    <p class="small muted">Apple processing date: {data.report.snapshot.processing_date}. Revision {data.report.snapshot.revision}. Completeness is not asserted; absent periods do not mean zero downloads.</p>
    {#if data.report.rows.length}
      <!-- svelte-ignore a11y_no_noninteractive_tabindex (Keyboard users need to focus and scroll wide tables.) -->
      <div class="table-scroll" role="region" aria-label="Apple download-event rows" tabindex="0"><table><caption class="sr-only">{data.report.snapshot.period_start}: separate Apple download-event types</caption><thead><tr><th>Event type</th><th>Territory</th>{#if data.source.variant === 'detailed'}<th>Campaign</th>{/if}<th>Source</th><th>More dimensions</th><th class="numeric">Reported count</th></tr></thead><tbody>{#each data.report.rows as row}<tr><td>{label(row.download_type)}</td><td>{row.territory ?? 'Not reported'}</td>{#if data.source.variant === 'detailed'}<td>{row.campaign ?? 'Not reported'}</td>{/if}<td>{row.source_type ?? 'Not reported'}{#if row.source_info}<small>{row.source_info}</small>{/if}</td><td><details class="row-details"><summary>View dimensions</summary><dl>{#each [['App version', row.app_version], ['Device', row.device], ['Platform version', row.platform_version], ['Page type', row.page_type], ['Pre-order', row.pre_order], ['Page title', row.page_title]] as [name, value]}<dt>{name}</dt><dd>{value ?? 'Not reported'}</dd>{/each}</dl></details></td><td class="numeric emphasis">{number(row.count)}</td></tr>{/each}</tbody></table></div>
    {:else}<p class="notice">No rows on this page. This does not mean zero downloads.</p>{/if}
    <nav class="form-actions" aria-label="Apple row pages">{#if data.page.offset && data.page.offset !== '0'}<a href={data.firstRows}>First rows</a>{/if}{#if data.nextRows}<a href={data.nextRows}>Next rows</a>{/if}</nav>
    <details class="form-details"><summary>Report provenance</summary><dl class="provenance"><dt>Instance</dt><dd>{data.report.snapshot.instance_id}</dd><dt>Imported (UTC)</dt><dd>{timestamp(data.report.snapshot.imported_at)}</dd><dt>Content SHA-256</dt><dd>{data.report.snapshot.content_sha256}</dd></dl></details>
    <p class="table-footnote">These are store download events, not confirmed installations or app first opens. No spend, revenue, CPI or ROAS is inferred. A reported zero is preserved as supplied by Apple; it does not remove privacy noise.</p>
  {:else}<div class="empty-state"><h3>{data.period ? 'Selected period not available' : 'No Apple reports yet'}</h3><p>No stored report is available for this selection. Missing data does not mean zero downloads. A successful empty instance may create no report period.</p></div>{/if}
</section>

<section id="available" class="report-section"><h2>Available periods</h2>
  {#if data.index.periods.length}<ul class="period-list">{#each data.index.periods as period}<li><a href={`?${new URLSearchParams({ period: period.period_start })}`}>{period.period_start}{#if period.period_end !== period.period_start} through {period.period_end}{/if}</a><span class="small muted">{period.row_count} rows · processed {period.processing_date} · revision {period.revision}</span></li>{/each}</ul>{:else}<p class="muted">No stored periods in this page of history.</p>{/if}
  {#if data.nextPeriods}<a href={data.nextPeriods}>Older periods</a>{/if}
</section>

<section id="jobs" class="report-section"><div class="section-heading"><div><h2>Sync status</h2><p class="small muted">Worker activity, discovery and imported report periods are different evidence.</p></div><a href={data.reloadStatus}>Reload status</a></div>
  <dl class="report-summary"><div><dt>Automatic worker</dt><dd class="date-value">{label(data.source.worker.state)}</dd></div><div><dt>Last heartbeat (UTC)</dt><dd class="date-value">{timestamp(data.source.worker.last_heartbeat_at)}</dd></div><div><dt>Next check (UTC)</dt><dd class="date-value">{data.source.worker.next_run_at == null ? 'Not scheduled' : timestamp(data.source.worker.next_run_at)}</dd></div></dl>
  {#if data.source.worker.state === 'stale'}<p class="notice">No recent worker heartbeat. Automatic imports may have stopped; ask the service operator to check.</p>{:else if data.source.worker.state === 'not_configured'}<p class="notice">No automatic worker observation is available. Saving a connection or queuing work does not prove imports are running.</p>{:else if data.source.worker.state === 'error'}<p class="notice">Automatic sync needs attention. Existing report periods remain available.</p>{/if}
  <h3>Report discovery</h3><dl class="discovery"><div><dt>Status</dt><dd>{label(data.source.discovery.state)}</dd></div><div><dt>Last successful listing (UTC)</dt><dd>{timestamp(data.source.discovery.last_success_at)}</dd></div><div><dt>Next discovery (UTC)</dt><dd>{data.source.discovery.next_discovery_at == null ? 'Not scheduled' : timestamp(data.source.discovery.next_discovery_at)}</dd></div><div><dt>Instances in last successful listing</dt><dd>{number(data.source.discovery.instance_count)}</dd></div></dl>
  {#if data.source.discovery.error_code}<p class="notice">{reason(data.source.discovery.error_code)}</p>{/if}
  <p class="small muted">Discovery lists available instances; it does not prove their reports were imported. Use each period’s retrieval time to assess freshness.</p>
  <h3>Instance attempts</h3>
  {#if data.jobs.queue_state === 'not_configured'}<p class="notice">The import queue is not configured. This is not a successful synchronization.</p>{:else if data.jobs.jobs.length}
    <!-- svelte-ignore a11y_no_noninteractive_tabindex (Keyboard users need to focus and scroll wide tables.) -->
    <div class="table-scroll" role="region" aria-label="Apple sync attempts" tabindex="0"><table><thead><tr><th>Instance / processing date</th><th>Status</th><th>Attempts</th><th>Last attempt (UTC)</th><th>Last success (UTC)</th><th>Result or error</th></tr></thead><tbody>{#each data.jobs.jobs as job}<tr><td>{job.instance_id}<small>{job.processing_date}</small></td><td>{label(job.state)}{#if job.state === 'retry'}<small>Eligible from {timestamp(job.due_at)}</small>{/if}</td><td>{job.attempts} / {job.max_attempts}</td><td>{timestamp(job.last_started_at)}</td><td>{timestamp(job.last_success_at)}</td><td>{#if job.result}{job.result.reported_period_count} represented periods; {job.result.replaced_period_count} replaced, {job.result.older_period_count} older.<small>Zero represented periods does not mean zero downloads.</small>{/if}{#if job.error_code}{reason(job.error_code)}{:else if !job.result}No completed import result.{/if}</td></tr>{/each}</tbody></table></div>
  {:else}<p class="muted">No sync attempts recorded.</p>{/if}
  {#if data.nextJobs}<a href={data.nextJobs}>Older attempts</a>{/if}
</section>
<style>
  .page-heading > div,.section-heading > div { min-width: 0; }
  .page-heading p,.breadcrumbs span,.provenance dd,.discovery dd,.report-summary dd { overflow-wrap: anywhere; }
  .period-list { list-style: none; padding: 0; }
  .period-list li { padding-block: 16px; border-bottom: 1px solid var(--line); display: flex; flex-wrap: wrap; gap: 12px 24px; justify-content: space-between; }
  .discovery { display: grid; grid-template-columns: repeat(2,minmax(0,1fr)); gap: 20px; margin-block: 20px; }
  .discovery dt,.provenance dt,.row-details dt { color: var(--muted); font-size: 12px; }
  .discovery dd,.provenance dd,.row-details dd { margin: 5px 0 12px; }
  .row-details { min-width: 150px; }
  .row-details dl { margin: 15px 0 0; }
  .row-details summary { cursor: pointer; }
  h3 { margin-block: 28px 14px; }
  @media(max-width:700px) { .discovery { grid-template-columns: minmax(0,1fr); } }
</style>
