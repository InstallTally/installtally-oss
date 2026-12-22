<script>
  import { page } from '$app/state';
</script>
<svelte:head><title>Page not found · InstallTally</title><meta name="robots" content="noindex" /></svelte:head>
<section class="wrap error-page"><p class="eyebrow">{page.status}</p><h1>{page.status === 404 ? 'This page isn’t here.' : 'Something went wrong.'}</h1><p>Find your way back to the product or documentation.</p><a href="/" class="button">Back to InstallTally</a><a href="/docs/" class="text-link">Read the docs →</a></section>

