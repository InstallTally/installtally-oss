<script>
  import { shortDay } from '#lib/connections.js';
  import { dailySpend, explain, fromFile, hasCount, linkPlace, money, platformCells } from '#lib/campaign-links.js';
  let { data, form } = $props();
  const base = $derived(`/workspaces/${data.workspace.id}/products/${data.product.id}`);
  const title = $derived(data.label || data.link.name);
  const canEdit = $derived(data.workspace.role !== 'viewer');
  const days = $derived(dailySpend(data.spendRows, [data.link], { [data.link.id]: title }));
  const all = $derived(/** @type {Array<['android'|'ios', 'google_play'|'app_store', string]>} */ ([['android', 'google_play', 'Android, Google Play'], ['ios', 'app_store', 'iOS, App Store']])
    .filter(([platform]) => platform === 'android' ? data.product.config.android_package : data.product.config.ios_app_id)
    .map(([platform, provider, heading]) => {
      const economics = data.result?.economics?.[platform] ?? null, store = data.result?.[provider] ?? null;
      const counted = economics && (economics.cpi_status !== 'no_platform_spend' || hasCount(economics, store) || store?.store_views?.page_views != null);
      return { platform, heading, file: fromFile(economics), known: economics?.installs != null, cells: counted ? platformCells(economics, store) : null, lines: explain(economics, store, provider, data.today) };
    }));
  /** An Android campaign need not explain missing iOS installs, and the other way round. */
  const stores = $derived(all.some(store => store.cells) ? all.filter(store => store.cells) : all);
