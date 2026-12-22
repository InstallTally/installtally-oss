<script>
  import { splitSources } from '#lib/store-sources.js';
  let { data } = $props();
  const sources = $derived(splitSources(/** @type {any[]} */ (data.index.sources)));
  const productPath = $derived(`/workspaces/${data.workspace.id}/products/${data.product.id}`);
</script>
<svelte:head><title>App Store reports · InstallTally</title></svelte:head>
<nav class="breadcrumbs" aria-label="Breadcrumb"><a href={productPath}>{data.product.name}</a><span aria-hidden="true">/</span><span>App Store reports</span></nav>
<div class="page-heading"><div><p class="eyebrow">App Store · {data.product.config.ios_app_id ?? 'No app ID registered'}</p><h1>App Store reports</h1><p>Choose a source to inspect its download events and reporting history.</p></div>{#if data.canManage}<a class="secondary" href={`${productPath}/app-store`}>Manage App Store connections</a>{/if}</div>
<p class="notice">Standard and detailed reports overlap. Daily, weekly and monthly reports also overlap. Read one source at a time; their totals must not be added together.</p>
{#snippet list(/** @type {any[]} */ items)}
  <ul class="source-list">{#each items as source (source.source_id)}<li><div><a href={`${productPath}/apple-reports/${source.source_id}`}>{source.source_id}</a><p class="small muted">{source.variant === 'detailed' ? 'Detailed · privacy thresholds and noise' : 'Standard aggregate'} · {source.granularity.toLowerCase()}</p></div><span class="tag">{source.enabled ? 'Enabled for imports' : 'Turned off'}</span></li>{/each}</ul>
{/snippet}
<section class="report-section"><h2>Report sources</h2>
  {#if data.index.sources.length}
    {@render list(sources.shown)}
    {#if sources.off.length}<details class="unused"><summary>{sources.off.length} {sources.off.length === 1 ? 'connection' : 'connections'} no longer used</summary><p class="small muted">The reports already imported are kept.</p>{@render list(sources.off)}</details>{/if}
  {:else}<div class="empty-state"><h3>No Apple sources yet</h3><p>A workspace owner can connect an authorized report. No source or missing data does not mean zero downloads.</p></div>{/if}
  {#if data.index.next_after}<a href={`?${new URLSearchParams({ after: data.index.next_after })}`}>More sources</a>{/if}
</section>
<p class="small muted">These are store download events, not confirmed installations or app first opens. Saved reports are kept when imports are turned off.</p>
<style>
  .source-list { padding: 0; list-style: none; margin-block: 24px; }
  .source-list li { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px 24px; padding-block: 22px; border-bottom: 1px solid var(--line); }
  .source-list li > div { min-width: 0; }
  .source-list a { font-size: 20px; overflow-wrap: anywhere; }
  .source-list p { margin: 8px 0 0; }
  .unused summary { cursor: pointer; padding-block: 14px; font-size: 13px; font-weight: 650; }
</style>
