"""Canonical OAuth stays bound while explicitly configured legacy hosts survive."""

import json
import sys

import pytest
from starlette.testclient import TestClient

from fpmeasure.accounts import Accounts
from fpmeasure.oauth import OAuthServer
from fpmeasure.oauth_grants import READ, OAuthGrants
from fpmeasure.server import create_app, main
from fpmeasure.service import Service

ORIGIN = "https://api.example.test"
LEGACY = "legacy.up.railway.app"
HEALTH = "healthcheck.railway.app"
SECRET = "synthetic-legacy-host-bearer"


def test_entrypoint_accepts_explicit_alias_without_accepting_arbitrary_hosts(
    tmp_path, monkeypatch
):
    config = tmp_path / "runtime.json"
    config.write_text(
        json.dumps(
            {
                "db_path": str(tmp_path / "live.sqlite"),
                "public_url": ORIGIN,
                "credentials": {SECRET: "fixture"},
                "public_host_aliases": [LEGACY, HEALTH],
            }
        )
    )
    config.chmod(0o600)
    monkeypatch.setattr(sys, "argv", ["fpmeasure-service", "--config", str(config)])

    def serve(app, **kwargs):
        with TestClient(app, base_url="https://" + LEGACY) as client:
            assert client.get("/health").status_code == 200
            assert (
                client.get(
                    "/v1/products", headers={"Authorization": "Bearer " + SECRET}
                ).status_code
                == 200
            )
            assert client.get("https://unlisted.example.test/health").status_code == 400
            assert client.get("https://" + HEALTH + "/health").status_code == 200
            assert (
                client.get(
                    "https://" + HEALTH + "/v1/products",
                    headers={"Authorization": "Bearer " + SECRET},
                ).status_code
                == 400
            )

    monkeypatch.setattr("uvicorn.run", serve)
    main()


@pytest.mark.parametrize(
    "aliases",
    [
        None,
        True,
        LEGACY,
        ["*"],
        ["*.example.test"],
        ["https://old.example.test"],
        ["old.example.test:443"],
        ["old.example.test/path"],
        ["user@old.example.test"],
        ["old.example.test?token=x"],
        ["127.0.0.1"],
        ["localhost"],
        ["old.example.test", "old.example.test"],
        ["api.example.test"],
        [123],
    ],
)
def test_alias_configuration_refuses_wildcards_urls_ips_and_ambiguity(
    tmp_path, aliases
):
    service = Service(tmp_path / "invalid.sqlite", ORIGIN)
    with pytest.raises(ValueError, match="host aliases"):
        create_app(service, {SECRET: "fixture"}, public_host_aliases=aliases)


def test_legacy_reads_redirects_and_oauth_resource_remain_separate(tmp_path):
    service = Service(tmp_path / "resource.sqlite", ORIGIN)
    accounts = Accounts(service)
    owner = accounts._account_for_verified_identity(
        "https://identity.example.test", "fixture-owner"
    )["id"]
    workspace = accounts.create_workspace(owner, "Fixture")["id"]
    product = service.create_product(
        workspace, slug="fixture", name="Fixture", android_package="com.example.fixture"
    )
    link = service.create_link(
        workspace,
        product["id"],
        name="Fixture",
        channel="example",
        country="PL",
        ad="fixture",
        test_mode=True,
    )
    grants = OAuthGrants(accounts, ORIGIN + "/mcp")
    oauth = OAuthServer(
        grants,
        "https://app.example.test",
        [
            dict(
                client_id="fixture-client",
                client_name="Fixture",
                redirect_uris=["http://127.0.0.1:4321/callback"],
                scope=READ,
            )
        ],
    )
    code = grants.issue_code(
        owner,
        workspace,
        "fixture-client",
        "http://127.0.0.1:4321/callback",
        "x" * 43,
        [READ],
    )
    token = grants.exchange_code("fixture-client", code.code).access_token
    app = create_app(
        service,
        {SECRET: workspace},
        oauth_server=oauth,
        public_host_aliases=[LEGACY, HEALTH],
    )
    headers = {
        "Accept": "application/json, text/event-stream",
        "Authorization": "Bearer " + token,
    }
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.post("/mcp", headers=headers, json=body).status_code == 200
        legacy_url = "https://" + LEGACY
        assert (
            client.post(legacy_url + "/mcp", headers=headers, json=body).status_code
            == 401
        )
        legacy_headers = headers | {"Authorization": "Bearer " + SECRET}
        assert (
            client.post(
                legacy_url + "/mcp", headers=legacy_headers, json=body
            ).status_code
            == 200
        )
        redirect = client.get(
            legacy_url + "/r/" + link["slug"] + "?platform=android",
            follow_redirects=False,
        )
        assert redirect.status_code == 302
        assert "play.google.com" in redirect.headers["location"]
        for path in [
            "/.well-known/oauth-authorization-server",
            "/authorize",
            "/token",
            "/revoke",
            "/internal/app/me",
        ]:
            response = client.get(legacy_url + path)
            assert response.status_code == 400
            assert response.headers["cache-control"] == "no-store"
        metadata = client.get("/.well-known/oauth-protected-resource/mcp").json()
        assert metadata["resource"] == ORIGIN + "/mcp"
        assert client.post("/mcp", json=body).status_code == 401
        for first, second in [
            (LEGACY, "api.example.test"),
            ("api.example.test", LEGACY),
        ]:
            duplicate_hosts = list(headers.items()) + [
                ("Host", first),
                ("Host", second),
            ]
            assert (
                client.post("/mcp", headers=duplicate_hosts, json=body).status_code
                == 400
            )