</script>
<svelte:head><title>{title} · InstallTally</title></svelte:head>
<nav class="breadcrumbs" aria-label="Breadcrumb"><a href="/">Workspaces</a><span aria-hidden="true">/</span><a href={`/workspaces/${data.workspace.id}`}>{data.workspace.name}</a><span aria-hidden="true">/</span><a href={`${base}#links`}>{data.product.name}</a><span aria-hidden="true">/</span><span>{title}</span></nav>
<div class="page-heading"><div><h1 class="link-title">{title}</h1><p>{linkPlace(data.link)}, created {shortDay(data.link.created_at.slice(0, 10), data.today)}</p></div>{#if data.link.archived || data.link.test_mode}<span class="tag">{data.link.archived ? 'Archived' : 'Test link'}</span>{/if}</div>
{#if canEdit}<details class="rename" open={Boolean(form?.message)}><summary>Rename</summary>
  <form method="POST" action="?/rename"><input type="hidden" name="_csrf" value={data.csrf} /><label>Name shown in this panel<input name="label" maxlength="80" value={data.label} placeholder={data.link.name} /></label><button class="secondary">Save name</button></form>
  <p class="small muted">The link and its reports do not change. Leave it empty to go back to {data.link.name}.</p>
</details>{/if}
{#if data.notice}<p class="notice" role="status">{data.notice}</p>{/if}
{#if form?.message}<p class="notice error" role="alert">{form.message}</p>{/if}

<section class="report-section">
  {#if data.link.archived}<p class="muted">This link is archived and no longer opens the store. Its results stay here.</p>
  {:else}<label for="shared-url">Address for your ad<input id="shared-url" class="url-field" readonly value={data.link.url} /></label><p class="small muted hint">Use a separate link for each campaign.</p>{/if}
</section>

<section class="report-section">
  <h2>Results</h2>
  {#if data.link.test_mode}<p class="muted">Test links are left out of reports.</p>
  {:else}
    {#each stores as store (store.platform)}
      <div class="platform">
        <h3>{store.heading}</h3>
        {#if store.cells}<dl class="figures">{#each [['Ad spend', store.cells.spend], ['Installs', store.cells.installs], ['CPI', store.cells.cpi], ['ROAS', store.cells.roas]] as [term, text]}<div><dt>{term}</dt><dd class:unknown={!text || !/\d/.test(text)}>{text ?? 'Unknown'}</dd></div>{/each}</dl>{/if}
        <dl class="reasons">{#each store.lines as line}<div><dt>{line.term}</dt><dd>{line.text}</dd></div>{/each}</dl>
        {#if canEdit && store.platform === 'ios' && (store.file || !store.known)}<p class="add"><a href={`${base}/app-store-campaigns`}>{store.file ? 'Add a newer file' : 'Add downloads from App Store Connect'}</a></p>{/if}
      </div>
    {/each}
    {#each data.result?.economics?.unassigned_spend ?? [] as unassigned}<p class="small muted">{money(unassigned.spend, unassigned.currency)} of spend names no platform, so it is not part of any CPI.</p>{/each}
  {/if}
</section>

{#if days.length}<section class="report-section"><h2>Ad spend by day</h2>
  <!-- svelte-ignore a11y_no_noninteractive_tabindex (Keyboard users need to focus and scroll wide tables.) -->
  <div class="table-scroll" role="region" aria-label="Ad spend by day" tabindex="0"><table><thead><tr><th>Date</th><th>Platform</th><th class="numeric">Spend</th><th class="numeric">Ad clicks</th><th>Source</th></tr></thead><tbody>{#each days as row}<tr><td class="nowrap">{row.day}</td><td>{row.platform}</td><td class="numeric">{money(row.spend, row.currency)}</td><td class="numeric">{row.clicks ?? 'Not reported'}</td><td>{row.source}</td></tr>{/each}</tbody></table></div>
</section>{/if}

<section class="report-section more">
  <details><summary>Link details</summary><dl class="reasons"><div><dt>Name for imports</dt><dd>{data.link.name}</dd></div><div><dt>Store tag</dt><dd>{data.link.campaign_token}</dd></div><div><dt>Ad identifier</dt><dd>{data.link.ad}</dd></div></dl></details>
  {#if canEdit && !data.link.archived}<details><summary>Archive this link</summary><form method="POST" action="?/archive" class="stack"><input type="hidden" name="_csrf" value={data.csrf} /><p>The link stops working and you cannot undo this. Its results stay.</p><button class="secondary">Archive link</button></form></details>{/if}
</section>

<style>
  .link-title { overflow-wrap: anywhere; font-size: clamp(26px, 4vw, 42px); }
  .rename { margin: -14px 0 34px; max-width: 640px; font-size: 13px; }
  .rename summary { cursor: pointer; font-weight: 650; }
  .rename form { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 12px; margin: 14px 0 10px; }
  .rename label { flex: 1 1 280px; }
  .hint { margin-top: 10px; max-width: 70ch; }
  #shared-url { max-width: 640px; font-size: 13px; }
  h2 { margin-bottom: 18px; }
  .platform { padding: 20px 0; border-top: 1px solid var(--line); }
  .figures { display: flex; flex-wrap: wrap; gap: 14px 48px; margin: 14px 0 18px; }
  .figures dt { font-size: 12px; color: var(--muted); }
  .figures dd { margin: 2px 0 0; font-size: 20px; font-weight: 650; font-variant-numeric: tabular-nums; }
  .figures dd.unknown { color: var(--muted); font-weight: 450; }
  .reasons { display: grid; gap: 10px; margin: 12px 0 0; font-size: 13px; line-height: 1.5; }
  .reasons div { display: grid; grid-template-columns: 190px minmax(0, 68ch); gap: 4px 20px; }
  .reasons dt { font-weight: 650; }
  .reasons dd { margin: 0; color: var(--muted); overflow-wrap: anywhere; }
  .add { margin: 14px 0 0; font-size: 13px; }
  .more { border-top: 1px solid var(--line); }
  .more details { border-bottom: 1px solid var(--line); }
  .more summary { cursor: pointer; padding: 14px 0; font-size: 13px; font-weight: 650; }
  .more details[open] { padding-bottom: 20px; }
  .more p { font-size: 13px; }
  @media (max-width: 700px) { .reasons div { grid-template-columns: 1fr; } .figures { gap: 14px 32px; } }
</style>
