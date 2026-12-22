"""Meta Ads insights → spend rows (spend, impressions, link clicks per ad/day).

Accepts Graph API insights rows (`spend`, `inline_link_clicks`) and the Meta
Ads MCP shape (`amount_spent: {value}`, `link_click`, or the whole
`{"ad_entities": "<json string>"}` payload). Meta's own install counts are
deliberately ignored: for an app in a restricted health category they are
missing in the EU, and installs come from first-party outcomes instead.
"""

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import date

from fpmeasure.model import SpendRow


def _number(value) -> float:
    if isinstance(value, dict):
        value = value.get("value")
    return float(value) if value not in (None, "") else 0.0


def parse_insights(rows) -> list[SpendRow]:
    if isinstance(rows, dict):
        rows = rows.get("ad_entities", rows.get("data", []))
    if isinstance(rows, str):
        rows = json.loads(rows)

    return [
        SpendRow(
            day=date.fromisoformat(row["date_start"]),
            channel="meta",
            campaign=row.get("campaign_name"),
            ad=row.get("ad_name") or row.get("name"),
            spend=_number(row.get("spend", row.get("amount_spent"))),
            impressions=int(_number(row.get("impressions"))),
            clicks=int(_number(row.get("inline_link_clicks", row.get("link_click")))),
            platform_installs=None,
        )
        for row in rows
        if row.get("date_start")
    ]


def fetch_ad_insights(
    *, access_token: str, ad_account_id: str, campaign_id: str, since: date, until: date
) -> list[SpendRow]:
    """Graph API insights per ad and day; the token needs ads_read."""
    query = urllib.parse.urlencode(
        {
            "level": "ad",
            "fields": "campaign_name,ad_name,spend,impressions,inline_link_clicks",
            "time_increment": "1",
            "time_range": json.dumps(
                {"since": since.isoformat(), "until": until.isoformat()}
            ),
            "filtering": json.dumps(
                [{"field": "campaign.id", "operator": "EQUAL", "value": campaign_id}]
            ),
            "limit": "500",
            "access_token": access_token,
        }
    )
    url = f"https://graph.facebook.com/v21.0/act_{ad_account_id}/insights?{query}"
    rows: list[dict] = []
    while url:
        with urllib.request.urlopen(url, timeout=60) as response:
            page = json.load(response)
        rows.extend(page.get("data", []))
        url = page.get("paging", {}).get("next")
    return parse_insights(rows)


GRAPH = "https://graph.facebook.com/v27.0/"
DIALOG = "https://www.facebook.com/v27.0/dialog/oauth"
# Meta leaves archived and deleted ads out of a list unless every wanted status is named.
AD_STATES = ("ACTIVE", "PAUSED", "DELETED", "PENDING_REVIEW", "DISAPPROVED", "PREAPPROVED", "PENDING_BILLING_INFO",
             "CAMPAIGN_PAUSED", "ARCHIVED", "ADSET_PAUSED", "IN_PROCESS", "WITH_ISSUES")


class MetaError(ValueError):
    """Safe failure: a code, never the token or a response body."""

    def __init__(self, code="invalid"):
        super().__init__("Meta request failed: " + code)
        self.code = code


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib would forward the Authorization header to the redirect target."""

    def redirect_request(self, *args, **kwargs):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _open(request, timeout):
    return _OPENER.open(request, timeout=timeout)


def _error_code(error):
    """Classify a Graph API failure by status and its numeric error code only."""
    try:
        code = json.loads(error.read(65536))["error"]["code"]
    except (ValueError, KeyError, TypeError, OSError):
        code = None
    if code in (4, 17, 32, 613) or (isinstance(code, int) and 80000 <= code < 80100):
        return "rate_limited"
    if error.code == 401 or code in (10, 102, 190) or (isinstance(code, int) and 200 <= code < 300):
        return "auth"
    return "transport" if error.code >= 500 or error.code == 429 else "invalid"


def _graph(url, token, opener):
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.netloc != "graph.facebook.com":
        raise MetaError("invalid")
    # Paging links can repeat the token; it belongs in the header only.
    query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True) if k != "access_token"]
    url = urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))
    request = urllib.request.Request(url, headers={"Authorization": "Bearer " + token} if token else {})
    try:
        with opener(request, timeout=30) as response:
            return json.loads(response.read(4 * 1024 * 1024))
    except urllib.error.HTTPError as error:
        raise MetaError(_error_code(error)) from None
    except (OSError, TimeoutError):
        raise MetaError("transport") from None
    except ValueError:
        raise MetaError("invalid") from None


def check_account(ad_account_id, token, *, opener=_open):
    """The ad account's currency, which also proves the token can read it."""
    data = _graph(f"{GRAPH}act_{ad_account_id}?fields=currency", token, opener)
    currency = data.get("currency") if isinstance(data, dict) else None
    if not isinstance(currency, str) or len(currency) != 3 or not currency.isupper():
        raise MetaError("invalid")
    return currency


