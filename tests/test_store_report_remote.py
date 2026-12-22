"""The installed-style stdio bridge must call hosted REST, never local SQLite."""

import asyncio
import json

import httpx
import pytest

from fpmeasure.mcp_server import build_mcp
from fpmeasure.remote import RemoteService


@pytest.mark.parametrize(
    "name,args,method,path,body",
    [
        (
            "list_store_sources",
            {"limit": 2, "offset": 3},
            "GET",
            "/store-sources",
            None,
        ),
        (
            "list_store_reports",
            {"source_id": "play"},
            "GET",
            "/store-sources/play/reports",
            None,
        ),
        (
            "get_store_report",
            {
                "source_id": "play",
                "month": "2026-10",
                "breakdown": "country",
                "offset": 1,
                "revision": 2,
            },
            "GET",
            "/store-sources/play/reports/2026-10/country",
            None,
        ),
        (
            "list_store_sync_jobs",
            {"source_id": "play"},
            "GET",
            "/store-sources/play/jobs",
            None,
        ),
        (
            "request_store_sync",
            {
                "source_id": "play",
                "months": ["2026-10"],
                "breakdowns": ["country"],
                "force": True,
            },
            "POST",
            "/store-sources/play/sync",
            {"months": ["2026-10"], "breakdowns": ["country"], "force": True},
        ),
        (
            "set_store_source_enabled",
            {"source_id": "play", "enabled": False},
            "PUT",
            "/store-sources/play",
            {"enabled": False},
        ),
    ],
)
def test_each_remote_tool_routes_to_fixed_host_with_bearer_and_selection(
    name, args, method, path, body
):
    seen = []

    def handler(request):
        seen.append(request)
        assert request.url.host == "api.example.test"
        assert request.url.path == "/v1/products/product-1" + path
        assert request.method == method
        assert request.headers["authorization"] == "Bearer synthetic-private-key"
        if body is not None:
            assert json.loads(request.content) == body
        for field in ("limit", "offset", "revision"):
            if field in args:
                assert request.url.params[field] == str(args[field])
        assert "workspace" not in request.url.params
        return httpx.Response(200, json={"fixture_result": "returned unchanged"})

    service = RemoteService("https://api.example.test", "synthetic-private-key")
    service.client.close()
    with httpx.Client(
        base_url=service.public_url,
        transport=httpx.MockTransport(handler),
        headers={"Authorization": "Bearer synthetic-private-key"},
    ) as client:
        service.client = client
        tool = build_mcp(service, workspace="local-label-cannot-select-tenant")
        result = asyncio.run(tool.call_tool(name, {"product_id": "product-1"} | args))
    assert len(seen) == 1
    assert "returned unchanged" in str(result)
    assert "synthetic-private-key" not in str(result)


@pytest.mark.parametrize(
    "product,source",
    [("../other", "play"), ("product-1?bad=x", "play"), ("product-1", "../other")],
)
def test_remote_source_paths_reject_traversal_before_network(product, source):
    seen = []
    service = RemoteService("https://api.example.test", "synthetic-private-key")
    service.client.close()

    def unexpected(request):
        seen.append(request)
        return httpx.Response(200, json={})

    with httpx.Client(
        base_url=service.public_url, transport=httpx.MockTransport(unexpected)
    ) as client:
        service.client = client
        tool = build_mcp(service, workspace="connection")
        with pytest.raises(Exception, match="Invalid identifier"):
            asyncio.run(
                tool.call_tool(
                    "list_store_reports", {"product_id": product, "source_id": source}
                )
            )
    assert not seen
