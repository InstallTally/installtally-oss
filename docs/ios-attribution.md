# Optional iOS attribution for InstallTally

The default store reports and links require no app changes. Teams that control their iOS app and an HTTPS domain can also forward copies of winning Apple postbacks. Each product keeps its own store ID, time zone and counters. Use an existing conversion manager or the Swift package below. A second conversion manager can interfere with the first.

## Data flow

1. A participating network signs an eligible ad. Confirm the network supports the selected campaign objective and placements. A tracked redirect alone does not establish eligibility.
2. The app updates Apple's conversion state. Apple decides whether to send a delayed postback and which fields to include. The winning network can receive conversion values even if the developer never configures a copy endpoint.
3. Apple's device sends the developer copy to the app owner's domain. A server-side relay forwards it to the authenticated product API. The receiver verifies the production signature and the numeric App Store ID before accepting counts.
4. The dashboard, REST report and MCP get_report expose separate daily groups. No user-level matching is performed. This does not backfill historical campaigns.

## Hosted AdAttributionKit and SKAdNetwork 4 copy endpoints

For a managed app the operator must first verify control of the App Store ID and the target workspace, get the owner's approval and set the API service's `INSTALLTALLY_IOS_BINDINGS` environment variable. Use one entry per verified app. This mapping lives exclusively in the deployment environment.

```json
{"123456789":["WORKSPACE-ID","PRODUCT-ID"]}
```

Deploy the backend first and the website proxy second. With no binding the managed endpoint returns 404. The website forwards only HTTPS POST bodies on the Apple path to the configured API. Verify that an invalid JWS at `https://installtally.com/.well-known/appattribution/report-attribution/` returns 400 with routing configured, then validate real Apple delivery before claiming coverage. Only the signed numeric app ID selects the binding. The product must still belong to that workspace and have the same App Store ID. Remove the entry and redeploy to stop receiving copies.

Set `AttributionCopyEndpoint` to `https://installtally.com` for AdAttributionKit. To receive SKAdNetwork 4 copies, also verify rejection of unsigned payloads at `https://installtally.com/.well-known/skadnetwork/report-attribution/` and set `NSAdvertisingAttributionReportEndpoint` to the same origin. SKAdNetwork 2 and 3 are unsupported. Each key replaces the previous destination for that framework in new builds. Keep the old receiver available for older builds and restore the previous key in a new build to roll back.

Preserve existing consent gates. Only a single component should update conversion values. A copy endpoint alone cannot make an ineligible ad or network send postbacks.

## Alternative owner-hosted relay for either framework

Deploy the InstallTally backend with the new route before enabling a relay. Route only HTTPS POSTs on these paths to [relay.mjs](../packages/ios-postback-relay/relay.mjs), a Fetch-compatible worker. Apple uses the registrable domain for AdAttributionKit, ignoring subdomains. Preserve existing receivers when adding routes.

- `/.well-known/appattribution/report-attribution/`
- `/.well-known/skadnetwork/report-attribution/`

Configure the server secret `INSTALLTALLY_ROUTES` as a JSON object. Map each numeric App Store ID to exactly one InstallTally product ID and the corresponding workspace write key. Generate a dedicated revocable key for each workspace. The key permits other writes in that workspace. Keep it in a server secret manager, out of the app, repository, client responses and logs. A shared domain must be operated by a trusted administrator. Separate deployments are appropriate for unrelated owners.

```json
{
  "123456789": {"product":"PRODUCT-UUID-A","key":"SERVER-ONLY-WRITE-KEY-A"},
  "987654321": {"product":"PRODUCT-UUID-B","key":"SERVER-ONLY-WRITE-KEY-B"}
}
```

Disable access and request-body logging at the edge, including IP addresses. Rate limit inbound requests and restrict forwarding to the fixed InstallTally origin. The relay uses the unverified ID only to select an allowlisted destination. It forwards the original body with fresh headers. It never follows redirects. A custom backend can POST the same JSON (maximum 16 KiB) to `https://api.installtally.com/v1/products/{product_id}/ios-postbacks` using server-side bearer authentication. HTTP 200 acknowledges receipt, including duplicates and nonwinning reports. Monitor aggregate HTTP error rates. Revoke the relay key and remove the mapping to stop forwarding.

## Configure each advertised app

Set both top-level Info.plist keys to the HTTPS origin you control. Use a valid TLS certificate.

```xml
<key>AttributionCopyEndpoint</key>
<string>https://example.org</string>
<key>NSAdvertisingAttributionReportEndpoint</key>
<string>https://example.org</string>
```

## Swift Package Manager

