"""Client-visible labels and destructive hints must describe actual operations."""

import pytest
from starlette.testclient import TestClient

from fpmeasure.server import create_app
from fpmeasure.service import Service


@pytest.fixture
def tools(tmp_path):
    service = Service(tmp_path / "metadata.sqlite", "http://127.0.0.1:8766")
    with TestClient(
        create_app(service, {"synthetic-metadata-key": "workspace"}),
        base_url=service.public_url,
    ) as client:
        response = client.post(
            "/mcp",
            headers={
                "Authorization": "Bearer synthetic-metadata-key",
                "Accept": "application/json, text/event-stream",
            },
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        )
        assert response.status_code == 200
        return {tool["name"]: tool for tool in response.json()["result"]["tools"]}


def test_all_tools_have_distinct_readable_titles_and_explicit_access_hints(tools):
    assert len(tools) == 36
    titles = []
    for tool in tools.values():
        title = tool.get("title")
        assert isinstance(title, str) and 3 <= len(title) <= 80, tool["name"]
        assert "_" not in title and title != tool["name"]
        titles.append(title)
        hints = tool["annotations"]
        assert isinstance(hints["readOnlyHint"], bool)
        assert isinstance(hints["destructiveHint"], bool)
        if hints["readOnlyHint"]:
            assert hints["destructiveHint"] is False
    assert len(set(titles)) == len(tools)


@pytest.mark.parametrize(
    "name",
    [
        "archive_product",
        "archive_link",
        "import_spend",
        "import_outcomes",
        "sync_data_source",
        "set_store_source_enabled",
    ],
)
def test_nonadditive_changes_are_not_described_as_nondestructive(tools, name):
    # Archiving, upsert replacement and enabled-state changes alter existing data.
    assert tools[name]["annotations"]["readOnlyHint"] is False
    assert tools[name]["annotations"]["destructiveHint"] is True


@pytest.mark.parametrize("name", ["create_product", "create_link"])
def test_additive_creates_retain_nondestructive_hint(tools, name):
    assert tools[name]["annotations"]["readOnlyHint"] is False
    assert tools[name]["annotations"]["destructiveHint"] is False


def test_queue_request_is_a_write_without_promising_idempotency(tools):
    hints = tools["request_store_sync"]["annotations"]
    assert hints["readOnlyHint"] is False
    assert hints["idempotentHint"] is False
    # force=True can replace terminal attempt state, so the static hint must cover it.
    assert hints["destructiveHint"] is True
