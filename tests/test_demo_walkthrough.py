"""The public synthetic walkthrough must agree with actual authenticated APIs."""

import json
from pathlib import Path

from jsonschema import Draft202012Validator
from starlette.testclient import TestClient

from fpmeasure.public_contracts import build_openapi
from fpmeasure.server import create_app
from fpmeasure.service import Service


def test_public_walkthrough_fixture_preserves_missing_evidence_and_report_provenance(
    tmp_path,
):
    fixture = json.loads(Path("website/static/examples/first-report.json").read_text())
    assert fixture["synthetic"] is True
    assert len(fixture["rows"]) == 4
    assert sum(row["installs"] for row in fixture["rows"]) == 840
    assert all(row["revenue"] is None for row in fixture["rows"])
    schemas = build_openapi()["components"]["schemas"]
    payload = {"source": fixture["source"], "rows": fixture["rows"]}
    Draft202012Validator(schemas["OutcomeImport"]).validate(payload)
    service = Service(tmp_path / "walkthrough.sqlite", "https://api.example.test")
    auth = {"Authorization": "Bearer synthetic-demo-token"}
    with TestClient(
        create_app(service, {"synthetic-demo-token": "demo-workspace"}),
        base_url=service.public_url,
    ) as client:
        created = client.post("/v1/products", headers=auth, json=fixture["product"])
        assert created.status_code == 201
        product = created.json()["id"]
        path = f"/v1/products/{product}"
        period = fixture["period"]
        report_url = path + f"/report?since={period['since']}&until={period['until']}"
        initial = client.get(report_url, headers=auth).json()
        assert {key: initial[key] for key in fixture["before_import"]} == fixture[
            "before_import"
        ]
        assert (
            client.get(path + "/integration", headers=auth).json()["sdk_required"]
            is False
        )
        assert (
            client.get(path + "/store-sources", headers=auth).json()
            == fixture["native_sources"]
        )

        link = client.post(path + "/links", headers=auth, json=fixture["test_link"])
        assert link.status_code == 201
        destinations = [
            client.get(
                "/r/" + link.json()["slug"] + "?platform=android",
                follow_redirects=False,
            )
            for _ in range(2)
        ]
        assert all(response.status_code == 302 for response in destinations)
        assert (
            destinations[0].headers["location"] == destinations[1].headers["location"]
        )
        assert "fp_click" not in destinations[0].headers["location"]
        assert client.get(report_url, headers=auth).json()["aggregate_outcomes"] == []
        with service.db() as db:
            assert db.execute("SELECT count(*) FROM clicks").fetchone()[0] == 0
            assert db.execute("SELECT count(*) FROM installs").fetchone()[0] == 0

        for _ in range(2):
            response = client.post(
                path + "/imports/outcomes", headers=auth, json=payload
            )
            assert response.status_code == 200
            assert response.json() == {"source": fixture["source"], "imported": 4}
        final = client.get(report_url, headers=auth).json()
        assert {key: final[key] for key in fixture["after_import"]} == fixture[
            "after_import"
        ]
        expected_rows = [row | {"source": fixture["source"]} for row in fixture["rows"]]
        actual_rows = [
            {key: value for key, value in row.items() if key != "imported_at"}
            for row in final["aggregate_outcomes"]
        ]
        assert sorted(actual_rows, key=lambda row: row["campaign"]) == sorted(
            expected_rows, key=lambda row: row["campaign"]
        )
        assert (
            client.get(path + "/store-sources", headers=auth).json()
            == fixture["native_sources"]
        )
        assert client.get(report_url).status_code == 401
