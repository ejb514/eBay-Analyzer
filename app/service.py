"""The analysis pipeline: find active listings, gather matching sold comps, rate each listing.
Also the watcher logic that turns new listings on saved searches into notifications."""
from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from .card_parser import CardAttributes, match, merge_query, parse_title, search_keywords, tokenize
from .config import Settings
from .models import Listing, Sale
from .providers import ActiveProvider, SoldProvider
from .scoring import MarketStats, market_stats, meets_min_rating, rate_listing
from .store import Store

log = logging.getLogger(__name__)
COMP_REFRESH_HOURS = 12


@dataclass
class Analysis:
    query_title: str
    grade_key: str
    keywords: str
    identified_from_image: bool
    stats: MarketStats
    listings: list[dict]
    comps: list[dict]
    excluded: dict[str, int]
    sources: dict[str, str]
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "query_title": self.query_title, "grade_key": self.grade_key, "keywords": self.keywords,
            "identified_from_image": self.identified_from_image, "stats": self.stats.to_dict(),
            "listings": self.listings, "comps": self.comps, "excluded": self.excluded,
            "sources": self.sources, "warnings": self.warnings,
        }


def infer_title_from_listings(listings: list[Listing], top: int = 10) -> str:
    """Image search returns visually similar listings; build a title from words most of the top results share."""
    titles = [l.title for l in listings[:top] if l.title]
    if not titles:
        return ""
    counts = Counter(t for title in titles for t in tokenize(title))
    keep = {t for t, c in counts.items() if c >= max(2, len(titles) // 2)}
    ordered, seen = [], set()
    for word in titles[0].split():
        w = "".join(ch for ch in word.lower() if ch.isalnum())
        if w in keep and w not in seen:
            ordered.append(word)
            seen.add(w)
    return " ".join(ordered) or titles[0]


def _listing_dict(l: Listing) -> dict:
    return {
        "item_id": l.item_id, "title": l.title, "price": l.price, "shipping": l.shipping, "total": l.total,
        "currency": l.currency, "url": l.url, "image_url": l.image_url, "buying_option": l.buying_option,
        "bid_count": l.bid_count, "end_time": l.end_time, "listed_at": l.listed_at, "seller": l.seller,
        "seller_feedback_pct": l.seller_feedback_pct,
    }


class Analyzer:
    def __init__(self, settings: Settings, store: Store, active: ActiveProvider, sold: SoldProvider):
        self.s, self.store, self.active, self.sold = settings, store, active, sold

    # ---------- comps ----------
    def refresh_comps(self, keywords: str, category: str = "") -> list[str]:
        """Pull fresh sold data from the provider into the local history. Returns warnings."""
        try:
            fetched = self.sold.fetch(keywords, category, self.s.comp_lookback_days)
            self.store.add_sales(fetched)
            return []
        except Exception as e:   # keep going with stored history
            log.warning("sold provider failed: %s", e)
            return [f"Could not fetch new sold data ({e}); using stored sales history only."]

    def matched_comps(self, query: CardAttributes) -> tuple[list[Sale], Counter]:
        excluded: Counter = Counter()
        comps = []
        for s in self.store.sales_since(self.s.comp_lookback_days):
            m = match(query, parse_title(s.title))
            if m.ok:
                comps.append(s)
            else:
                excluded[m.reason.split(" (")[0]] += 1
        return comps, excluded

    # ---------- analysis ----------
    def analyze(self, title: str | None = None, image: bytes | None = None, grader: str | None = None,
                grade: str | None = None, category: str = "", refresh: bool = True) -> Analysis:
        title = (title or "").strip()
        if not title and not image:
            raise ValueError("Give a card title, an image, or both.")
        warnings: list[str] = []
        identified = False
        listings: dict[str, Listing] = {}

        image_results: list[Listing] = []
        if image:
            try:
                image_results = self.active.search_by_image(image, category)
            except Exception as e:
                warnings.append(f"Image search failed: {e}")
            if not title:
                title = infer_title_from_listings(image_results)
                identified = True
                if not title:
                    raise ValueError("Couldn't identify the card from the image. Try adding a title.")
                if not grader:
                    # Use the most common grade among the closest visual matches.
                    keys = Counter(parse_title(l.title).grade_key for l in image_results[:5])
                    if keys:
                        top_key = keys.most_common(1)[0][0]
                        if top_key != "RAW":
                            parts = top_key.split()
                            grader, grade = parts[0], parts[1]
            for l in image_results:
                listings[l.item_id] = l

        query = merge_query(title, grader, grade)
        keywords = search_keywords(title, query)
        try:
            for l in self.active.search(keywords, category):
                listings[l.item_id] = l
        except Exception as e:
            warnings.append(f"Active listing search failed: {e}")

        if refresh:
            warnings += self.refresh_comps(keywords, category)
        comps, excluded = self.matched_comps(query)
        stats = market_stats(comps)
        comp_totals = sorted(s.total for s in comps)

        rated = []
        listing_excluded: Counter = Counter()
        for l in listings.values():
            m = match(query, parse_title(l.title))
            if not m.ok:
                listing_excluded[m.reason.split(" (")[0]] += 1
                continue
            r = rate_listing(l, stats, comp_totals)
            rated.append({**_listing_dict(l), "deal": r.to_dict(), "match_score": round(m.score, 2)})
        rated.sort(key=lambda x: (x["deal"]["ratio"] is None, x["deal"]["ratio"] or 0))

        if stats.n == 0:
            warnings.append(f"No {query.grade_key} sales found for this card in the last "
                            f"{self.s.comp_lookback_days} days, so listings can't be rated yet.")
        if self.sold.name == "ebay-insights":
            warnings.append("eBay only provides 90 days of sold data; the 1-year view fills in as the app "
                            "keeps collecting sales (or import older sales by CSV).")

        return Analysis(
            query_title=title, grade_key=query.grade_key, keywords=keywords, identified_from_image=identified,
            stats=stats, listings=rated,
            comps=[{"title": s.title, "total": s.total, "sold_at": s.sold_at, "url": s.url, "source": s.source}
                   for s in sorted(comps, key=lambda s: s.sold_at or datetime.min.replace(tzinfo=timezone.utc),
                                   reverse=True)],
            excluded={"listings": dict(listing_excluded), "sales": dict(excluded)},
            sources={"active": self.active.name, "sold": self.sold.name},
            warnings=warnings,
        )

    # ---------- watches / notifications ----------
    def create_watch(self, title: str, grader: str | None = None, grade: str | None = None, category: str = "",
                     max_price: float | None = None, min_rating: str | None = None) -> int:
        query = merge_query(title, grader, grade)
        watch_id = self.store.add_watch(title, query.grader, query.grade, category, max_price, min_rating)
        # Record what's on eBay now, so only listings that appear later trigger notifications.
        try:
            current = self._matching_active(title, query, category)
            self.store.mark_seen(watch_id, [l.item_id for l in current])
            self.store.update_watch(watch_id, last_checked=datetime.now(timezone.utc).isoformat())
        except Exception as e:
            self.store.update_watch(watch_id, last_error=str(e))
        return watch_id

    def _matching_active(self, title: str, query: CardAttributes, category: str) -> list[Listing]:
        keywords = search_keywords(title, query)
        return [l for l in self.active.search(keywords, category) if match(query, parse_title(l.title)).ok]

    def check_watch(self, watch: dict) -> int:
        """Look for new listings on one saved search. Returns the number of notifications created."""
        now = datetime.now(timezone.utc)
        query = merge_query(watch["title"], watch["grader"] or "RAW", watch["grade"])
        keywords = search_keywords(watch["title"], query)
        try:
            current = self._matching_active(watch["title"], query, watch["category"] or "")
        except Exception as e:
            self.store.update_watch(watch["id"], last_checked=now.isoformat(), last_error=str(e))
            return 0
        new_ids = set(self.store.unseen(watch["id"], [l.item_id for l in current]))
        created = 0
        if new_ids:
            last = watch.get("last_comp_refresh")
            if not last or datetime.fromisoformat(last) < now - timedelta(hours=COMP_REFRESH_HOURS):
                self.refresh_comps(keywords, watch["category"] or "")
                self.store.update_watch(watch["id"], last_comp_refresh=now.isoformat())
            comps, _ = self.matched_comps(query)
            stats = market_stats(comps)
            totals = sorted(s.total for s in comps)
            for l in current:
                if l.item_id not in new_ids:
                    continue
                r = rate_listing(l, stats, totals)
                if watch["max_price"] and l.total > watch["max_price"]:
                    continue
                if not meets_min_rating(r.rating, watch["min_rating"]):
                    continue
                self.store.add_notification(watch["id"], l.item_id, {
                    **_listing_dict(l), "deal": r.to_dict(), "market_value": stats.market_value,
                    "grade_key": query.grade_key,
                })
                created += 1
            self.store.mark_seen(watch["id"], list(new_ids))
        self.store.update_watch(watch["id"], last_checked=now.isoformat(), last_error=None)
        return created

    def check_all_watches(self) -> int:
        return sum(self.check_watch(w) for w in self.store.list_watches(active_only=True))
