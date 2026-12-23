"""Product-scoped attribution operations shared by REST, MCP and integrations.

No provider credentials or person identifiers are returned in reports. SQLite is
for a single-host service; workspace authorization always precedes private reads.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import math
import re
import secrets
import sqlite3
from bisect import bisect_left, bisect_right
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode, urlsplit, urlunsplit, parse_qsl
from uuid import uuid4
from zoneinfo import ZoneInfo

from fpmeasure import ios_postbacks
from fpmeasure.apple_onboarding import apple_setup_guidance
from fpmeasure.overall_economics import app_store_revenue, google_play_sales, overall_economics


class ServiceError(ValueError):
    pass


def now():
    return datetime.now(UTC).isoformat()


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def bounded(value, label, maximum=200, empty=False):
    if (
        not isinstance(value, str)
        or (not value.strip() and not empty)
        or len(value) > maximum
    ):
        raise ServiceError(f"Invalid {label}")
    return value.strip()


class Service:
    def __init__(self, db_path, public_url):
        self.db_path = str(db_path)
        self.public_url = public_url.rstrip("/")
        parsed = urlsplit(self.public_url)
        if (
            parsed.scheme not in ("https", "http")
            or not parsed.netloc
            or parsed.query
            or parsed.fragment
        ):
            raise ServiceError("Invalid public URL")
        if parsed.scheme == "http" and parsed.hostname not in (
            "127.0.0.1",
            "localhost",
            "::1",
        ):
            raise ServiceError("Public service requires HTTPS")
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS products (
              id TEXT PRIMARY KEY, workspace TEXT NOT NULL, slug TEXT NOT NULL,
              name TEXT NOT NULL, config TEXT NOT NULL, created_at TEXT NOT NULL,
              archived INTEGER NOT NULL DEFAULT 0, UNIQUE(workspace,slug));
            CREATE TABLE IF NOT EXISTS ios_replays (
              product_id TEXT NOT NULL REFERENCES products(id), digest BLOB NOT NULL,
              PRIMARY KEY(product_id,digest));
            CREATE TABLE IF NOT EXISTS ios_counts (
              product_id TEXT NOT NULL REFERENCES products(id), received_day TEXT NOT NULL,
              framework TEXT NOT NULL, network TEXT NOT NULL, source_identifier TEXT NOT NULL,
              conversion_type TEXT NOT NULL, window_index INTEGER NOT NULL, value TEXT NOT NULL,
              n INTEGER NOT NULL,
              PRIMARY KEY(product_id,received_day,framework,network,source_identifier,conversion_type,window_index,value)
            );
            CREATE TABLE IF NOT EXISTS links (
              id TEXT PRIMARY KEY, product_id TEXT NOT NULL REFERENCES products(id),
              slug TEXT UNIQUE NOT NULL, name TEXT NOT NULL, channel TEXT NOT NULL,
              country TEXT NOT NULL, ad TEXT NOT NULL, campaign_token TEXT NOT NULL,
              test_mode INTEGER NOT NULL, archived INTEGER NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS clicks (
              id TEXT PRIMARY KEY, link_id TEXT NOT NULL REFERENCES links(id),
              platform TEXT NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
              consumed INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS installs (
              product_id TEXT NOT NULL REFERENCES products(id), installation TEXT NOT NULL,
              click_id TEXT UNIQUE REFERENCES clicks(id), platform TEXT NOT NULL,
              created_at TEXT NOT NULL, PRIMARY KEY(product_id,installation));
            CREATE TABLE IF NOT EXISTS spend (
              product_id TEXT NOT NULL REFERENCES products(id), day TEXT NOT NULL,
              channel TEXT NOT NULL, campaign TEXT NOT NULL, ad TEXT NOT NULL,
              country TEXT NOT NULL, currency TEXT NOT NULL, spend REAL NOT NULL,
              clicks INTEGER NOT NULL, source TEXT NOT NULL, imported_at TEXT NOT NULL,
              platform TEXT NOT NULL DEFAULT '',
              PRIMARY KEY(product_id,day,channel,campaign,ad,country,currency,source,platform));
            CREATE TABLE IF NOT EXISTS aggregates (
              product_id TEXT NOT NULL REFERENCES products(id), day TEXT NOT NULL,
              channel TEXT NOT NULL, campaign TEXT NOT NULL, country TEXT NOT NULL,
              platform TEXT NOT NULL, source TEXT NOT NULL, installs INTEGER NOT NULL,
              revenue REAL, currency TEXT NOT NULL, imported_at TEXT NOT NULL,
              PRIMARY KEY(product_id,day,channel,campaign,country,platform,source,currency));
            CREATE TABLE IF NOT EXISTS audit (
              id INTEGER PRIMARY KEY, workspace TEXT NOT NULL, product_id TEXT,
              operation TEXT NOT NULL, created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS link_labels (
              link_id TEXT PRIMARY KEY REFERENCES links(id),
              label TEXT NOT NULL, updated_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS exchange_rates (
              day TEXT NOT NULL, base TEXT NOT NULL, quote TEXT NOT NULL,
              rate REAL NOT NULL, source TEXT NOT NULL, PRIMARY KEY(day,base,quote));
            CREATE INDEX IF NOT EXISTS clicks_link ON clicks(link_id,created_at);
            CREATE INDEX IF NOT EXISTS installs_product ON installs(product_id,created_at);
            """)
            if "platform" not in [r[1] for r in db.execute("PRAGMA table_info(spend)")]:
                # The platform is part of the row key, so the table is rebuilt once.
                db.executescript("""
                BEGIN;
                CREATE TABLE spend_with_platform (
                  product_id TEXT NOT NULL REFERENCES products(id), day TEXT NOT NULL,
                  channel TEXT NOT NULL, campaign TEXT NOT NULL, ad TEXT NOT NULL,
                  country TEXT NOT NULL, currency TEXT NOT NULL, spend REAL NOT NULL,
                  clicks INTEGER NOT NULL, source TEXT NOT NULL, imported_at TEXT NOT NULL,
                  platform TEXT NOT NULL DEFAULT '',
                  PRIMARY KEY(product_id,day,channel,campaign,ad,country,currency,source,platform));
                INSERT INTO spend_with_platform
                  SELECT product_id,day,channel,campaign,ad,country,currency,spend,clicks,source,imported_at,''
                  FROM spend;
                DROP TABLE spend;
                ALTER TABLE spend_with_platform RENAME TO spend;
                COMMIT;
                """)

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.db_path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA journal_mode=WAL")
        try:
            with db:
                yield db
        finally:
            db.close()

    def _product(self, db, workspace, product_id):
        row = db.execute(
            "SELECT * FROM products WHERE id=? AND workspace=? AND archived=0",
            (product_id, workspace),
        ).fetchone()
        if row is None:
            raise ServiceError("Product not found or access denied")
        return dict(row)

    def _audit(self, db, workspace, product_id, operation):
        db.execute(
            "INSERT INTO audit(workspace,product_id,operation,created_at) VALUES(?,?,?,?)",
            (workspace, product_id, operation, now()),
        )

    def create_product(
        self,
        workspace,
        slug,
        name,
        android_package=None,
        ios_app_id=None,
        apple_provider_token=None,
        web_url=None,
        timezone="UTC",
        currency="USD",
        measurement_mode="aggregate",
    ):
        if measurement_mode not in ("aggregate", "referral"):
            raise ServiceError("Measurement mode must be aggregate or referral")
        bounded(workspace, "workspace")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,62}", slug):
            raise ServiceError(
                "Product slug must contain 2–63 lowercase letters, digits or hyphens"
            )
        name = bounded(name, "name")
        if android_package and not re.fullmatch(
            r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+", android_package
        ):
            raise ServiceError("Invalid Android package")
        if ios_app_id and not re.fullmatch(r"[0-9]{5,20}", ios_app_id):
            raise ServiceError("Invalid iOS app ID")
        if apple_provider_token and not re.fullmatch(
            r"[0-9]{1,30}", apple_provider_token
        ):
            raise ServiceError("Invalid Apple provider token")
        if web_url:
            p = urlsplit(web_url)
            if (
                p.scheme != "https"
                or not p.hostname
                or p.username
                or p.password
                or p.fragment
            ):
                raise ServiceError("Web destination requires a public HTTPS URL")
            if p.hostname.lower() == "localhost" or "." not in p.hostname:
                raise ServiceError("Invalid web destination")
            try:
                if not ipaddress.ip_address(p.hostname).is_global:
                    raise ServiceError("Private IP destination is not allowed")
            except ValueError as e:
                if isinstance(e, ServiceError):
                    raise
        if not any((android_package, ios_app_id, web_url)):
            raise ServiceError("Register at least one platform destination")
        try:
            ZoneInfo(timezone)
        except (KeyError, ValueError):
            raise ServiceError("Invalid time zone") from None
        if not re.fullmatch(r"[A-Z]{3}", currency):
            raise ServiceError("Currency must be a three-letter code")
        config = dict(
            android_package=android_package,
            ios_app_id=ios_app_id,
            apple_provider_token=apple_provider_token,
            web_url=web_url,
            timezone=timezone,
            currency=currency,
            measurement_mode=measurement_mode,
        )
        with self.db() as db:
            old = db.execute(
                "SELECT * FROM products WHERE workspace=? AND slug=?", (workspace, slug)
            ).fetchone()
            if old:
                if (
                    old["archived"]
                    or json.loads(old["config"]) != config
                    or old["name"] != name
                ):
                    raise ServiceError(
                        "Product slug already exists with different settings"
                    )
                return self.get_product(workspace, old["id"])
            pid = str(uuid4())
            db.execute(
                "INSERT INTO products(id,workspace,slug,name,config,created_at) VALUES(?,?,?,?,?,?)",
                (pid, workspace, slug, name, json.dumps(config), now()),
            )
            self._audit(db, workspace, pid, "create_product")
        return self.get_product(workspace, pid)

    def get_product(self, workspace, product_id):
        with self.db() as db:
            row = self._product(db, workspace, product_id)
        row["config"] = json.loads(row["config"])
        return row

    def list_products(self, workspace):
        with self.db() as db:
            return [
                dict(r) | {"config": json.loads(r["config"])}
                for r in db.execute(
                    "SELECT * FROM products WHERE workspace=? AND archived=0 ORDER BY created_at",
                    (workspace,),
                )
            ]

    def set_apple_provider_token(self, workspace, product_id, apple_provider_token):
        """Complete missing iOS setup once; never replace an existing campaign tag."""
        if not isinstance(apple_provider_token, str) or not re.fullmatch(
            r"[0-9]{1,30}", apple_provider_token
        ):
            raise ServiceError("Invalid Apple provider token")
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            product = self._product(db, workspace, product_id)
            config = json.loads(product["config"])
            if not config.get("ios_app_id"):
                raise ServiceError("Register an iOS app before adding its provider token")
            current = config.get("apple_provider_token")
            if current and current != apple_provider_token:
                raise ServiceError("An existing Apple provider token cannot be replaced")
            if not current:
                config["apple_provider_token"] = apple_provider_token
                db.execute(
                    "UPDATE products SET config=? WHERE id=? AND workspace=?",
                    (json.dumps(config), product_id, workspace),
                )
                self._audit(db, workspace, product_id, "set_apple_provider_token")
        return product | {"config": config}

    def archive_product(self, workspace, product_id):
        with self.db() as db:
            self._product(db, workspace, product_id)
            db.execute("UPDATE products SET archived=1 WHERE id=?", (product_id,))
            self._audit(db, workspace, product_id, "archive_product")
        return {"archived": True, "product_id": product_id}

    def create_link(
        self, workspace, product_id, name, channel, country, ad, test_mode=False
    ):
        name, channel, ad = (
            bounded(v, k) for v, k in [(name, "name"), (channel, "channel"), (ad, "ad")]
        )
        if not re.fullmatch(r"[A-Z]{2}", country):
            raise ServiceError("Country must be a two-letter code")
        with self.db() as db:
            self._product(db, workspace, product_id)
            existing = db.execute(
                "SELECT * FROM links WHERE product_id=? AND name=? AND channel=? AND country=? AND ad=? AND test_mode=? AND archived=0",
                (product_id, name, channel, country, ad, int(test_mode)),
            ).fetchone()
            if existing:
                return dict(existing) | {
                    "url": f"{self.public_url}/r/{existing['slug']}"
                }
            lid, slug = str(uuid4()), secrets.token_urlsafe(12)
            campaign_token = "fp_" + secrets.token_hex(12)
            db.execute(
                "INSERT INTO links(id,product_id,slug,name,channel,country,ad,campaign_token,test_mode,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    lid,
                    product_id,
                    slug,
                    name,
                    channel,
                    country,
                    ad,
                    campaign_token,
                    int(test_mode),
                    now(),
                ),
            )
            self._audit(db, workspace, product_id, "create_link")
            row = dict(db.execute("SELECT * FROM links WHERE id=?", (lid,)).fetchone())
        return row | {"url": f"{self.public_url}/r/{slug}"}

    def list_links(self, workspace, product_id):
        with self.db() as db:
            self._product(db, workspace, product_id)
            return [
                dict(r) | {"url": f"{self.public_url}/r/{r['slug']}"}
                for r in db.execute(
                    "SELECT * FROM links WHERE product_id=? ORDER BY created_at",
                    (product_id,),
                )
            ]

    def link_labels(self, workspace, product_id):
        """Readable names people gave their links, by link ID."""
        with self.db() as db:
            self._product(db, workspace, product_id)
            return {
                r["link_id"]: r["label"]
                for r in db.execute(
                    "SELECT b.link_id,b.label FROM link_labels b JOIN links l ON l.id=b.link_id WHERE l.product_id=?",
                    (product_id,),
                )
            }

    def label_link(self, workspace, product_id, link_id, label):
        """Show a link under a readable name. Its own name still matches imported spend."""
        label = bounded(label, "name: use at most 80 characters", 80, empty=True)
        if label and not label.isprintable():
            raise ServiceError("Invalid name: use one line of text")
        with self.db() as db:
            self._product(db, workspace, product_id)
            if not db.execute(
                "SELECT 1 FROM links WHERE id=? AND product_id=?", (link_id, product_id)
            ).fetchone():
                raise ServiceError("Link not found")
            if label:
                db.execute(
                    "INSERT INTO link_labels VALUES(?,?,?) ON CONFLICT(link_id) "
                    "DO UPDATE SET label=excluded.label, updated_at=excluded.updated_at",
                    (link_id, label, now()),
                )
            else:
                db.execute("DELETE FROM link_labels WHERE link_id=?", (link_id,))
            self._audit(db, workspace, product_id, "label_link")
        return {"link_id": link_id, "label": label or None}

    def archive_link(self, workspace, product_id, link_id):
        with self.db() as db:
            self._product(db, workspace, product_id)
            row = db.execute(
                "SELECT id FROM links WHERE id=? AND product_id=?",
                (link_id, product_id),
            ).fetchone()
            if not row:
                raise ServiceError("Link not found")
            db.execute("UPDATE links SET archived=1 WHERE id=?", (link_id,))
            self._audit(db, workspace, product_id, "archive_link")
        return {"archived": True, "link_id": link_id}

    def resolve_link(self, slug, platform):
        if platform not in ("android", "ios", "web"):
            raise ServiceError("Select android, ios or web")
        with self.db() as db:
            row = db.execute(
                "SELECT l.*,p.config FROM links l JOIN products p ON p.id=l.product_id WHERE l.slug=? AND l.archived=0 AND p.archived=0",
                (slug,),
            ).fetchone()
            if row is None:
                raise ServiceError("Link not found")
            cfg = json.loads(row["config"])
            aggregate = cfg.get("measurement_mode", "aggregate") == "aggregate"
            if aggregate:
                tags = {
                    "utm_source": row["channel"],
                    "utm_campaign": row["campaign_token"],
                }
                if platform == "android" and cfg["android_package"]:
                    url = "https://play.google.com/store/apps/details?" + urlencode(
                        {
                            "id": cfg["android_package"],
                            **tags,
                            "referrer": urlencode(tags),
                        }
                    )
                elif platform == "ios" and cfg["ios_app_id"]:
                    if not cfg["apple_provider_token"]:
                        raise ServiceError(
                            "Apple provider token required for iOS campaign measurement"
                        )
                    url = (
                        f"https://apps.apple.com/app/apple-store/id{cfg['ios_app_id']}?"
                        + urlencode(
                            {
                                "ct": row["campaign_token"],
                                "pt": cfg["apple_provider_token"],
                                "mt": "8",
                            }
                        )
                    )
                elif platform == "web" and cfg["web_url"]:
                    parsed = urlsplit(cfg["web_url"])
                    query = dict(parse_qsl(parsed.query)) | tags
                    # Strip known person-level identifiers from the configured destination.
                    for key in ("fp_click", "fp_product", "fbclid", "gclid", "msclkid"):
                        query.pop(key, None)
                    url = urlunsplit(
                        (
                            parsed.scheme,
                            parsed.netloc,
                            parsed.path,
                            urlencode(query),
                            "",
                        )
                    )
                else:
                    raise ServiceError("Platform destination is not configured")
                return {
                    "url": url,
                    "referral_token": None,
                    "product_id": row["product_id"],
                    "method": "store_campaign_aggregate"
                    if platform != "web"
                    else "campaign_tags_only",
                }
            token = secrets.token_urlsafe(32)
            # No IP, user-agent, external ad click ID or raw token is persisted.
            if platform == "android" and cfg["android_package"]:
                referrer = urlencode(
                    {"fp_product": row["product_id"], "fp_click": token}
                )
                url = "https://play.google.com/store/apps/details?" + urlencode(
                    {"id": cfg["android_package"], "referrer": referrer}
                )
            elif platform == "ios" and cfg["ios_app_id"]:
                if not cfg["apple_provider_token"]:
                    raise ServiceError(
                        "Apple provider token required for iOS campaign measurement"
                    )
                query = {"ct": row["campaign_token"], "mt": "8"}
                if cfg["apple_provider_token"]:
                    query["pt"] = cfg["apple_provider_token"]
                url = (
                    f"https://apps.apple.com/app/apple-store/id{cfg['ios_app_id']}?"
                    + urlencode(query)
                )
            elif platform == "web" and cfg["web_url"]:
                p = urlsplit(cfg["web_url"])
                query = dict(parse_qsl(p.query)) | {
                    "fp_product": row["product_id"],
                    "fp_click": token,
                }
                url = urlunsplit((p.scheme, p.netloc, p.path, urlencode(query), ""))
            else:
                raise ServiceError("Platform destination is not configured")
            db.execute(
                "INSERT INTO clicks(id,link_id,platform,created_at,expires_at) VALUES(?,?,?,?,?)",
                (
                    digest(token),
                    row["id"],
                    platform,
                    now(),
                    (datetime.now(UTC) + timedelta(days=30)).isoformat(),
                ),
            )
        return {
            "url": url,
            "referral_token": None if platform == "ios" else token,
            "product_id": row["product_id"],
            "method": "apple_campaign_aggregate"
            if platform == "ios"
            else "first_party_referral",
        }

    def record_install(self, product_id, installation_id, platform, referral_token):
        bounded(installation_id, "anonymous installation ID", 200)
        bounded(referral_token, "referral token", 200)
        if platform not in ("android", "web"):
            raise ServiceError(
                "Deferred install attribution is supported for Android; iOS uses Apple aggregates"
            )
        with self.db() as db:
            product = db.execute(
                "SELECT config FROM products WHERE id=? AND archived=0", (product_id,)
            ).fetchone()
            if (
                product is None
                or json.loads(product["config"]).get("measurement_mode", "aggregate")
                != "referral"
            ):
                raise ServiceError(
                    "Individual install events disabled in aggregate mode"
                )
            # Serialize consumption/deduplication, including concurrent request retries.
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT c.*,l.product_id FROM clicks c JOIN links l ON l.id=c.link_id JOIN products p ON p.id=l.product_id WHERE c.id=? AND l.product_id=? AND l.archived=0 AND p.archived=0",
                (digest(referral_token), product_id),
            ).fetchone()
            if row is None or row["platform"] != platform or row["expires_at"] < now():
                raise ServiceError("Invalid or expired referral")
            iid = digest(installation_id)
            existing = db.execute(
                "SELECT click_id FROM installs WHERE product_id=? AND installation=?",
                (product_id, iid),
            ).fetchone()
            if existing:
                if existing["click_id"] != row["id"]:
                    raise ServiceError(
                        "Installation already attributed; first attribution is immutable"
                    )
                return {"attributed": True, "duplicate": True}
            if row["consumed"]:
                raise ServiceError("Referral already consumed")
            db.execute(
                "INSERT INTO installs VALUES(?,?,?,?,?)",
                (product_id, iid, row["id"], platform, now()),
            )
            db.execute("UPDATE clicks SET consumed=1 WHERE id=?", (row["id"],))
        return {"attributed": True, "duplicate": False}

    def import_spend(self, workspace, product_id, rows, source="manual"):
        source = bounded(source, "source", 100)
        if len(rows) > 10000:
            raise ServiceError("Maximum 10000 rows per import")
        validated = []
        for r in rows:
            try:
                day = date.fromisoformat(r["day"]).isoformat()
                currency = r["currency"]
                if not re.fullmatch(r"[A-Z]{3}", currency):
                    raise ValueError()
                spend = float(r["spend"])
                clicks = int(r["clicks"])
                if (
                    not math.isfinite(spend)
                    or spend < 0
                    or clicks < 0
                    or clicks != r["clicks"]
                ):
                    raise ValueError()
                fields = [
                    bounded(r.get(k, ""), k, empty=k in ("ad", "country"))
                    for k in ("channel", "campaign", "ad", "country")
                ]
                platform = r.get("platform", "")
                if platform not in ("", "android", "ios"):
                    raise ValueError()
            except (KeyError, ValueError, TypeError):
                raise ServiceError("Invalid spend row") from None
            validated.append(
                (product_id, day, *fields, currency, spend, clicks, source, now(), platform)
            )
        with self.db() as db:
            self._product(db, workspace, product_id)
            db.executemany(
                "INSERT INTO spend(product_id,day,channel,campaign,ad,country,currency,spend,clicks,source,imported_at,platform) VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(product_id,day,channel,campaign,ad,country,currency,source,platform) DO UPDATE SET spend=excluded.spend,clicks=excluded.clicks,imported_at=excluded.imported_at",
                validated,
            )
            self._audit(db, workspace, product_id, "import_spend")
        return {"imported": len(validated), "source": source}

    def import_exchange_rates(self, rows, source):
        """Published daily rates (for example NBP averages); operator or runtime only."""
        source = bounded(source, "source", 100)
        validated = []
        for r in rows:
            try:
                day = date.fromisoformat(r["day"]).isoformat()
                rate = float(r["rate"])
                if (
                    not all(re.fullmatch(r"[A-Z]{3}", r[k]) for k in ("base", "quote"))
                    or not math.isfinite(rate)
                    or rate <= 0
                ):
                    raise ValueError()
            except (KeyError, ValueError, TypeError):
                raise ServiceError("Invalid exchange rate row") from None
            validated.append((day, r["base"], r["quote"], rate, source))
        with self.db() as db:
            db.executemany("INSERT OR REPLACE INTO exchange_rates VALUES (?,?,?,?,?)", validated)
        return {"imported": len(validated), "source": source}

    @staticmethod
    def _longest_periods(periods):
        """Pick non-overlapping periods, longest granularity first: {(granularity, start): end}."""
        rank = {"MONTHLY": 0, "WEEKLY": 1, "DAILY": 2}
        taken, chosen = [], {}
        for granularity, first, last in sorted(periods, key=lambda p: (rank.get(p[0], 2), p[1])):
            if all(last < a or first > b for a, b in taken):
                taken.append((first, last))
                chosen[(granularity, first)] = last
        return chosen

    def _commerce(self, db, product_id, family, keys, start, end):
        """Summed App Store commerce rows for a campaign, each day counted once."""
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='app_store_commerce_rows'"
        ).fetchone():
            return None, []
        chosen = self._longest_periods(db.execute(
            "SELECT granularity, period_start, period_end FROM app_store_commerce_periods "
            "WHERE product_id=? AND family=? AND period_start>=? AND period_end<=?",
            (product_id, family, start, end),
        ).fetchall())
        rows = [
            r for r in db.execute(
                "SELECT granularity, period_start, item, count, proceeds_usd FROM app_store_commerce_rows "
                "WHERE product_id=? AND family=? AND campaign IN (?,?)",
                (product_id, family, *keys),
            )
            if (r["granularity"], r["period_start"]) in chosen
        ]
        return (max(chosen.values()) if chosen else None), rows

    @staticmethod
    def _store_views(db, product_id, start, end):
        """App Store page views and impressions per campaign, as minimums: {campaign: views}.

        Apple leaves small groups out of days and months alike. Both describe the
        same views, so a month counts once, with whichever of the two names more.
        """
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='app_store_commerce_rows'"
        ).fetchone():
            return {}
        scope = ("FROM app_store_commerce_periods p {} WHERE p.product_id=? AND p.family='engagement' "
                 "AND p.period_start>=? AND p.period_end<=?")
        through = db.execute("SELECT MAX(p.period_end) " + scope.format(""), (product_id, start, end)).fetchone()[0]
        months, first = {}, {}
        for r in db.execute(
            "SELECT r.campaign, r.item, r.granularity, r.period_start, SUM(r.count) n "
            + scope.format("JOIN app_store_commerce_rows r ON r.product_id=p.product_id AND r.family=p.family "
                           "AND r.granularity=p.granularity AND r.period_start=p.period_start")
            + " AND r.campaign<>'' AND r.item IN ('Page view','Impression') AND r.count IS NOT NULL "
            "GROUP BY r.campaign, r.item, r.granularity, r.period_start",
            (product_id, start, end),
        ):
            counts = months.setdefault((r["campaign"], r["item"]), {}).setdefault(r["period_start"][:7], {})
            counts[r["granularity"]] = counts.get(r["granularity"], 0) + r["n"]
            first[r["campaign"]] = min(first.get(r["campaign"], r["period_start"]), r["period_start"])

        def total(campaign, item):
            found = months.get((campaign, item))
            return max(0, sum(max(counts.values()) for counts in found.values())) if found else None

        return {
            campaign: {"page_views": total(campaign, "Page view"), "impressions": total(campaign, "Impression"),
                       "first_period": day, "report_through": through, "lower_bound": True}
            for campaign, day in first.items()
        }

    def import_outcomes(self, workspace, product_id, rows, source):
        source = bounded(source, "source", 100)
        if len(rows) > 10000:
            raise ServiceError("Maximum 10000 rows per import")
        validated = []
        for r in rows:
            try:
                day = date.fromisoformat(r["day"]).isoformat()
                installs = int(r["installs"])
                if installs < 0 or installs != r["installs"]:
                    raise ValueError()
                fields = [
                    bounded(r.get(k, ""), k, empty=k == "country")
                    for k in ("channel", "campaign", "country", "platform")
                ]
                revenue = r.get("revenue")
                currency = r.get("currency", "")
                if revenue is not None:
                    revenue = float(revenue)
                    if (
                        not math.isfinite(revenue)
                        or revenue < 0
                        or not re.fullmatch("[A-Z]{3}", currency)
                    ):
                        raise ValueError()
            except (KeyError, ValueError, TypeError):
                raise ServiceError("Invalid aggregate outcome row") from None
            validated.append(
                (product_id, day, *fields, source, installs, revenue, currency, now())
            )
        with self.db() as db:
            self._product(db, workspace, product_id)
            db.executemany(
                "INSERT INTO aggregates VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(product_id,day,channel,campaign,country,platform,source,currency) DO UPDATE SET installs=excluded.installs,revenue=excluded.revenue,imported_at=excluded.imported_at",
                validated,
            )
            self._audit(db, workspace, product_id, "import_outcomes")
        return {"imported": len(validated), "source": source}

    def report(self, workspace, product_id, since=None, until=None, test_mode=False):
        try:
            start = date.fromisoformat(since).isoformat() if since else "0001-01-01"
            end = date.fromisoformat(until).isoformat() if until else "9999-12-31"
            if start > end:
                raise ValueError()
        except ValueError:
            raise ServiceError("Invalid date range") from None
        with self.db() as db:
            product = self._product(db, workspace, product_id)
            links = []
            for l in db.execute(
                "SELECT * FROM links WHERE product_id=? AND test_mode=?",
                (product_id, int(test_mode)),
            ):
                clicks = db.execute(
                    "SELECT COUNT(*) FROM clicks WHERE link_id=? AND substr(created_at,1,10) BETWEEN ? AND ?",
                    (l["id"], start, end),
                ).fetchone()[0]
                installs = db.execute(
                    "SELECT COUNT(*) FROM installs i JOIN clicks c ON c.id=i.click_id WHERE c.link_id=? AND substr(i.created_at,1,10) BETWEEN ? AND ?",
                    (l["id"], start, end),
                ).fetchone()[0]
                links.append(
                    {
                        k: l[k]
                        for k in (
                            "id",
                            "name",
                            "channel",
                            "country",
                            "ad",
                            "campaign_token",
                            "archived",
                        )
                    }
                    | {"clicks": clicks, "installs": installs}
                )
            costs = (
                []
                if test_mode
                else [
                    dict(r)
                    for r in db.execute(
                        "SELECT currency,source,SUM(spend) spend,SUM(clicks) platform_clicks,MAX(day) data_through,MAX(imported_at) last_import FROM spend WHERE product_id=? AND day BETWEEN ? AND ? GROUP BY currency,source",
                        (product_id, start, end),
                    )
                ]
            )
            spend_rows = (
                []
                if test_mode
                else [
                    dict(r)
                    for r in db.execute(
                        "SELECT day,channel,campaign,ad,country,platform,currency,spend,clicks,source,imported_at FROM spend WHERE product_id=? AND day BETWEEN ? AND ? ORDER BY day,campaign",
                        (product_id, start, end),
                    )
                ]
            )
            outcomes = (
                []
                if test_mode
                else [
                    dict(r)
                    for r in db.execute(
                        "SELECT day,channel,campaign,country,platform,source,installs,revenue,currency,imported_at FROM aggregates WHERE product_id=? AND day BETWEEN ? AND ? ORDER BY day",
                        (product_id, start, end),
                    )
                ]
            )
            link_results = self._link_results(db, product_id, links, start, end)
            for link, result in zip(links, link_results):
                result["economics"] = (
                    None if test_mode else self._link_economics(db, product_id, result, start, end)
                )
            store_results = (
                {"google_play": None, "app_store": None}
                if test_mode  # test-mode reports exclude provider imports
                else self._store_results(db, product_id, start, end)
            )
            if store_results["app_store"] is not None:
                store_results["app_store"]["revenue"] = app_store_revenue(db, product_id, start, end)
            if store_results["google_play"] is not None:
                store_results["google_play"]["sales"] = google_play_sales(db, product_id, start, end, self._exchange_rate)
            postbacks = [] if test_mode else ios_postbacks.groups(db, product_id, start, end)
            overall = None if test_mode else overall_economics(
                db, product_id, start, end, exchange_rate=self._exchange_rate,
                store_results=lambda first, last: self._store_results(db, product_id, first, last),
            )
        mode = json.loads(product["config"]).get("measurement_mode", "aggregate")
        installs = sum(l["installs"] for l in links)
        totals = {"clicks": sum(l["clicks"] for l in links), "installs": installs}
        if mode == "aggregate":
            totals = {"clicks": None, "installs": None}
            links = [l | {"clicks": None, "installs": None} for l in links]
        return {
            "product_id": product_id,
            "product_name": product["name"],
            "generated_at": now(),
            "date_basis": "First-party UTC; provider aggregates retain source calendar dates",
            "since": since,
            "until": until,
            "test_mode": test_mode,
            "measurement_mode": mode,
            "totals": totals,
            "revenue_status": "reported_aggregate"
            if any(r["revenue"] is not None for r in outcomes)
            else "unavailable",
            "links": links,
            "link_results": link_results,
            "store_results": store_results,
            "ios_postbacks": postbacks,
            "overall_economics": overall,
            "costs": costs,
            "spend_rows": spend_rows,
            "aggregate_outcomes": outcomes,
            "measurement_status": "provider_aggregates_only"
            if mode == "aggregate"
            else (
                "attributed_first_opens_received"
                if installs
                else "no_attributed_installs"
            ),
            "limitations": [
                "First opens are reported by the app using a valid referral, not verified store downloads.",
                "Click counts may include bots; not unique people.",
                "Provider day boundaries may differ from UTC; cross-source daily counts are not automatically reconciled.",
                "Aggregate provider outcomes are separate; never add them to first-party counts.",
                "Cost per install and return on ad spend are shown per link and platform only when spend, store installs and campaign revenue are matched by the link's token or name, share one currency and cover the same days; otherwise they stay unknown.",
                "Overall cost per install and return on ad spend divide all spend recorded for a platform by everything the store reports for the same days. They include people who came without an ad, so for the ads alone the cost is higher and the return lower. Never present them as campaign results.",
                "Cost per install uses store-reported installs (Google Play acquisitions, App Store first-time downloads), not ad-platform installs. Campaign revenue comes from imported aggregates and usually arrives later than spend.",
                "iOS App Store campaign data is aggregate, not per-person deferred attribution.",
                "First opens from Google Analytics are an early Android count for links Google Play has not listed yet. Google Play's acquisitions replace them and the two are never added. When reporting freshness, show first_opens_after_play separately through first_opens_through for each Android link with newer data.",
                "Google Play sales cover all customers, before Google's fee, and Google does not say when a buyer installed the app. Never divide them by ad spend or add them to App Store proceeds, which are after Apple's commission.",
                "Google Play folds small UTM values into 'Other' and both stores report with a delay; a link absent from a store report is unknown, not zero.",
                "App Store campaign counts are aggregates with privacy thresholds; download types stay separate and are never added together.",
            ],
        }

    APPLE_ACQUISITIONS = ("first_time_download", "redownload")
    APPLE_EXCLUDED = ("auto_update", "manual_update", "restore")

    def _store_results(self, db, product_id, start, end):
        """Product totals per store for the dashboard, kept apart by store.

        Google Play totals come from the country breakdown (every acquisition
        has a country); top sources come from the traffic-source breakdown of
        the same report. App Store counts only first-time downloads and
        redownloads; updates and restores are reported separately as excluded.
        """
        tables = {
            r[0]
            for r in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name IN "
                "('provider_report_rows','app_store_rows','app_store_periods','app_store_total_days')"
            )
        }
        google_play = app_store = None
        if "provider_report_rows" in tables:
            # One source per store: two sources for the same app would repeat
            # the same acquisitions. Use the one with the latest reported day.
            chosen = db.execute(
                "SELECT source_id, MIN(day), MAX(day) FROM provider_report_rows "
                "WHERE product_id=? AND breakdown='country' GROUP BY source_id "
                "ORDER BY MAX(day) DESC, source_id LIMIT 1",
                (product_id,),
            ).fetchone()
            if chosen is not None:
                source_id, first_day, report_through = chosen
                days = [
                    {"day": r[0], "acquisitions": r[1], "visitors": r[2], "incomplete": bool(r[3])}
                    for r in db.execute(
                        "SELECT day, SUM(acquisitions), SUM(visitors), SUM(acquisitions IS NULL) "
                        "FROM provider_report_rows WHERE product_id=? AND source_id=? "
                        "AND breakdown='country' AND day BETWEEN ? AND ? GROUP BY day ORDER BY day",
                        (product_id, source_id, start, end),
                    )
                ]
                sources = [
                    {"traffic_source": r[0], "utm_source": r[1], "utm_campaign": r[2], "acquisitions": r[3]}
                    for r in db.execute(
                        "SELECT traffic_source, utm_source, utm_campaign, SUM(acquisitions) a "
                        "FROM provider_report_rows WHERE product_id=? AND source_id=? "
                        "AND breakdown='traffic_source' AND day BETWEEN ? AND ? GROUP BY 1,2,3 "
                        "HAVING a IS NOT NULL ORDER BY a DESC, 1, 2, 3 LIMIT 8",
                        (product_id, source_id, start, end),
                    )
                ]
                google_play = {
                    "metric": "store_listing_acquisitions",
                    "source_id": source_id,
                    "first_day": first_day,
                    "report_through": report_through,
                    "totals": {
                        "acquisitions": sum(d["acquisitions"] or 0 for d in days),
                        "visitors": sum(d["visitors"] or 0 for d in days),
                    },
                    # Days where Google left a number blank: totals exclude them, never as zero.
                    "incomplete_days": sum(d["incomplete"] for d in days),
                    "days": days,
                    "top_sources": sources,
                }
        if {"app_store_rows", "app_store_periods"} <= tables:
            # Standard and detailed reports describe the same downloads; prefer
            # detailed (it carries campaigns), then the latest reported period.
            chosen = db.execute(
                "SELECT p.source_id, MIN(p.period_start), MAX(p.period_start) FROM app_store_periods p "
                "LEFT JOIN app_store_sources s ON s.product_id=p.product_id AND s.source_id=p.source_id "
                "WHERE p.product_id=? AND COALESCE(s.granularity,'DAILY')='DAILY' GROUP BY p.source_id "
                "ORDER BY COALESCE(s.variant='detailed', 0) DESC, MAX(p.period_start) DESC, p.source_id LIMIT 1",
                (product_id,),
            ).fetchone()
            # Standard reports hold the whole count. Detailed ones leave small groups out, so
            # they only fill the days no Standard report describes, as "at least". A Standard
            # day comes from the newest report: the automatic import or a connected source.
            standard = {
                r[0]: (r[1], None) for r in db.execute(
                    "SELECT day, processing_date FROM app_store_total_days "
                    "WHERE product_id=? AND family='downloads_total'", (product_id,),
                )
            } if "app_store_total_days" in tables else {}
            for day, processed, source in db.execute(
                "SELECT p.period_start, p.processing_date, p.source_id FROM app_store_periods p "
                "JOIN app_store_sources s ON s.product_id=p.product_id AND s.source_id=p.source_id "
                "WHERE p.product_id=? AND s.variant='standard' AND s.granularity='DAILY' ORDER BY p.source_id",
                (product_id,),
            ):
                if day not in standard or standard[day][0] < processed:
                    standard[day] = (processed, source)
            if chosen is not None or standard:
                source_id, first_period, report_through = chosen or (None, min(standard), max(standard))
                if standard:
                    first_period = min(first_period, min(standard))
                    report_through = max(report_through, max(standard))
                rows = [
                    (day, "standard", kind, source, count)
                    for day, kind, source, count in db.execute(
                        "SELECT day, item, source_type, count FROM app_store_totals WHERE product_id=? "
                        "AND family='downloads_total' AND day BETWEEN ? AND ?",
                        (product_id, start, end),
                    ) if standard[day][1] is None
                ] if "app_store_total_days" in tables else []
                for source, period, dimensions, count in db.execute(
                    "SELECT source_id, period_start, dimensions, count FROM app_store_rows WHERE product_id=? "
                    "AND period_start BETWEEN ? AND ? ORDER BY period_start, position",
                    (product_id, start, end),
                ):
                    if source == (standard[period][1] if period in standard else source_id):
                        data = json.loads(dimensions)
                        rows.append((period, "standard" if period in standard else "detailed",
                                     data.get("download_type"), data.get("source_type"), count))
                # Apple completes a day in the report processed two days later.
                processed = dict(db.execute(
                    "SELECT period_start, processing_date FROM app_store_periods WHERE product_id=? AND source_id=?",
                    (product_id, source_id),
                ).fetchall()) if source_id else {}
                processed |= {day: report[0] for day, report in standard.items()}
                by_day, excluded, by_source = {}, dict.fromkeys(self.APPLE_EXCLUDED, 0), {}
                hidden = dict.fromkeys(self.APPLE_ACQUISITIONS, 0)
                for period, report, kind, source, count in rows:
                    day = by_day.setdefault(period, {
                        "day": period, "report": report, "first_time_download": 0, "redownload": 0,
                        "lower_bound": report == "detailed",
                        "complete": processed[period] >= (date.fromisoformat(period) + timedelta(days=2)).isoformat(),
                    })
                    if kind in excluded:
                        excluded[kind] += count if count and count > 0 else 0
                    elif kind in self.APPLE_ACQUISITIONS:
                        if count is None:
                            day["lower_bound"] = True  # Apple hid a small count
                            hidden[kind] += 1
                        else:
                            day[kind] += count
                            source = source or "Not reported"
                            by_source[source] = by_source.get(source, 0) + count
                days = [by_day[k] for k in sorted(by_day)]
                app_store = {
                    "metric": "app_store_downloads",
                    "source_id": source_id,
                    "first_period": first_period,
                    "report_through": report_through,
                    "totals": {kind: sum(d[kind] for d in days) for kind in self.APPLE_ACQUISITIONS},
                    # Rows Apple hid per download type: those totals are lower bounds.
                    "hidden_rows": hidden,
                    "excluded": excluded,
                    "days": days,
                    "top_sources": [
                        {"source_type": k, "downloads": v}
                        for k, v in sorted(by_source.items(), key=lambda item: (-item[1], item[0]))[:8]
                    ],
                    "lower_bound": any(d["lower_bound"] for d in days),
                }
        return {"google_play": google_play, "app_store": app_store}

    APPLE_PAID_STARTS = ("Full price from free trial", "Full price subscription start activation")

    @staticmethod
    def _exchange_rate(db, base, quote, day):
        """The latest published rate up to that day, if it is at most a week old."""
        row = db.execute(
            "SELECT day, rate FROM exchange_rates WHERE base=? AND quote=? AND day<=? ORDER BY day DESC LIMIT 1",
            (base, quote, day),
        ).fetchone()
        if row is None or (date.fromisoformat(day) - date.fromisoformat(row["day"])).days > 7:
            return None
        return row["rate"]

    @staticmethod
    def _campaign_total(db, product_id, token, start, end):
        """The newest whole total from an App Store Connect file that fits the selected dates.

        A file that starts before the link is as good as one that starts with it.
        """
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='app_store_campaign_totals'"
        ).fetchone():
            return None
        return db.execute(
            "SELECT t.* FROM app_store_campaign_totals t JOIN links l ON l.product_id=t.product_id AND l.campaign_token=t.campaign "
            "WHERE t.product_id=? AND t.campaign=? AND t.downloads IS NOT NULL AND t.end_day<=? "
            "AND MAX(t.start_day, substr(l.created_at,1,10))>=? ORDER BY t.end_day DESC, t.start_day LIMIT 1",
            (product_id, token, end, start),
        ).fetchone()

    @staticmethod
    def _first_opens(db, product_id, token, start, end, play_through):
        """Android first opens that Google Analytics ties to this link, and the last whole day they cover.

        Nothing found is unknown: Google can leave small counts out.
        """
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='analytics_first_opens'"
        ).fetchone():
            return None
        row = db.execute(
            "SELECT SUM(o.users) users, SUM(CASE WHEN o.day > ? THEN o.users END) after_play, c.through "
            "FROM analytics_first_opens o JOIN analytics_connections c USING(product_id) "
            "WHERE o.product_id=? AND o.campaign=? AND o.day BETWEEN ? AND ?",
            (play_through, product_id, token, start, end),
        ).fetchone()
        return (row["users"], min(end, row["through"]), row["after_play"] or None) if row["users"] else None

    @staticmethod
    def _revenuecat_proceeds(db, product_id, token, start, end, *, ios=False):
        """Store-specific proceeds RevenueCat explicitly ties to this link.

        Its own source name keeps it apart from revenue someone imported by hand, even under the name revenuecat.
        """
        table = "revenuecat_ios_proceeds" if ios else "revenuecat_proceeds"
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone():
            return []
        return db.execute(
            f"SELECT day,'revenuecat_connection' source,currency,proceeds revenue FROM {table} "
            "WHERE product_id=? AND campaign=? AND day BETWEEN ? AND ?",
            (product_id, token, start, end),
        ).fetchall()

    def _link_economics(self, db, product_id, result, start, end):
        """Spend, installs and revenue for one link, per platform, with honest gaps."""
        keys = (result["campaign_token"], result["name"])
        spend_rows = db.execute(
            "SELECT day,platform,currency,spend FROM spend WHERE product_id=? "
            "AND campaign IN (?,?) AND day BETWEEN ? AND ?",
            (product_id, *keys, start, end),
        ).fetchall()
        unassigned = {}
        for r in spend_rows:
            if not r["platform"]:
                unassigned[r["currency"]] = unassigned.get(r["currency"], 0.0) + r["spend"]
        economics = {
            "unassigned_spend": [
                {"currency": c, "spend": round(v, 2)} for c, v in sorted(unassigned.items())
            ]
        }
        stores = {
            "android": (result["google_play"], lambda s: s["acquisitions"], False),
            "ios": (
                result["app_store"],
                lambda s: (s["downloads"] or {}).get("first_time_download", 0),
                bool(result["app_store"].get("lower_bound")),
            ),
        }
        for platform, (store, count, lower_bound) in stores.items():
            rows = [r for r in spend_rows if r["platform"] == platform]
            currencies = sorted({r["currency"] for r in rows})
            reported = store["status"] == "reported"
            installs = count(store) if reported else None
            # Apple's reports leave groups out; the file holds the whole total, unless it is older and smaller.
            whole = self._campaign_total(db, product_id, result["campaign_token"], start, end) if platform == "ios" else None
            if whole and whole["downloads"] < (installs or 0):
                whole = None
            if whole:
                installs, lower_bound = whole["downloads"], False
            # Google Play is days late. Until it names the link, first opens stand in for installs.
            opened = self._first_opens(
                db, product_id, result["campaign_token"], start, end, store["report_through"]
            ) if platform == "android" else None
            early = opened if installs is None else None
            if early:
                installs = early[0]
            item = {
                "spend": None, "currency": None, "installs": installs,
                "installs_source": "campaigns_file" if whole else "google_analytics" if early else "store_report" if reported else None,
                "installs_lower_bound": lower_bound if reported else False,
                "cpi": None, "cpi_spend": None, "cpi_through": None, "cpi_status": None,
                "revenue": None, "revenue_source": None,
                "roas": None, "roas_spend": None, "roas_through": None, "roas_status": None,
                "revenue_usd": None, "exchange_rate": None, "trial_starts": None, "paid_starts": None,
                "first_opens": opened[0] if opened else None, "first_opens_through": opened[1] if opened else None,
                "first_opens_after_play": opened[2] if opened else None,
            }
            economics[platform] = item
            if platform == "ios":
                _, events = self._commerce(db, product_id, "subscription_events", keys, start, end)
                if events:
                    item["trial_starts"] = sum(
                        r["count"] or 0 for r in events if r["item"] == "Free trial start activation"
                    )
                    item["paid_starts"] = sum(
                        r["count"] or 0 for r in events if r["item"] in self.APPLE_PAID_STARTS
                    )
            if not rows:
                item["cpi_status"] = item["roas_status"] = "no_platform_spend"
                continue
            if len(currencies) > 1:
                item["cpi_status"] = item["roas_status"] = "mixed_currencies"
                continue
            currency = currencies[0]
            item["spend"], item["currency"] = round(sum(r["spend"] for r in rows), 2), currency

            def spent_through(day, since=""):
                return round(sum(r["spend"] for r in rows if since <= r["day"] <= day), 2)

            if installs is None:
                item["cpi_status"] = "installs_unknown"
            else:
                # A store reports late: spend after its last reported day has no installs yet.
                through = whole["end_day"] if whole else early[1] if early else min(end, store["report_through"])
                item["cpi_through"] = through
                item["cpi_spend"] = spent_through(through, whole["start_day"] if whole else "")
                if not installs:
                    item["cpi_status"] = "no_installs"
                elif not item["cpi_spend"]:
                    item["cpi_status"] = "no_spend_in_reported_days"
                else:
                    item["cpi"] = round(item["cpi_spend"] / installs, 4)
                    item["cpi_status"] = "early" if early else "at_most" if lower_bound else "ok"
            revenue = db.execute(
                "SELECT day,source,currency,revenue FROM aggregates WHERE product_id=? "
                "AND campaign IN (?,?) AND platform=? AND revenue IS NOT NULL AND day BETWEEN ? AND ?",
                (product_id, *keys, platform, start, end),
            ).fetchall()
            if platform == "android":
                connected = self._revenuecat_proceeds(db, product_id, result["campaign_token"], start, end)
                # Days without a purchase say less than revenue someone imported by hand.
                if not revenue or any(r["revenue"] for r in connected):
                    revenue += connected
            purchases_through, purchases = (
                self._commerce(db, product_id, "purchases", keys, start, end)
                if platform == "ios" and not revenue else (None, [])
            )
            proceeds = round(sum(r["proceeds_usd"] or 0 for r in purchases), 2)
            from_file = bool(whole and whole["proceeds_usd"] and not revenue and whole["proceeds_usd"] >= proceeds)
            # Apple and manual aggregates take precedence. Never add duplicate store receipts.
            if platform == "ios" and not (revenue or purchases or from_file):
                revenue = self._revenuecat_proceeds(db, product_id, result["campaign_token"], start, end, ios=True)
            if purchases or from_file:
                # Apple reports proceeds in USD. Its reports withhold small rows: a lower bound.
                item["revenue_usd"], item["revenue_source"], item["roas_through"] = (
                    (whole["proceeds_usd"], "campaigns_file", whole["end_day"]) if from_file
                    else (proceeds, "app_store_purchases", purchases_through))
                rate = 1.0 if currency == "USD" else self._exchange_rate(db, "USD", currency, item["roas_through"])
                if rate is None:
                    item["roas_status"] = "exchange_rate_unknown"
                else:
                    item["exchange_rate"] = None if currency == "USD" else rate
                    item["revenue"] = round(item["revenue_usd"] * rate, 2)
                    item["roas_spend"] = spent_through(item["roas_through"], whole["start_day"] if from_file else "")
                    if item["roas_spend"]:
                        item["roas"] = round(item["revenue"] / item["roas_spend"], 4)
                        item["roas_status"] = "ok" if from_file else "at_least"
                    else:
                        item["roas_status"] = "no_spend_in_revenue_days"
            elif not revenue:
                item["roas_status"] = "revenue_unknown"
            elif len({r["source"] for r in revenue}) > 1:
                item["roas_status"] = "overlapping_revenue_sources"
            elif {r["currency"] for r in revenue} != {currency}:
                item["roas_status"] = "currency_mismatch"
            else:
                item["revenue"] = round(sum(r["revenue"] for r in revenue), 2)
                item["revenue_source"] = revenue[0]["source"]
                item["roas_through"] = max(r["day"] for r in revenue)
                item["roas_spend"] = spent_through(item["roas_through"])
                if item["roas_spend"]:
                    item["roas"] = round(item["revenue"] / item["roas_spend"], 4)
                    # RevenueCat knows the campaign only of buyers whose app passed it on.
                    item["roas_status"] = "at_least" if item["revenue_source"] == "revenuecat_connection" else "ok"
                else:
                    item["roas_status"] = "no_spend_in_revenue_days"
        return economics

    @staticmethod
    def _missing_reason(link, stored, spend_days, platform, report_through, report_days, start, end):
        """Why a store report has no row for this link. Never an install count.

        Nobody tells us when the ads started, so this returns the two dates we
        know: when the link was created and the first imported spend since then.
        Spend from before the link, under a reused name, is another campaign.
        """
        created, first_spend = stored["created"], None
        if not stored["test_mode"]:
            first_spend = min(
                (day for key in {link["campaign_token"], link["name"]}
                 for day, spent_on in spend_days.get(key, ())
                 if day >= created and spent_on in (platform, "")),
                default=None,
            )
        first = max(start, created)
        days = 0
        if first > end:
            reason = "outside_date_range"
        elif first > report_through:
            reason = "report_not_there_yet"
        else:
            days = bisect_right(report_days, end) - bisect_left(report_days, first)
            if first_spend is not None and first_spend > report_through:
                reason = "report_before_spend"
            else:
                reason = "not_named" if days else "no_report_days"
        return {"reason": reason, "link_created": created, "first_spend": first_spend, "report_days": days}

    def _link_results(self, db, product_id, links, start, end):
        """Store results per campaign link, matched by its token.

        Google Play lists the token as utm_campaign in the traffic-source
        report; App Store detailed download reports carry it as Campaign (ct).
        """
        tables = {
            r[0]
            for r in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name IN "
                "('provider_report_rows','app_store_rows','app_store_periods')"
            )
        }
        play_through = apple_through = None
        if "provider_report_rows" in tables:
            play_through = db.execute(
                "SELECT MAX(day) FROM provider_report_rows WHERE product_id=? AND breakdown='traffic_source'",
                (product_id,),
            ).fetchone()[0]
        apple_periods, taken, apple_campaigns = {}, [], "imported"
        if {"app_store_rows", "app_store_periods"} <= tables:
            apple_through = db.execute(
                "SELECT MAX(period_end) FROM app_store_periods WHERE product_id=?",
                (product_id,),
            ).fetchone()[0]
            # A standard report has no Campaign column, so it says nothing about a link.
            detailed = (
                "FROM app_store_periods p LEFT JOIN app_store_sources s "
                "ON s.product_id=p.product_id AND s.source_id=p.source_id "
                "WHERE p.product_id=? AND COALESCE(s.variant,'detailed')='detailed'"
            )
            campaigns_through = db.execute(
                "SELECT MAX(p.period_end) " + detailed, (product_id,)
            ).fetchone()[0]
            # Daily, weekly and monthly reports overlap. Count each day once, from
            # the longest reported period that fits the date range: Apple withholds
            # small rows, and longer periods show campaigns the daily rows hide.
            rank = {"MONTHLY": 0, "WEEKLY": 1, "DAILY": 2}
            imported = []
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='app_store_commerce_periods'"
            ).fetchone():
                # Weekly and monthly downloads imported automatically for every connected app.
                imported = [
                    (rank[r["granularity"]], r["period_start"], ("imported", r["granularity"]),
                     r["period_end"], r["granularity"])
                    for r in db.execute(
                        "SELECT granularity, period_start, period_end FROM app_store_commerce_periods "
                        "WHERE product_id=? AND family='downloads' AND granularity IN ('WEEKLY','MONTHLY')",
                        (product_id,),
                    )
                ]
                latest = max((p[3] for p in imported), default=None)
                campaigns_through = max(filter(None, (campaigns_through, latest)), default=None)
                imported = [p for p in imported if p[1] >= start and p[3] <= end]
            if campaigns_through is not None:
                apple_through = campaigns_through
            elif apple_through is not None:
                # Only a standard report so far: a connected detailed one is still on its way.
                connected = db.execute(
                    "SELECT 1 FROM app_store_sources WHERE product_id=? AND variant='detailed' AND enabled=1",
                    (product_id,),
                ).fetchone()
                apple_campaigns = "awaited" if connected else "not_connected"
            candidates = sorted(
                imported + [
                    (rank.get(r["granularity"], 2), r["period_start"], r["source_id"], r["period_end"],
                     r["granularity"] if r["granularity"] in rank else "DAILY")
                    for r in db.execute(
                        "SELECT p.source_id, p.period_start, p.period_end, "
                        "COALESCE(s.granularity,'DAILY') granularity " + detailed
                        + " AND p.period_start>=? AND p.period_end<=?",
                        (product_id, start, end),
                    )
                ],
                key=lambda p: (p[0], p[1], str(p[2])),
            )
            for _, first, source_id, last, granularity in candidates:
                if all(last < a or first > b for a, b in taken):
                    taken.append((first, last))
                    apple_periods[(source_id, first)] = granularity

        # Read once per report, not once per link.
        play_days = [] if play_through is None else [
            r[0] for r in db.execute(
                "SELECT DISTINCT day FROM provider_report_rows WHERE product_id=? "
                "AND breakdown='traffic_source' AND day BETWEEN ? AND ? ORDER BY day",
                (product_id, start, end),
            )
        ]
        apple_days = sorted(
            (date.fromisoformat(a) + timedelta(days=n)).isoformat()
            for a, b in taken
            for n in range((date.fromisoformat(b) - date.fromisoformat(a)).days + 1)
        )
        stored = {
            r["id"]: r for r in db.execute(
                "SELECT id, substr(created_at,1,10) created, test_mode FROM links WHERE product_id=?",
                (product_id,),
            )
        }
        spend_days = {}
        if play_through is not None or apple_through is not None:
            for r in db.execute(
                "SELECT DISTINCT campaign, day, platform FROM spend WHERE product_id=? AND spend>0",
                (product_id,),
            ):
                spend_days.setdefault(r["campaign"], []).append((r["day"], r["platform"]))

        store_views = self._store_views(db, product_id, start, end)
        results = []
        for link in links:
            token = link["campaign_token"]
            if play_through is None:
                play = {"status": "no_report", "acquisitions": None, "visitors": None, "report_through": None}
            else:
                row = db.execute(
                    "SELECT SUM(acquisitions) a, SUM(visitors) v, MIN(day) d0, MAX(day) d1, COUNT(*) n "
                    "FROM provider_report_rows WHERE product_id=? AND breakdown='traffic_source' "
                    "AND utm_campaign=? AND day BETWEEN ? AND ?",
                    (product_id, token, start, end),
                ).fetchone()
                play = (
                    {"status": "reported", "acquisitions": row["a"], "visitors": row["v"],
                     "first_day": row["d0"], "last_day": row["d1"], "report_through": play_through}
                    if row["n"]
                    else {"status": "not_in_report", "acquisitions": None, "visitors": None,
                          "report_through": play_through,
                          "missing": self._missing_reason(
                              link, stored[link["id"]], spend_days, "android", play_through, play_days, start, end)}
                )
            if apple_through is None:
                apple = {"status": "no_report", "downloads": None, "report_through": None}
            else:
                rows = [
                    {"key": (r["source_id"], r["period_start"]), "period_start": r["period_start"],
                     "kind": json.loads(r["dimensions"]).get("download_type") or "unknown", "count": r["count"]}
                    for r in db.execute(
                        "SELECT source_id, period_start, dimensions, count FROM app_store_rows WHERE product_id=? "
                        "AND period_start BETWEEN ? AND ? AND json_extract(dimensions,'$.campaign')=?",
                        (product_id, start, end, token),
                    )
                ]
                if any(isinstance(key[0], tuple) for key in apple_periods):
                    rows += [
                        {"key": (("imported", r["granularity"]), r["period_start"]),
                         "period_start": r["period_start"], "kind": r["item"], "count": r["count"]}
                        for r in db.execute(
                            "SELECT granularity, period_start, item, count FROM app_store_commerce_rows "
                            "WHERE product_id=? AND family='downloads' AND campaign=?",
                            (product_id, token),
                        )
                    ]
                rows = [r for r in rows if r["key"] in apple_periods]
                if rows:
                    downloads, suppressed = {}, 0
                    for r in rows:
                        kind = r["kind"]
                        if r["count"] is None:
                            suppressed += 1
                        else:
                            downloads[kind] = downloads.get(kind, 0) + r["count"]
                    apple = {"status": "reported", "downloads": downloads,
                             "first_period": min(r["period_start"] for r in rows),
                             "last_period": max(r["period_start"] for r in rows),
                             "report_through": apple_through}
                    used = {apple_periods[r["key"]] for r in rows}
                    apple["granularities"] = [g for g in ("MONTHLY", "WEEKLY", "DAILY") if g in used]
                    # Only Detailed reports name campaigns, and they leave out groups below
                    # five in every period, a single day included.
                    apple["lower_bound"] = True
                    if suppressed:
                        apple["suppressed_rows"] = suppressed
                else:
                    apple = {"status": "not_in_report", "downloads": None, "report_through": apple_through,
                             "missing": self._missing_reason(
                                 link, stored[link["id"]], spend_days, "ios", apple_through, apple_days, start, end)}
                    if apple_campaigns == "awaited":
                        apple["report_through"] = None
                        apple["missing"] |= {"reason": "report_not_there_yet", "report_days": 0}
                    elif apple_campaigns == "not_connected":
                        apple["missing"] |= {"reason": "no_campaign_report", "report_days": 0}
            apple["store_views"] = store_views.get(token)
            results.append(
                {"link_id": link["id"], "name": link["name"], "channel": link["channel"],
                 "country": link["country"], "ad": link["ad"], "campaign_token": token,
                 "archived": link["archived"], "google_play": play, "app_store": apple}
            )
        return results

    def integration_status(self, workspace, product_id):
        p = self.get_product(workspace, product_id)
        cfg = p["config"]
        with self.db() as db:
            android_test = bool(
                db.execute(
                    "SELECT COUNT(*) FROM installs i JOIN clicks c ON c.id=i.click_id JOIN links l ON l.id=c.link_id WHERE i.product_id=? AND i.platform='android' AND l.test_mode=1",
                    (product_id,),
                ).fetchone()[0]
            )
        aggregate = cfg.get("measurement_mode", "aggregate") == "aggregate"
        return {
            "measurement_mode": "aggregate" if aggregate else "referral",
            "sdk_required": not aggregate,
            "product_id": product_id,
            "endpoint": f"{self.public_url}/v1/installs",
            "android": {
                "configured": bool(cfg["android_package"]),
                "method": "google_play_campaign_aggregate"
                if aggregate
                else "play_install_referrer",
                "test_install_received": False if aggregate else android_test,
                "production_verified": False,
                "next_step": "Connect Google Play acquisition exports; do not equate install-button clicks with acquisitions."
                if aggregate
                else "Release native Install Referrer integration, then verify an actual Play install.",
            },
            "ios": {
                "configured": bool(cfg["ios_app_id"]),
                "method": "apple_campaign_aggregate",
                "provider_token_configured": bool(cfg["apple_provider_token"]),
                "setup": apple_setup_guidance(bool(cfg["apple_provider_token"]))
                if cfg["ios_app_id"] else None,
                "next_step": "Import Apple campaign aggregates; no individual deferred match.",
            },
            "web": {
                "configured": bool(cfg["web_url"]),
                "method": "campaign_tags_only" if aggregate else "first_party_referral",
            },
            "next_steps": [
                "Create a test link; test events do not enter live reports.",
                "Import product-scoped spend and outcome aggregates using MCP.",
                "Verify source coverage before migrating campaigns. Aggregate mode requires no app SDK; referral mode requires a verified released integration.",
            ],
        }
