"""Workspace-scoped stdio bridge to a hosted service; bearer stays in a private file."""

from __future__ import annotations
import argparse
import json
from pathlib import Path
import httpx
from fpmeasure.mcp_server import build_mcp
from fpmeasure.service import ServiceError
from fpmeasure.sources import DataSources
from fpmeasure.remote_reports import RemoteAppleReportSources, RemoteReportSources


class RemoteService:
    # The key decides the workspace. The configured name is only a label.
    workspace_is_label = True

    def __init__(self, url, token):
        self.public_url = url.rstrip("/")
        self.store_sources = RemoteReportSources(self)
        self.apple_sources = RemoteAppleReportSources(self)
        self.client = httpx.Client(
            base_url=self.public_url,
            headers={"Authorization": "Bearer " + token},
            timeout=30,
            follow_redirects=False,
        )

    def call(self, method, path, data=None, params=None):
        r = self.client.request(method, path, json=data, params=params)
        if r.status_code >= 400:
            raise ServiceError(
                f"Service request failed ({r.status_code}); check product access and configuration"
            )
        return r.json()

    def create_product(
        self,
        workspace,
        slug,
        name,
        android_package=None,
        ios_app_id=None,
        apple_provider_token=None,
        web_url=None,
        timezone="UTC",
        currency="USD",
        measurement_mode="aggregate",
    ):
        return self.call(
            "POST",
            "/v1/products",
            dict(
                slug=slug,
                name=name,
                android_package=android_package,
                ios_app_id=ios_app_id,
                apple_provider_token=apple_provider_token,
                web_url=web_url,
                timezone=timezone,
                currency=currency,
                measurement_mode=measurement_mode,
            ),
        )

    def list_products(self, workspace):
        return self.call("GET", "/v1/products")

    def get_product(self, workspace, product_id):
        return self.call("GET", f"/v1/products/{product_id}")

    def set_apple_provider_token(self, workspace, product_id, apple_provider_token):
        return self.call("PUT", f"/v1/products/{product_id}/apple-provider-token",
            {"apple_provider_token": apple_provider_token})

    def archive_product(self, workspace, product_id):
        return self.call("DELETE", f"/v1/products/{product_id}")

    def integration_status(self, workspace, product_id):
        return self.call("GET", f"/v1/products/{product_id}/integration")

    def list_links(self, workspace, product_id):
        return self.call("GET", f"/v1/products/{product_id}/links")

    def create_link(
        self, workspace, product_id, name, channel, country, ad, test_mode=False
    ):
        return self.call(
            "POST",
            f"/v1/products/{product_id}/links",
            dict(
                name=name, channel=channel, country=country, ad=ad, test_mode=test_mode
            ),
        )

    def archive_link(self, workspace, product_id, link_id):
        return self.call("DELETE", f"/v1/products/{product_id}/links/{link_id}")

    def import_spend(self, workspace, product_id, rows, source="manual"):
        return self.call(
            "POST",
            f"/v1/products/{product_id}/imports/spend",
            dict(rows=rows, source=source),
        )

    def import_outcomes(self, workspace, product_id, rows, source):
        return self.call(
            "POST",
            f"/v1/products/{product_id}/imports/outcomes",
            dict(rows=rows, source=source),
        )

    def report(self, workspace, product_id, since=None, until=None, test_mode=False):
        params = {"test_mode": str(test_mode).lower()}
        if since:
            params["since"] = since
        if until:
            params["until"] = until
        return self.call("GET", f"/v1/products/{product_id}/report", params=params)


def main():
    parser = argparse.ArgumentParser(
        description="Connect fpmeasure MCP to a hosted workspace"
    )
    parser.add_argument("--config", required=True)
    args = parser.parse_args()
    path = Path(args.config).expanduser()
    if path.stat().st_mode & 0o077:
        parser.error("Connection file must have mode 600")
    cfg = json.loads(path.read_text())
    service = RemoteService(cfg["url"], cfg["token"])
    build_mcp(
        service,
        workspace=cfg.get("workspace", "connection"),
        sources=DataSources(service, cfg.get("sources", {})),
    ).run(transport="stdio")


if __name__ == "__main__":
    main()
