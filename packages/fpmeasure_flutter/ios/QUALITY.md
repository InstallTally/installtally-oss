# Apple quality v1

Opt in per app. In authenticated MCP call `get_ios_quality_kit` with
`{"product_id":"YOUR_PRODUCT","events":["onboarding","returnDayOne"]}`.
The tool returns source, a license, instructions and an initializer. It changes
no settings. Select any nonempty subset of onboarding, returnDayOne, trial and paid.
The build controls the allowed events. Changing them requires another release.

For native Swift use the returned `swift_package.url` with Xcode, link the
`InstallTally` product and import InstallTally. Use `swift_package.initialization`
with your own first-run flag. See the [Swift package guide](https://github.com/InstallTally/installtally-oss/blob/main/docs/ios-attribution.md#swift-package-manager).
The standalone instructions below are for hosts integrating the source directly.
Choose exactly one method.

1. Review the disclosure to ad networks and your consent policy. Even without
   identifiers the network can learn these values. Never encode health, account
   or demographic information. Check for other conversion writers first.
2. Confirm your App Store ID is bound to the right InstallTally product on the
   receiver. Set both AttributionCopyEndpoint and NSAdvertisingAttributionReportEndpoint
   in the shipping Info.plist to your receiver origin (hosted service
   `https://installtally.com`). Verify eligibility separately with the ad network.
3. Add InstallTallyQuality.swift to the iOS app target and retain LICENSE.
   Instantiate once before Flutter starts. Use the main thread.

```swift
// App delegate property
private var quality: InstallTallyQuality?

// At launch on iOS 16.1 or later
if #available(iOS 16.1, *) {
    quality = InstallTallyQuality(enabled: [.onboarding, .returnDayOne])
    // Flutter only, after starting the engine
    // quality?.bind(to: flutterEngine.binaryMessenger)
}
```

4. Connect your verified consent state on each launch. Call
   `quality?.consent(true)` on grant and `quality?.consent(false)` on denial,
   revocation or account change. Wait while unknown. Signal foreground on the
   first visible session even if consent is still unknown. No update occurs
   until both consent and a visible session are present. Never signal foreground
   for a silent push. A grant allows baseline 0.
   Revocation cannot recall earlier updates. Call `quality?.record(.onboarding)`
   after successful setup within 24 hours, `quality?.foreground()` on actual
   background returns as well, and optionally record .trial or .paid on confirmed
   new subscriptions only. Flutter uses the channel `installtally/quality-v1`
   with argument-free methods allow, deny, onboarding, foreground, trial, paid.
5. The clock starts on first integration launch. Existing flutter.* defaults
   suppress upgrades heuristically. Native hosts must exclude existing installs
   using their own migration state. Check your privacy manifest for UserDefaults.
   Test fresh installs, upgrades, withdrawal, and a supported signed ad before
   making decisions. An API success does not establish a delivered postback.

## Read the report

Use only known v1 traffic in the first window (window_index 0). The client stops
after 48 hours. Day-one return means reopening between 24 and 48 hours.
In get_report → ios_postbacks → unsigned_values, decode fine values using
`QualityValue.events(fine:)`. Each row includes all retained milestones.

| Fine | Events |
| --- | --- |
| 0 | baseline |
| 1 | onboarding |
| 2 | return |
| 3 | trial |
| 4 | paid |
| 5 | onboarding + return |
| 6 | onboarding + trial |
| 7 | return + trial |
| 8 | onboarding + paid |
| 9 | return + paid |
| 10 | trial + paid |
| 11 | onboarding + return + trial |
| 12 | onboarding + return + paid |
| 13 | onboarding + trial + paid |
| 14 | return + trial + paid |
| 15 | all four |

Coarse low means no recorded onboarding, medium means onboarding, high means
onboarding plus trial or paid. With onboarding disabled all coarse values are low.
Apple may hide values. Groups and individual buckets below five are suppressed.
Keep missing evidence unknown. Values are unsigned and do not prove revenue.
Receipt dates can lag. Do not equate network source identifiers with tracking
links, join to individuals or divide total campaign spend by partial counts.
