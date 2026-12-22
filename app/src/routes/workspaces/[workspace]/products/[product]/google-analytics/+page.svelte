<script>
  import { cloudProject, shortDay } from '#lib/connections.js';
  let { data, form } = $props();
  const base = $derived(`/workspaces/${data.workspace.id}/products/${data.product.id}`);
  const c = $derived(data.connection), play = $derived(data.connection.google_play_reader);
  const ownKey = $derived(c.connected && c.reader === 'own_key'), signedIn = $derived(c.connected && c.reader === 'google_login');
  const account = $derived(c.connected && !signedIn); // a service account reads this connection now
  const reader = $derived((account ? c.reader_email : play?.email) ?? null), project = $derived(cloudProject(reader));
  const when = (/** @type {number} */ seconds) => new Date(seconds * 1000).toISOString().slice(0, 16).replace('T', ' ') + ' UTC';
  const count = (/** @type {number} */ n, /** @type {string} */ word) => `${new Intl.NumberFormat('en').format(n)} ${word}${n === 1 ? '' : 's'}`;
  const problems = /** @type {Record<string,string>} */ ({
    permission_denied: 'Google refused access. Check that the email above is still a Viewer of this property.',
    api_disabled: 'The Google Analytics Data API is turned off in the Google Cloud project of this service account.',
    authentication: 'Google no longer accepts the key. Connect again below.',
    credential_configuration: 'The saved key cannot be used any more. Connect again below.'
  });
  const again = $derived(c.google_login ? 'Continue with Google again below.' : 'Connect a service account below.');
  const signInProblems = $derived(/** @type {Record<string,string>} */ ({
    permission_denied: `The Google account used for this connection can no longer open the property. ${again}`,
    authentication: `Google no longer accepts the sign-in. ${again}`,
    credential_configuration: `The saved sign-in cannot be used any more. ${again}`
  }));
  const found = $derived(c.first_opens ? `${count(c.first_opens, 'first open')} from ${count(c.campaigns, 'campaign link')}, through ${shortDay(c.through, data.today)}.` : 'No first opens from your campaign links yet.');
  const status = $derived(!c.last_status ? 'The first import has not finished yet.'
    : c.last_status === 'ok' ? `${found} Last import ${when(c.last_sync_at)}.`
      : `The import of ${when(c.last_sync_at)} failed. ${(signedIn ? signInProblems : problems)[c.last_status] ?? 'It is tried again within six hours.'}`);