For iPhone and iPad on iOS 16.1 or later, choose **File → Add Package Dependencies**
in Xcode and paste `https://github.com/InstallTally/installtally-oss.git`.
Choose a reviewed commit containing the root Package.swift and select the
**InstallTally** product for your application target. Commit Package.resolved.
No semantic version is required when you pin a commit. No API key belongs in the app.

Keep one instance for the app process. This example uses UIKit lifecycle methods
in a single-scene app. Call them from your own scene delegate. In SwiftUI,
signal the first active scene and each actual return from the background.
Skip transient inactive states such as system dialogs.

```swift
import InstallTally

@MainActor
final class Acquisition {
    private let quality: AppleQuality
    private var visible = false

    init(isNewInstall: Bool) {
        quality = AppleQuality(
            enabled: [.onboarding, .returnDayOne, .trial, .paid],
            isNewInstall: isNewInstall
        )
    }

    func didBecomeActive() {
        guard !visible else { return }
        visible = true
        quality.foreground()
    }

    func didEnterBackground() { visible = false }
    func completedSetup() { quality.record(.onboarding) }
    func startedFreeTrial() { quality.record(.trial) }
    func boughtSubscription() { quality.record(.paid) }
    func endMeasurement() { quality.stop() }
}
```

Create the instance only when permitted by your measurement policy. Pass your
existing first-run flag before you mark setup complete. Pass false for upgrades
and restarts. A previously started window continues after a restart. If you
cannot distinguish an old installation from a new one, pass false. A new
SDK-specific preference cannot distinguish an upgrade. Never hard-code true.

Choose a nonempty subset of events. A first visible session records baseline 0.
Only report confirmed new trial and paid subscription events. Exclude restores.
Call stop on withdrawal or account switch. This ends measurement permanently
for this installation. The app-private UserDefaults marker, mask and last sent
value support deduplication. The next launch after 48 hours clears the event
state and retains an expired marker. Review your app's disclosures and the
[quality v1 mapping](../packages/fpmeasure_flutter/ios/QUALITY.md#read-the-report).

Use one conversion writer. The Swift package and the standalone MCP file share
the same engine. Never include both or run another conversion manager alongside.
Confirm your copy endpoints and App Store ID binding separately.

## Manual conversion mapping

For custom values, the separate [InstallTallyIOS](../packages/InstallTallyIOS)
local package remains available. Review its repository license separately.

```swift
import InstallTallyIOS

func recordFirstLaunch() async throws {
    try await Conversion.firstLaunch.submit()
}
```

Call once on first launch using the host's lifecycle. Handle errors without blocking app use. The package uses AdAttributionKit on iOS 17.4 and later and SKAdNetwork on iOS 16.1 through 17.3. Production ingestion supports AdAttributionKit and SKAdNetwork 4.0. Older signed formats and Apple development signatures are rejected. The package makes no independent network requests, reads no IDFA, stores no device identifier and never requests ATT.

First launch is the only predefined state. Apps may explicitly define a reviewed mapping with `Conversion(fine: 1, coarse: .medium)` and call `submit()` at an appropriate milestone. Keep a single monotonic mapping per app and document its effective dates. Never encode health, pregnancy, account, contact or other sensitive information. Review ad-network policies, disclosures and consent requirements before enabling even a generic milestone. No RevenueCat events are automatically forwarded.

## Interpret and verify

- Check `GET /v1/products/{product_id}/report` or MCP get_report for `ios_postbacks`. A blank list can mean no visible groups, including suppressed data. Test mode always excludes these rows.
- Dates are receipt days in the product time zone. Network source IDs can be truncated and are unrelated to store campaign tokens. Keep leading zeros. Require a verified time-bounded network mapping before assigning a campaign.
- Only window index 0 with conversion type download is a first-window download signal. Later windows, redownloads and re-engagement are separate. Never add signals to store downloads. Do not derive exact CPI, revenue, ROAS or onboarding completion from them.
- Signature verification protects attribution fields. Fine and coarse values are unsigned and can be altered in transit outside the trusted boundary. Never use them for billing. The receiver retains one product-scoped digest per postback for replay protection and aggregate counters, with no raw payload storage. Only daily groups and individual value buckets of five or more appear.
- Before rollout, build a release candidate, validate both well-known routes on the controlled domain, verify network eligibility and confirm production delivery for the intended app with a separate control app. Verify that retries leave counts unchanged. A successful build alone cannot establish Apple delivery.

See Apple's [advertised app configuration](https://developer.apple.com/documentation/adattributionkit/configuring-an-advertised-app), [AdAttributionKit verification](https://developer.apple.com/documentation/adattributionkit/verifying-a-postback), [SKAdNetwork endpoint](https://developer.apple.com/documentation/bundleresources/information-property-list/nsadvertisingattributionreportendpoint) and [SKAdNetwork verification](https://developer.apple.com/documentation/storekit/verifying-an-install-validation-postback).
