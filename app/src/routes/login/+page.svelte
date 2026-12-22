<script>let { data } = $props();</script>
<svelte:head><title>Sign in · InstallTally</title><meta name="description" content="Sign in to your private app acquisition workspace." /></svelte:head>
<section class="login-layout">
  <div class="login-intro"><p class="eyebrow">Your acquisition workspace</p><h1>See what brought<br />your app here.</h1><p>Campaign links and store reports, together.<br />No attribution SDK required.</p><div class="privacy-note"><span class="status-dot"></span> Free to use. Your workspace stays private.</div></div>
  <div class="login-form"><p class="eyebrow">Welcome to InstallTally</p><h2>Sign in to continue</h2><p>{data.connection ? 'Sign in to review your AI client’s access request. You will choose a workspace and permissions before connecting.' : 'Create a workspace for your app, or return to your reports.'}</p>
    {#if data.message}<p class="notice error" role="alert">{data.message}</p>{/if}
    <form action="/auth/start" method="POST"><button class="google-sign-in" type="submit"><img src="/google-sign-in-light.png" width="180" height="40" alt="Sign in with Google" /></button></form>
    <p class="small muted">Use your Google account to sign in or create an InstallTally account. For account recovery, use Google’s recovery process.</p>
    <p class="small muted">Google shares your email address with InstallTally. We use it for messages about your account, such as a change to our terms or a blocked link. We send news only if you turn it on.</p>
  </div>
</section>
