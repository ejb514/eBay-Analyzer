"""Turn matched sold comps into a market value, and rate a listing against it."""
from __future__ import annotations

import math
import statistics
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

from .models import Listing, Sale

HALF_LIFE_DAYS = 60.0   # a sale 60 days old counts half as much as one from today

RATINGS = [  # (max ratio of listing total to market value, label)
    (0.70, "Steal"),
    (0.85, "Great deal"),
    (0.95, "Good deal"),
    (1.05, "Fair price"),
    (1.20, "Above market"),
    (math.inf, "Overpriced"),
]
RATING_ORDER = [r[1] for r in RATINGS]


@dataclass
class MarketStats:
    n: int
    n_outliers_removed: int
    market_value: float | None        # recency-weighted median of total sale price
    median: float | None
    p25: float | None
    p75: float | None
    low: float | None
    high: float | None
    median_30d: float | None
    median_90d: float | None
    sales_30d: int
    trend_pct: float | None           # last 90 days vs. the 90-365 days before
    last_sale_at: datetime | None
    confidence: str                   # high / medium / low / none

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class DealRating:
    rating: str
    ratio: float | None               # listing total / market value
    pct_vs_market: float | None       # negative = below market
    percentile: float | None          # share of comps that sold for less than this listing
    savings: float | None
    confidence: str
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _age_days(d: datetime | None, now: datetime) -> float | None:
    if d is None:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return max((now - d).total_seconds() / 86400, 0)


def _weighted_median(values: list[float], weights: list[float]) -> float:
    pairs = sorted(zip(values, weights))
    total = sum(weights)
    acc = 0.0
    for v, w in pairs:
        acc += w
        if acc >= total / 2:
            return v
    return pairs[-1][0]


def _quantile(sorted_vals: list[float], q: float) -> float:
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = (len(sorted_vals) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def remove_outliers(sales: list[Sale]) -> tuple[list[Sale], int]:
    """Drop sales outside 1.5 IQR in log space (catches mis-titled lots, best-offer typos, $0.99 shill sales)."""
    if len(sales) < 5:
        return sales, 0
    logs = sorted(math.log(s.total) for s in sales if s.total > 0)
    q1, q3 = _quantile(logs, 0.25), _quantile(logs, 0.75)
    iqr = max(q3 - q1, 0.1)
    lo, hi = q1 - 1.5 * iqr, q3 + 1.5 * iqr
    kept = [s for s in sales if s.total > 0 and lo <= math.log(s.total) <= hi]
    return kept, len(sales) - len(kept)


def market_stats(sales: list[Sale], now: datetime | None = None) -> MarketStats:
    now = now or datetime.now(timezone.utc)
    kept, removed = remove_outliers(sales)
    if not kept:
        return MarketStats(0, removed, None, None, None, None, None, None, None, None, 0, None, None, "none")
    totals = sorted(s.total for s in kept)
    ages = [_age_days(s.sold_at, now) for s in kept]
    weights = [0.5 ** ((a if a is not None else 180) / HALF_LIFE_DAYS) for a in ages]
    mv = _weighted_median([s.total for s in kept], weights)

    def med(max_age, min_age=0.0):
        vals = [s.total for s, a in zip(kept, ages) if a is not None and min_age <= a <= max_age]
        return (statistics.median(vals), len(vals)) if vals else (None, 0)

    m30, n30 = med(30)
    m90, n90 = med(90)
    m_old, n_old = med(365, 90.0001)
    trend = round((m90 / m_old - 1) * 100, 1) if m90 and m_old and n90 >= 3 and n_old >= 3 else None
    dated = [s.sold_at for s in kept if s.sold_at]
    n = len(kept)
    if n >= 10 and n90 >= 3:
        conf = "high"
    elif n >= 4:
        conf = "medium"
    else:
        conf = "low"
    return MarketStats(
        n=n, n_outliers_removed=removed, market_value=round(mv, 2),
        median=round(statistics.median(totals), 2), p25=round(_quantile(totals, 0.25), 2),
        p75=round(_quantile(totals, 0.75), 2), low=totals[0], high=totals[-1],
        median_30d=round(m30, 2) if m30 else None, median_90d=round(m90, 2) if m90 else None,
        sales_30d=n30, trend_pct=trend, last_sale_at=max(dated) if dated else None, confidence=conf,
    )


def rate_listing(listing: Listing, stats: MarketStats, comp_totals: list[float] | None = None,
                 now: datetime | None = None) -> DealRating:
    now = now or datetime.now(timezone.utc)
    notes: list[str] = []
    if listing.shipping is None:
        notes.append("Shipping cost not shown (calculated or local pickup); rated on item price only.")
    if listing.buying_option == "AUCTION":
        msg = f"Auction: this is the current bid ({listing.bid_count or 0} bids); the final price is usually higher."
        if listing.end_time:
            hours = (listing.end_time - now).total_seconds() / 3600
            if hours > 24:
                msg += f" Ends in {hours / 24:.1f} days."
            elif hours > 0:
                msg += f" Ends in {hours:.0f}h."
        notes.append(msg)
    elif listing.buying_option == "BEST_OFFER":
        notes.append("Accepts offers: you may be able to pay less than the asking price.")
    if listing.seller_feedback_pct is not None and listing.seller_feedback_pct < 98:
        notes.append(f"Seller feedback is {listing.seller_feedback_pct}%: check their history.")

    if not stats.market_value:
        return DealRating("Not enough sales data", None, None, None, None, "none", notes)

    ratio = listing.total / stats.market_value
    label = next(lbl for limit, lbl in RATINGS if ratio <= limit)
    if stats.confidence == "low":
        notes.append(f"Only {stats.n} comparable sale(s) found: treat this rating as a rough guide.")
    if stats.trend_pct is not None and abs(stats.trend_pct) >= 15:
        direction = "up" if stats.trend_pct > 0 else "down"
        notes.append(f"Prices are trending {direction} {abs(stats.trend_pct):.0f}% over the last 90 days.")
    pct = None
    if comp_totals:
        pct = round(100 * sum(1 for t in comp_totals if t < listing.total) / len(comp_totals), 0)
    if ratio < 0.5:
        notes.append("Far below market: double-check the title, photos, and grade (possible wrong card or scam).")
    return DealRating(
        rating=label, ratio=round(ratio, 3), pct_vs_market=round((ratio - 1) * 100, 1), percentile=pct,
        savings=round(stats.market_value - listing.total, 2), confidence=stats.confidence, notes=notes,
    )


def meets_min_rating(rating: str, min_rating: str | None) -> bool:
    if not min_rating:
        return True
    if rating not in RATING_ORDER or min_rating not in RATING_ORDER:
        return False
    return RATING_ORDER.index(rating) <= RATING_ORDER.index(min_rating)
