from dataclasses import replace
from datetime import datetime, timedelta, timezone

from app.config import Settings
from app.models import Listing, Sale
from app.providers import MockActiveProvider, MockSoldProvider, parse_sales_csv
from app.scoring import market_stats, meets_min_rating, rate_listing
from app.service import Analyzer, infer_title_from_listings
from app.store import Store

NOW = datetime.now(timezone.utc)


def sale(price, days_ago, title="2020 Prizm Joe Burrow #307 PSA 10"):
    return Sale(title=title, price=price, sold_at=NOW - timedelta(days=days_ago), shipping=0)


def listing(total, **kw):
    return Listing(item_id="1", title="2020 Prizm Joe Burrow #307 PSA 10", price=total, shipping=0.0,
                   currency="USD", url="u", **kw)


def test_outliers_removed_and_recency_weighted():
    sales = [sale(100, d) for d in range(1, 40, 3)] + [sale(5, 2), sale(1000, 3)]
    st = market_stats(sales)
    assert st.n_outliers_removed == 2
    assert st.market_value == 100
    assert st.confidence == "high"


def test_recent_sales_dominate_market_value():
    sales = [sale(50, 300 + i) for i in range(6)] + [sale(100, i + 1) for i in range(5)]
    assert market_stats(sales).market_value == 100


def test_ratings():
    st = market_stats([sale(100, d) for d in range(1, 30, 2)])
    assert rate_listing(listing(65), st).rating == "Steal"
    assert rate_listing(listing(80), st).rating == "Great deal"
    assert rate_listing(listing(92), st).rating == "Good deal"
    assert rate_listing(listing(100), st).rating == "Fair price"
    assert rate_listing(listing(115), st).rating == "Above market"
    assert rate_listing(listing(150), st).rating == "Overpriced"
    assert rate_listing(listing(100), market_stats([])).rating == "Not enough sales data"


def test_auction_note():
    st = market_stats([sale(100, d) for d in range(1, 30, 2)])
    r = rate_listing(listing(40, buying_option="AUCTION", bid_count=3, end_time=NOW + timedelta(days=3)), st)
    assert any("current bid" in n for n in r.notes)


def test_min_rating():
    assert meets_min_rating("Steal", "Good deal")
    assert not meets_min_rating("Fair price", "Good deal")
    assert meets_min_rating("Overpriced", None)


def test_csv_import():
    text = "Title,Sold Price,Shipping,Sold Date,Link\n" \
           "2020 Prizm Joe Burrow #307 PSA 10,$310.00,Free,2026-03-01,https://x\n" \
           "bad row,,,,\n" \
           "2020 Prizm Joe Burrow #307 PSA 9,\"$1,020.50\",4.99,03/02/2026,\n"
    sales = parse_sales_csv(text)
    assert len(sales) == 2
    assert sales[0].price == 310 and sales[0].shipping == 0
    assert sales[1].price == 1020.5 and sales[1].sold_at.month == 3


def _analyzer():
    s = replace(Settings(), db_path=":memory:")
    return Analyzer(s, Store(":memory:"), MockActiveProvider(), MockSoldProvider())


def test_analyze_end_to_end_only_same_grade():
    a = _analyzer()
    res = a.analyze("2020 Panini Prizm Joe Burrow #307 PSA 10")
    assert res.grade_key == "PSA 10"
    assert res.stats.n > 0
    assert all(c["title"].endswith("PSA 10") for c in res.comps)
    assert res.listings and all(l["title"].endswith("PSA 10") for l in res.listings)
    ratios = [l["deal"]["ratio"] for l in res.listings]
    assert ratios == sorted(ratios)


def test_analyze_raw_excludes_graded():
    res = _analyzer().analyze("2020 Panini Prizm Joe Burrow #307", grader="RAW")
    assert res.grade_key == "RAW"
    assert all("PSA" not in c["title"] and "BGS" not in c["title"] for c in res.comps)


def test_image_only_identifies_card():
    res = _analyzer().analyze(image=b"fake-bytes")
    assert res.identified_from_image
    assert "Burrow" in res.query_title


def test_infer_title():
    ls = [Listing(str(i), t, 1, 0, "USD", "u") for i, t in enumerate([
        "2020 Panini Prizm Joe Burrow #307 RC PSA 10", "Joe Burrow 2020 Prizm #307 Rookie PSA 10 Gem",
        "2020 Prizm Joe Burrow Rookie #307", "Some other card"])]
    t = infer_title_from_listings(ls)
    assert "Burrow" in t and "Prizm" in t and "other" not in t


class FlipProvider(MockActiveProvider):
    def __init__(self):
        self.extra = []
    def search(self, keywords, category=""):
        return super().search(keywords, category) + self.extra


def test_watch_notifies_only_on_new_matching_listings():
    s = replace(Settings(), db_path=":memory:")
    active = FlipProvider()
    a = Analyzer(s, Store(":memory:"), active, MockSoldProvider())
    wid = a.create_watch("2020 Panini Prizm Joe Burrow #307 PSA 10")
    assert a.check_all_watches() == 0     # existing listings are not "new"

    def mk(i, title, price):
        return Listing(i, title, price, 0.0, "USD", "u")
    active.extra = [
        mk("new-psa10", "2020 Panini Prizm Joe Burrow #307 PSA 10", 50.0),
        mk("new-psa9", "2020 Panini Prizm Joe Burrow #307 PSA 9", 50.0),     # wrong grade
        mk("new-lot", "2020 Panini Prizm Joe Burrow #307 PSA 10 lot", 50.0),  # junk
    ]
    assert a.check_all_watches() == 1
    notes = a.store.list_notifications()
    assert notes[0]["item_id"] == "new-psa10" and notes[0]["watch_id"] == wid
    assert a.check_all_watches() == 0     # not notified twice


def test_watch_filters_by_max_price():
    s = replace(Settings(), db_path=":memory:")
    active = FlipProvider()
    a = Analyzer(s, Store(":memory:"), active, MockSoldProvider())
    a.create_watch("2020 Panini Prizm Joe Burrow #307 PSA 10", max_price=10)
    active.extra = [Listing("n1", "2020 Panini Prizm Joe Burrow #307 PSA 10", 50.0, 0.0, "USD", "u")]
    assert a.check_all_watches() == 0
