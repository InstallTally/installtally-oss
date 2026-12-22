<script>
  let { data, form } = $props();
  const emails = $derived({ yours: data.email ?? 'your current account', other: data.offer.email ?? 'the other account' });
  /** @param {'yours'|'other'} account */
  const name = account => emails[account];
  // Most often the wrong account was picked, so no workspace is ticked for it.
  const empty = $derived([...data.offer.workspaces, ...data.offer.connections].every(item => item.account === 'yours'));
  /** @param {string[]} scopes */
  const access = scopes => scopes.includes('fpmeasure:write') ? 'Can read and change data.' : 'Can read data.';
  /** @param {number} timestamp */
  const date = timestamp => new Date(timestamp * 1000).toISOString().slice(0, 16).replace('T', ' at ') + ' UTC';
</script>
<svelte:head><title>Share workspaces between two accounts · InstallTally</title></svelte:head>
<section class="consent-layout">
  <h1>Share workspaces between two accounts</h1>
  {#if form?.message}<p class="notice error" role="alert">{form.message}</p>{/if}
  {#if empty}
    <div class="notice error wrong-account">
      <p role="alert">{name('other')} does not own any workspaces in InstallTally and has no AI clients connected. Nothing has changed yet. If you expected to see your apps, choose the account you use for them.</p>
      <form method="POST" action="/connections?/otherAccount"><input type="hidden" name="_csrf" value={data.csrf} /><button class="secondary">Choose a different account</button></form>
    </div>
  {/if}
  {#if data.offer.workspaces.length === 0}
    <p class="consent-intro">Neither {name('yours')} nor {name('other')} owns a workspace, so there is nothing to share.</p>
    <a class="secondary" href="/connections">Back to AI connections</a>
  {:else}
    <p class="consent-intro">{name('yours')} and {name('other')} will both be able to open the workspaces you select.</p>
    <form method="POST" class="consent-form stack">
      <input type="hidden" name="_csrf" value={data.csrf} />
      <fieldset>
        <legend>Workspaces to share</legend>
        {#each data.offer.workspaces as workspace}
          <label class="permission-choice"><input type="checkbox" name="workspace_id" value={workspace.id} checked={form?.chosen.includes(workspace.id) ?? !empty} /><span>{workspace.name}<small>{workspace.joined ? 'Both accounts already have access. Their roles stay as they are.' : `From ${name(workspace.account)}. ${name(workspace.account === 'yours' ? 'other' : 'yours')} will become an owner too.`}</small></span></label>
        {/each}
      </fieldset>
      {#if data.offer.connections.length > 0}
        <fieldset>
          <legend>Let these AI clients use the shared workspaces</legend>
          {#each data.offer.connections as grant}
            <label class="permission-choice"><input type="checkbox" name="grant_id" value={grant.id} checked={form?.grants.includes(grant.id) ?? true} /><span>{grant.client_name}<small>Connected by {name(grant.account)} on {date(grant.created_at)}. {access(grant.scopes)}</small></span></label>
          {/each}
        </fieldset>
      {/if}
      <p class="small muted">To undo this later, open Access in each shared workspace and remove the added account. To stop only an AI client from using a workspace, open AI connections in the account that connected it.</p>
      <div class="form-actions"><button class="button">Share workspaces</button><a class="secondary" href="/connections">Cancel</a></div>
    </form>
  {/if}
</section>
