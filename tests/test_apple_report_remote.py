"""Hosted Apple reads through the installed-style stdio bridge, never SQLite."""

import asyncio

import httpx
import pytest

from fpmeasure.mcp_server import build_mcp
from fpmeasure.remote import RemoteService


@pytest.mark.parametrize(
    "name,args,path",
    [
        ("list_app_store_sources", {"limit": 2, "after": "a"}, ""),
        ("get_app_store_source", {"source_id": "apple"}, "/apple"),
        (
            "list_app_store_periods",
            {"source_id": "apple", "before": "2026-10-30"},
            "/apple/periods",
        ),
        (
            "get_app_store_period",
            {
                "source_id": "apple",
                "period_start": "2026-10-30",
                "offset": 1,
                "revision": 2,
            },
            "/apple/periods/2026-10-30",
        ),
        (
            "list_app_store_sync_jobs",
            {
                "source_id": "apple",
                "before_processing_date": "2026-11-02",
                "before_instance_id": "abc.def",
            },
            "/apple/jobs",
        ),
    ],
)
def test_remote_apple_calls_preserve_fixed_path_queries_and_server_result(
    name, args, path
):
    seen = []

    def handle(request):
        seen.append(request)
        assert request.url.host == "api.example.test"
        assert request.url.path == "/v1/products/product-1/app-store-sources" + path
        assert request.method == "GET"
        assert request.headers["authorization"] == "Bearer synthetic-token"
        for field, value in args.items():
            if field not in ("source_id", "period_start"):
                assert request.url.params[field] == str(value)
        assert "workspace" not in request.url.params
        return httpx.Response(
            200, json={"result": "server provenance preserved", "count": None}
        )

    service = RemoteService("https://api.example.test", "synthetic-token")
    service.client.close()
    with httpx.Client(
        base_url=service.public_url,
        headers={"Authorization": "Bearer synthetic-token"},
        transport=httpx.MockTransport(handle),
    ) as client:
        service.client = client
        result = asyncio.run(
            build_mcp(service, workspace="cannot-select-tenant").call_tool(
                name, {"product_id": "product-1"} | args
            )
        )
    assert len(seen) == 1
    assert "server provenance preserved" in str(
        result
    ) and "synthetic-token" not in str(result)


@pytest.mark.parametrize(
    "args",
    [
        {
            "product_id": "../foreign",
            "source_id": "apple",
            "period_start": "2026-10-30",
        },
        {
            "product_id": "product-1",
            "source_id": "apple?other=1",
            "period_start": "2026-10-30",
        },
        {"product_id": "product-1", "source_id": "apple", "period_start": "../keys"},
    ],
)
def test_apple_path_substitution_is_rejected_before_network(args):
    service = RemoteService("https://api.example.test", "synthetic-token")
    service.client.close()
    seen = []

    def handle(request):
        seen.append(request)
        return httpx.Response(200, json={})

    with httpx.Client(
        base_url=service.public_url, transport=httpx.MockTransport(handle)
    ) as client:
        service.client = client
        with pytest.raises(Exception, match="Invalid identifier"):
            asyncio.run(
                build_mcp(service, workspace="local").call_tool(
                    "get_app_store_period", args
                )
            )
    assert not seen
