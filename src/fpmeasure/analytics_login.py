"""Continue with Google: the owner signs in and picks the Analytics property of the app.

It uses the Google client of InstallTally's own sign-in with one more redirect
address and one read-only scope. Google has no permission for a single property,
so the sign-in could open every property of that Google account. Only the report
of the chosen one is ever requested. The shared flow is in provider_login.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlencode

from fpmeasure.connectors.google_analytics import DIALOG, AnalyticsError, GoogleAnalyticsReader, exchange_code
from fpmeasure.maintenance import _print
from fpmeasure.oidc import _https_url
from fpmeasure.provider_login import ProviderLogin


@dataclass(frozen=True)
class AnalyticsLoginConfig:
    client_id: str
    client_secret: str = field(repr=False)
    app_origin: str
    # Until Google verifies the app for this scope, only these workspaces see the button.
    workspaces: tuple[str, ...] | None = None

    def __post_init__(self):
        if not isinstance(self.client_id, str) or not re.fullmatch(
            r"[0-9]+-[a-z0-9]+\.apps\.googleusercontent\.com", self.client_id
        ):
            raise ValueError("The Google Analytics button needs a Google OAuth client ID")
        if not isinstance(self.client_secret, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,200}", self.client_secret):
            raise ValueError("Configure the Google client secret")
        object.__setattr__(self, "app_origin", _https_url(self.app_origin, origin=True, local=True))

    @property
    def redirect_uri(self):
        return self.app_origin + "/google-analytics/callback"


class AnalyticsLogin(ProviderLogin):
    NAME, ERROR, CHOICES, NOTHING = "analytics_login", AnalyticsError, "properties", "no_properties"
    EXPIRED = "This connection attempt expired; continue with Google again"
    UNAVAILABLE = "Connecting with Google is not available for this workspace yet"
    NOT_OFFERED = "Choose one of the properties that Google listed"

    def __init__(self, connections, *, exchange=exchange_code, log=_print):
        super().__init__(connections, connections.login_config, exchange=exchange,
                         offer=lambda token: connections.login_reader(token).properties(), log=log)

    def _dialog(self, state):
        # Google returns a refresh token for certain only when it asks for consent again.
        return DIALOG + "?" + urlencode({
            "client_id": self.config.client_id, "redirect_uri": self.config.redirect_uri, "response_type": "code",
            "scope": GoogleAnalyticsReader.scope, "access_type": "offline", "prompt": "select_account consent",
            "state": state})

    def choose(self, account_id, workspace, product_id, request_id, *, property_id, expected_revision):
        return self._choose(
            account_id, workspace, product_id, request_id, property_id,
            lambda token: self.connections.connect(account_id, workspace, product_id, property_id=property_id,
                                                   credentials=None, login_token=token,
                                                   expected_revision=expected_revision))
