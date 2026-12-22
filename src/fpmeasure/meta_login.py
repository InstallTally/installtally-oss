"""Connect with Facebook: the customer signs in at Meta and picks an ad account.

InstallTally owns one Meta app. Its Facebook Login for Business configuration
decides the permissions (ads_read) and returns a token limited to the assets the
customer selected. The shared flow is in provider_login.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlencode

from fpmeasure.connectors.meta import DIALOG, MetaError, exchange_code, list_ad_accounts
from fpmeasure.maintenance import _print
from fpmeasure.oidc import _https_url
from fpmeasure.provider_login import ProviderLogin


@dataclass(frozen=True)
class MetaLoginConfig:
    app_id: str
    app_secret: str = field(repr=False)
    config_id: str
    app_origin: str
    # Until Meta approves the app for everyone, only these workspaces see the button.
    workspaces: tuple[str, ...] | None = None

    def __post_init__(self):
        for name in ("app_id", "config_id"):
            value = getattr(self, name)
            if not isinstance(value, str) or not re.fullmatch(r"[0-9]{5,25}", value):
                raise ValueError("Configure the numeric Meta app and login configuration IDs")
        if not isinstance(self.app_secret, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,200}", self.app_secret):
            raise ValueError("Configure the Meta app secret")
        object.__setattr__(self, "app_origin", _https_url(self.app_origin, origin=True, local=True))

    @property
    def redirect_uri(self):
        return self.app_origin + "/meta/callback"


class MetaLogin(ProviderLogin):
    NAME, ERROR, CHOICES, NOTHING = "meta_login", MetaError, "accounts", "no_accounts"
    EXPIRED = "This connection attempt expired; connect with Facebook again"
    UNAVAILABLE = "Connecting with Facebook is not available for this workspace yet"
    NOT_OFFERED = "Choose one of the ad accounts you selected at Meta"

    def __init__(self, connections, config, *, exchange=exchange_code, list_accounts=list_ad_accounts,
                 log=_print):
        super().__init__(connections, config, exchange=exchange, offer=list_accounts, log=log)

    def _dialog(self, state):
        return DIALOG + "?" + urlencode({
            "client_id": self.config.app_id, "config_id": self.config.config_id,
            "redirect_uri": self.config.redirect_uri, "response_type": "code",
            "override_default_response_type": "true", "state": state})

    accounts = ProviderLogin.choices

    def choose(self, account_id, workspace, product_id, request_id, *, ad_account_id, expected_revision):
        return self._choose(
            account_id, workspace, product_id, request_id, ad_account_id,
            lambda token: self.connections.connect(account_id, workspace, product_id, ad_account_id=ad_account_id,
                                                   access_token=token, expected_revision=expected_revision))
