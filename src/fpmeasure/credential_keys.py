"""Validated deployment key rings; provider adapters define their own AAD format."""

from __future__ import annotations

import base64
import re


class ProviderKeyRing:
    @classmethod
    def from_config(cls, config):
        try:
            if not isinstance(config, dict) or set(config) != {"active_key", "keys"}:
                raise ValueError()
            if (
                not isinstance(config["keys"], dict)
                or not 1 <= len(config["keys"]) <= 5
            ):
                raise ValueError()
            decoded = {}
            for key_id, encoded in config["keys"].items():
                if (
                    not isinstance(key_id, str)
                    or not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", key_id)
                    or not isinstance(encoded, str)
                    or len(encoded) != 44
                ):
                    raise ValueError()
                value = base64.b64decode(encoded, altchars=b"-_", validate=True)
                if (
                    len(value) != 32
                    or base64.urlsafe_b64encode(value).decode() != encoded
                ):
                    raise ValueError()
                decoded[key_id] = value
            if (
                not isinstance(config["active_key"], str)
                or config["active_key"] not in decoded
            ):
                raise ValueError()
            return cls(config["active_key"], decoded)
        except (ValueError, TypeError):
            raise ValueError("Invalid provider encryption configuration") from None

    def __init__(self, active_key, keys):
        self.active_key, self._keys = active_key, dict(keys)
