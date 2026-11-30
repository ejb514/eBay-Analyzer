"""Data sources, behind small interfaces so they can be swapped.

Active listings:  EbayActiveProvider (Browse API) | MockActiveProvider
Sold comps:       EbayInsightsSoldProvider (Marketplace Insights, restricted) | MockSoldProvider | NoSoldProvider
                  plus anything imported through CSV (stored in the database by Store).
"""
from __future__ import annotations

import csv
import hashlib
import io
import random
from datetime import datetime, timedelta, timezone
from typing import Protocol

from .config import Settings
from .ebay_client import EbayClient
from .models import Listing, Sale


class ActiveProvider(Protocol):
    name: str
    def search(self, keywords: str, category: str = "") -> list[Listing]: ...
    def search_by_image(self, image: bytes, category: str = "") -> list[Listing]: ...


class SoldProvider(Protocol):
    name: str
    def fetch(self, keywords: str, category: str = "", lookback_days: int = 365) -> list[Sale]: ...


# ---------------- eBay ----------------
class EbayActiveProvider:
    name = "ebay-browse"

    def __init__(self, client: EbayClient):
        self.client = client

    def search(self, keywords: str, category: str = "") -> list[Listing]:
        return self.client.search_active(keywords, category, max_items=200)

    def search_by_image(self, image: bytes, category: str = "") -> list[Listing]:
        return self.client.search_active_by_image(image, category, max_items=100)


class EbayInsightsSoldProvider:
    name = "ebay-insights"

    def __init__(self, client: EbayClient):
        self.client = client

    def fetch(self, keywords: str, category: str = "", lookback_days: int = 365) -> list[Sale]:
        return self.client.search_sold(keywords, category, lookback_days)


class NoSoldProvider:
    name = "none"

    def fetch(self, keywords: str, category: str = "", lookback_days: int = 365) -> list[Sale]:
        return []


# ---------------- CSV import ----------------
_DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%b %d, %Y", "%d %b %Y", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S")


def _parse_money(v: str | None) -> float | None:
    if v is None:
        return None
    v = str(v).strip().lower()
    if not v or v in {"free", "free shipping"}:
        return 0.0 if v else None
    cleaned = "".join(ch for ch in v if ch.isdigit() or ch == ".")
    return float(cleaned) if cleaned else None