def exchange_code(config, code, *, opener=_open):
    """Trade the login code for the customer's token; Meta documents this call as GET."""
    query = urllib.parse.urlencode({
        "client_id": config.app_id, "client_secret": config.app_secret,
        "redirect_uri": config.redirect_uri, "code": code,
    })
    data = _graph(f"{GRAPH}oauth/access_token?{query}", None, opener)
    token = data.get("access_token") if isinstance(data, dict) else None
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_|.-]{30,1000}", token):
        raise MetaError("invalid")
    return token


def _pages(url, token, opener, limit):
    """Rows of a Graph API list, following its paging links."""
    for _ in range(limit):
        page = _graph(url, token, opener)
        yield from page.get("data", [])
        url = (page.get("paging") or {}).get("next")
        if not url:
            return


def list_ad_accounts(token, *, opener=_open):
    """The ad accounts the customer shared in the login dialog, sorted by name."""
    found = {}
    for row in _pages(f"{GRAPH}me/adaccounts?fields=account_id,name,currency&limit=100", token, opener, 10):
        account, currency = str(row.get("account_id", "")), row.get("currency")
        if re.fullmatch(r"[1-9][0-9]{4,19}", account) and isinstance(currency, str):
            found[account] = {"id": account, "name": str(row.get("name") or account)[:200], "currency": currency}
    return sorted(found.values(), key=lambda a: (a["name"], a["id"]))


def fetch_link_spend(ad_account_id, token, since, until, *, opener=_open):
    """Spend and link clicks per ad and day, with each ad's destination link and platform."""
    currency = check_account(ad_account_id, token, opener=opener)
    query = urllib.parse.urlencode({
        "level": "ad", "fields": "ad_id,spend,inline_link_clicks", "time_increment": "1", "limit": "500",
        "time_range": json.dumps({"since": since.isoformat(), "until": until.isoformat()}),
    })
    insights = list(_pages(f"{GRAPH}act_{ad_account_id}/insights?{query}", token, opener, 40))
    try:
        spent = [
            (date.fromisoformat(r["date_start"]).isoformat(), str(r["ad_id"]), float(r.get("spend") or 0),
             int(float(r.get("inline_link_clicks") or 0)))
            for r in insights
        ]
    except (KeyError, ValueError, TypeError):
        raise MetaError("invalid") from None
    spent = [r for r in spent if r[2] > 0 and r[1].isdigit()]
    ads, ids = {}, sorted({r[1] for r in spent})
    fields = "creative{link_url,object_story_spec,asset_feed_spec{link_urls}},adset{targeting{user_os}}"
    for start in range(0, len(ids), 50):
        query = urllib.parse.urlencode({
            "fields": "id," + fields, "limit": "50",
            "filtering": json.dumps([
                {"field": "id", "operator": "IN", "value": ids[start:start + 50]},
                {"field": "effective_status", "operator": "IN", "value": AD_STATES},
            ]),
        })
        page = _pages(f"{GRAPH}act_{ad_account_id}/ads?{query}", token, opener, 50)
        ads.update({str(ad.get("id")): ad for ad in page})
    rows = []
    for day, ad_id, spend, clicks in sorted(spent):
        ad = ads.get(ad_id) or {}
        creative = ad.get("creative") or {}
        links = [u.get("website_url") for u in (creative.get("asset_feed_spec") or {}).get("link_urls") or []]
        story = creative.get("object_story_spec") or {}
        action = ((story.get("video_data") or {}).get("call_to_action") or {}).get("value") or {}
        links += [(story.get("link_data") or {}).get("link"), action.get("link"), creative.get("link_url")]
        systems = ((ad.get("adset") or {}).get("targeting") or {}).get("user_os") or []
        kinds = {"android" if str(s).lower().startswith("android") else "ios" if str(s).lower().startswith("ios") else ""
                 for s in systems}
        rows.append({
            "day": day, "ad_id": ad_id, "spend": round(spend, 2), "clicks": clicks,
            "platform": kinds.pop() if len(kinds) == 1 else "",
            "link_url": next((u for u in links if isinstance(u, str) and u), ""), "currency": currency,
        })
    return rows
