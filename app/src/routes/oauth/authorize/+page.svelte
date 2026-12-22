<script>
  let { data, form } = $props();
  const added = $derived(data.added.flatMap((/** @type {{email:string|null, workspaces:Array<{id:string,name:string}>}} */ account) => account.workspaces.map(workspace => ({ ...workspace, email: account.email }))));
  const empty = $derived(data.added.filter((/** @type {{workspaces:unknown[]}} */ account) => account.workspaces.length === 0));
  const count = $derived(data.workspaces.length + added.length);
  /** Your last choice wins, also after the trip to Google. @param {string} id @param {boolean} usual */
  function ticked(id, usual) { return form?.chosen?.includes(id) ?? (data.choice ? !data.choice.none && !data.choice.skipped.includes(id) : usual); }
</script>
{#snippet another()}<button class="secondary" formaction={`?/anotherAccount&request=${data.request}`} formnovalidate>Add another Google account</button>{/snippet}
<svelte:head><title>Connect your AI client · InstallTally</title></svelte:head>
<section class="consent-layout">
  <p class="eyebrow">AI connection · MCP</p>
  <h1>Connect {data.consent.client_name}</h1>
  <p class="consent-intro">Choose the workspaces this client can use. It will see every app in them. You can change this or revoke access at any time in AI connections.</p>
  {#if data.email}<p class="small">Signed in as {data.email}.</p>{/if}
  <dl class="connection-details">
    <div><dt>Client ID</dt><dd><code>{data.consent.client_id}</code></dd></div>
    <div><dt>Return address</dt><dd><code>{data.consent.redirect_uri}</code></dd></div>
  </dl>
  <p class="small muted">Client names are supplied by the client. Check the client ID and return address before allowing access.</p>
  {#if form?.message}<p class="notice error" role="alert">{form.message}</p>{:else if data.step}<p class="notice error" role="alert">{data.step.message}</p>{/if}
  {#each empty as account}<p class="notice" role="status">{account.email ?? 'The account you added'} has no more workspaces to add. You can add only workspaces that this account owns.</p>{/each}
  {#if count === 0}
    <div class="form-panel">
      <h2>Create a workspace to continue</h2>
      <p>A workspace holds your products, campaign links and aggregate reports.</p>
      <form method="POST" action={`?/createWorkspace&request=${data.request}`} class="stack">
        <input type="hidden" name="_csrf" value={data.csrf} />
        <label>Workspace name<input name="name" required maxlength="200" autocomplete="organization" placeholder="Your app or studio" /></label>
        <button class="button">Create workspace</button>
      </form>
    </div>
    <form method="POST" class="another-account"><input type="hidden" name="_csrf" value={data.csrf} /><p class="small muted">Do you already use InstallTally with another Google account?</p>{@render another()}</form>
  {/if}
  <form method="POST" action={`?/decide&request=${data.request}`} class="consent-form stack">
    <input type="hidden" name="_csrf" value={data.csrf} />
    {#if count > 0}
      <fieldset>
        <legend>{count === 1 ? 'Workspace' : 'Workspaces: select one or more'}</legend>
        {#each data.workspaces as workspace}
          <label class="permission-choice"><input type="checkbox" name="workspace_id" value={workspace.id} checked={ticked(workspace.id, data.workspaces.length === 1)} /><span>{workspace.name}<small>Your role: {workspace.role}</small></span></label>
        {/each}
        {#each added as workspace}
          <label class="permission-choice"><input type="checkbox" name="workspace_id" value={workspace.id} checked={ticked(workspace.id, true)} /><span>{workspace.name}<small>From {workspace.email ?? 'the account you added'}. {data.email ?? 'This account'} will become an owner too, until you remove it under Access.</small></span></label>
        {/each}
        {#each [...data.workspaces, ...added] as workspace}<input type="hidden" name="offered" value={workspace.id} />{/each}
        <div class="another-account"><p class="small muted">Do you also use InstallTally with another Google account?</p>{@render another()}</div>
      </fieldset>
      <fieldset>
        <legend>Permissions for this connection</legend>
        <div><strong>Read reports and app settings</strong><p class="small muted">View aggregate reports, apps, campaign links and connected data sources.</p></div>
        {#if data.consent.scopes.includes('fpmeasure:write')}
          <label class="permission-choice"><input type="checkbox" name="write" value="true" checked={form?.write ?? data.choice?.write ?? false} /><span>Also allow changes<small>Create or archive apps and links, import reports, and refresh connected data sources. Works only in workspaces where you are an owner or editor.</small></span></label>
        {/if}
      </fieldset>
      <p class="small muted">Access ends after 30 days. Connect again to renew it. The client can never do more in a workspace than your own role there allows.</p>
    {/if}
    <div class="form-actions">
      {#if count > 0}<button class="button" name="decision" value="approve">Allow connection <span aria-hidden="true">→</span></button>{/if}
      <button class="secondary" name="decision" value="deny" formnovalidate>Cancel connection</button>
    </div>
  </form>
</section>
