"""Explain the two independent Apple setup tasks without accessing Apple."""

CAMPAIGN_HELP = (
    "https://developer.apple.com/help/"
    "app-store-connect-analytics/acquisition/campaign-links"
)
REPORT_HELP = (
    "https://developer.apple.com/documentation/"
    "appstoreconnectapi/downloading-analytics-reports"
)


def apple_setup_guidance(token_configured: bool) -> dict:
    return {
        "provider_token": {
            "status": "configured" if token_configured else "needs_campaign_link",
            "parameter": "pt",
            "lookup_api": "not_documented",
            "can_defer": True,
            "browser_fallback": False,
            "help_url": CAMPAIGN_HELP,
            "steps": [
                "Reuse a configured pt or an existing public campaign link explicitly selected by the owner.",
                "Read pt from that public link and use set_apple_provider_token; never infer it from an app ID or invent a lookup API.",
                "If no verified link is available, leave iOS campaign redirects waiting. Do not open a browser or provider console; continue report setup without pt.",
            ],
            "owner_reference_steps": [
                "Open App Store Connect > Apps > your app > Analytics > Acquisition > Campaigns.",
                "Click + and enter a campaign name to generate an App Store campaign link.",
                "Copy the digits after pt= from that generated link, or share the public link with your agent. Do not copy the illustrative token below.",
                "If Campaigns or + is missing, wait until Apple has analytics data. Continue app registration and report setup without this token.",
            ],
            "example_link": "https://apps.apple.com/app/id123456789?pt=123456&ct=example&mt=8",
            "scope": "Public developer-account tag, reused across campaigns in that account; not an API key, app ID or campaign ct.",
            "save_tool": "set_apple_provider_token",
        },
        "reports": {
            "api": "App Store Connect Analytics Reports API",
            "provider_token_required": False,
            "setup_transport": "private_mcp_companion",
            "requires_existing_oauth_owner": True,
            "requires_enabled_private_setup": True,
            "browser_fallback": False,
            "setup_tools": [
                "begin_provider_setup",
                "prepare_provider_handoff",
                "advance_provider_setup",
            ],
            "help_url": REPORT_HELP,
            "key_role": "Sales and Reports",
            "request_type": "ONGOING",
            "request_creation_role": "Admin",
            "campaign_report": "App Store Downloads Detailed",
            "campaign_dimension": "Campaign",
            "campaign_parameter": "ct",
            "provider_access_check": "not_performed_by_guidance",
            "steps": [
                "Load the official setup-app-store-reports skill. Reuse existing OAuth owner authorization and matching sources; missing authority or server tools is an explicit blocker, without browser fallback.",
                "Use begin_provider_setup and the official local MCP companion to transfer an explicitly selected Sales and Reports reader file through a recipient-encrypted handoff. Raw keys and plaintext upload capabilities never enter model context or remote MCP arguments.",
                "If the initial ONGOING request is missing, use explicitly approved local Admin bootstrap through the companion. Keep the Admin key local and separate from the permanent reader.",
                "Use advance_provider_setup to discover the active request and App Store Downloads Detailed/DAILY automatically. Retain the encrypted server reader. If the server exposes background_setup, use set_provider_setup_background with the current revision and explicit durable owner consent to continue after the client closes. Otherwise resume explicitly later. Never invent identifiers or counts.",
                "Read source, worker, job and actual report evidence through MCP. A saved key or queued job is not verified access. The first requested Apple reports can take 1–2 days.",
            ],
            "limitations": "Campaign is the ct value, not pt. Keep download types separate; detailed reports apply privacy protections. Missing or suppressed counts remain unknown.",
        },
    }
