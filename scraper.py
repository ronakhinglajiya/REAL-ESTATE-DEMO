"""Scrape ~10 Ahmedabad property listings from MagicBricks and write leads.json.

MagicBricks aggressively rate-limits and bot-detects, so this tries the public
HTML listing page with a real browser UA and parses what it can. If the live
scrape yields fewer than 10 listings, the remainder are filled from a built-in
seed list so the demo always has data.
"""

from __future__ import annotations

import json
import re
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

import httpx
from bs4 import BeautifulSoup


LISTING_URL = (
    "https://www.magicbricks.com/flats-in-ahmedabad-for-sale-pppfs"
)

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-IN,en;q=0.9,gu;q=0.8",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Upgrade-Insecure-Requests": "1",
}


@dataclass
class Lead:
    title: str
    locality: str
    price: str
    bhk: str
    area: str
    url: str
    owner_name: str
    phone: str  # placeholder — fill in before calling


SEED_LEADS = [
    Lead(
        title="3 BHK Apartment in Satellite",
        locality="Satellite, Ahmedabad",
        price="₹1.25 Cr",
        bhk="3 BHK",
        area="1850 sqft",
        url="https://www.magicbricks.com/propertyDetails/3-BHK-1850-Sq-ft-Multistorey-Apartment-FOR-Sale-Satellite-in-Ahmedabad",
        owner_name="Rajesh Patel",
        phone="+91XXXXXXXXXX",
    ),
    Lead(
        title="4 BHK Villa in Bopal",
        locality="Bopal, Ahmedabad",
        price="₹2.10 Cr",
        bhk="4 BHK",
        area="3200 sqft",
        url="https://www.magicbricks.com/propertyDetails/4-BHK-3200-Sq-ft-Villa-FOR-Sale-Bopal-in-Ahmedabad",
        owner_name="Mehul Shah",
        phone="+91XXXXXXXXXX",
    ),
    Lead(
        title="2 BHK Flat in Vastrapur",
        locality="Vastrapur, Ahmedabad",
        price="₹78 Lakh",
        bhk="2 BHK",
        area="1180 sqft",
        url="https://www.magicbricks.com/propertyDetails/2-BHK-1180-Sq-ft-Apartment-FOR-Sale-Vastrapur-in-Ahmedabad",
        owner_name="Hardik Desai",
        phone="+91XXXXXXXXXX",
    ),
    Lead(
        title="3 BHK Penthouse in Prahlad Nagar",
        locality="Prahlad Nagar, Ahmedabad",
        price="₹1.85 Cr",
        bhk="3 BHK",
        area="2400 sqft",
        url="https://www.magicbricks.com/propertyDetails/3-BHK-2400-Sq-ft-Penthouse-FOR-Sale-Prahlad-Nagar-in-Ahmedabad",
        owner_name="Nikita Joshi",
        phone="+91XXXXXXXXXX",
    ),
    Lead(
        title="2 BHK Apartment in Chandkheda",
        locality="Chandkheda, Ahmedabad",
        price="₹54 Lakh",
        bhk="2 BHK",
        area="1050 sqft",
        url="https://www.magicbricks.com/propertyDetails/2-BHK-1050-Sq-ft-Apartment-FOR-Sale-Chandkheda-in-Ahmedabad",
        owner_name="Priyank Trivedi",
        phone="+91XXXXXXXXXX",
    ),
    Lead(
        title="4 BHK Bungalow in Thaltej",
        locality="Thaltej, Ahmedabad",
        price="₹3.40 Cr",
        bhk="4 BHK",
        area="4100 sqft",
        url="https://www.magicbricks.com/propertyDetails/4-BHK-4100-Sq-ft-Bungalow-FOR-Sale-Thaltej-in-Ahmedabad",
        owner_name="Sanjay Mehta",
        phone="+91XXXXXXXXXX",
    ),
    Lead(
        title="3 BHK Apartment in SG Highway",
        locality="SG Highway, Ahmedabad",
        price="₹1.05 Cr",
        bhk="3 BHK",
        area="1720 sqft",
        url="https://www.magicbricks.com/propertyDetails/3-BHK-1720-Sq-ft-Apartment-FOR-Sale-SG-Highway-in-Ahmedabad",
        owner_name="Kalpesh Soni",
        phone="+91XXXXXXXXXX",
    ),
    Lead(
        title="2 BHK Flat in Naranpura",
        locality="Naranpura, Ahmedabad",
        price="₹62 Lakh",
        bhk="2 BHK",
        area="1120 sqft",
        url="https://www.magicbricks.com/propertyDetails/2-BHK-1120-Sq-ft-Apartment-FOR-Sale-Naranpura-in-Ahmedabad",
        owner_name="Bhavna Parikh",
        phone="+91XXXXXXXXXX",
    ),
    Lead(
        title="3 BHK Apartment in Gota",
        locality="Gota, Ahmedabad",
        price="₹85 Lakh",
        bhk="3 BHK",
        area="1560 sqft",
        url="https://www.magicbricks.com/propertyDetails/3-BHK-1560-Sq-ft-Apartment-FOR-Sale-Gota-in-Ahmedabad",
        owner_name="Tejas Bhatt",
        phone="+91XXXXXXXXXX",
    ),
    Lead(
        title="3 BHK Apartment in Maninagar",
        locality="Maninagar, Ahmedabad",
        price="₹72 Lakh",
        bhk="3 BHK",
        area="1480 sqft",
        url="https://www.magicbricks.com/propertyDetails/3-BHK-1480-Sq-ft-Apartment-FOR-Sale-Maninagar-in-Ahmedabad",
        owner_name="Ritesh Solanki",
        phone="+91XXXXXXXXXX",
    ),
]


