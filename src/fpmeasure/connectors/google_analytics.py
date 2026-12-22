"""Android first opens per campaign from the Google Analytics Data API, read-only.

One report of one property: new users per day for the campaigns named by the
caller. It uses the bounded transport of the Google Play downloader with
Analytics' read-only scope, and reads as a service account or, after the owner
continued with Google, with that sign-in. Only then it also lists properties.
"""

from __future__ import annotations

import json
import re
from datetime import datetime

import httpx
from google.auth.credentials import TokenState
from google.auth.exceptions import GoogleAuthError
from google.oauth2.credentials import Credentials as UserCredentials

from fpmeasure.connectors.google_play_download import (
    TOKEN_URI,
    DownloadError,
    GooglePlayDownloader,
    _AuthRequest,
    _json,
    _status,
)
from fpmeasure.service import ServiceError

DIALOG = "https://accounts.google.com/o/oauth2/v2/auth"
MAX_ROWS, MAX_REPORT, MAX_ERROR, MAX_PAGES = 100_000, 32 * 1024 * 1024, 65536, 10
PROPERTY_ID = r"[1-9][0-9]{4,19}"


class AnalyticsError(ServiceError):
    def __init__(self, code):
        self.code = code
        super().__init__(f"Google Analytics report failed: {code}")


def _turned_off(response):
    """Google answers 403 both without access and with its Data API switched off; only the reason differs."""
    data = b""
    for chunk in response.iter_raw():
        data += chunk
        if len(data) > MAX_ERROR:
            return False
    try:
        return any(d.get("reason") == "SERVICE_DISABLED" for d in json.loads(data)["error"]["details"])
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return False


def exchange_code(config, code, *, transport=None):
    """Trade the one-time code of a sign-in for a refresh token that may read Analytics."""
    try:
        with httpx.Client(transport=transport, trust_env=False, follow_redirects=False, timeout=10) as client:
            response = client.post(TOKEN_URI, data={
                "grant_type": "authorization_code", "client_id": config.client_id, "client_secret": config.client_secret,
                "redirect_uri": config.redirect_uri, "code": code})
        _status(response.status_code, token=True)
        answer = _json(response.content)
    except httpx.HTTPError:
        raise AnalyticsError("network") from None
    except DownloadError as error:
        raise AnalyticsError(error.code) from None
    # The owner can sign in and still leave the permission out.
    if GoogleAnalyticsReader.scope not in str(answer.get("scope", "")).split():
        raise AnalyticsError("not_granted")
    token = answer.get("refresh_token")
    if not isinstance(token, str) or not re.fullmatch(r"[!-~]{10,2048}", token):
        raise AnalyticsError("invalid_response")
    return token


