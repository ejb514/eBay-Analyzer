# Card Deal Analyzer

A web app that finds trading cards for sale on eBay and tells you whether each listing is a good deal,
by comparing it with what the same card **in the same grade** has sold for over the past year.

- Search by **card title**, a **photo of the card**, or both.
- **Graded cards are matched on grading company and grade.** A PSA 10 is only compared with PSA 10 sales,
  a BGS 9.5 with BGS 9.5, and a raw card only with raw sales. BGS Black Label and PSA qualifiers (OC, ST, MK, ...)
  get their own buckets. Supported graders: PSA, BGS/Beckett, SGC, CGC/CSG, TAG, HGA, ISA, BCCG, GMA, KSA, MNT, AGS.
- Year, card number, print run (`/99`), 1/1, and autographs must agree, and lots, reprints, customs, breaks and boxes are thrown out.
- Each listing gets a rating (**Steal, Great deal, Good deal, Fair price, Above market, Overpriced**) with the
  % above/below market, where it sits among past sales, and notes (auction still running, best offer, low seller feedback, ...).
- **Watchlist + alerts:** save a search, and the app checks eBay on a schedule and shows an in-app alert
  (with the deal rating) whenever a new matching listing appears. Alerts can be limited to a max price or a minimum rating.

## Run it

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # then fill in keys, see below
uvicorn app.main:app --reload
# open http://localhost:8000
```

With no keys it runs in **demo mode** on generated sample data, so you can try the whole flow first.

Tests: `pytest`

## Data sources and the keys you need

| What | Source | Key / access | Notes |
|---|---|---|---|
| Active listings (title search) | eBay **Browse API** `item_summary/search` | eBay developer account: App ID + Cert ID | Free; default quota is 5,000 calls/day. |
| Active listings (photo search) | eBay **Browse API** `item_summary/search_by_image` | Same keys | eBay marks this method experimental. Without a title, the app builds one from the closest visual matches. |
| Sold prices | eBay **Marketplace Insights API** | Same keys **plus eBay approval** for the `buy.marketplace.insights` scope | Restricted: you apply through eBay's developer program and approval isn't guaranteed. **Only returns the last 90 days.** |
| Older sold prices | CSV import (Watchlist tab) | None | Columns: `title, price, shipping, date, url`. Use it to back-fill a full year. |

**Getting eBay keys:** sign up at <https://developer.ebay.com>, create a *Production* keyset under
*Application Keys*, and copy the **App ID (Client ID)** and **Cert ID (Client Secret)** into `.env`. Then set
`ACTIVE_PROVIDER=ebay`. For sold data, request Marketplace Insights access from eBay and, once approved, set `SOLD_PROVIDER=insights`.

### The sold-data tradeoff (read this)

eBay's public APIs don't give you a year of sold prices:

1. **Marketplace Insights** is the only official sold-data API. It needs eBay's approval and covers 90 days.
2. To reach a **1-year view**, the app **saves every sale it sees** to its database and keeps it, so history
   grows to a full year as the app runs. You can also import older sales by CSV right away.
3. Third-party options exist (paid card-price services, scraping APIs), but most either have no public API,
   only give aggregated prices rather than individual sales, or scrape eBay against its terms. SerpApi's eBay
   engine, for example, no longer supports its sold-listings filter. The sold provider is a small interface
   (`app/providers.py`), so another source can be dropped in later.

Until sold data is connected (Insights approval or CSV imports), real searches will show listings but say
"Not enough sales data" instead of a rating.

## How the rating works

1. Matching sales from the last `COMP_LOOKBACK_DAYS` (default 365) are collected; price = sale price + shipping.
2. Outliers are removed (1.5 x IQR on log prices), which catches mis-titled lots and $0.99 shill sales.
3. **Market value** = recency-weighted median (a sale 60 days old counts half as much as today's), so a moving market is tracked.
4. Listing total (price + shipping) / market value: <= 0.70 Steal, <= 0.85 Great, <= 0.95 Good, <= 1.05 Fair, <= 1.20 Above market, else Overpriced.
5. Confidence is high with 10+ comps including 3+ in the last 90 days, medium with 4+, low otherwise.

Auctions are rated on the *current bid* and flagged, since the final price is usually higher.

## Layout

```
app/
  card_parser.py   title parsing: grader, grade, black label, qualifiers, serials, autos, junk filter, matching
  ebay_client.py   OAuth + Browse API (text and image search) + Marketplace Insights
  providers.py     pluggable active/sold data sources, CSV parser, demo data
  scoring.py       market value and deal rating
  service.py       analysis pipeline and watch checking
  store.py         SQLite: sales history, watches, seen listings, notifications
  main.py          FastAPI routes + background watcher
  static/          the web UI
tests/
```

## Extending alerts

New-listing detection is in `Analyzer.check_watch`; notifications are rows in the `notifications` table and show
in the Alerts tab (the page polls every minute and shows a badge). To also send email, SMS, or push, add a sender
where `add_notification` is called. When a watch is created, the listings already on eBay are recorded as seen,
so you're only alerted about listings that appear afterwards.
