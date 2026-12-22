"""Offline catalog preparation; no publication or endpoint ownership claims."""

import json
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parents[1]
COMMAND = [sys.executable, str(ROOT / "scripts/prepare_mcp_registry.py")]
ARGS = [
    "--name",
    "com.example/fpmeasure",
    "--api-origin",
    "https://api.example.net",
    "--website",
    "https://example.net",
    "--version",
    "0.1.0",
]


def run(args=ARGS):
    return subprocess.run(COMMAND + args, capture_output=True, text=True, cwd=ROOT)


def test_remote_manifest_matches_official_schema_and_has_no_private_material():
    result = run()
    assert result.returncode == 0, result.stderr
    manifest = json.loads(result.stdout)
    schema = json.loads(
        (ROOT / "docs/launch/distribution/schema/server.schema.json").read_text()
    )
    jsonschema.Draft7Validator(
        schema, format_checker=jsonschema.FormatChecker()
    ).validate(manifest)
    assert manifest["name"] == "com.example/fpmeasure"
    assert manifest["version"] == "0.1.0"
    assert manifest["remotes"] == [
        {"type": "streamable-http", "url": "https://api.example.net/mcp"}
    ]
    assert manifest["websiteUrl"] == "https://example.net"
    assert "Free" in manifest["description"]
    assert manifest["title"] == "InstallTally"  # the public brand, not the internal package name
    assert not {"packages", "repository", "headers", "_meta"} & manifest.keys()
    assert "not verified" in result.stderr


def test_origin_change_updates_the_only_remote_and_normalizes_trailing_slash():
    args = ARGS.copy()
    args[3] = "https://service.example.org/"
    args[5] = "https://docs.example.org/"
    result = run(args)
    assert result.returncode == 0, result.stderr
    manifest = json.loads(result.stdout)
    assert manifest["remotes"][0]["url"] == "https://service.example.org/mcp"
    assert manifest["websiteUrl"] == "https://docs.example.org"


@pytest.mark.parametrize(
    "value",
    [
        "http://api.example.net",
        "https://user:PRIVATE_VALUE@api.example.net",
        "https://api.example.net/mcp",
        "https://api.example.net?secret=PRIVATE_VALUE",
        "https://api.example.net/#PRIVATE_VALUE",
        "https://localhost",
        "https://127.0.0.1",
        "https://api.example.net:443",
        "https://api.example.net\n",
        "https://api.exam\tple.net",
        "https://api.exam\nple.net",
    ],
)
def test_invalid_origins_fail_without_output_or_echoing_credentials(value):
    args = ARGS.copy()
    args[3] = value
    result = run(args)
    assert result.returncode != 0
    assert not result.stdout
    assert "error:" in result.stderr
    assert "PRIVATE_VALUE" not in result.stderr


@pytest.mark.parametrize(
    "position,value",
    [(1, "invalid"), (1, "com.example/extra/path"), (7, "latest"), (7, "^0.1.0")],
)
def test_invalid_names_or_nonrelease_versions_fail(position, value):
    args = ARGS.copy()
    args[position] = value
    result = run(args)
    assert result.returncode != 0
    assert not result.stdout
    assert "error:" in result.stderr


def test_icon_is_served_from_the_website_and_validates():
    result = run(ARGS + ["--icon", "https://example.net/icon-512.png", "--icon-size", "512x512"])
    assert result.returncode == 0, result.stderr
    manifest = json.loads(result.stdout)
    assert manifest["icons"] == [
        {"src": "https://example.net/icon-512.png", "mimeType": "image/png", "sizes": ["512x512"]}
    ]
    schema = json.loads((ROOT / "docs/launch/distribution/schema/server.schema.json").read_text())
    jsonschema.Draft7Validator(schema).validate(manifest)
    assert "repository" not in manifest  # only an explicitly given public repository is linked


@pytest.mark.parametrize(
    "icon",
    [
        "https://elsewhere.example/icon.png",
        "http://example.net/icon.png",
        "https://example.net/icon.svg",
        "https://example.net/icon.png?v=1",
        "https://example.net/",
    ],
)
def test_icon_outside_the_website_or_not_png_is_rejected(icon):
    result = run(ARGS + ["--icon", icon])
    assert result.returncode != 0
    assert icon not in result.stderr and result.stdout == ""


def test_icon_size_must_be_width_by_height():
    result = run(ARGS + ["--icon", "https://example.net/icon-512.png", "--icon-size", "big"])
    assert result.returncode != 0


PUBLIC_REPO = "https://github.com/InstallTally/installtally-ai-plugins"


def test_repository_is_linked_only_when_given_and_validates():
    # GitHub's MCP Registry reads the repository from server.json; the server
    # source is private, so the public plugin repository is linked explicitly.
    result = run(ARGS + ["--repository", PUBLIC_REPO])
    assert result.returncode == 0, result.stderr
    manifest = json.loads(result.stdout)
    assert manifest["repository"] == {"url": PUBLIC_REPO, "source": "github"}
    schema = json.loads((ROOT / "docs/launch/distribution/schema/server.schema.json").read_text())
    jsonschema.Draft7Validator(schema, format_checker=jsonschema.FormatChecker()).validate(manifest)
    assert "repository" not in json.loads(run().stdout)


@pytest.mark.parametrize(
    "repository",
    [
        "http://github.com/InstallTally/installtally-ai-plugins",
        "https://gitlab.com/InstallTally/installtally-ai-plugins",
        "https://github.com/InstallTally",
        "https://github.com/InstallTally/installtally-ai-plugins/tree/main",
        "https://github.com/InstallTally/installtally-ai-plugins.git",
        "https://github.com/InstallTally/installtally-ai-plugins/",
        "https://github.com/InstallTally/installtally-ai-plugins?tab=readme",
        "https://github.com/InstallTally/installtally-ai-plugins#readme",
        "https://PRIVATE_VALUE@github.com/InstallTally/installtally-ai-plugins",
        "https://github.com/Install Tally/plugins",
    ],
)
def test_repository_must_be_a_plain_github_repository_url(repository):
    result = run(ARGS + ["--repository", repository])
    assert result.returncode != 0
    assert result.stdout == ""
    assert "error:" in result.stderr
    assert "PRIVATE_VALUE" not in result.stderr
