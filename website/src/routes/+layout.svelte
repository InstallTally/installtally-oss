<script>
  import '@fontsource-variable/manrope';
  import '../style.css';
  let { children } = $props();
</script>

<a class="skip-link" href="#main">Skip to content</a>
<header class="site-header wrap">
  <a class="wordmark" href="/" aria-label="InstallTally home"><span class="brand-icon" aria-hidden="true"><i></i><i></i><i></i></span>InstallTally<span class="brand-dot">.</span></a>
  <nav aria-label="Main navigation">
    <a href="/how-it-works/">How it works</a>
    <a href="/privacy/">Privacy</a>
    <a href="/docs/">Docs</a>
    <a href="/pricing/">Free pricing</a>
  </nav>
  <div class="header-actions">
    <a class="github-link" href="https://github.com/InstallTally/installtally-oss" aria-label="InstallTally on GitHub">
      <img src="/github.svg" alt="" width="22" height="22" />
    </a>
    <a class="button button-small" href="https://app.installtally.com/login">Get started <span aria-hidden="true">↗</span></a>
  </div>
</header>

<main id="main">{@render children()}</main>

<footer class="site-footer wrap">
  <div class="footer-intro">
    <a class="wordmark" href="/">InstallTally<span class="brand-dot">.</span></a>
    <p>Measure growth.<br />Leave people out of it.</p>
    <span class="small muted">Free app acquisition measurement.</span>
  </div>
  <div><h2>Product</h2><a href="/how-it-works/">How it works</a><a href="/demo/">Sample report</a><a href="/pricing/">Completely free</a><a href="/privacy/">Privacy approach</a><a href="/terms/">Terms of Service</a></div>
  <div><h2>Developers</h2><a href="/docs/quickstart/">Quickstart</a><a href="/docs/mcp/">MCP documentation</a><a href="/docs/api/">API reference</a><a href="/docs/security/">Security</a><a href="https://github.com/InstallTally/installtally-oss">Open source on GitHub</a></div>
  <div><h2>Learn</h2><a href="/guides/measure-app-installs-without-sdk/">Measure without an SDK</a><a href="/guides/google-play-install-clicks-vs-acquisitions/">Google Play metrics</a><a href="/guides/app-store-campaign-measurement/">App Store campaigns</a><a href="/llms.txt">Documentation for AI</a></div>
  <div class="footer-bottom"><span>© 2026 MYMOBI Roman Barzyczak</span><a href="mailto:hello@installtally.com">hello@installtally.com</a><span>Aggregate by default. No attribution SDK.</span></div>
</footer>