</script>
<svelte:head><title>Connect Google Analytics · InstallTally</title></svelte:head>
<nav class="breadcrumbs" aria-label="Breadcrumb"><a href={base}>{data.product.name}</a><span aria-hidden="true">/</span><span>Google Analytics</span></nav>
<div class="page-heading"><div><h1>{c.connected ? 'Google Analytics connection' : 'Connect Google Analytics'}</h1>{#if !c.connected}<p>Google Play reports installs days late. If your Android app already uses Google Analytics, you can see first opens from your campaign links sooner, usually the next day.</p>{/if}</div></div>
{#if data.notice}<p class="notice" role="status">{data.notice}</p>{/if}
{#if data.problem}<p class="notice error" role="alert">{data.problem}</p>{/if}
{#if form?.message}<p class="notice error" role="alert">{form.message}</p>{/if}
{#if c.connected}<section class="report-section connection"><h2>Connected</h2><p>Property {c.property_id}, {#if signedIn}read with the Google account that connected it.{:else}read by <span class="email">{c.reader_email}</span>{/if}</p><p>{status}</p></section>{/if}
{#snippet checkFirst()}<p class="check-first">Check first that Google Analytics lists your campaign links. <a href="https://installtally.com/docs/google-analytics/">How to check</a></p>{/snippet}
{#snippet serviceAccount()}
<section class="report-section connection"><h2>{account ? 'Change the connection' : 'Give read access'}</h2>
  {#snippet steps()}<ol>
    <li>In Google Analytics, open Admin, then Property access management. Add {#if reader}this service account as a Viewer: <strong class="email copied">{reader}</strong>{:else}the email of your Google service account as a Viewer. It is in the JSON key, next to “client_email”.{/if}</li>
    <li>In Admin, open Property details and copy the property ID.</li>
    {#if ownKey || !play?.managed}<li>In Google Cloud, turn on the <a href={`https://console.cloud.google.com/apis/library/analyticsdata.googleapis.com${project ? `?project=${project}` : ''}`}>Google Analytics Data API</a> in the project {#if project}<strong class="email">{project}</strong>, where this service account belongs{:else}of that service account. The email names it between @ and .iam{/if}.</li>{/if}
  </ol>{/snippet}
  {#if account}<details class="steps"><summary>How to give access to a property</summary>{@render steps()}</details>
  {:else}{#if !c.google_login}{@render checkFirst()}{/if}{@render steps()}{/if}
  <form method="POST" action="?/save" enctype="multipart/form-data" class="form-grid">
    <input type="hidden" name="_csrf" value={data.csrf} /><input type="hidden" name="expected_revision" value={c.revision} />
    <label>Property ID<input name="property_id" inputmode="numeric" value={c.property_id ?? ''} placeholder="123456789" maxlength="20" required /><small>Digits only. A code that starts with G- is something else.</small></label>
    {#if ownKey || play}<details class="other"><summary>Use another service account</summary><label>Its JSON key<input type="file" name="credentials" accept="application/json,.json" /><small>Without a file, InstallTally {ownKey ? 'keeps using' : 'uses'} {reader}{#if !ownKey}, which already reads Google Play{/if}.{#if ownKey && play}{' '}To use the Google Play account instead, disconnect first.{/if}</small></label></details>
    {:else}<label>Service-account JSON key<input type="file" name="credentials" accept="application/json,.json" required /><small>Up to 64 KiB. It is encrypted and never shown again. Keep it out of AI chats.</small></label>{/if}
    <button class="button">{account ? 'Save changes' : 'Connect'}</button>
  </form>
  <p class="small muted">The first import starts right after you save. Viewer access covers the whole property, but InstallTally asks only for first opens on Android per day from campaign links of {data.product.name}. <a href="https://installtally.com/docs/google-analytics/">How first opens are counted</a></p>
</section>
{/snippet}
{#if data.choice}
<section class="report-section connection"><h2>Choose the property</h2>
  <p>Pick the one that receives data from {data.product.name}.{#if c.first_opens}{' '}Choosing another property removes the first opens imported from {c.property_id}.{/if}</p>
  <form method="POST" action={`?/choose&choose=${data.choice.request}`}>
    <input type="hidden" name="_csrf" value={data.csrf} /><input type="hidden" name="expected_revision" value={c.revision} />
    <fieldset class="choices"><legend>Properties this Google account can open</legend>
      {#each data.choice.properties as property (property.id)}<label><input type="radio" name="property_id" value={property.id} checked={property.id === c.property_id || (!c.property_id && data.choice.properties.length === 1)} required /><span>{property.name}<small>{property.account ? `${property.account}, ` : ''}{property.id}</small></span></label>{/each}
    </fieldset>
    <button class="button">Connect this property</button>
  </form>
  <p class="small muted not-listed">Not on the list? <a href={`${base}/google-analytics`}>Start again with another Google account</a></p>
</section>
{:else if c.google_login}
<section class="report-section connection"><h2>{c.connected ? 'Reconnect or change the property' : 'Connect your property'}</h2>
  {#if !c.connected}{@render checkFirst()}{/if}
  <p>Google opens and asks you to let InstallTally see your Google Analytics data. Back here, you pick the property that receives data from {data.product.name}. Use a Google account that can open that property.</p>
  <p class="small muted">The permission is read-only. Google gives it for every property your account can open. InstallTally lists them so you can pick one, then reads only that one: first opens on Android per day from campaign links of {data.product.name}. <a href="https://installtally.com/docs/google-analytics/">How first opens are counted</a></p>
  <form method="POST" action="?/login"><input type="hidden" name="_csrf" value={data.csrf} /><button class="google-continue"><img src="/google-g.png" width="22" height="22" alt="" />Continue with Google</button></form>
</section>
{/if}
{#if c.google_login}<details class="own-token"><summary>{account ? 'Change the service account or its property' : 'Use a service account instead'}</summary>{@render serviceAccount()}</details>{:else}{@render serviceAccount()}{/if}
{#if c.connected}<section class="report-section connection"><h2>Disconnect</h2><p>Stop imports{ownKey ? ' and delete the key from InstallTally' : signedIn ? ' and delete the Google sign-in from InstallTally' : ''}. Imported first opens stay in your reports. {#if signedIn}To end access at Google too, remove InstallTally from <a href="https://myaccount.google.com/connections">your Google Account</a>. That ends it for every app you connected with that account.{:else}To end access at Google too, remove the email in Property access management.{/if}</p><form method="POST" action="?/disconnect"><input type="hidden" name="_csrf" value={data.csrf} /><input type="hidden" name="expected_revision" value={c.revision} /><button class="secondary">Disconnect Google Analytics</button></form></section>{/if}
<style>
  .email { overflow-wrap: anywhere; }
  .copied { display: block; width: fit-content; margin-top: 4px; user-select: all; }
  ol { margin: 14px 0 26px; padding-left: 20px; max-width: 72ch; line-height: 1.6; }
  li + li { margin-top: 8px; }
  .steps { margin-bottom: 26px; }
  .other { grid-column: 1 / -1; max-width: 560px; }
  .steps summary, .other summary { cursor: pointer; font-size: 13px; font-weight: 650; }
  .other label { margin-top: 14px; }
  .not-listed { margin-top: 22px; }
  .check-first { margin-bottom: 14px; }
</style>
