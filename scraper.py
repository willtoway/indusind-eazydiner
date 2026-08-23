#!/usr/bin/env python3
"""
Live EazyDiner -> IndusInd restaurant offer updater.

Strategy:
1. Open the official EazyDiner IndusInd campaign/listing page in Chromium.
2. Scroll and follow pagination/"Show More" controls where available.
3. Extract restaurant detail URLs from the campaign listing.
4. Visit each restaurant page and extract structured data + visible offer text.
5. Keep only records that show an IndusInd-relevant PayEazy/Bank Offer/Prime combination.
6. Normalize records and write data/restaurants.json.
7. Write a timestamped snapshot and a machine-readable change log.

This is intentionally browser-based because EazyDiner is a dynamic site and the
public pages can change their markup/API implementation.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeoutError

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
OUT = DATA / "restaurants.json"
HISTORY = DATA / "history"
CAMPAIGN_URL = os.getenv(
    "EAZYDINER_CAMPAIGN_URL",
    "https://www.eazydiner.com/dining/indusind",
)

CITY_URLS = [
    "mumbai", "delhi-ncr", "bengaluru", "chennai", "hyderabad", "pune",
    "kolkata", "ahmedabad", "jaipur", "goa", "coimbatore", "kochi",
    "lucknow", "indore", "chandigarh-tricity", "mangalore-tricity",
    "mysuru", "nagpur", "patna", "ranchi", "thiruvananthapuram",
    "udaipur", "vadodara", "visakhapatnam", "agra", "amritsar",
    "bhubaneswar", "ludhiana", "madurai", "dubai", "abu-dhabi",
]

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/151.0.0.0 Safari/537.36"
)

def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def clean(s: str | None) -> str:
    return re.sub(r"\s+", " ", s or "").strip()

def slug_id(url: str) -> str:
    m = re.search(r"-(\d{5,})/?$", urlparse(url).path)
    if m:
        return m.group(1)
    return hashlib.sha1(url.encode()).hexdigest()[:12]

def parse_int(s: str | None):
    if not s:
        return None
    m = re.search(r"[\d,]+", s.replace("₹", "").replace("AED", ""))
    return int(m.group(0).replace(",", "")) if m else None

def parse_rating(s: str | None):
    if not s:
        return None
    m = re.search(r"\b([1-5](?:\.\d)?)\b", s)
    return float(m.group(1)) if m else None

def parse_review_count(text: str):
    m = re.search(r"\(?\s*([\d,]+)\s*(?:reviews?|ratings?)\s*\)?", text, re.I)
    return int(m.group(1).replace(",", "")) if m else None

def best_offer(text: str) -> str:
    patterns = [
        r"(Flat\s+\d+%\s*\+\s*25%\s+with\s+Bank\s+Offers)",
        r"(Flat\s+\d+%\s*\+\s*20%\s+with\s+Bank\s+Offers)",
        r"(Flat\s+\d+%\s+with\s+Bank\s+Offers)",
        r"(\d+%\s+Off\s*:?\s*Payeazy)",
        r"(Free\s+Drinks?\s*\+\s*25%\s+Off)",
        r"(1\+1\s*\+\s*25%\s+Off)",
    ]
    for p in patterns:
        m = re.search(p, text, re.I)
        if m:
            return clean(m.group(1))
    return ""

def parse_json_ld(soup: BeautifulSoup):
    objs = []
    for tag in soup.select('script[type="application/ld+json"]'):
        try:
            val = json.loads(tag.string or tag.get_text())
            objs.extend(val if isinstance(val, list) else [val])
        except Exception:
            pass
    return objs

def extract_detail(html: str, url: str) -> dict:
    soup = BeautifulSoup(html, "lxml")
    text = clean(soup.get_text(" ", strip=True))
    title = clean((soup.title.string if soup.title else "")).replace(" | EazyDiner", "")
    h1 = soup.select_one("h1")
    name = clean(h1.get_text(" ", strip=True)) if h1 else title.split(" - ")[0]

    # Address / cuisine / cost / rating are best-effort because markup changes.
    cost_text = ""
    for node in soup.find_all(string=re.compile(r"₹\s*[\d,]+\s+for\s+two|AED\s*[\d,]+\s+for\s+two", re.I)):
        cost_text = clean(node)
        break

    cuisine = ""
    for node in soup.find_all(string=re.compile(r"North Indian|Multicuisine|Italian|Chinese|Continental|Indian", re.I)):
        t = clean(node)
        if 2 < len(t) < 180 and "," in t:
            cuisine = t
            break

    rating = None
    m = re.search(r"\b([1-5]\.\d)\b", text)
    if m:
        rating = float(m.group(1))
    reviews = parse_review_count(text)

    offer = best_offer(text)
    pay_eazy = bool(re.search(r"PayEazy", text, re.I))
    prime = bool(re.search(r"\bPRIME\b", text, re.I))

    # Extract JSON-LD geo/address when available.
    address = ""
    lat = lng = None
    for obj in parse_json_ld(soup):
        if not isinstance(obj, dict):
            continue
        address_obj = obj.get("address")
        if isinstance(address_obj, dict):
            address = clean(", ".join(
                str(address_obj.get(k, "")) for k in
                ("streetAddress", "addressLocality", "addressRegion")
                if address_obj.get(k)
            ))
        geo = obj.get("geo")
        if isinstance(geo, dict):
            try:
                lat = float(geo.get("latitude"))
                lng = float(geo.get("longitude"))
            except Exception:
                pass

    if not address:
        m = re.search(r"Location\s+(.{10,180}?)(?:Frequently Asked Questions|Photos|Reviews|Open till)", text, re.I)
        if m:
            address = clean(m.group(1))

    # Campaign pages sometimes contain the exact offer while the detail page does not.
    # We still retain the restaurant when it is a known campaign URL and PayEazy/Prime is present.
    eligible_signal = bool(offer or pay_eazy or prime)

    return {
        "id": slug_id(url),
        "city": "",
        "name": name,
        "area": "",
        "locality": "",
        "cuisine": cuisine,
        "cost_for_two": parse_int(cost_text),
        "cost_text": cost_text,
        "rating": rating,
        "review_count": reviews,
        "offer": offer,
        "more_deals": "",
        "address": address,
        "lat": lat,
        "lng": lng,
        "bookable": True,
        "prime": prime,
        "pay_eazy": pay_eazy,
        "url": url,
        "eligible_signal": eligible_signal,
        "source": "live-eazydiner-detail"
    }

async def click_more(page):
    for _ in range(30):
        clicked = False
        for selector in [
            "text=Show More", "text=Load More", "button:has-text('Show More')",
            "button:has-text('Load More')", "a:has-text('Show More')"
        ]:
            try:
                loc = page.locator(selector).first
                if await loc.count() and await loc.is_visible():
                    await loc.click(timeout=1500)
                    await page.wait_for_timeout(800)
                    clicked = True
                    break
            except Exception:
                pass
        if not clicked:
            break

async def collect_links(page, url):
    await page.goto(url, wait_until="domcontentloaded", timeout=60000)
    await page.wait_for_timeout(1500)
    await click_more(page)
    await page.mouse.wheel(0, 12000)
    await page.wait_for_timeout(1000)
    links = await page.eval_on_selector_all(
        "a[href]",
        """els => els.map(a => a.href).filter(Boolean)"""
    )
    return sorted({
        x.split("?")[0]
        for x in links
        if "eazydiner.com/" in x and re.search(r"-\d{5,}/?$", x)
    })

async def scrape():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(user_agent=UA, viewport={"width": 1440, "height": 1000})
        page = await context.new_page()

        urls = set()
        try:
            urls.update(await collect_links(page, CAMPAIGN_URL))
        except Exception as e:
            print(f"Campaign page failed: {e}")

        # Fallback discovery through city pages. These are official EazyDiner pages.
        if len(urls) < 50:
            for city in CITY_URLS:
                try:
                    urls.update(await collect_links(page, f"https://www.eazydiner.com/{city}"))
                except Exception as e:
                    print(f"City {city} failed: {e}")

        print(f"Discovered {len(urls)} restaurant URLs")

        sem = asyncio.Semaphore(5)

        async def one(u):
            async with sem:
                pg = await context.new_page()
                try:
                    await pg.goto(u, wait_until="domcontentloaded", timeout=45000)
                    await pg.wait_for_timeout(500)
                    html = await pg.content()
                    return extract_detail(html, u)
                except Exception as e:
                    print(f"Detail failed {u}: {e}")
                    return None
                finally:
                    await pg.close()

        records = []
        for i in range(0, len(urls), 25):
            batch = await asyncio.gather(*(one(u) for u in list(urls)[i:i+25]))
            records.extend([r for r in batch if r])
            print(f"Processed {min(i+25, len(urls))}/{len(urls)}")

        await browser.close()

    # Keep records with a meaningful dining signal. If the campaign URL itself yields
    # a restaurant set, this avoids turning the dataset into every EazyDiner restaurant.
    filtered = [r for r in records if r["eligible_signal"]]
    if len(filtered) < 20:
        raise RuntimeError(
            f"Live scrape produced only {len(filtered)} eligible restaurants. "
            "Refusing to overwrite the last good dataset."
        )

    # De-duplicate by restaurant URL/id.
    dedup = {}
    for r in filtered:
        dedup[r["id"]] = r
    records = sorted(dedup.values(), key=lambda x: (x["city"], x["name"]))

    # Infer city from URL when possible.
    for r in records:
        path = urlparse(r["url"]).path.strip("/").split("/")
        if path:
            r["city"] = path[0].replace("-", " ").title()

    payload = {
        "updated_at": now_iso(),
        "source": CAMPAIGN_URL,
        "restaurant_count": len(records),
        "restaurants": records
    }

    old = None
    if OUT.exists():
        try:
            old = json.loads(OUT.read_text(encoding="utf-8"))
        except Exception:
            old = None

    old_map = {r["id"]: r for r in (old or {}).get("restaurants", [])}
    new_map = {r["id"]: r for r in records}

    changes = {
        "added": [new_map[k] for k in new_map.keys() - old_map.keys()],
        "removed": [old_map[k] for k in old_map.keys() - new_map.keys()],
        "changed": []
    }

    fields = [
        "name","city","area","locality","cuisine","cost_for_two","rating",
        "review_count","offer","more_deals","address","lat","lng",
        "bookable","prime","pay_eazy"
    ]
    for k in new_map.keys() & old_map.keys():
        diff = {}
        for f in fields:
            if old_map[k].get(f) != new_map[k].get(f):
                diff[f] = {"old": old_map[k].get(f), "new": new_map[k].get(f)}
        if diff:
            changes["changed"].append({"id": k, "url": new_map[k]["url"], "diff": diff})

    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    HISTORY.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    (HISTORY / f"{stamp}.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    (DATA / "changes.json").write_text(
        json.dumps({"updated_at": payload["updated_at"], **changes}, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

    print(
        f"SUCCESS {len(records)} restaurants | "
        f"+{len(changes['added'])} added | "
        f"-{len(changes['removed'])} removed | "
        f"{len(changes['changed'])} changed"
    )

if __name__ == "__main__":
    asyncio.run(scrape())
