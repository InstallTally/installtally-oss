<script>
  import { postbackRows } from '#lib/ios-postbacks.js';
  import AppleProviderHelp from "#lib/components/AppleProviderHelp.svelte";
  import SetupStatus from '#lib/components/SetupStatus.svelte';
  import Connections from '#lib/components/Connections.svelte';
  import { withAnalytics } from '#lib/connections.js';
  import DayBars from '#lib/components/DayBars.svelte';
  import SpendReturn from '#lib/components/SpendReturn.svelte';
  import { missingSales } from '#lib/play-sales.js';
  import CampaignTable from '#lib/components/CampaignTable.svelte';
  import { campaignTable, dailySpend } from '#lib/campaign-links.js';
  let { data, form } = $props();
  const number = (/** @type {number|null|undefined} */ value) => value == null ? 'Not reported' : new Intl.NumberFormat('en').format(value);
  const money = (/** @type {number|null|undefined} */ value) => value == null ? 'Not reported' : new Intl.NumberFormat('en', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(value);
  const base = $derived(`/workspaces/${data.workspace.id}/products/${data.product.id}`);
  const filtered = $derived(Boolean(data.dates.since || data.dates.until));
  const campaigns = $derived(campaignTable({ links: data.links, results: data.report.link_results ?? [], spendRows: data.report.spend_rows, labels: data.labels, today: data.report.generated_at.slice(0, 10), filtered, offerAnalytics: data.canConnectAnalytics && !data.analytics }));
  const spendDays = $derived(dailySpend(data.report.spend_rows, data.links, data.labels));
  const postbacks = $derived(postbackRows(data.report));
  /** Product totals per store. Google Play and App Store measure different things and are never added. */
  const play = $derived(data.report.store_results?.google_play ?? null);
  const appStore = $derived(data.report.store_results?.app_store ?? null);
  /** Ad spend against everything a store reports; null without spend for that platform. */
  const overall = $derived(data.report.overall_economics);
  const spendFor = (/** @type {'android'|'ios'} */ platform) => overall && overall[platform].status !== 'no_platform_spend' ? overall[platform] : null;
  /** Days only a detailed report covers: it leaves small groups out of every count. */
  const detailedDays = $derived((appStore?.days ?? []).some((/** @type {any} */ day) => day.report === 'detailed'));
  const GREEN = '#2a7a3f', OCHRE = '#c0892c'; // validated pair: contrast and colour-blind separation pass on white
  const plural = (/** @type {number} */ n, /** @type {string} */ one, /** @type {string} */ many) => `${number(n)} ${n === 1 ? one : many}`;
  const span = (/** @type {Array<{day:string}>} */ days) => days.length ? `${days[0].day} to ${days.at(-1)?.day}` : 'no days';
  const excludedNote = $derived.by(() => {
    if (!appStore) return '';
    const names = /** @type {Array<[string, string, string]>} */ ([['auto_update', 'automatic update', 'automatic updates'], ['manual_update', 'manual update', 'manual updates'], ['restore', 'device restore', 'device restores']]);
    const parts = names.filter(([key]) => appStore.excluded[key] > 0).map(([key, one, many]) => plural(appStore.excluded[key], one, many));
    if (!parts.length) return '';
    return `Not counted above: ${parts.length > 1 ? `${parts.slice(0, -1).join(', ')} and ${parts.at(-1)}` : parts[0]}. They come from apps already installed.`;
  });
</script>
<svelte:head><title>{data.product.name} report · InstallTally</title></svelte:head>
<nav class="breadcrumbs" aria-label="Breadcrumb"><a href="/">Workspaces</a><span aria-hidden="true">/</span><a href={`/workspaces/${data.workspace.id}`}>{data.workspace.name}</a><span aria-hidden="true">/</span><span>{data.product.name}</span></nav>
<div class="page-heading"><div><p class="eyebrow">Acquisition evidence</p><h1>{data.product.name}</h1><p>Store reports, campaign links and the limits of what they tell you.</p></div><span class="tag">{data.product.config.measurement_mode === 'aggregate' ? 'Aggregate measurement' : 'Optional referral mode'}</span></div>
<nav class="section-nav" aria-label="Product sections"><a href="#connections">Data sources</a><a href="#links">Campaign links</a><a href="#report">Store results</a><a href="#store-reports">Google Play reports</a>{#if data.workspace.role !== 'viewer'}<a href="#import">Import data</a>{/if}<a href="#coverage">Coverage</a></nav>
{#if data.notice}<p class="notice" role="status">{data.notice}</p>{/if}
{#if form?.message}<p class="notice error" role="alert">{form.message}</p>{/if}
{#if data.workspace.role === 'viewer'}<p class="small muted access-note">Read-only access. A workspace owner can change your role.</p>{/if}
<section id="connections" class="app-connections" aria-labelledby="connections-title">
  <h2 id="connections-title">Data sources</h2>
  {#if data.connections}<Connections connections={withAnalytics(data.connections, data.canConnectAnalytics)} base={`/workspaces/${data.workspace.id}/products/${data.product.id}`} canConnect={data.workspace.role === 'owner'} app={data.product.name} />{/if}
  <details id="setup-details" class="setup-details" open={data.setupOpen}><summary>Setup and import details</summary>
    {#if data.canConnectPlay || data.canConnectApple}<p><a href={`/workspaces/${data.workspace.id}/products/${data.product.id}/setup`}>Choose or resume store setup</a></p>{/if}
    <SetupStatus items={data.setup} refresh={`/workspaces/${data.workspace.id}/products/${data.product.id}`} />
  </details>
</section>
<div class="report-dates"><form method="GET" class="date-filter"><label>From<input type="date" name="since" value={data.dates.since ?? ''} /></label><label>Through<input type="date" name="until" value={data.dates.until ?? ''} /></label><button class="secondary">Apply</button><a href={`/workspaces/${data.workspace.id}/products/${data.product.id}`}>All dates</a></form></div>
<section id="links" class="report-section">
  {#if data.product.config.ios_app_id && !data.product.config.apple_provider_token}<div class="notice"><h3>Complete iOS campaign setup</h3><p>Your app is registered. Add its public Apple provider token whenever you’re ready to use iOS campaign links. Imports still work without it.</p>{#if data.workspace.role !== 'viewer'}<form method="POST" action="?/setAppleProviderToken" class="stack"><input type="hidden" name="_csrf" value={data.csrf} /><label>Apple provider token<input name="apple_provider_token" inputmode="numeric" pattern={'[0-9]{1,30}'} required placeholder="123456" /></label><button class="secondary">Save Apple provider token</button></form>{/if}<AppleProviderHelp /></div>{/if}
  <div class="section-heading"><div><h2>Campaign links</h2><p class="small muted">CPI is ad spend per install. ROAS is campaign revenue as a share of ad spend.</p></div>{#if data.workspace.role === 'owner' && data.metaAds}<a class="secondary" href={`${base}/meta-ads`}>Meta Ads spend</a>{/if}</div>
  <CampaignTable table={campaigns} {base} {filtered} canEdit={data.workspace.role !== 'viewer'}>
  {#if spendDays.length}<details><summary>Ad spend by day</summary>
    <!-- svelte-ignore a11y_no_noninteractive_tabindex (Keyboard users need to focus and scroll wide tables.) -->
    <div class="table-scroll" role="region" aria-label="Ad spend by day" tabindex="0"><table><thead><tr><th>Date</th><th>Campaign</th><th>Platform</th><th class="numeric">Spend</th><th class="numeric">Ad clicks</th><th>Source</th></tr></thead><tbody>{#each spendDays as row}<tr><td class="nowrap">{row.day}</td><td>{row.campaign}</td><td>{row.platform}</td><td class="numeric">{money(row.spend)} {row.currency}</td><td class="numeric">{number(row.clicks)}</td><td>{row.source}</td></tr>{/each}</tbody></table></div>
  </details>{/if}
  {#if data.workspace.role !== 'viewer'}<details><summary>Create a campaign link</summary><form method="POST" action="?/createLink" class="form-grid"><input type="hidden" name="_csrf" value={data.csrf} /><label>Link name<input name="name" required placeholder="Launch campaign" /></label><label>Channel<input name="channel" required placeholder="google" /></label><label>Country<input name="country" required placeholder="PL" /></label><label>Ad identifier<input name="ad" required placeholder="launch-01" /></label><label class="checkbox"><input type="checkbox" name="test_mode" />Test link (excluded from live first-party reports)</label><button class="button">Create link</button></form><p class="small muted">Creating a link does not change any active ads.</p></details>{/if}
  </CampaignTable>
</section>
{#if postbacks.length}
  <section class="report-section">
    <h2>iOS ad attribution</h2>
    <p class="small muted">Apple sends these reports after a delay. Dates show when they arrived. One download can appear in several windows. Keep these counts separate from store downloads.</p>
    <p class="small muted">Source IDs may be partial. Apple does not sign conversion values. Groups and values with fewer than five reports are hidden.</p>
    <!-- svelte-ignore a11y_no_noninteractive_tabindex (Keyboard users need to scroll the table.) -->
    <div class="table-scroll" role="region" aria-label="iOS ad attribution" tabindex="0">
      <table>
        <thead><tr><th>Received</th><th>Framework</th><th>Network</th><th>Source ID</th><th>Type</th><th>Window</th><th>Reports</th><th>Unsigned values</th></tr></thead>
        <tbody>
          {#each postbacks as row}
            <tr><td class="nowrap">{row.received_day}</td><td>{row.framework}</td><td>{row.network}</td><td>{row.source_identifier}</td><td>{row.conversion_type}</td><td>{row.window}</td><td>{row.postbacks}</td><td>{row.values}</td></tr>
          {/each}
        </tbody>
      </table>
    </div>
  </section>
{/if}
<section id="report" class="report-section">
  <div class="section-heading"><div><h2>Store results</h2><p class="small muted">Installs as each store reports them. Google Play counts store-listing acquisitions and the App Store counts downloads, so the two stay separate.</p></div></div>
  {#if !play && !appStore}
    <div class="empty-state"><h3>No store reports yet</h3><p>Give InstallTally access to your Google Play or App Store reports. The first report usually arrives a few days later.</p>{#if data.canConnectPlay || data.canConnectApple}<a class="secondary" href={`/workspaces/${data.workspace.id}/products/${data.product.id}/setup`}>Choose or resume store setup</a>{/if}</div>
  {:else}
  <div class="store-blocks">
    {#if play}
    <article class="store-block" aria-labelledby="play-results">
      <header><h3 id="play-results">Google Play</h3><p class="small muted">New installs from your store listing, reported through {play.report_through}{play.sales ? `. Sales ${play.sales.first_day} to ${play.sales.report_through}` : ''}</p></header>
      <dl class="report-summary store-summary"><div><dt>Acquisitions</dt><dd>{number(play.totals.acquisitions)}</dd></div><div><dt>Store-listing visitors</dt><dd>{number(play.totals.visitors)}</dd></div>{#if play.sales}<div><dt>Sales after refunds, without tax, before Google’s fee</dt><dd>{new Intl.NumberFormat('en', { maximumFractionDigits: 0 }).format(play.sales.sales_usd)} USD</dd></div>{:else}<div><dt>Days with data</dt><dd>{number(play.days.length)}</dd></div>{/if}</dl>
      {#if play.days.length}<DayBars days={play.days} series={[{ key: 'acquisitions', label: 'Acquisitions', color: GREEN }]} unit="Acquisitions" label={`Store-listing acquisitions per day, ${span(play.days)}. ${number(play.totals.acquisitions)} in total. Exact numbers are in the Day by day table.`} />{:else}<p class="muted">No Google Play days in this date range.</p>{/if}
      {#if play.incomplete_days}<p class="table-footnote">{play.incomplete_days === 1 ? '1 day is' : `${number(play.incomplete_days)} days are`} missing numbers for some countries. Google left them blank, so the number of acquisitions may be slightly low.</p>{/if}
      {#if play.sales}<p class="small muted sales-note">The sales total is not your payout: Google’s fee is not taken off. It covers everyone who bought on these days, including people who installed long ago, so it cannot show whether your ads paid off.{missingSales(play.sales) ? ` ${missingSales(play.sales)}` : ''}</p>{/if}
      {#if spendFor('android')}<SpendReturn item={spendFor('android')} platform="android" />{/if}
      {#if play.top_sources.length}
        <h4>Where acquisitions came from</h4>
        <!-- svelte-ignore a11y_no_noninteractive_tabindex (Keyboard users need to focus and scroll wide tables.) -->
        <div class="table-scroll" role="region" aria-label="Google Play traffic sources" tabindex="0"><table><thead><tr><th>Traffic source</th><th>UTM source</th><th>UTM campaign</th><th class="numeric">Acquisitions</th></tr></thead><tbody>
          {#each play.top_sources as row}<tr><td>{row.traffic_source ?? 'Not reported'}</td><td>{row.utm_source ?? 'Not set'}</td><td>{row.utm_campaign ?? 'Not set'}</td><td class="numeric">{number(row.acquisitions)}</td></tr>{/each}
        </tbody></table></div>
      {/if}
      <details><summary>Day by day</summary>
        <!-- svelte-ignore a11y_no_noninteractive_tabindex (Keyboard users need to focus and scroll wide tables.) -->
        <div class="table-scroll" role="region" aria-label="Google Play by day" tabindex="0"><table><thead><tr><th>Date</th><th class="numeric">Acquisitions</th><th class="numeric">Store-listing visitors</th></tr></thead><tbody>
          {#each play.days as day}<tr><td class="nowrap">{day.day}</td><td class="numeric">{number(day.acquisitions)}{#if day.incomplete && day.acquisitions != null}<small>some countries not reported</small>{/if}</td><td class="numeric">{number(day.visitors)}</td></tr>{/each}
        </tbody></table></div>
      </details>
    </article>
    {:else if spendFor('android')}
    <article class="store-block" aria-labelledby="play-results"><header><h3 id="play-results">Google Play</h3></header><SpendReturn item={spendFor('android')} platform="android" /></article>
    {/if}
    {#if appStore}
    <article class="store-block" aria-labelledby="apple-results">
      <header><h3 id="apple-results">App Store</h3><p class="small muted">First-time downloads and redownloads, reported through {appStore.report_through}{appStore.revenue ? `. Purchases ${appStore.revenue.first_day} to ${appStore.revenue.report_through}` : ''}</p></header>
      <dl class="report-summary store-summary">
        {#each [['first_time_download', 'First-time downloads'], ['redownload', 'Redownloads']] as [key, title]}
          <div><dt>{title}</dt>{#if appStore.hidden_rows[key] && !appStore.totals[key]}<dd class="hidden-count">Hidden by Apple</dd>{:else if appStore.hidden_rows[key] || detailedDays}<dd><small>at least</small> {number(appStore.totals[key])}</dd>{:else}<dd>{number(appStore.totals[key])}</dd>{/if}</div>
        {/each}
        {#if appStore.revenue}<div><dt>All proceeds after Apple’s commission and tax</dt><dd>{#if appStore.revenue.incomplete}<small>at least</small>{' '}{/if}{new Intl.NumberFormat('en', { maximumFractionDigits: 0 }).format(appStore.revenue.proceeds_usd)} USD</dd></div>
        {:else}<div><dt>Days with data</dt><dd>{number(appStore.days.length)}</dd></div>{/if}
      </dl>
      {#if appStore.days.length}<DayBars days={appStore.days} series={[{ key: 'first_time_download', label: 'First-time downloads', color: GREEN }, { key: 'redownload', label: 'Redownloads', color: OCHRE }]} unit="Downloads" label={`App Store first-time downloads and redownloads per day, ${span(appStore.days)}. Exact numbers are in the Day by day table.`} />{:else}<p class="muted">No App Store days in this date range.</p>{/if}
      {#if appStore.lower_bound}<p class="table-footnote">Apple hides small counts for privacy. “At least” and “Hidden by Apple” show where.</p>{/if}
      {#if excludedNote}<p class="table-footnote">{excludedNote}</p>{/if}
      {#if spendFor('ios')}<SpendReturn item={spendFor('ios')} platform="ios" />{/if}
      {#if appStore.top_sources.length}
        <h4>Where downloads came from</h4>
        <!-- svelte-ignore a11y_no_noninteractive_tabindex (Keyboard users need to focus and scroll wide tables.) -->
        <div class="table-scroll" role="region" aria-label="App Store source types" tabindex="0"><table><thead><tr><th>Source type</th><th class="numeric">Downloads (both kinds)</th></tr></thead><tbody>
          {#each appStore.top_sources as row}<tr><td>{row.source_type}</td><td class="numeric">{number(row.downloads)}</td></tr>{/each}
        </tbody></table></div>
      {/if}
      <details><summary>Day by day</summary>
        <!-- svelte-ignore a11y_no_noninteractive_tabindex (Keyboard users need to focus and scroll wide tables.) -->
        <div class="table-scroll" role="region" aria-label="App Store by day" tabindex="0"><table><thead><tr><th>Date</th><th class="numeric">First-time downloads</th><th class="numeric">Redownloads</th></tr></thead><tbody>
          {#each appStore.days as day}<tr><td class="nowrap">{day.day}</td><td class="numeric">{day.lower_bound ? 'at least ' : ''}{number(day.first_time_download)}</td><td class="numeric">{day.lower_bound ? 'at least ' : ''}{number(day.redownload)}</td></tr>{/each}
        </tbody></table></div>
      </details>
    </article>
    {:else if spendFor('ios')}
    <article class="store-block" aria-labelledby="apple-results"><header><h3 id="apple-results">App Store</h3></header><SpendReturn item={spendFor('ios')} platform="ios" /></article>
    {/if}
  </div>
  {#if overall?.unassigned_spend.length}<p class="small muted unassigned-spend">InstallTally does not know whether {overall.unassigned_spend.map((/** @type {any} */ s) => `${money(s.spend)} ${s.currency}`).join(' and ')} of ad spend was for Android or iOS, so it is left out above. Run separate ads for each, or name the platform when you import spend.</p>{/if}
  {/if}
</section>
<section id="imported" class="report-section">
  <div class="section-heading"><div><h2>Imported reports</h2><p class="small muted">Numbers you added yourself or through an AI assistant (MCP). Each keeps its source, date and currency. They are not added to store results.</p></div></div>
  <dl class="report-summary"><div><dt>Imported rows</dt><dd>{data.report.aggregate_outcomes.length}</dd></div><div><dt>Sources in this period</dt><dd>{data.sources.length || 'Not reported'}</dd></div><div><dt>Latest acquisition date</dt><dd class="date-value">{data.dataThrough ?? 'Not reported'}</dd></div></dl>
  {#if data.report.aggregate_outcomes.length}
    <!-- svelte-ignore a11y_no_noninteractive_tabindex (Keyboard users need to focus and scroll wide tables.) -->
    <div class="table-scroll" role="region" aria-label="Acquisition rows" tabindex="0"><table><caption class="sr-only">Store acquisition rows; overlapping sources are not combined</caption><thead><tr><th>Date</th><th>Source / platform</th><th>Campaign</th><th>Country</th><th class="numeric">Acquisitions</th><th class="numeric">Revenue</th><th>Currency</th></tr></thead><tbody>
      {#each data.report.aggregate_outcomes as row}<tr><td class="nowrap">{row.day}</td><td><strong>{row.source}</strong><small>{row.platform} · {row.channel}</small></td><td>{row.campaign || 'Not reported'}</td><td>{row.country || 'Not reported'}</td><td class="numeric emphasis">{number(row.installs)}</td><td class="numeric">{money(row.revenue)}</td><td>{row.currency || 'Not reported'}</td></tr>{/each}
    </tbody></table></div>
    <p class="table-footnote">Last imported: {data.importedAt}. Sources may overlap; their acquisitions and currencies are not added together.</p>
  {:else}<div class="empty-state"><span class="large-mark" aria-hidden="true">↗</span><h3>No imported rows for this period</h3><p>Numbers you add yourself or through an AI assistant appear here. Store results above come from the connected stores.</p>{#if data.workspace.role !== 'viewer'}<a class="secondary" href="#import">Import a report</a>{/if}</div>{/if}
</section>
<section id="store-reports" class="report-section"><div class="section-heading"><div><h2>Google Play reports</h2><p class="small muted">Store-listing acquisitions by visit date, kept separate from imported install totals.</p></div>{#if data.canConnectPlay}<a class="secondary" href={`/workspaces/${data.workspace.id}/products/${data.product.id}/google-play`}>Manual Google Play connection</a>{/if}</div>
  {#if data.stores.sources.length}<ul>{#each data.stores.sources as source}<li><a href={`/workspaces/${data.workspace.id}/products/${data.product.id}/sources/${source.source_id}`}>{source.source_id} · {source.package_name}</a> — {source.enabled ? 'Enabled' : 'Turned off'}</li>{/each}</ul>
  {:else}<p class="muted">No store sources yet. {data.canConnectPlay ? 'Connect an authorized Google Play source to schedule imports.' : 'Ask your workspace owner or the service operator to connect a report source.'} You can also import aggregate data below.</p>{/if}
  {#if data.canConnectAnalytics}<p>{#if data.analytics}First opens from Google Analytics stand in until Google Play lists a link. <a href={`${base}/google-analytics`}>Manage Google Analytics</a>{:else}These reports arrive days late. <a href={`${base}/google-analytics`}>Connect Google Analytics</a> to see first opens sooner.{/if}</p>{/if}
  {#if data.canConnectRevenueCat}
    <p>{#if data.revenuecat}<a href={`${base}/revenuecat`}>Manage RevenueCat</a> to check proceeds by store.
      {:else if data.product.config.android_package}<a href={`${base}/revenuecat`}>Connect RevenueCat</a> to see a return on ad spend for Android.
      {:else}<a href={`${base}/revenuecat`}>Connect RevenueCat</a> to import matching App Store proceeds.{/if}</p>
  {/if}
  {#if data.canConnectSales}<p>InstallTally can also read what the app sold. <a href={`${base}/google-play-sales`}>Google Play sales</a></p>{/if}
  {#if data.stores.next_offset !== null}<a href={`?${new URLSearchParams({ ...data.dates, store_offset: String(data.stores.next_offset) })}#store-reports`}>More sources</a>{/if}
</section>
{#if data.product.config.ios_app_id}<section id="apple-reports" class="report-section"><div class="section-heading"><div><h2>App Store reports</h2><p class="small muted">Download events, their reporting periods and privacy limits.</p></div><a class="button" href={`/workspaces/${data.workspace.id}/products/${data.product.id}/apple-reports`}>View Apple reports</a></div>{#if data.canConnectApple}<p><a href={`/workspaces/${data.workspace.id}/products/${data.product.id}/app-store`}>Manage App Store connections</a></p>{/if}</section>{/if}
{#if data.workspace.role !== 'viewer'}<section id="import" class="report-section"><div class="section-heading"><div><p class="eyebrow">Bring your existing evidence</p><h2>Import aggregate data</h2><p class="small muted">Import a supported aggregate file. Automatic Google Play sources have their own report view above.</p></div></div>
  <form method="POST" action="?/importReport" class="import-form"><input type="hidden" name="_csrf" value={data.csrf} /><div class="form-grid"><label>Report type<select name="kind"><option value="outcomes">Store acquisitions and optional revenue</option><option value="spend">Ad spend and platform clicks</option></select></label><label>Source name<input name="source" required placeholder="google-play-export" maxlength="100" /><small>Use the same source name when correcting a previous import.</small></label></div><label>Aggregate rows (JSON array)<textarea name="rows" required rows="8" spellcheck="false" placeholder="Paste rows from an authorized aggregate report"></textarea></label><div class="form-actions"><button class="button">Import report</button><a href="/templates/acquisitions.json" download>Acquisition example</a><a href="/templates/spend.json" download>Spend example</a></div><p class="small muted">Examples contain synthetic data. Upload only aggregates you are authorized to use. Reimporting the same source and row key replaces that row; it does not add another copy.</p></form>
</section>{/if}
<section id="coverage" class="coverage"><p class="eyebrow">Read the evidence accurately</p><h2>What this report can tell you</h2><div class="coverage-columns"><p>Store acquisitions, store-button clicks and app first opens are different measurements. Only import the metric the source actually reports.</p><p>“Not reported” means unknown. A displayed zero is an actual imported zero. Providers may delay or suppress rows; an absent row does not prove zero.</p><p>Revenue stays unknown unless the source reports it. Product-wide revenue cannot be assigned to campaigns just because their acquisition counts are known.</p></div><p class="small muted">{data.report.date_basis}. This view shows live-mode reports; test-mode first-party activity is excluded.</p></section>
