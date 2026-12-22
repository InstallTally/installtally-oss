<details class="provider-help" open><summary>Where do I find my Apple provider token?</summary>
  <ol><li>Open App Store Connect → Apps → your app → Analytics → Acquisition → Campaigns.</li><li>Click “+”, enter a campaign name, then copy the generated campaign link.</li><li>Copy the digits after <code>pt=</code>: in <code>?pt=123456&amp;ct=launch&amp;mt=8</code>, the provider token is <code>123456</code>.</li></ol>
  <p class="small muted">The pt value identifies your developer account and is reused across its campaigns. It is not your App Store app ID, campaign ct, or private API key. Apple does not document a public API to retrieve it. If Campaigns or “+” is missing, wait for analytics data; you can finish later. Report API setup can start without pt.</p>
  <a href="https://developer.apple.com/help/app-store-connect-analytics/acquisition/campaign-links">Apple’s campaign-link instructions ↗</a>
</details>