class GoogleAnalyticsReader(GooglePlayDownloader):
    scope = "https://www.googleapis.com/auth/analytics.readonly"

    def _open(self, info):
        if isinstance(info, dict) and info.get("type") == "authorized_user":
            try:
                return UserCredentials.from_authorized_user_info(info, [self.scope])
            except ValueError:
                raise DownloadError("configuration") from None
        return super()._open(info)

    def _check(self, response, token):
        if response.status_code == 403 and not token and _turned_off(response):
            raise DownloadError("api_disabled")
        super()._check(response, token)

    def first_opens(self, property_id, campaigns, since, until):
        """New Android users per day for exactly these campaigns, with the property's time zone."""
        if not isinstance(property_id, str) or not re.fullmatch(PROPERTY_ID, property_id) or not campaigns or since > until:
            raise AnalyticsError("configuration")
        body = {
            "dateRanges": [{"startDate": since.isoformat(), "endDate": until.isoformat()}],
            "dimensions": [{"name": "date"}, {"name": "firstUserCampaignName"}],
            "metrics": [{"name": "newUsers"}],
            "dimensionFilter": {"andGroup": {"expressions": [
                {"filter": {"fieldName": "platform", "stringFilter": {"matchType": "EXACT", "value": "Android"}}},
                {"filter": {"fieldName": "firstUserCampaignName",
                            "inListFilter": {"values": list(campaigns), "caseSensitive": True}}},
            ]}},
            "limit": str(MAX_ROWS),
        }
        try:
            data = self._ask("POST", f"https://analyticsdata.googleapis.com/v1beta/properties/{property_id}:runReport",
                             self.monotonic() + 60, content=json.dumps(body).encode(),
                             headers={"Content-Type": "application/json"})
            return self._read(_json(data), set(campaigns), since, until)
        except DownloadError as error:
            raise self._failure(error) from None

    def properties(self):
        """Every property this identity can open, with the name of its Analytics account."""
        found, query, deadline = {}, {"pageSize": "200"}, self.monotonic() + 45
        try:
            for _ in range(MAX_PAGES):
                page = _json(self._ask("GET", "https://analyticsadmin.googleapis.com/v1beta/accountSummaries",
                                       deadline, params=query))
                for account in page.get("accountSummaries", []):
                    for item in account.get("propertySummaries", []):
                        property_id = item["property"].removeprefix("properties/")
                        if re.fullmatch(PROPERTY_ID, property_id):
                            found[property_id] = {
                                "id": property_id, "name": str(item.get("displayName") or property_id)[:200],
                                "account": str(account.get("displayName") or "")[:200]}
                if not page.get("nextPageToken"):
                    break
                query["pageToken"] = str(page["nextPageToken"])
        except DownloadError as error:
            raise self._failure(error) from None
        except (TypeError, KeyError, AttributeError):
            raise AnalyticsError("invalid_response") from None
        return sorted(found.values(), key=lambda p: (p["account"].casefold(), p["name"].casefold(), p["id"]))

    @staticmethod
    def _failure(error):
        # A missing address is not a report that is still on its way.
        return AnalyticsError("invalid_response" if error.code == "report_not_ready" else error.code)

    def _ask(self, method, url, deadline, *, headers=None, **kwargs):
        with self.lock, httpx.Client(
            transport=self.transport, trust_env=False, follow_redirects=False, timeout=5
        ) as client:
            auth = _AuthRequest(self, client, deadline)
            if self.credentials.token_state is not TokenState.FRESH:
                try:
                    self.credentials.refresh(auth)
                except GoogleAuthError:
                    raise auth.error or DownloadError("authentication") from None
            data, _ = self._request(
                client, method, url, deadline=deadline, maximum=MAX_REPORT,
                headers={"Authorization": "Bearer " + self.credentials.token} | (headers or {}), **kwargs,
            )
            return data

    @staticmethod
    def _read(report, campaigns, since, until):
        """Accept the whole report in the requested shape, or none of it."""
        try:
            rows, zone = report.get("rows", []), report["metadata"]["timeZone"]
            if (
                [d["name"] for d in report["dimensionHeaders"]] != ["date", "firstUserCampaignName"]
                or [m["name"] for m in report["metricHeaders"]] != ["newUsers"]
                or report.get("rowCount", 0) != len(rows)
                or not re.fullmatch(r"[A-Za-z0-9_+/-]{1,64}", zone)
            ):
                raise ValueError()
            found = {}
            for row in rows:
                (day, campaign), (users,) = ([v["value"] for v in row[k]] for k in ("dimensionValues", "metricValues"))
                day = datetime.strptime(day, "%Y%m%d").date()
                if (
                    campaign not in campaigns or not since <= day <= until or (day, campaign) in found
                    or not re.fullmatch(r"0|[1-9][0-9]{0,8}", users)
                ):
                    raise ValueError()
                found[day, campaign] = int(users)
        except (ValueError, TypeError, KeyError, AttributeError):
            raise DownloadError("invalid_response") from None
        return {"time_zone": zone, "rows": [
            {"day": day.isoformat(), "campaign": campaign, "users": users} for (day, campaign), users in sorted(found.items())]}
