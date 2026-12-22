"""Verify Apple postback copies. Persist only replay digests and daily counters."""

import base64
import hashlib
import json
import re
from datetime import datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils

# Apple Developer, AdAttributionKit, Verifying a postback. Production key only.
APPLE_KEY = serialization.load_der_public_key(base64.b64decode(
    "MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAEWdp8GPcGqmhgzEFj9Z2nSpQVddayaPe4FMzqM9wib1+"
    "aHaaIzoHoLN9zW4K8y4SPykE3YVK3sVqW6Af0lfx3gg=="
))
MIN_GROUP = 5
COPY_PATH = "/.well-known/appattribution/report-attribution/"
SKAN_PATH = "/.well-known/skadnetwork/report-attribution/"
COPY_PATHS = (COPY_PATH, SKAN_PATH)


def hosted_copy(service, bindings, obj, path):
    """Resolve the destination exclusively from a signed ID and operator configuration."""
    from fpmeasure.service import ServiceError

    try:
        if path == COPY_PATH and "attribution-signature" not in obj:
            fields = _aak(obj["jws-string"])
        elif path == SKAN_PATH and "jws-string" not in obj:
            fields = _skan(obj)
        else:
            raise ValueError
    except (InvalidSignature, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise ServiceError("Invalid production Apple postback") from None
    binding = bindings.get(str(fields[0]))
    if binding is None:
        return False
    ingest(service, *binding, obj, verified=fields)
    return True


def _decode(value):
    return base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)


def _aak(token):
    header, payload, signature = token.split(".")
    if json.loads(_decode(header)) != {"alg": "ES256", "kid": "apple-cas-identifier/0"}:
        raise ValueError
    raw = _decode(signature)
    if len(raw) != 64:
        raise ValueError
    sig = utils.encode_dss_signature(int.from_bytes(raw[:32]), int.from_bytes(raw[32:]))
    APPLE_KEY.verify(sig, f"{header}.{payload}".encode("ascii"), ec.ECDSA(hashes.SHA256()))
    obj = json.loads(_decode(payload))
    return (obj["advertised-item-identifier"], obj["postback-identifier"], obj["ad-network-identifier"],
            obj["source-identifier"], obj["conversion-type"], obj["postback-sequence-index"], obj["did-win"])


def _skan(obj):
    if obj["version"] != "4.0" or type(obj["redownload"]) is not bool:
        raise ValueError
    sources = [k for k in ("source-app-id", "source-domain") if k in obj]
    if len(sources) > 1 or type(obj["fidelity-type"]) is not int:
        raise ValueError
    fields = ["version", "ad-network-id", "source-identifier", "app-id", "transaction-id",
              "redownload", *sources, "fidelity-type", "did-win", "postback-sequence-index"]
    parts = [str(obj[k]).lower() if type(obj[k]) is bool else str(obj[k]) for k in fields]
    if any("\u2063" in part for part in parts):
        raise ValueError
    APPLE_KEY.verify(base64.b64decode(obj["attribution-signature"], validate=True),
                     "\u2063".join(parts).encode(), ec.ECDSA(hashes.SHA256()))
    return (obj["app-id"], obj["transaction-id"], obj["ad-network-id"], obj["source-identifier"],
            "redownload" if obj["redownload"] else "download", obj["postback-sequence-index"], obj["did-win"])


def _unsigned_value(obj):
    fine, coarse = obj.get("conversion-value"), obj.get("coarse-conversion-value")
    if type(fine) is int and 0 <= fine <= 63:
        return f"fine:{fine}"
    if coarse in ("low", "medium", "high"):
        return f"coarse:{coarse}"
    return ""


def ingest(service, workspace, product_id, obj, *, verified=None):
    from fpmeasure.service import ServiceError

    with service.db() as db:
        cfg = json.loads(service._product(db, workspace, product_id)["config"])
        try:
            if "jws-string" in obj:
                framework, fields = "AdAttributionKit", verified or _aak(obj["jws-string"])
            else:
                framework, fields = "SKAdNetwork", verified or _skan(obj)
            app, identifier, network, source, kind, window, won = fields
            if (type(app) is not int or str(app) != cfg.get("ios_app_id")
                    or not re.fullmatch(r"[a-zA-Z0-9.-]{1,128}", network)
                    or not re.fullmatch(r"[0-9]{2,4}", source)
                    or kind not in ("download", "redownload", "re-engagement")
                    or type(window) is not int or window not in (0, 1, 2) or type(won) is not bool):
                raise ValueError
            digest = hashlib.sha256(f"{product_id}:{framework}:{UUID(identifier)}".encode()).digest()
        except (InvalidSignature, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            raise ServiceError("Invalid production Apple postback for this app") from None
        if not won:
            return
        day = datetime.now(ZoneInfo(cfg["timezone"])).date().isoformat()
        db.execute("BEGIN IMMEDIATE")
        service._product(db, workspace, product_id)
        if db.execute("INSERT INTO ios_replays VALUES (?,?) ON CONFLICT DO NOTHING",
                      (product_id, digest)).rowcount:
            db.execute("INSERT INTO ios_counts VALUES (?,?,?,?,?,?,?,?,1) "
                       "ON CONFLICT DO UPDATE SET n=n+1",
                       (product_id, day, framework, network, source, kind, window, _unsigned_value(obj)))


def groups(db, product_id, start, end):
    rows = db.execute(
        "SELECT received_day,framework,network,source_identifier,conversion_type,window_index,value,n "
        "FROM ios_counts WHERE product_id=? AND received_day BETWEEN ? AND ? ORDER BY 1,2,3,4,5,6,7",
        (product_id, start, end))
    result = {}
    for row in rows:
        key = tuple(row)[:6]
        group = result.setdefault(key, dict(zip(row.keys(), key)) | {"postbacks": 0, "unsigned_values": []})
        group["postbacks"] += row["n"]
        if row["value"] and row["n"] >= MIN_GROUP:
            group["unsigned_values"].append({"value": row["value"], "postbacks": row["n"]})
    return [group for group in result.values() if group["postbacks"] >= MIN_GROUP]
