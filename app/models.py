from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Listing:
    """An active eBay listing."""
    item_id: str
    title: str
    price: float
    shipping: float | None
    currency: str
    url: str
    image_url: str | None = None
    buying_option: str = "FIXED_PRICE"   # FIXED_PRICE, AUCTION, BEST_OFFER
    bid_count: int | None = None
    end_time: datetime | None = None
    listed_at: datetime | None = None
    seller: str | None = None
    seller_feedback_pct: float | None = None
    condition: str | None = None

    @property
    def total(self) -> float:
        return round(self.price + (self.shipping or 0.0), 2)


@dataclass
class Sale:
    """A completed (sold) sale used as a price comp."""
    title: str
    price: float
    sold_at: datetime | None
    shipping: float | None = None
    currency: str = "USD"
    url: str | None = None
    item_id: str | None = None
    source: str = "unknown"
    extra: dict = field(default_factory=dict)

    @property
    def total(self) -> float:
        return round(self.price + (self.shipping or 0.0), 2)
