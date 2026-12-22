"""Versioned integration files distributed through MCP; one source of truth."""

from importlib.resources import files
from pathlib import Path

FILES = [
    "pubspec.yaml",
    "lib/fpmeasure_flutter.dart",
    "android/build.gradle",
    "android/src/main/AndroidManifest.xml",
    "android/src/main/kotlin/com/fpmeasure/flutter/FpmeasurePlugin.kt",
]


def flutter_bundle(public_url, product_id):
    root = files("fpmeasure").joinpath("sdk", "flutter")
    if not root.joinpath("pubspec.yaml").is_file():
        root = Path(__file__).resolve().parents[2] / "packages/fpmeasure_flutter"
    return {
        "version": "0.1.0",
        "files": {name: root.joinpath(name).read_text() for name in FILES},
        "initialization": f"final measurement = Fpmeasure(baseUrl: Uri.parse('{public_url}'), productId: '{product_id}');\n// After the host app's applicable consent gate, without blocking UI:\nunawaited(measurement.trackFirstOpen(consentGranted: true));",
        "steps": [
            "Write files into a local fpmeasure_flutter package and add a path dependency from the host app.",
            "Inspect the app consent gate; invoke only after applicable consent. Retry on later consented launches.",
            "Run app tests, inspect native dependency/R8 requirements, and build through the native host if it embeds Flutter.",
            "Verify a real fresh Google Play test-track installation using a test-mode campaign link.",
            "Only then create a live link and migrate a controlled campaign. Retain existing Branch invite/handoff behavior.",
        ],
        "platforms": ["android"],
        "limits": [
            "iOS uses Apple campaign aggregates; this package does not implement iOS deferred attribution.",
            "Flutter tests and native compile do not prove an actual Play referrer or consent lifecycle.",
            "The same plugin supports any registered Android product; no product-specific SDK code.",
        ],
    }
