<script>
  let { data, form } = $props();
  const base = $derived(`/workspaces/${data.workspace.id}/products/${data.product.id}`);
  const c = $derived(data.connection);
  const when = (/** @type {number|null} */ seconds) => seconds ? new Date(seconds * 1000).toISOString().slice(0, 16).replace('T', ' ') + ' UTC' : 'not yet';
  const status = $derived(!c.last_status ? 'The first import has not finished yet. Reload this page in a minute.'
    : c.last_status === 'ok' ? (c.campaigns ? `Last import ${when(c.last_sync_at)}: proceeds in ${c.currency} through ${c.through} for ${c.campaigns === 1 ? '1 campaign link' : `${c.campaigns} campaign links`}.` : `Last import ${when(c.last_sync_at)}: no proceeds for your campaign links yet. They appear after someone who installed from one of your links buys in the app, if your app passes the campaign to RevenueCat.`)
    : c.last_status === 'auth' ? `Last import ${when(c.last_sync_at)} failed: RevenueCat no longer accepts this key. Save a new key below.`
    : c.last_status === 'not_found' ? `Last import ${when(c.last_sync_at)} failed: RevenueCat does not find this project for this key. Save the project ID and key again below.`
    : c.last_status === 'rate_limited' ? `Last import ${when(c.last_sync_at)} was limited by RevenueCat. It is tried again within six hours.`
    : `Last import ${when(c.last_sync_at)} failed. It is tried again within six hours.`);
</script>
<svelte:head><title>Connect RevenueCat · InstallTally</title></svelte:head>
<nav class="breadcrumbs" aria-label="Breadcrumb"><a href={base}>{data.product.name}</a><span aria-hidden="true">/</span><span>RevenueCat connection</span></nav>
<div class="page-heading"><div><h1>{c.connected ? 'RevenueCat connection' : 'Connect RevenueCat'}</h1><p>Import proceeds for matching campaign links separately for each store.</p></div></div>
{#if data.notice}<p class="notice" role="status">{data.notice}</p>{/if}
{#if form?.message}<p class="notice error" role="alert">{form.message}</p>{/if}
{#if c.connected}
  <section class="report-section connection">
    <h2>Connected</h2>
    <p>Project {c.project_id}. {data.product.config.android_package ? status : ''}</p>
    {#if c.ios}
      <p>App Store import enabled. {#if !c.ios.last_status}Waiting for the first import.{:else if c.ios.last_status !== 'ok'}Last import failed. Check project access and chart permissions.{:else if !c.ios.campaigns}No campaign proceeds matched yet.{:else}{c.ios.campaigns} matching links through {c.ios.through} in {c.ios.currency}.{/if}</p>
    {/if}
    <p class="small muted">InstallTally reads daily proceeds in UTC every six hours, including up to 400 days of history. Each store uses its ad spend currency where available. Imported amounts are after store fees, taxes and refunds.</p>
  </section>
{/if}
<section class="report-section connection"><h2>How your app tells RevenueCat the campaign</h2>
  {#if data.product.config.ios_app_id}
    <p>On iOS, only existing RevenueCat <code>$campaign</code> values matching an InstallTally token count. Apple postbacks cannot identify subscribers. Apple campaign proceeds and manual revenue take precedence over RevenueCat. Missing matches remain unknown.</p>
  {/if}
  {#if data.product.config.android_package}
  <p>RevenueCat can split proceeds by campaign only if your app tells it the campaign. This is a small change in your app’s code, so you may need your developer. When the app opens for the first time, it reads the Google Play install referrer and passes its <code>utm_campaign</code> value to RevenueCat as the <code>$campaign</code> attribute. For InstallTally links, that value starts with <code>fp_</code>. <a href="https://installtally.com/docs/revenuecat/">Steps for your developer</a></p>
  <p>To check, open a recent Android customer in RevenueCat and look for <code>$campaign</code> among their attributes. You can connect now. Until your app does this, imports find no proceeds for your links.</p>
  {/if}
</section>
<section class="report-section connection"><h2>Create a read-only key</h2>
  <ol><li>In RevenueCat, open Project settings → API keys and choose + New secret API key.</li><li>Choose API version V2. Set Charts &amp; Metrics to read only and every other permission to no access.</li><li>Generate the key and copy it. It starts with <code>sk_</code>.</li><li>Copy the project ID from Project settings → General.</li></ol>
  <p>This key can read every chart in the project. InstallTally reads proceeds by campaign for {data.product.config.android_package ? 'Google Play' : 'the App Store'}{data.product.config.android_package && data.product.config.ios_app_id ? ' and optionally the App Store' : ''}. Only proceeds matching this app’s links are stored.</p>
  <p class="small muted">InstallTally encrypts the key and never shows it again. Keep it out of AI chats.</p>
</section>
<section class="report-section connection"><h2>{c.connected ? 'Replace the key' : 'Save connection'}</h2>
  <p class="small muted">Saving checks the key with RevenueCat.</p>
  <form method="POST" action="?/save" class="form-grid">
    <input type="hidden" name="_csrf" value={data.csrf} /><input type="hidden" name="expected_revision" value={c.revision} />
    <label>Project ID<input name="project_id" autocomplete="off" spellcheck="false" pattern={'proj_?[0-9A-Za-z]{4,40}'} value={c.project_id ?? ''} required /><small>It starts with proj, for example proj1a2b3c4d.</small></label>
    <label>Secret API key<input name="api_key" type="password" autocomplete="off" spellcheck="false" minlength="23" maxlength="203" required /><small>A V2 secret key with Charts &amp; Metrics set to read only.</small></label>
    {#if data.product.config.ios_app_id}
      <label class="checkbox"><input type="checkbox" name="include_ios" checked={Boolean(c.ios)} required={!data.product.config.android_package} />Allow App Store proceeds for this app. Clearing this stops new iOS imports when you save. Existing reports stay available.</label>
    {/if}
    <label class="checkbox"><input type="checkbox" name="acknowledge_read_access" required />I am authorized to connect this RevenueCat project and allow InstallTally to read its charts.</label>
    <button class="button">{c.connected ? 'Replace the key' : 'Save connection'}</button>
  </form>
</section>
{#if c.connected}<section class="report-section connection"><h2>Disconnect</h2><p>Stop imports and remove the encrypted key from InstallTally. Imported proceeds stay in your reports. This does not delete the key in RevenueCat; do that under Project settings → API keys.</p><form method="POST" action="?/disconnect"><input type="hidden" name="_csrf" value={data.csrf} /><input type="hidden" name="expected_revision" value={c.revision} /><button class="secondary">Disconnect RevenueCat</button></form></section>{/if}
