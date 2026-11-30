"""Minimal eBay REST client: OAuth (client credentials), Browse API search and image search,
and the Marketplace Insights API (sold items, restricted access)."""
from __future__ import annotations

import base64
import time
from datetime import datetime, timedelta, timezone

import httpx

from .config import Settings
from .models import Listing, Sale

BROWSE_SCOPE = "https://api.ebay.com/oauth/api_scope"
INSIGHTS_SCOPE = "https://api.ebay.com/oauth/api_scope/buy.marketplace.insights"

# Useful leaf categories. eBay's search accepts one category per call.
CATEGORIES = {
    "sports": "261328",   # Sports Mem, Cards & Fan Shop > Sports Trading Cards > Trading Card Singles
    "tcg": "183454",      # Toys & Hobbies > Collectible Card Games > CCG Individual Cards (Pokemon, MTG, ...)
    "any": "",
}


class EbayError(RuntimeError):
    pass


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


class EbayClient:
    def __init__(self, settings: Settings, http: httpx.Client | None = None):
        self.s = settings
        self.http = http or httpx.Client(timeout=30)
        self._tokens: dict[str, tuple[str, float]] = {}

    # ---------- auth ----------
    def _token(self, scope: str) -> str:
        cached = self._tokens.get(scope)
        if cached and cached[1] > time.time() + 60:
            return cached[0]
        if not self.s.has_ebay_keys:
            raise EbayError("EBAY_CLIENT_ID / EBAY_CLIENT_SECRET are not set")
        basic = base64.b64encode(f"{self.s.ebay_client_id}:{self.s.ebay_client_secret}".encode()).decode()
        r = self.http.post(
            f"{self.s.ebay_api_base}/identity/v1/oauth2/token",
            headers={"Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded"},
            data={"grant_type": "client_credentials", "scope": scope},
        )
        if r.status_code != 200:
            raise EbayError(f"eBay OAuth failed ({r.status_code}): {r.text[:300]}")
        body = r.json()
        self._tokens[scope] = (body["access_token"], time.time() + int(body.get("expires_in", 7200)))
        return body["access_token"]

    def _headers(self, scope: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token(scope)}",
            "X-EBAY-C-MARKETPLACE-ID": self.s.ebay_marketplace,
            "Content-Type": "application/json",
        }

    # ---------- Browse API (active listings) ----------
    def search_active(self, keywords: str, category: str = "", max_items: int = 200,
                      sort: str | None = None) -> list[Listing]:
        params: dict[str, str | int] = {"q": keywords, "limit": min(max_items, 200)}
        if category:
            params["category_ids"] = category
        if sort:
            params["sort"] = sort
        return self._paged_browse("GET", "/buy/browse/v1/item_summary/search", params, None, max_items)

    def search_active_by_image(self, image_bytes: bytes, category: str = "", max_items: int = 100) -> list[Listing]:
        params: dict[str, str | int] = {"limit": min(max_items, 200)}
        if category:
            params["category_ids"] = category
        body = {"image": base64.b64encode(image_bytes).decode()}
        return self._paged_browse("POST", "/buy/browse/v1/item_summary/search_by_image", params, body, max_items)

    def _paged_browse(self, method, path, params, body, max_items) -> list[Listing]:
        out: list[Listing] = []
        offset = 0
        while len(out) < max_items:
            p = {**params, "offset": offset}
            r = self.http.request(method, f"{self.s.ebay_api_base}{path}", params=p,
                                  headers=self._headers(BROWSE_SCOPE), json=body)
            if r.status_code != 200:
                raise EbayError(f"eBay Browse {path} failed ({r.status_code}): {r.text[:300]}")
            data = r.json()
            items = data.get("itemSummaries", [])
            out.extend(self._to_listing(i) for i in items)
            offset += len(items)
            if not items or offset >= int(data.get("total", 0)):
                break
        return out[:max_items]

    @staticmethod
    def _to_listing(i: dict) -> Listing:
        options = i.get("buyingOptions", []) or []
        is_auction = "AUCTION" in options and "FIXED_PRICE" not in options
        price_obj = (i.get("currentBidPrice") if is_auction else None) or i.get("price") or {}
        ship = None
        for opt in i.get("shippingOptions", []) or []:
            cost = (opt.get("shippingCost") or {}).get("value")
            if cost is not None:
                ship = float(cost) if ship is None else min(ship, float(cost))
        seller = i.get("seller") or {}
        return Listing(
            item_id=i["itemId"],
            title=i.get("title", ""),
            price=float(price_obj.get("value", 0) or 0),
            shipping=ship,
            currency=price_obj.get("currency", "USD"),
            url=i.get("itemWebUrl", ""),
            image_url=(i.get("image") or {}).get("imageUrl"),
            buying_option="AUCTION" if is_auction else ("BEST_OFFER" if "BEST_OFFER" in options else "FIXED_PRICE"),
            bid_count=i.get("bidCount"),
            end_time=_parse_dt(i.get("itemEndDate")),
            listed_at=_parse_dt(i.get("itemCreationDate")),
            seller=seller.get("username"),
            seller_feedback_pct=float(seller["feedbackPercentage"]) if seller.get("feedbackPercentage") else None,
            condition=i.get("condition"),
        )

    # ---------- Marketplace Insights API (sold items; requires eBay approval) ----------
    def search_sold(self, keywords: str, category: str = "", lookback_days: int = 90,
                    max_items: int = 400) -> list[Sale]:
        """eBay only exposes the last 90 days of sales here, even if a longer window is asked for."""
        since = datetime.now(timezone.utc) - timedelta(days=min(lookback_days, 90))
        params: dict[str, str | int] = {
            "q": keywords,
            "limit": 200,
            "filter": f"lastSoldDate:[{since.strftime('%Y-%m-%dT%H:%M:%S.000Z')}..]",
        }
        if category:
            params["category_ids"] = category
        out: list[Sale] = []
        offset = 0
        while len(out) < max_items:
            r = self.http.get(f"{self.s.ebay_api_base}/buy/marketplace_insights/v1_beta/item_sales/search",
                              params={**params, "offset": offset}, headers=self._headers(INSIGHTS_SCOPE))
            if r.status_code != 200:
                raise EbayError(f"eBay Marketplace Insights failed ({r.status_code}): {r.text[:300]}")
            data = r.json()
            items = data.get("itemSales", [])
            for s in items:
                price = s.get("lastSoldPrice") or {}
                out.append(Sale(
                    title=s.get("title", ""),
                    price=float(price.get("value", 0) or 0),
                    currency=price.get("currency", "USD"),
                    sold_at=_parse_dt(s.get("lastSoldDate")),
                    url=s.get("itemWebUrl"),
                    item_id=s.get("itemId"),
                    source="ebay-insights",
                ))
            offset += len(items)
            if not items or offset >= int(data.get("total", 0)):
                break
        return out[:max_items]
