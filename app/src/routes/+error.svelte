<script>
  import { page } from '$app/state';
</script>
<svelte:head><title>Request unavailable · InstallTally</title></svelte:head>
<section class="empty-state"><p class="eyebrow">Request unavailable · {page.status}</p><h1>We couldn’t show this page.</h1><p>{page.error?.message ?? 'Please try again.'}</p><a class="button" href="/">Back to workspaces</a></section>
