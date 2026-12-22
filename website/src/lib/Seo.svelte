<script>
  let { title, description, path = '/', noindex = false, schema = null, markdown = false } = $props();
  const origin = __SITE_ORIGIN__;
  const released = __SITE_RELEASE__;
  const socialImageAlt = 'InstallTally: Measure app installs. Skip the SDK. Completely free, aggregate by default. Built for developers and AI agents.';
  const serialized = $derived(schema ? JSON.stringify(schema).replace(/</g, '\\u003c') : '');
</script>

<svelte:head>
  <title>{title} · InstallTally</title>
  <meta name="description" content={description} />
  <link rel="canonical" href={origin + path} />
  <meta name="robots" content={noindex || !released ? 'noindex, follow' : 'index, follow'} />
  <meta property="og:type" content="website" />
  <meta property="og:site_name" content="InstallTally" />
  <meta property="og:title" content={title} />
  <meta property="og:description" content={description} />
  <meta property="og:url" content={origin + path} />
  <meta property="og:image" content={origin + '/social.png'} />
  <meta property="og:image:type" content="image/png" />
  <meta property="og:image:width" content="1200" />
  <meta property="og:image:height" content="630" />
  <meta property="og:image:alt" content={socialImageAlt} />
  <meta name="twitter:card" content="summary_large_image" />
  <meta name="twitter:image" content={origin + '/social.png'} />
  <meta name="twitter:image:alt" content={socialImageAlt} />
  {#if markdown}<link rel="alternate" type="text/markdown" href={path.slice(0, -1) + '.md'} title={title + ' (Markdown)'} />{/if}
  {#if schema}{@html '<script type="application/ld+json">' + serialized + '</script>'}{/if}
</svelte:head>

