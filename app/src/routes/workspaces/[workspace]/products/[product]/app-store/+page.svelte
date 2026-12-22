<script>
  let { data, form } = $props();
  const base = $derived(`/workspaces/${data.workspace.id}/products/${data.product.id}`);
  const selected = $derived(form?.requestId ?? '');
  const requests = $derived(form?.requests ?? (selected ? [{ request_id: selected, access_type: 'Selected', stopped: false }] : []));
  const reports = $derived(form?.reports ?? []);
  const state = (/** @type {any} */ connection) => connection.credential_state === 'disconnected' ? 'Disconnected' : connection.source.enabled ? 'Enabled for imports' : 'Turned off';
</script>
<svelte:head><title>App Store connections · InstallTally</title><script src="/apple-connections.js" defer></script></svelte:head>
<nav class="breadcrumbs" aria-label="Breadcrumb"><a href={base}>{data.product.name}</a><span aria-hidden="true">/</span><span>App Store connections</span></nav>
<div class="page-heading"><div><p class="eyebrow">App Store ID {data.product.config.ios_app_id}</p><h1>{data.connection ? 'Manage App Store' : 'Connect App Store'}</h1><p>Read your app’s download reports. No SDK or app release required.</p></div></div>
{#if data.notice}<p class="notice" role="status">{data.notice}</p>{/if}
{#if form?.message}<p class="notice error" role="alert">{form.message}</p>{/if}
{#if data.connection}
  <section class="report-section"><div class="section-heading"><div><h2>{state(data.connection)}</h2><p class="small muted">{data.sourceId} · {data.connection.source.variant} · {data.connection.source.granularity}</p></div><a href={`${base}/app-store`}>All connections</a></div>
    <p>Saving a key does not prove Apple permission, a successful import or fresh data.</p>
    {#if data.connection.credential_state === 'disconnected'}<p>Existing reports remain available. Reconnect a key and turn on imports to use this source again.</p>{/if}
    <p class="small muted">Key version {data.connection.credential_revision}. The source keeps its original app and report selection.</p>
    {#if data.connection.credential_state === 'configured'}
      <form method="POST" action={`?/setEnabled&source=${data.sourceId}`} class="form-actions"><input type="hidden" name="_csrf" value={data.csrf} /><input type="hidden" name="source_id" value={data.sourceId} /><input type="hidden" name="expected_revision" value={data.connection.credential_revision} /><input type="hidden" name="expected_binding_revision" value={data.connection.source.binding_revision} /><input type="hidden" name="enabled" value={data.connection.source.enabled ? 'false' : 'true'} /><button class="secondary">{data.connection.source.enabled ? 'Turn off imports' : 'Turn on imports'}</button></form>
    {/if}
  </section>
{:else}
  <section class="report-section"><h2>Saved connections</h2>
    {#if data.connections.connections.length}<ul class="apple-connections">{#each data.connections.connections as connection}<li><a href={`?source=${connection.source.source_id}`}>{connection.source.source_id}</a><span>{state(connection)} · {connection.source.variant} · {connection.source.granularity}</span></li>{/each}</ul>{:else}<p class="muted">No saved Apple connections. Start with read-only access below.</p>{/if}
    {#if data.connections.next_cursor}<a href={`?after=${data.connections.next_cursor}`}>More connections</a>{/if}
  </section>
{/if}
<details class="form-details report-section"><summary>Prepare Apple report access</summary><ol><li>In App Store Connect, have an administrator enable Analytics Reports for this app.</li><li>Use an approved team API key with Sales and Reports access. Keep its issuer ID, key ID and downloaded <code>.p8</code> file together.</li><li>Select an existing request and an App Store Downloads report below. InstallTally reads reports; it does not create requests or change Apple settings.</li></ol><p>The team key may allow access beyond this app. InstallTally requests the registered app shown above. Keep keys out of AI chats and MCP calls.</p><p class="small muted">The key is encrypted when you save the connection. Discovery uses it only for that read. Revoke an unneeded key separately in App Store Connect.</p></details>
<section class="report-section apple-setup"><h2>{data.connection ? 'Replace the key' : 'Set up a connection'}</h2>
  {#if data.connection && !data.connection.source.enabled}<p class="notice">This connection stays turned off when you replace or reconnect its key. Turn on imports when you are ready.</p>{/if}
  <p data-discovery-message class="notice" role="status" aria-live="polite" hidden></p>
  <noscript><p class="notice">After each discovery step, enter the key identifiers and choose the file again. Your browser does not retain file inputs across page loads.</p></noscript>
  <form method="POST" action={data.connection ? `?/save&source=${data.sourceId}` : '?/save'} enctype="multipart/form-data" class="stack apple-setup-form" data-apple-form data-discovery-url={`${base}/app-store/discovery`}>
    <input type="hidden" name="_csrf" value={data.csrf} /><input type="hidden" name="expected_revision" value={data.connection?.credential_revision ?? 0} />
    <label>Source name<input name="source_id" value={data.sourceId ?? form?.sourceId ?? 'app-store'} pattern={'[a-z0-9]([a-z0-9_]|-){0,62}'} maxlength="63" required readonly={Boolean(data.connection)} /><small>Use a separate name for each report variant or time granularity.</small></label>
    <fieldset><legend>1 · Team API key</legend><div class="form-grid"><label>Issuer ID<input name="issuer_id" maxlength="36" required autocomplete="off" spellcheck="false" /></label><label>Key ID<input name="key_id" maxlength="10" required autocomplete="off" spellcheck="false" /></label></div><label>Private key (.p8)<input type="file" name="private_key" accept=".p8,application/octet-stream" required /><small>One file, up to 24 KiB. The saved key is never displayed.</small></label><label class="checkbox"><input type="checkbox" name="acknowledge_team_key_access" required />I am authorized to use this team key and understand that its Apple permissions may cover other apps.</label></fieldset>
    {#if !data.connection}
      <button class="secondary" formaction="?/discoverRequests" formnovalidate data-discover="requests">Find report requests</button>
      <fieldset data-request-step hidden={!requests.length} disabled={!requests.length}><legend>2 · Analytics request</legend><label>Report request<select name="request_id" required>{#each requests as request}<option value={request.request_id} selected={request.request_id === selected} disabled={request.stopped}>{request.request_id} · {request.stopped ? 'Stopped' : request.access_type}</option>{/each}</select><small>Stopped requests cannot be read. Ask your App Store Connect administrator to resume reporting.</small></label><button class="secondary" formaction="?/discoverReports" formnovalidate data-discover="reports">Find download reports</button></fieldset>
      {#if form?.stage === 'requests' && !requests.length}<p class="notice">No analytics requests were returned. Ask your App Store Connect administrator to enable report generation.</p>{/if}
      <fieldset data-report-step hidden={!reports.length} disabled={!reports.length}><legend>3 · Download report</legend><label>Report<select name="report_selection" required>{#each reports as report}<option value={`${report.report_id}|${report.variant}`}>{report.variant === 'detailed' ? 'Detailed · campaign dimensions' : 'Standard · aggregate totals'} ({report.report_id})</option>{/each}</select></label><label>Time granularity<select name="granularity"><option value="DAILY">Daily</option><option value="WEEKLY">Weekly · detailed only</option><option value="MONTHLY">Monthly · detailed only</option></select></label><p class="small muted">Detailed reports apply privacy thresholds and noise. Missing rows are not zero. Standard and detailed reports overlap; do not add their totals together.</p></fieldset>
      {#if form?.stage === 'reports' && !reports.length}<p class="notice">No supported download reports were returned. Apple may still be preparing them; try again after reporting is available.</p>{/if}
    {/if}
    <button class="button" data-save disabled={!data.connection && !reports.length}>{data.connection ? 'Replace key' : 'Save connection'}</button>
  </form>
  <p class="small muted setup-footnote">The worker checks enabled sources on its next cycle. Download events, acquisitions and first opens are different metrics. Saving does not certify a complete date range or any installation count.</p>
</section>
{#if data.connection?.credential_state === 'configured'}<section class="report-section"><h2>Disconnect this source</h2><p>Stop imports and remove the active encrypted key from InstallTally. Existing reports remain available. This does not revoke the Apple key or erase retained backups.</p><form method="POST" action={`?/disconnect&source=${data.sourceId}`} class="form-actions"><input type="hidden" name="_csrf" value={data.csrf} /><input type="hidden" name="source_id" value={data.sourceId} /><input type="hidden" name="expected_revision" value={data.connection.credential_revision} /><button class="secondary">Disconnect source</button></form></section>{/if}
<style>
  [hidden] { display: none !important; }
  .apple-setup { max-width: 760px; }
  .apple-setup h2 { margin-bottom: 24px; }
  .apple-connections { padding: 0; list-style: none; margin-block: 18px; }
  .apple-connections li { padding-block: 15px; border-bottom: 1px solid var(--line); display: flex; flex-wrap: wrap; gap: 12px 30px; justify-content: space-between; }
  .apple-connections span,.setup-footnote { color: var(--muted); font-size: 12px; }
  .section-heading > div { min-width: 0; }
  .section-heading p,.apple-connections a { overflow-wrap: anywhere; }
  .setup-footnote { margin-top: 22px; }
  button:disabled { opacity: .55; cursor: not-allowed; }
</style>
