# Mock competitor stores

Two pretend retailers, MegaMart and QuickShop, that sell the same catalogue as
the store under test at their own markups with a deterministic daily jitter.
They give the shopper agent something to compare against and give the nightly
market-research step real competitor rows with a name and a URL.

Nothing here is a real retailer, and the profile says so. Checkout is not offered.

Runs as the `competitors` service in the software stack on port 8100
(`http://localhost:8100/`, `/prices?skus=SKU-001`, `/{store}/catalog/search`).
Freeze the date with `SHELFIQ_DEMO_DATE=2026-11-28` to make a season active.
