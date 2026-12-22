<script>
  let { data, form } = $props();
  const base = $derived(`/workspaces/${data.workspace.id}/products/${data.product.id}`);
  const c = $derived(data.connection);
  const when = (/** @type {number|null} */ seconds) => seconds ? new Date(seconds * 1000).toISOString().slice(0, 16).replace('T', ' ') + ' UTC' : 'not yet';
  const status = $derived(!c.last_status ? 'The first import has not finished yet.' : c.last_status === 'ok' ? `Last import ${when(c.last_sync_at)}: ${c.last_rows} spend rows for your campaign links.` : c.last_status === 'auth' ? `Last import ${when(c.last_sync_at)} failed: Meta no longer accepts this connection. Connect again below.` : c.last_status === 'rate_limited' ? `Last import ${when(c.last_sync_at)} was limited by Meta. It is retried on the next run.` : `Last import ${when(c.last_sync_at)} failed. It is retried on the next run.`);
</script>
<svelte:head><title>Connect Meta Ads · InstallTally</title></svelte:head>
<nav class="breadcrumbs" aria-label="Breadcrumb"><a href={base}>{data.product.name}</a><span aria-hidden="true">/</span><span>Meta Ads connection</span></nav>
<div class="page-heading"><div><h1>{c.connected ? 'Meta Ads connection' : 'Connect Meta Ads'}</h1><p>Import daily spend for ads that use your campaign links, so the report can show CPI and ROAS.</p></div></div>
{#if data.notice}<p class="notice" role="status">{data.notice}</p>{/if}
{#if data.problem}<p class="notice error" role="alert">{data.problem}</p>{/if}
{#if form?.message}<p class="notice error" role="alert">{form.message}</p>{/if}
{#if c.connected}<section class="report-section connection"><h2>Connected</h2><p>Ad account {c.ad_account_id}, currency {c.currency}. {status}</p><p class="small muted">Spend is imported every six hours for the last seven days. Only ads whose destination is one of this app's campaign links are imported. The platform comes from the ad set's Android or iOS targeting.</p></section>{/if}
{#snippet ownToken()}
<section class="report-section connection"><h2>Prepare a read-only token</h2>
  <ol><li>In Meta Business settings, open Users → System users and add a system user for InstallTally.</li><li>Assign your ad account to it with the “View performance” permission only.</li><li>Generate a token for that system user with the <code>ads_read</code> permission and no others. Meta asks which app the token belongs to, and only a business app can issue one. If yours is greyed out, <a href="https://developers.facebook.com/apps/creation/">create an app in Meta for Developers</a> with the use case “Measure ad performance data with Marketing API” and connect it to the same business portfolio. If Meta offers an expiry, a token that never expires saves you from reconnecting later.</li><li>Copy the ad account ID: the number after <code>act=</code> in the Ads Manager address.</li></ol>
  <p class="small muted">With <code>ads_read</code>, InstallTally can read spend, link clicks, each ad's destination and its Android or iOS targeting. It cannot change ads or budgets. The token is encrypted and never shown again. Keep it out of AI chats.</p>
</section>
<section class="report-section connection"><h2>{c.connected ? 'Replace the token' : 'Save connection'}</h2>
  <p class="small muted">Saving checks the token with Meta. For a CPI per store, target each ad set at Android or iOS only. If several apps share this ad account, use the same ID and token on each app's page; each app imports only the ads that lead to its own links.</p>
  <form method="POST" action="?/save" class="form-grid">
    <input type="hidden" name="_csrf" value={data.csrf} /><input type="hidden" name="expected_revision" value={c.revision} />
    <label>Ad account ID<input name="ad_account_id" inputmode="numeric" pattern={'(act_)?[0-9]{5,20}'} value={c.ad_account_id ?? ''} required /><small>Digits only, for example 1234567890.</small></label>
    <label>Access token<input name="access_token" type="password" autocomplete="off" spellcheck="false" minlength="30" maxlength="1000" required /><small>A system-user token with <code>ads_read</code>.</small></label>
    <label class="checkbox"><input type="checkbox" name="acknowledge_read_access" required />I am authorized to connect this ad account and allow InstallTally to read its spend.</label>
    <button class="button">{c.connected ? 'Replace the token' : 'Save connection'}</button>
  </form>
</section>
{/snippet}
{#if data.choice}
<section class="report-section connection"><h2>Choose the ad account</h2>
  <p>Pick the account that advertises {data.product.name}. Only ads that lead to its campaign links are imported.</p>
  <form method="POST" action="?/choose">
    <input type="hidden" name="_csrf" value={data.csrf} /><input type="hidden" name="request" value={data.choice.request} /><input type="hidden" name="expected_revision" value={c.revision} />
    <fieldset class="choices"><legend>Ad accounts you shared at Meta</legend>
      {#each data.choice.accounts as account, index (account.id)}<label><input type="radio" name="ad_account_id" value={account.id} checked={account.id === c.ad_account_id || (index === 0 && data.choice.accounts.length === 1)} required /><span>{account.name}<small>{account.id}, {account.currency}</small></span></label>{/each}
    </fieldset>
    <button class="button">Connect this account</button>
  </form>
</section>
{:else if c.facebook_login}
<section class="report-section connection"><h2>{c.connected ? 'Reconnect or change the account' : 'Connect your ad account'}</h2>
  <p>Facebook opens and asks which ad accounts InstallTally may read. Back here, you pick the one that advertises {data.product.name}. You need to be an admin of the Meta business portfolio that owns the account.</p>
  <p class="small muted">InstallTally asks for one permission, <code>ads_read</code>, and uses it to read spend, link clicks, each ad's destination and its Android or iOS targeting. The permission does not allow changes to ads or budgets.</p>
  <form method="POST" action="?/login"><input type="hidden" name="_csrf" value={data.csrf} /><button class={c.connected ? 'secondary' : 'button'}>{c.connected ? 'Reconnect with Facebook' : 'Connect with Facebook'}</button></form>
</section>
{/if}
{#if c.facebook_login}<details class="own-token"><summary>Use your own access token instead</summary>{@render ownToken()}</details>{:else}{@render ownToken()}{/if}
{#if c.connected}<section class="report-section connection"><h2>Disconnect</h2><p>Stop imports and remove the encrypted token from InstallTally. Imported spend stays in your reports. {c.facebook_login ? 'To end access at Meta as well, remove InstallTally there under Business settings → Integrations → Connected apps, or revoke the token if you pasted your own.' : 'This does not revoke the token in Meta.'}</p><form method="POST" action="?/disconnect"><input type="hidden" name="_csrf" value={data.csrf} /><input type="hidden" name="expected_revision" value={c.revision} /><button class="secondary">Disconnect Meta Ads</button></form></section>{/if}
