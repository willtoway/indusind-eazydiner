# EazyDiner × IndusInd — live restaurant offer tracker

This project converts the uploaded static dashboard into a source-connected system.

## What changed

The old dashboard embedded a fixed `const DATA = [...]` catalogue. This version separates:

- `scraper.py` — live browser scraper
- `data/restaurants.json` — current normalized dataset
- `data/changes.json` — added/removed/changed restaurants
- `data/history/` — timestamped snapshots
- `site/index.html` — dashboard that reads the JSON instead of embedding restaurant data
- `.github/workflows/update.yml` — automatic refresh every 6 hours + manual refresh

## Official source

Primary source:
`https://www.eazydiner.com/dining/indusind`

The IndusInd site itself currently points customers to EazyDiner for the relevant restaurant offer flow, and its current terms explicitly say restaurant/offer data is dynamic and can change without notice.

## Run locally

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium
python scraper.py
cd site
python -m http.server 8000
```

Then open:

`http://localhost:8000`

For local serving from the repository root, use a server that exposes both `site/` and `data/`, for example:

```bash
python -m http.server 8000
```

and open:

`http://localhost:8000/site/`

## Deploy

The included GitHub Action:

1. runs the scraper every 6 hours,
2. refuses to overwrite the last good dataset if the scrape unexpectedly returns too few records,
3. stores a timestamped snapshot,
4. records added/removed/changed records,
5. commits the new dataset,
6. deploys the repository through GitHub Pages.

Enable GitHub Pages for the repository using **GitHub Actions** as the source.

## Important implementation detail

The scraper deliberately uses Playwright instead of assuming a permanent public API endpoint. EazyDiner is a dynamic site and its page/API implementation can change. The scraper first tries the IndusInd campaign/listing page, then uses official city pages only as a discovery fallback.

If EazyDiner changes its markup, the extraction functions in `scraper.py` are the only part that should normally need adjustment.

## Data quality protections

A live scraper should never blindly replace good data with an empty/partial result. This implementation:

- requires a minimum number of eligible restaurants,
- keeps the last successful JSON if a scrape fails,
- records snapshots,
- computes added/removed/changed records,
- keeps the original EazyDiner URL for every restaurant.

## Caveat

This project is designed for normal public-page access. It does not attempt to bypass login, CAPTCHA, anti-bot controls, or other access restrictions. If EazyDiner blocks automated access, the correct next step is to use an authorized feed/API or a permitted integration rather than bypassing those controls.
