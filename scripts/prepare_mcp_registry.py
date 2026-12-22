"""Prepare remote-only Registry metadata offline. Never publish or contact a host."""

import argparse
import ipaddress
import json
import re
import sys
from urllib.parse import urlsplit

SCHEMA = "https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json"


def public_origin(value):
    parsed = urlsplit(value)
    host = parsed.hostname or ""
    if (
        value != value.strip()
        or any(ord(char) <= 32 or ord(char) == 127 for char in value)
        or parsed.scheme != "https"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.netloc != host
        or parsed.path not in ("", "/")
        or "?" in value
        or "#" in value
        or "." not in host
        or not re.fullmatch(r"[a-z0-9][a-z0-9.-]*[a-z0-9]", host)
        or ".." in host
    ):
        raise ValueError("Invalid public HTTPS origin")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return "https://" + host
    raise ValueError("Use a public DNS hostname")


def website_png(value, website):
    """An icon must be a PNG served by the listed website, without a query."""
    parsed = urlsplit(value)
    if (
        any(ord(char) <= 32 or ord(char) == 127 for char in value)
        or parsed.scheme != "https"
        or parsed.username is not None
        or parsed.password is not None
        or "https://" + (parsed.hostname or "") != public_origin(website)
        or parsed.netloc != parsed.hostname
        or not re.fullmatch(r"(/[A-Za-z0-9._-]+)+\.png", parsed.path)
        or "?" in value
        or "#" in value
    ):
        raise ValueError("Icon must be a PNG on the website")
    return value


def github_repository(value):
    """A public GitHub repository URL as the Registry links it: no credentials or extra path."""
    parsed = urlsplit(value)
    match = re.fullmatch(r"/([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9._-]{1,100})", parsed.path)
    if (
        any(ord(char) <= 32 or ord(char) == 127 for char in value)
        or parsed.scheme != "https"
        or parsed.netloc != "github.com"
        or "?" in value
        or "#" in value
        or not match
        or match.group(2) in (".", "..")
        or match.group(2).endswith(".git")
    ):
        raise ValueError("Repository must be a GitHub repository URL")
    return {"url": value, "source": "github"}


def manifest(name, api_origin, website, version, icon=None, icon_size=None, repository=None):
    if (
        not 3 <= len(name) <= 200
        or not re.fullmatch(r"[a-zA-Z0-9.-]+/[a-zA-Z0-9._-]+", name)
        or "." not in name.split("/")[0]
        or not re.fullmatch(
            r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?", version
        )
        or len(version) > 255
    ):
        raise ValueError("Invalid namespace/name or release version")
    if icon_size is not None and (icon is None or not re.fullmatch(r"[1-9][0-9]{0,4}x[1-9][0-9]{0,4}", icon_size)):
        raise ValueError("Icon size must be WxH")
    result = {
        "$schema": SCHEMA,
        "name": name,
        "title": "InstallTally",
        "description": "Free, SDK-free app acquisition reports with shared campaign links and aggregate data.",
        "version": version,
        "websiteUrl": public_origin(website),
        "remotes": [
            {"type": "streamable-http", "url": public_origin(api_origin) + "/mcp"}
        ],
    }
    if icon is not None:
        entry = {"src": website_png(icon, website), "mimeType": "image/png"}
        if icon_size is not None:
            entry["sizes"] = [icon_size]
        result["icons"] = [entry]
    if repository is not None:
        result["repository"] = github_repository(repository)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("name", "api-origin", "website", "version"):
        parser.add_argument("--" + field, required=True)
    parser.add_argument("--icon", help="PNG URL on the website")
    parser.add_argument("--icon-size", help="WxH, e.g. 512x512")
    parser.add_argument("--repository", help="public GitHub repository URL")
    args = parser.parse_args()
    try:
        result = manifest(args.name, args.api_origin, args.website, args.version,
                          icon=args.icon, icon_size=args.icon_size,
                          repository=args.repository)
    except ValueError:
        parser.error(
            "Invalid registry metadata input; use explicit public origins and a release version."
        )
    print(json.dumps(result, indent=2))
    print(
        "Prepared only: namespace ownership and endpoint availability are not verified.",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
