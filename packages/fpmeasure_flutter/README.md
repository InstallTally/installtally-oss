# fpmeasure_flutter

For optional aggregate iOS conversion updates see [Apple quality v1](ios/QUALITY.md).
This independent integration works without Android referral mode.

Android first-open attribution for any registered fpmeasure product. Obtain all package files and product-specific initialization through MCP `get_flutter_sdk`. Add this directory as a path dependency, then call `Fpmeasure.trackFirstOpen(consentGranted: true)` after the host app's applicable consent gate, without awaiting it on the startup/UI path.

The plugin reads Google Play Install Referrer, keeps an anonymous UUID in no-backup storage, and posts only product ID, UUID and opaque referral token to the service. It stores acknowledgement only after the server confirms attribution. Call again on later consented launches to retry transient failures. Reinstalls get new no-backup state. No tracking is performed before the explicit call.

Do not pass an admin bearer, account identity, email, device advertising ID or health data. `consentGranted` must reflect the app's actual applicable consent state. iOS returns `unsupported` and uses separate App Store campaign aggregates; this package is not an iOS deferred-link matcher.

Unit tests mock the native channel. A compiled APK does not prove Play referrer delivery. Verify a fresh install from a Play test track with a test-mode campaign link before changing production ads.
