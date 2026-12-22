<script>
  /**
   * Ad spend next to everything one store reports for the same days. The store does not say
   * which installs came from an ad, so the numbers are limits: the ads cannot have done better.
   */
  let { item, platform } = $props();
  const android = $derived(platform === 'android');
  const store = $derived(android ? 'Google Play' : 'the App Store');
  const reporter = $derived(android ? 'Google Play' : 'Apple');
  const unit = $derived(android ? 'acquisitions' : 'first-time downloads');
  const one = $derived(android ? 'acquisition' : 'download');
  const whole = (/** @type {number} */ value) => new Intl.NumberFormat('en', { maximumFractionDigits: 0 }).format(value);
  const money = (/** @type {number} */ value) => new Intl.NumberFormat('en', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(value);
  const percent = (/** @type {number} */ ratio) => new Intl.NumberFormat('en', { style: 'percent', maximumFractionDigits: 0 }).format(ratio);
  const leftOut = $derived((item.spend ?? 0) - (item.matched_spend ?? 0));
</script>

<h4>Ad spend and return</h4>
{#if item.status === 'ok'}
  <p class="small muted">Ad days covered by {reporter}’s reports so far: {item.ad_days} ({item.ad_days > 1 ? `${item.first_day} to ${item.last_day}` : item.first_day}).{leftOut >= 0.01 ? ` Another ${money(leftOut)} ${item.currency} of ad spend is on days without a complete report, so it is left out.` : ''}</p>
  <dl class="report-summary store-summary spend-return">
    <div><dt>Ad spend</dt><dd>{money(item.matched_spend)} {item.currency}</dd></div>
    <div><dt>Cost per {one} from an ad</dt><dd><small>{item.installs_lower_bound ? 'about' : 'at least'}</small> {money(item.cost_per_install)} {item.currency}</dd></div>
    <div><dt>Return on ad spend so far</dt>{#if item.roas != null}<dd><small>at most</small> {percent(item.roas)}</dd>{:else}<dd class="hidden-count">Unknown</dd>{/if}</div>
  </dl>
  <p>{android ? 'Google Play' : 'The App Store'} does not say which of the {whole(item.installs)} {unit} came from an ad. {item.roas != null ? 'Both figures assume' : 'The cost assumes'} that all of them did. For example, if ads brought half of them{item.roas != null ? ', and those people paid like the rest' : ''}, each cost {item.installs_lower_bound ? 'about ' : ''}{money(item.cost_per_install * 2)} {item.currency}{item.roas != null ? ` and the return is about ${percent(item.roas / 2)}` : ''}. The real share is unknown and may be lower.{item.installs_lower_bound ? ` Some ${unit} are missing from the report, so even this lowest possible cost is approximate.` : ''}</p>
  {#if item.installs_per_day_before != null}<p>The app averaged {whole(item.installs_per_day)} {one}s a day on these days and {whole(item.installs_per_day_before)} a day in the {item.days_before} days before. This does not show how many the ads brought. Other ads, a holiday or a store feature can change {one}s too.</p>{/if}
  {#if item.revenue_status === 'ok'}
    <p>People who downloaded the app on these days brought you {money(item.revenue)} {item.currency}{item.exchange_rate ? ` (${money(item.revenue_usd)} USD)` : ''} by <span class="nowrap">{item.revenue_through}</span>, after Apple’s commission and tax. Payments count for 30 days after each download, so the return can rise until then. {item.roas < 1 ? 'Even if every download came from an ad, the ads have not paid for themselves yet.' : `This does not prove that the ads paid for themselves. They did only if the people who came from an ad paid at least ${money(item.matched_spend)} ${item.currency} of this money.`}</p>
  {:else if android}<p>The return is unknown because Google Play does not say when a buyer installed the app.</p>
  {:else if item.revenue_status === 'exchange_rate_unknown'}<p>The return is unknown: these downloads brought {money(item.revenue_usd)} USD, but there is no exchange rate to {item.currency}.</p>
  {:else if item.revenue_status === 'starts_later'}<p>The return is unknown: Apple’s purchases report starts on {item.revenue_from}, after these ads did. Choose dates from that day to see it.</p>
  {:else if item.revenue_status === 'incomplete_report'}<p>The return is unknown: InstallTally could not read one of Apple’s purchases reports for these days.</p>
  {:else if item.revenue_status === 'not_reported_yet'}<p>The return is unknown: Apple has not reported purchases for all of these days yet.</p>
  {:else}<p>The return is unknown: no App Store purchases report has been imported yet.</p>{/if}
{:else if item.status === 'not_reported_yet'}<p>You spent {money(item.spend)} {item.currency} on {android ? 'Android' : 'iOS'} ads. {reporter} has not reported those days yet.</p>
{:else if item.status === 'hidden_counts'}<p>You spent {money(item.matched_spend)} {item.currency} on {android ? 'Android' : 'iOS'} ads on the days {reporter} has reported, but {reporter} hides small numbers and did not say how many {unit} there were. The cost and return are unknown.</p>
{:else if item.status === 'no_installs'}<p>You spent {money(item.matched_spend)} {item.currency} on {android ? 'Android' : 'iOS'} ads on {item.ad_days > 1 ? `${item.ad_days} days from ${item.first_day} to ${item.last_day}` : item.first_day}. The report from {store} shows no {unit} then.</p>
{:else if item.status === 'mixed_currencies'}<p>Ad spend on these dates is in more than one currency, so there is no single cost or return.</p>
{:else if item.status === 'overlapping_spend_sources'}<p>Spend for the same ads and day came from more than one source ({item.spend_sources.join(', ')}), so the same money may be counted twice. Keep one source to see the cost and return.</p>{/if}

<style>
  p { max-width: 60ch; margin: 0 0 10px; }
  .spend-return { margin: 14px 0 18px; }
</style>
