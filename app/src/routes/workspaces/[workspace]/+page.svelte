<script>
  import AppleProviderHelp from "#lib/components/AppleProviderHelp.svelte";
  let { data, form } = $props();
</script>
<svelte:head><title>{data.workspace.name} · InstallTally</title></svelte:head>
<nav class="breadcrumbs" aria-label="Breadcrumb"><a href="/">Workspaces</a><span aria-hidden="true">/</span><span>{data.workspace.name}</span></nav>
<div class="page-heading"><div><p class="eyebrow">Workspace · {data.workspace.role}</p><h1>{data.workspace.name}</h1><p>Your apps, campaign links and acquisition evidence.</p></div>{#if data.workspace.role === 'owner'}<div class="heading-actions"><a class="secondary" href={`/workspaces/${data.workspace.id}/api-keys`}>API keys</a><a class="secondary" href={`/workspaces/${data.workspace.id}/members`}>Manage access</a></div>{/if}</div>
{#if form?.message}<p class="notice error" role="alert">{form.message}</p>{/if}
<div class="split-layout">
  <section aria-label="Products">
    {#each data.products as product}<a class="workspace-row" href={`/workspaces/${data.workspace.id}/products/${product.id}`}><div><span class="app-icon" aria-hidden="true">{product.name.slice(0,1)}</span><span><strong>{product.name}</strong><small>{product.config.android_package ?? (product.config.ios_app_id ? `App Store ${product.config.ios_app_id}` : product.config.web_url)}</small></span></div><span aria-hidden="true">→</span></a>{:else}<div class="empty-state compact"><p class="eyebrow">Nothing to install</p><h2>Add your first app.</h2><p>Register its store destination. Then create a shared campaign link and import an aggregate report.</p></div>{/each}
  </section>
  {#if data.workspace.role !== 'viewer'}
  <aside id="add-app" class="form-panel"><p class="eyebrow">New app</p><h2>Add an app</h2><p class="small muted">Prefer your agent to do this? <a href={`/?workspace=${data.workspace.id}#agent-setup-title`}>Connect MCP and use the setup prompt</a>.</p><form method="POST" action="?/createProduct" class="stack"><input type="hidden" name="_csrf" value={data.csrf} />
    <label>App name<input name="name" maxlength="200" required placeholder="Orbit Notes" /></label><label>Short name<input name="slug" required pattern={'[a-z0-9][a-z0-9-]{1,62}'} placeholder="orbit-notes" /><small>2–63 lowercase letters, numbers or hyphens.</small></label>
    <fieldset><legend>Choose your platforms — add one or both</legend>
      <details class="platform-setup"><summary>Set up iOS</summary><label>App Store app ID<input name="ios_app_id" inputmode="numeric" placeholder="1234567890" /><small>The numeric ID after “id” in your App Store URL.</small></label><label>Apple provider token (optional)<input name="apple_provider_token" inputmode="numeric" pattern={'[0-9]{1,30}'} placeholder="Skip for now" /><small>Add it later from this app’s campaign setup. It is needed only for iOS campaign links; app registration and report imports can start without it.</small></label><AppleProviderHelp /></details>
      <details class="platform-setup"><summary>Set up Android</summary><label>Android package<input name="android_package" placeholder="com.example.app" /><small>The package name in your project or the id= value in your Google Play URL.</small></label></details>
      <details class="platform-setup"><summary>Add a website (optional)</summary><label>Website<input name="web_url" type="url" placeholder="https://your-app.com" /></label></details>
    </fieldset>
    <details><summary>Reporting settings</summary><label>Default currency<input name="currency" value="USD" pattern={'[A-Z]{3}'} maxlength="3" /></label><label>Time zone<input name="timezone" value="UTC" /></label></details>
    <p class="small muted">Uses aggregate measurement. No SDK or individual click tokens.</p><button class="button">Add app <span aria-hidden="true">→</span></button>
  </form></aside>
  {:else}<aside class="form-panel"><h2>Read-only access</h2><p>You can read reports. Ask a workspace owner for editor access to add products or import data.</p></aside>{/if}
</div>
