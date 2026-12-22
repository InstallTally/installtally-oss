<script>
  import { addedCampaigns } from '#lib/campaign-links.js';
  let { data, form } = $props();
  const base = $derived(`/workspaces/${data.workspace.id}/products/${data.product.id}`);
</script>
<svelte:head><title>Add App Store downloads · InstallTally</title></svelte:head>
<nav class="breadcrumbs" aria-label="Breadcrumb"><a href={base}>{data.product.name}</a><span aria-hidden="true">/</span><span>Add App Store downloads</span></nav>
<div class="page-heading"><div><h1>Add App Store downloads</h1><p>Apple leaves small campaigns out of the reports InstallTally imports, but App Store Connect shows them. Add its Campaigns table here to see your cost per install. Bigger campaigns appear without a file.</p></div></div>
{#if form?.added}<p class="notice" role="status">{addedCampaigns(form.added, data.today)} <a href={`${base}#links`}>See campaign results</a></p>{/if}
{#if form?.message}<p class="notice error" role="alert">{form.message}</p>{/if}
<section class="report-section add-file">
  <ol>
    <li>In <a href="https://appstoreconnect.apple.com/analytics">App Store Connect</a>, open your app, then Analytics, Acquisition and Campaigns.</li>
    <li>Choose dates that start before your first ad. Remove all filters, including App Download Date.</li>
    <li>Download the table with the arrow button and add the file here.</li>
  </ol>
  <form method="POST" enctype="multipart/form-data" class="stack">
    <input type="hidden" name="_csrf" value={data.csrf} />
    <label>Campaigns file (.csv)<input type="file" name="file" accept=".csv,text/csv" required /></label>
    <button class="button">Add file</button>
  </form>
  <p class="small muted">Apple shows a campaign after five first-time downloads. To refresh the numbers, add a newer file. Files are never added together.</p>
</section>
<style>
  .add-file { max-width: 680px; }
  .add-file ol { margin: 0 0 28px; padding-left: 20px; line-height: 1.6; }
  .add-file li + li { margin-top: 8px; }
  .add-file > p { margin-top: 24px; }
  .add-file .button { justify-self: start; }
</style>
