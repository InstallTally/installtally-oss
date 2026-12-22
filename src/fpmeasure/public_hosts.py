"""Explicit legacy-host compatibility without changing the canonical OAuth resource."""

import ipaddress
import re

from starlette.responses import JSONResponse

HEALTHCHECK_HOST = "healthcheck.railway.app"


def host_aliases(values, canonical):
    try:
        if not isinstance(values, (list, tuple)) or len(values) > 16:
            raise ValueError()
        for value in values:
            if (
                not isinstance(value, str)
                or len(value) > 253
                or value == canonical
                or not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", value)
                or any(
                    not label
                    or len(label) > 63
                    or label.startswith("-")
                    or label.endswith("-")
                    for label in value.split(".")
                )
            ):
                raise ValueError()
            try:
                ipaddress.ip_address(value)
            except ValueError:
                pass
            else:
                raise ValueError()
        if len(set(values)) != len(values):
            raise ValueError()
        return tuple(values)
    except (ValueError, TypeError):
        raise ValueError("Invalid public host aliases") from None


class LegacyHostMiddleware:
    def __init__(self, app, aliases):
        self.app, self.aliases = app, frozenset(aliases)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            hosts = [value for key, value in scope["headers"] if key.lower() == b"host"]
            if len(hosts) != 1:
                return await JSONResponse(
                    {"error": "Exactly one Host header is required"},
                    400,
                    headers={"Cache-Control": "no-store"},
                )(scope, receive, send)
            host = hosts[0].decode("latin1").split(":", 1)[0].lower()
            if host in self.aliases:
                path = scope["path"]
                health_only = host == HEALTHCHECK_HOST
                forbidden = (
                    path.startswith(("/.well-known/", "/internal/app/", "/private/"))
                    or path in ("/authorize", "/token", "/revoke", "/register")
                    or (
                        health_only
                        and (
                            path != "/health" or scope["method"] not in ("GET", "HEAD")
                        )
                    )
                )
                if forbidden:
                    return await JSONResponse(
                        {
                            "error": "Use the canonical API origin "
                            "for account and OAuth operations"
                        },
                        400,
                        headers={
                            "Cache-Control": "no-store",
                            "X-Content-Type-Options": "nosniff",
                        },
                    )(scope, receive, send)
                scope["fpmeasure.legacy_host"] = True
        await self.app(scope, receive, send)
