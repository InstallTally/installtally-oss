"""Public examples must execute and schemas must describe actual service surfaces."""

import asyncio
import inspect
import json
import re
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from starlette.routing import Route
from starlette.testclient import TestClient

from fpmeasure.public_contracts import build_openapi, build_mcp_catalog
from fpmeasure.server import BoundaryMiddleware, create_app, ProductInput, LinkInput, InstallInput
from fpmeasure.service import Service


@pytest.fixture
def contract_service(tmp_path):
    return Service(tmp_path / "contract.sqlite", "http://127.0.0.1:8766")


def test_openapi_covers_real_rest_routes_and_auth_boundaries(contract_service):
    schema = build_openapi()
    app = create_app(contract_service, {"synthetic-docs-token": "docs-workspace"})
    actual = set()
    for route in app.routes:
        if not isinstance(route, Route):
            continue
        paths = [route.path]
        if "{kind}" in route.path:
            paths = [route.path.replace("{kind}", kind) for kind in ("spend", "outcomes")]
        actual.update((path, method.lower()) for path in paths for method in route.methods if method != "HEAD")
    described = {(path, method) for path, methods in schema["paths"].items() for method in methods}
    assert described == actual
    for path, methods in schema["paths"].items():
        for operation in methods.values():
            assert operation["security"] == ([{"workspaceBearer": []}] if path.startswith("/v1/products") else [])
            assert set(re.findall(r"\{(\w+)\}", path)) == {
                p["name"] for p in operation.get("parameters", []) if p["in"] == "path"
            }


def test_request_models_are_exported_from_actual_runtime_models():
    models = build_openapi()["components"]["schemas"]
    for model in (ProductInput, LinkInput, InstallInput):
        assert models[model.__name__] == model.model_json_schema()
        Draft202012Validator.check_schema(models[model.__name__])


def test_markdown_examples_execute_against_the_rest_service(contract_service):
    content = Path("website/src/content/docs/api.md").read_text()
    product_input, link_input, outcomes = [json.loads(body) for body in re.findall(r"```json\n(.*?)\n```", content, re.S)]
    schema = build_openapi()
    schemas = schema["components"]["schemas"]
    for payload, name in ((product_input, "ProductInput"), (link_input, "LinkInput"), (outcomes, "OutcomeImport")):
        Draft202012Validator(schemas[name]).validate(payload)
    auth = {"Authorization": "Bearer synthetic-docs-token"}
    with TestClient(create_app(contract_service, {"synthetic-docs-token": "docs-workspace"}), base_url=contract_service.public_url) as client:
        assert client.get("/v1/products").status_code == 401
        created = client.post("/v1/products", headers=auth, json=product_input)
        assert created.status_code == 201
        Draft202012Validator({"$ref": "#/components/schemas/Product", "components": schema["components"]}).validate(created.json())
        pid = created.json()["id"]
        link = client.post(f"/v1/products/{pid}/links", headers=auth, json=link_input)
        assert link.status_code == 201
        Draft202012Validator({"$ref": "#/components/schemas/Link", "components": schema["components"]}).validate(link.json())
        imported = client.post(f"/v1/products/{pid}/imports/outcomes", headers=auth, json=outcomes)
        assert imported.json() == {"imported": 1, "source": outcomes["source"]}
        result = client.get(f"/v1/products/{pid}/report?since=2026-10-01&until=2026-10-07", headers=auth).json()
        Draft202012Validator({"$ref": "#/components/schemas/Report", "components": schema["components"]}).validate(result)
        assert result["measurement_mode"] == "aggregate"
        assert result["totals"]["installs"] is None
        assert result["aggregate_outcomes"][0]["installs"] == 42
        assert result["aggregate_outcomes"][0]["revenue"] is None


def test_public_mcp_catalog_matches_real_http_tool_discovery(contract_service):
    catalog = asyncio.run(build_mcp_catalog(contract_service))
    assert "workspace-api-key" in catalog["authentication"]["types"]
    headers = {"Authorization": "Bearer synthetic-docs-token", "Accept": "application/json, text/event-stream"}
    with TestClient(create_app(contract_service, {"synthetic-docs-token": "docs-workspace"}), base_url=contract_service.public_url) as client:
        result = client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
        assert result.status_code == 200
        assert catalog["tools"] == result.json()["result"]["tools"]
    assert len(catalog["tools"]) == 36
    for tool in catalog["tools"]:
        Draft202012Validator.check_schema(tool["inputSchema"])
    assert "fpmeasure://onboarding" in {r["uri"] for r in catalog["resources"]}
    assert "connect_product" in {p["name"] for p in catalog["prompts"]}
    assert "synthetic-docs-token" not in json.dumps(catalog)


def test_checked_in_public_contracts_are_current(contract_service):
    public = Path("website/static/contracts")
    assert json.loads((public / "openapi.json").read_text()) == build_openapi()
    assert json.loads((public / "mcp.json").read_text()) == asyncio.run(build_mcp_catalog(contract_service))


def test_meta_spend_guide_example_is_valid_and_does_not_invent_installs(contract_service):
    content = Path("website/src/content/docs/meta-ads.md").read_text()
    payload, = [json.loads(body) for body in re.findall(r"```json\n(.*?)\n```", content, re.S)]
    schema = build_openapi()
    Draft202012Validator(schema["components"]["schemas"]["SpendImport"]).validate(payload)
    auth = {"Authorization": "Bearer synthetic-docs-token"}
    with TestClient(create_app(contract_service, {"synthetic-docs-token": "docs-workspace"}), base_url=contract_service.public_url) as client:
        product = client.post("/v1/products", headers=auth, json={
            "slug": "meta-docs-fixture", "name": "Meta docs fixture", "android_package": "com.example.metafixture"
        }).json()["id"]
        path = f"/v1/products/{product}"
        assert client.post(path + "/imports/spend", json=payload).status_code == 401
        for _ in range(2):
            response = client.post(path + "/imports/spend", headers=auth, json=payload)
            assert response.status_code == 200, response.text
            assert response.json() == {"imported": 1, "source": payload["source"]}
        report = client.get(path + "/report?since=2026-11-01&until=2026-11-01", headers=auth).json()
        assert report["totals"] == {"clicks": None, "installs": None}
        assert report["aggregate_outcomes"] == []
        assert len(report["spend_rows"]) == 1
        row = report["spend_rows"][0]
        assert (row["spend"], row["clicks"], row["currency"], row["source"]) == (12.5, 25, "USD", payload["source"])


def test_documented_redirect_limit_matches_the_service():
    limit = inspect.signature(BoundaryMiddleware).parameters["redirect_limit"].default
    content = Path("website/src/content/docs/api.md").read_text()
    assert f"{limit:,} requests per peer per minute" in content


def test_website_tests_read_only_files_the_website_image_contains():
    # The image copies the website folder alone and runs these tests while it builds,
    # so a path outside that folder passes in CI and then stops the deploy.
    tests = sorted(Path("website/tests").glob("*.mjs"))
    assert tests
    outside = [path.name for path in tests if "../../" in path.read_text()]
    assert outside == []
