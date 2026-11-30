"""eBay client against canned responses (no network)."""
import json
from dataclasses import replace

import httpx

from app.config import Settings
from app.ebay_client import EbayClient

ITEM = {
    "itemId": "v1|123|0", "title": "2020 Prizm Joe Burrow #307 PSA 10",
    "price": {"value": "250.00", "currency": "USD"}, "buyingOptions": ["FIXED_PRICE", "BEST_OFFER"],
    "shippingOptions": [{"shippingCost": {"value": "4.99", "currency": "USD"}}],
    "itemWebUrl": "https://www.ebay.com/itm/123", "image": {"imageUrl": "https://i.ebayimg.com/x.jpg"},
    "seller": {"username": "cardshop", "feedbackPercentage": "99.8"}, "itemCreationDate": "2026-11-29T10:00:00.000Z",
}
AUCTION = {**ITEM, "itemId": "v1|456|0", "buyingOptions": ["AUCTION"], "currentBidPrice": {"value": "120.00", "currency": "USD"},
           "bidCount": 7, "itemEndDate": "2026-12-02T10:00:00.000Z"}


def handler(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/oauth2/token"):
        return httpx.Response(200, json={"access_token": "tok", "expires_in": 7200})
    assert request.headers["Authorization"] == "Bearer tok"
    if request.url.path.endswith("/item_summary/search"):
        return httpx.Response(200, json={"total": 2, "itemSummaries": [ITEM, AUCTION]})
    if request.url.path.endswith("/search_by_image"):
        assert "image" in json.loads(request.content)
        return httpx.Response(200, json={"total": 1, "itemSummaries": [ITEM]})
    if request.url.path.endswith("/item_sales/search"):
        return httpx.Response(200, json={"total": 1, "itemSales": [{
            "itemId": "v1|9|0", "title": "2020 Prizm Joe Burrow #307 PSA 10",
            "lastSoldPrice": {"value": "260.00", "currency": "USD"}, "lastSoldDate": "2026-11-20T00:00:00.000Z"}]})
    return httpx.Response(404)


def client():
    s = replace(Settings(), ebay_client_id="id", ebay_client_secret="secret")
    return EbayClient(s, http=httpx.Client(transport=httpx.MockTransport(handler)))


def test_search_active_parses_items():
    items = client().search_active("Joe Burrow PSA 10")
    fixed, auction = items
    assert fixed.total == 254.99 and fixed.buying_option == "BEST_OFFER" and fixed.seller_feedback_pct == 99.8
    assert auction.buying_option == "AUCTION" and auction.price == 120 and auction.bid_count == 7


def test_search_by_image():
    assert len(client().search_active_by_image(b"img")) == 1


def test_sold():
    sales = client().search_sold("Joe Burrow PSA 10")
    assert sales[0].price == 260 and sales[0].source == "ebay-insights"