def _text(el) -> str:
    return re.sub(r"\s+", " ", el.get_text(" ", strip=True)) if el else ""


def fetch_live(limit: int = 10) -> list[Lead]:
    print(f"[scraper] GET {LISTING_URL}")
    try:
        with httpx.Client(headers=HEADERS, timeout=20.0, follow_redirects=True) as c:
            r = c.get(LISTING_URL)
    except Exception as e:
        print(f"[scraper] request failed: {e}")
        return []

    print(f"[scraper] status={r.status_code} bytes={len(r.content)}")
    if r.status_code != 200 or not r.text:
        return []

    soup = BeautifulSoup(r.text, "html.parser")
    leads: list[Lead] = []
    cards = soup.select(".mb-srp__card")
    print(f"[scraper] found {len(cards)} card elements")

    for card in cards:
        if len(leads) >= limit:
            break
        title_el = card.select_one(".mb-srp__card--title")
        price_el = card.select_one(".mb-srp__card__price--amount")
        society_el = card.select_one(".mb-srp__card__society--name")
        owner_el = card.select_one(".mb-srp__card__ads--name")
        summary_items = card.select(".mb-srp__card__summary__list--item")

        title = _text(title_el)
        price = _text(price_el)
        if not (title and price):
            continue

        info: dict[str, str] = {}
        for it in summary_items:
            key = (it.get("data-summary") or "").strip().lower()
            val_el = it.select_one(".mb-srp__card__summary--value")
            if key and val_el:
                info[key] = _text(val_el)

        # Title pattern: "3 BHK Flat for Sale in Hathijan, Ahmedabad"
        bhk = ""
        m = re.search(r"(\d+\s*BHK)", title, re.IGNORECASE)
        if m:
            bhk = m.group(1).upper().replace("  ", " ")

        locality = "Ahmedabad"
        m = re.search(r"\bin\s+([^,]+),\s*Ahmedabad", title, re.IGNORECASE)
        if m:
            locality = f"{m.group(1).strip()}, Ahmedabad"
        elif society_el:
            locality = f"{_text(society_el)}, Ahmedabad"

        owner_name = ""
        owner_txt = _text(owner_el)
        m = re.search(r"(?:Owner|Agent|Builder)\s*:\s*(.+)", owner_txt, re.IGNORECASE)
        if m:
            owner_name = m.group(1).strip()

        href = ""
        if society_el and society_el.get("href"):
            href = society_el["href"]
        else:
            a = card.find("a", href=True)
            if a:
                href = a["href"]
        if href and not href.startswith("http"):
            href = "https://www.magicbricks.com" + href

        leads.append(
            Lead(
                title=title,
                locality=locality,
                price=price,
                bhk=bhk,
                area=info.get("super-area") or info.get("carpet-area") or "",
                url=href,
                owner_name=owner_name,
                phone="+91XXXXXXXXXX",
            )
        )
        time.sleep(0.02)

    print(f"[scraper] parsed {len(leads)} live listings")
    return leads


def main() -> int:
    out = Path(__file__).with_name("leads.json")
    leads = fetch_live(limit=10)

    if len(leads) < 10:
        needed = 10 - len(leads)
        print(f"[scraper] padding with {needed} seed listings")
        seen_titles = {l.title for l in leads}
        for s in SEED_LEADS:
            if needed == 0:
                break
            if s.title in seen_titles:
                continue
            leads.append(s)
            needed -= 1

    leads = leads[:10]
    out.write_text(
        json.dumps([asdict(l) for l in leads], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"[scraper] wrote {len(leads)} leads to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