def _parse_date(v: str | None) -> datetime | None:
    if not v:
        return None
    v = v.strip()
    try:
        d = datetime.fromisoformat(v.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(v, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def parse_sales_csv(text: str, source: str = "csv") -> list[Sale]:
    """Accepts a CSV with a header row. Recognised columns (case-insensitive):
    title, price (or sold price / sale price), shipping, date (or sold date / sale date), url (or link)."""
    reader = csv.DictReader(io.StringIO(text))
    def col(row, *names):
        lowered = {k.strip().lower(): v for k, v in row.items() if k}
        for n in names:
            if n in lowered and lowered[n] not in (None, ""):
                return lowered[n]
        return None
    out = []
    for row in reader:
        title = col(row, "title", "name", "item title")
        price = _parse_money(col(row, "price", "sold price", "sale price", "sold_price"))
        if not title or not price:
            continue
        out.append(Sale(
            title=title, price=price,
            shipping=_parse_money(col(row, "shipping", "shipping cost")),
            sold_at=_parse_date(col(row, "date", "sold date", "sale date", "sold_date", "date sold")),
            url=col(row, "url", "link"), source=source,
        ))
    return out


# ---------------- Mock (demo without API keys) ----------------
_GRADE_MULT = {
    "RAW": 1.0, "PSA 10": 6.0, "PSA 9": 2.2, "PSA 8": 1.4, "BGS 9.5": 3.2, "BGS 10": 9.0,
    "BGS 10 BL": 20.0, "SGC 10": 4.0, "SGC 9.5": 2.6, "CGC 10": 3.6, "CGC 9.5": 2.4, "PSA 7": 1.1,
}


def _grade_suffix(key: str) -> str:
    if key == "RAW":
        return ""
    if key.endswith(" BL"):
        return f" {key[:-3]} Black Label"
    return f" {key}"


def _seed(text: str) -> int:
    return int(hashlib.md5(text.lower().encode()).hexdigest()[:8], 16)


def _base_title(keywords: str) -> str:
    from .card_parser import _GRADE_RE
    import re
    return re.sub(r"\s+", " ", _GRADE_RE.sub(" ", keywords.replace("Black Label", ""))).strip() or "2020 Panini Prizm Joe Burrow #307"


class MockSoldProvider:
    """Plausible sales across grades so the app can be tried without eBay access."""
    name = "mock"

    def fetch(self, keywords: str, category: str = "", lookback_days: int = 365) -> list[Sale]:
        base_title = _base_title(keywords)
        rng = random.Random(_seed(base_title))
        base = rng.uniform(8, 120)
        now = datetime.now(timezone.utc)
        sales: list[Sale] = []
        for key, mult in _GRADE_MULT.items():
            for n in range(rng.randint(6, 30)):
                age = rng.uniform(0, lookback_days)
                trend = 1 + 0.25 * (1 - age / max(lookback_days, 1)) - 0.12   # gently rising market
                price = round(base * mult * trend * rng.lognormvariate(0, 0.18), 2)
                sales.append(Sale(
                    title=f"{base_title}{_grade_suffix(key)}", price=price,
                    shipping=rng.choice([0, 0, 4.99, 5.25, 1.25]), sold_at=now - timedelta(days=age),
                    url=None, item_id=f"mock-s-{_seed(base_title)}-{key}-{n}", source="mock"))
        # noise the matcher must reject
        sales.append(Sale(f"{base_title} LOT of 5", base * 3, now - timedelta(days=5), source="mock", item_id="mock-noise-1"))
        sales.append(Sale(f"{base_title} REPRINT", 3.0, now - timedelta(days=9), source="mock", item_id="mock-noise-2"))
        return sales


class MockActiveProvider:
    """Active listings that change over time (one new listing per few minutes), to exercise alerts."""
    name = "mock"

    def search(self, keywords: str, category: str = "") -> list[Listing]:
        base_title = _base_title(keywords)
        rng = random.Random(_seed(base_title) + 1)
        base = random.Random(_seed(base_title)).uniform(8, 120)
        listings: list[Listing] = []
        keys = list(_GRADE_MULT.items())
        for n in range(24):
            key, mult = rng.choice(keys)
            price = round(base * mult * rng.uniform(0.6, 1.5), 2)
            auction = rng.random() < 0.25
            listings.append(self._mk(f"mock-a-{_seed(base_title)}-{n}", f"{base_title}{_grade_suffix(key)}",
                                     price, rng, auction))
        # A "new" listing appears every 5 minutes so the watcher has something to find.
        bucket = int(datetime.now(timezone.utc).timestamp() // 300)
        for b in range(bucket - 2, bucket + 1):
            r = random.Random(_seed(base_title) + b)
            key, mult = r.choice(keys)
            listings.append(self._mk(f"mock-new-{_seed(base_title)}-{b}", f"{base_title}{_grade_suffix(key)}",
                                     round(base * mult * r.uniform(0.55, 1.3), 2), r, False))
        return listings

    def search_by_image(self, image: bytes, category: str = "") -> list[Listing]:
        return self.search("2020 Panini Prizm Joe Burrow #307 Rookie", category)

    @staticmethod
    def _mk(item_id, title, price, rng, auction) -> Listing:
        now = datetime.now(timezone.utc)
        return Listing(
            item_id=item_id, title=title, price=price, shipping=rng.choice([0.0, 4.99, 1.25]), currency="USD",
            url=f"https://www.ebay.com/sch/i.html?_nkw={title.replace(' ', '+')}",
            buying_option="AUCTION" if auction else "FIXED_PRICE",
            bid_count=rng.randint(0, 15) if auction else None,
            end_time=now + timedelta(hours=rng.uniform(1, 120)) if auction else None,
            listed_at=now - timedelta(hours=rng.uniform(0, 200)),
            seller=f"seller{rng.randint(1, 999)}", seller_feedback_pct=round(rng.uniform(96, 100), 1),
        )


def build_providers(settings: Settings) -> tuple[ActiveProvider, SoldProvider]:
    client = EbayClient(settings) if settings.has_ebay_keys else None
    if settings.active_provider == "ebay":
        if not client:
            raise RuntimeError("ACTIVE_PROVIDER=ebay needs EBAY_CLIENT_ID and EBAY_CLIENT_SECRET")
        active: ActiveProvider = EbayActiveProvider(client)
    else:
        active = MockActiveProvider()
    if settings.sold_provider == "insights":
        if not client:
            raise RuntimeError("SOLD_PROVIDER=insights needs EBAY_CLIENT_ID and EBAY_CLIENT_SECRET")
        sold: SoldProvider = EbayInsightsSoldProvider(client)
    elif settings.sold_provider == "mock":
        sold = MockSoldProvider()
    else:
        sold = NoSoldProvider()   # "csv"/"none": only sales imported into the database are used
    return active, sold
