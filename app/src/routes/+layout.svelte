<script>
  import '@fontsource-variable/manrope';
  import '../style.css';
  let { data, children } = $props();
</script>

<svelte:head><meta name="robots" content="noindex, nofollow" /></svelte:head>
<a class="skip" href="#main">Skip to content</a>
<div class="app-shell">
  <header class="app-header">
    <a href="/" class="wordmark" aria-label="InstallTally workspaces"><span class="brand-bars" aria-hidden="true"><i></i><i></i><i></i></span>InstallTally<span class="dot">.</span></a>
    <nav aria-label="Main navigation">
      {#if data.signedIn}
        <a href="/">Workspaces</a>
        <a href="/connections">AI connections</a>
        <form action="/auth/logout" method="POST"><input type="hidden" name="_csrf" value={data.csrf} /><button class="text-button">Sign out</button></form>
      {/if}
      {#if data.website}<a href={`${data.website}/docs/`}>Documentation ↗</a>{/if}
    </nav>
  </header>
  <main id="main">{@render children()}</main>
  <footer class="app-footer"><span>Free app acquisition measurement.</span><a href="mailto:hello@installtally.com">Contact support</a><span>Aggregate by default. No attribution SDK.</span></footer>
</div>
