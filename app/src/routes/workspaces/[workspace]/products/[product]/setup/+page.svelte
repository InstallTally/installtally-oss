<script>
  /** @type {{data:import('./$types').PageData,form:import('./$types').ActionData}} */
  let { data, form } = $props();
  const base = $derived(`/workspaces/${data.workspace.id}/products/${data.product.id}`);
</script>

<svelte:head><title>Connect store reports · {data.product.name} · InstallTally</title></svelte:head>
<a href={base}>← {data.product.name}</a>
<h1>Connect your store reports</h1>
<p>Choose how to connect each store. Your app stays SDK-free. You can save progress and return here.</p>
{#if form?.message}<p role="alert">{form.message}</p>{/if}
{#each data.rows as row}
  <section aria-labelledby={'title-' + row.id}>
    <h2 id={'title-' + row.id}>{row.label}</h2>
    <p><code>{row.destination}</code></p>
    {#if !row.setup}
      <form method="POST" action="?/start">
        <input type="hidden" name="_csrf" value={data.csrf} />
        <input type="hidden" name="provider" value={row.id} />
        <button>Choose a setup method</button>
      </form>
    {:else}
      {#if row.setup.credential_saved}
        <p role="status">A reader is already saved. Reuse it; no new file is needed.</p>
        <a href={base + (row.id === 'app_store' ? '/apple-reports' : '#store-reports')}>Check report evidence</a>
      {:else}
        <p>No reader saved yet. Select the method that suits you.</p>
      {/if}
      {#if row.setup.background_setup}
        <p>Background setup: {row.setup.background_setup.state.replaceAll('_',' ')}. Saved access and imported reports are separate checks.</p>
      {/if}
      <div class="methods">
        {#each row.setup.setup_methods ?? [] as method}
          <form method="POST" action="?/method">
        <input type="hidden" name="_csrf" value={data.csrf} />
            <input type="hidden" name="setup_id" value={row.setup.id} />
            <input type="hidden" name="expected_revision" value={row.setup.revision} />
            <input type="hidden" name="method" value={method.id} />
            <button disabled={!method.available} aria-pressed={row.setup.setup_method === method.id} aria-describedby={method.reason ? row.id + '-' + method.id : undefined}>{method.label}</button>
            {#if method.reason}<p id={row.id + '-' + method.id}>{method.reason}</p>{/if}
          </form>
        {/each}
      </div>
      {#if ['existing','guided'].includes(row.setup.setup_method) && !row.setup.credential_saved}
        <form method="POST" action="?/upload" enctype="multipart/form-data" id={'private-' + row.id}>
          <input type="hidden" name="_csrf" value={data.csrf} />
          <input type="hidden" name="setup_id" value={row.setup.id} />
          <input type="hidden" name="expected_revision" value={row.setup.revision} />
          <input type="hidden" name="method" value={row.setup.setup_method} />
          <h3>Select your reader privately</h3>
          <p>The file goes directly to the authenticated service. Key contents never belong in chat.</p>
          {#if row.id === 'app_store'}
            <label>Public Issuer ID<input name="issuer_id" required autocomplete="off" /></label>
            <label>Public Key ID<input name="key_id" required autocomplete="off" /></label>
          {/if}
          <label>{row.id === 'app_store' ? 'Apple key (.p8)' : 'Google reader (.json)'}<input type="file" name="reader" accept={row.id === 'app_store' ? '.p8' : '.json'} required /></label>
          <label><input type="checkbox" name="acknowledge_access" required />
            {row.id === 'app_store' ? 'This is a Sales and Reports reader for the intended Apple team. I authorize InstallTally to hold it for team-wide report access.' : 'This reader belongs to the intended Google Play developer account. I authorize InstallTally to hold it for account-wide nonfinancial report access.'}
          </label>
          <button>Save reader securely</button>
        </form>
      {/if}
      {#if row.setup.credential_saved && row.setup.setup_method && row.setup.background_setup && !row.setup.background_setup.enabled && row.setup.background_setup.state !== 'source_connected'}
        <form method="POST" action="?/background" id={'reports-' + row.id}>
          <input type="hidden" name="_csrf" value={data.csrf} />
          <input type="hidden" name="setup_id" value={row.setup.id} />
          <input type="hidden" name="expected_revision" value={row.setup.revision} />
          <input type="hidden" name="method" value={row.setup.setup_method} />
          {#if row.id === 'google_play'}<label>Google Play report bucket or Cloud Storage URI<input name="bucket" required placeholder="Paste Copy Cloud Storage URI here" /></label>{/if}
          <label><input type="checkbox" name="acknowledge_background" required />I authorize InstallTally to use this reader to finish connecting reports in the background and enable scheduled imports.</label>
          <button>Continue in the background</button>
        </form>
      {/if}
      {#if row.guide}
        <p>{row.guide.scope}</p>
        <p class="note">Official documentation checked {row.guide.source_reviewed_at}. Console walkthrough not yet verified. If a control differs, use the linked official instructions.</p>
        <ol>
          {#each row.guide.steps as step}
            <li>
              <details open={step.id === row.guide.steps.find(/** @param {{status:string}} candidate */ (candidate) => candidate.status !== 'owner_confirmed')?.id}>
                <summary>{step.title}{step.status === 'owner_confirmed' ? ' — confirmed by you' : ''}</summary>
                <p>{step.instructions}</p>
                {#if step.destination_url}<a href={step.destination_url} target="_blank" rel="noreferrer">Open the official console ↗</a>{/if}
                <p><strong>What this produces:</strong> {step.output}</p>
                <details><summary>I need help with this step</summary><p>{step.recovery}</p><a href={step.source_url} target="_blank" rel="noreferrer">Official instructions ↗</a></details>
                {#if step.verification === 'owner_confirmation' && step.status !== 'owner_confirmed'}
                  <form method="POST" action="?/step">
        <input type="hidden" name="_csrf" value={data.csrf} />
                    <input type="hidden" name="setup_id" value={row.setup.id} />
                    <input type="hidden" name="expected_revision" value={row.setup.revision} />
                    <input type="hidden" name="step_id" value={step.id} />
                    <button>I've done this</button>
                  </form>
                {:else if step.verification === 'private_receipt' && !row.setup.credential_saved}
                  <a href={'#private-' + row.id}>Select your file privately</a>
                {:else if step.verification === 'provider_check'}
                  <p>Resume the official setup skill through MCP to check this step. A manual acknowledgment cannot verify provider access.</p>
                {/if}
              </details>
            </li>
          {/each}
        </ol>
        <p>{row.guide.evidence_note}</p>
      {/if}
    {/if}
  </section>
{/each}
<a href={base}>Save and continue later</a>

<style>
  section { margin-block:2rem; padding:1.5rem; border:1px solid var(--border,#d7dfd4); border-radius:1rem; }
  .methods { display:grid; gap:1rem; margin-block:1.5rem; }
  .methods button { width:100%; text-align:left; }
  button[aria-pressed="true"] { outline:3px solid #39743c; outline-offset:3px; }
  button:disabled { opacity:.6; cursor:not-allowed; }
  li { padding-block:.75rem; }
  summary { cursor:pointer; font-weight:600; }
  .note { font-size:.9rem; }
  code { overflow-wrap:anywhere; }
  form { margin-block:.8rem; }
</style>
