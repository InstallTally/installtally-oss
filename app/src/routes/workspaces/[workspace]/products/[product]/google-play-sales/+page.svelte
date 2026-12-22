<script>
  import { salesStatus } from '#lib/play-sales.js';
  let { data, form } = $props();
  const base = $derived(`/workspaces/${data.workspace.id}/products/${data.product.id}`);
  const s = $derived(data.sales);
</script>
{#snippet fresh()}<p>This import is new: no live app has used it yet. Compare the first total with the “Estimated sales” report in Play Console. <a href="https://installtally.com/docs/google-play-sales/">What the total means</a></p>{/snippet}
<svelte:head><title>Google Play sales · InstallTally</title></svelte:head>
<nav class="breadcrumbs" aria-label="Breadcrumb"><a href={base}>{data.product.name}</a><span aria-hidden="true">/</span><span>Google Play sales</span></nav>
<div class="page-heading"><div><h1>{s.connected ? 'Google Play sales' : 'Show Google Play sales'}</h1>{#if !s.connected}<p>See what {data.product.name} sold on Google Play, in US dollars, next to its installs.</p>{/if}</div></div>
{#if data.notice}<p class="notice" role="status">{data.notice}</p>{/if}
{#if form?.message}<p class="notice error" role="alert">{form.message}</p>{/if}
{#if s.connected}<section class="report-section connection"><h2>Import</h2><p>{salesStatus(s, data.today)}</p>{@render fresh()}<p class="small muted">Sales for a day appear about eight days later, because Google can take up to seven days to add an order. A late refund can still change a day. The total is on the <a href={`${base}#report`}>app page</a>.</p></section>{/if}
{#if !s.reader_email}
<section class="report-section connection"><h2>Connect Google Play first</h2><p>Sales use the same connection as your Google Play reports, plus one more permission. This app has no connection yet.</p><a class="button" href={`${base}/google-play`}>Connect Google Play</a></section>
{:else}
<section class="report-section connection"><h2>{s.connected ? 'Access at Google' : 'Give access to sales'}</h2>
  {#snippet steps()}<ol>
    <li>In Play Console, open Users and permissions and choose <strong class="email">{s.reader_email}</strong>.</li>
    <li>Under Account permissions, select “View financial data, orders, and cancellation data survey responses” and save.</li>
  </ol>{/snippet}
  {#snippet scope()}<p>This permission lets InstallTally read the financial data of every app in your developer account. It opens only the monthly sales file, which lists the orders of all your apps. It saves only daily totals for {data.product.name}: amounts per currency and the number of orders and refunds, without order numbers, countries or addresses. Everyone who can read this app’s reports, including connected AI assistants and API keys, can see the total.</p>{/snippet}
  {#if s.connected}<details class="steps"><summary>Which permission sales need</summary>{@render steps()}</details>
  {@render scope()}
  {:else}
  {@render fresh()}
  {@render steps()}
  {@render scope()}
  <form method="POST" action="?/turnOn"><input type="hidden" name="_csrf" value={data.csrf} /><input type="hidden" name="expected_revision" value={s.revision} /><button class="button">Turn on sales</button></form>
  <p class="small muted after">InstallTally checks the permission first. The first import reads this month and the two before it.</p>
  {/if}
</section>
{/if}
{#if s.connected}<section class="report-section connection"><h2>Turn off</h2><p>Stop the import and delete the imported sales. Backups can keep a copy until they expire. To end access at Google too, remove the permission in Play Console.</p><form method="POST" action="?/turnOff"><input type="hidden" name="_csrf" value={data.csrf} /><input type="hidden" name="expected_revision" value={s.revision} /><button class="secondary">Turn off and delete sales</button></form></section>{/if}
<style>
  section > p, li { text-wrap: pretty; }
  .notice, section > p { max-width: 58ch; }
  .email { overflow-wrap: anywhere; }
  form { margin-top: 26px; }
  ol { margin: 14px 0 22px; padding-left: 20px; max-width: 72ch; line-height: 1.6; }
  li + li { margin-top: 8px; }
  .steps { margin-bottom: 18px; }
  .steps summary { cursor: pointer; font-size: 13px; font-weight: 650; }
  .after { margin-top: 18px; }
</style>
