"""Scrape Google Maps for business leads and optionally save them to CSV."""

from __future__ import annotations

import argparse
import csv
import json
import re
from datetime import date
from pathlib import Path
from urllib.parse import quote_plus, urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from playwright.sync_api import Page, TimeoutError as PlaywrightTimeoutError, sync_playwright

LEAD_FIELDS = [
    "name",
    "service",
    "address",
    "website",
    "email",
    "rating",
    "date_created",
    "status",
]

EMAIL_REGEX = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
IGNORED_EMAIL_DOMAINS = ("example.com", "sentry.io", "wixpress.com", "domain.com")
IGNORED_EMAIL_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js")


def _dismiss_consent(page: Page) -> None:
    """Dismiss Google consent dialog if it appears."""
    for label in ("Reject all", "Accept all"):
        button = page.locator(f'button:has-text("{label}")').first
        try:
            if button.is_visible(timeout=1500):
                button.click()
                page.wait_for_timeout(1000)
                return
        except PlaywrightTimeoutError:
            continue


def _collect_place_urls(page: Page, target_count: int) -> list[str]:
    """Scroll the Google Maps results feed and collect unique place URLs."""
    feed = page.locator('div[role="feed"]')
    feed.wait_for(state="visible", timeout=15000)

    urls: list[str] = []
    seen: set[str] = set()
    stagnant_scrolls = 0

    # Collect extra URLs as buffer because listings without a website or email are skipped.
    desired_urls = max(target_count * 4, target_count + 15)

    while len(urls) < desired_urls and stagnant_scrolls < 12:
        links = page.locator('div[role="feed"] a.hfpxzc')
        before_count = len(urls)

        for i in range(links.count()):
            href = links.nth(i).get_attribute("href")
            if href and href not in seen:
                seen.add(href)
                urls.append(href)
                if len(urls) >= desired_urls:
                    break

        if len(urls) >= desired_urls:
            break

        if page.locator("text=You've reached the end of the list.").is_visible():
            break

        stagnant_scrolls = stagnant_scrolls + 1 if len(urls) == before_count else 0
        feed.evaluate("el => el.scrollBy(0, el.scrollHeight)")
        page.wait_for_timeout(1200)

    return urls


def _extract_lead_from_place(page: Page, url: str, service: str) -> dict | None:
    """Open a Google Maps place URL and extract standardized lead fields."""
    page.goto(url, wait_until="domcontentloaded", timeout=20000)
    heading = page.locator("h1.DUwDvf").first
    try:
        heading.wait_for(state="visible", timeout=10000)
    except PlaywrightTimeoutError:
        return None

    name = heading.inner_text().strip()
    if not name:
        return None

    address = ""
    addr_btn = page.locator('button[data-item-id="address"]').first
    if addr_btn.count() > 0:
        aria = addr_btn.get_attribute("aria-label") or ""
        address = aria.removeprefix("Address:").strip() or addr_btn.inner_text().strip()

    website = ""
    web_link = page.locator('a[data-item-id="authority"]').first
    if web_link.count() > 0:
        website = (web_link.get_attribute("href") or "").strip()

    rating: float | None = None
    rating_el = page.locator('div.F7nice span[aria-hidden="true"]').first
    if rating_el.count() > 0:
        raw_rating = rating_el.inner_text().strip().replace(",", ".")
        try:
            rating = float(raw_rating)
        except ValueError:
            rating = None

    return {
        "name": name,
        "service": service,
        "address": address,
        "website": website,
        "rating": rating,
        "date_created": date.today().isoformat(),
        "status": "lead",
    }


def _is_valid_email(email: str) -> bool:
    """Filter out asset filenames and placeholder/tracking emails."""
    lower = email.lower().strip()
    if any(lower.endswith(ext) for ext in IGNORED_EMAIL_EXTENSIONS):
        return False
    if any(domain in lower for domain in IGNORED_EMAIL_DOMAINS):
        return False
    return True


def _find_email_in_html(html: str) -> str:
    """Extract the first valid email from mailto links or page text."""
    soup = BeautifulSoup(html, "html.parser")
    for link in soup.select('a[href^="mailto:"]'):
        href = link.get("href", "")
        candidate = href.removeprefix("mailto:").split("?")[0].strip()
        if candidate and EMAIL_REGEX.fullmatch(candidate) and _is_valid_email(candidate):
            return candidate

    for match in EMAIL_REGEX.findall(soup.get_text(" ") + " " + html):
        if _is_valid_email(match):
            return match
    return ""


def _extract_email_from_website(website_url: str) -> str:
    """Fetch a business website (and its contact/about page if needed) to find an email."""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        )
    }
    try:
        resp = requests.get(website_url, headers=headers, timeout=8, allow_redirects=True)
        resp.raise_for_status()
    except requests.RequestException:
        return ""

    email = _find_email_in_html(resp.text)
    if email:
        return email

    # Check up to 2 contact/about links on the same domain.
    base_domain = urlparse(resp.url).netloc
    soup = BeautifulSoup(resp.text, "html.parser")
    checked = 0
    for anchor in soup.find_all("a", href=True):
        href = anchor["href"].strip()
        if not any(kw in href.lower() for kw in ("contact", "about")):
            continue
        next_url = urljoin(resp.url, href)
        if urlparse(next_url).netloc != base_domain:
            continue
        try:
            sub_resp = requests.get(next_url, headers=headers, timeout=6, allow_redirects=True)
            if sub_resp.ok:
                email = _find_email_in_html(sub_resp.text)
                if email:
                    return email
        except requests.RequestException:
            pass
        checked += 1
        if checked >= 2:
            break

    return ""


def scrape_google_maps(service: str, city: str, count: int) -> list[dict]:
    """Scrape Google Maps and return exactly `count` leads."""
    if count < 1:
        raise ValueError("count must be at least 1")

    query = quote_plus(f"{service} in {city}")
    search_url = f"https://www.google.com/maps/search/{query}?hl=en"

    leads: list[dict] = []
    seen_keys: set[tuple[str, str]] = set()

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            locale="en-US",
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
        )
        page = context.new_page()
        page.goto(search_url, wait_until="domcontentloaded", timeout=30000)
        _dismiss_consent(page)

        place_urls = _collect_place_urls(page, target_count=count)
        for url in place_urls:
            if len(leads) >= count:
                break
            lead = _extract_lead_from_place(page, url, service=service)
            if not lead or not lead["website"]:
                continue
            key = (lead["name"].lower(), lead["address"].lower())
            if key in seen_keys:
                continue
            email = _extract_email_from_website(lead["website"])
            if not email:
                continue
            lead["email"] = email
            seen_keys.add(key)
            leads.append(lead)

        browser.close()

    if len(leads) != count:
        raise RuntimeError(
            f"Expected {count} leads for '{service}' in '{city}', but found {len(leads)}."
        )

    return leads


def save_leads_to_csv(leads: list[dict], output_path: str) -> Path:
    """Save leads to a CSV file with exact lead field headers."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=LEAD_FIELDS)
        writer.writeheader()
        for lead in leads:
            writer.writerow({field: lead.get(field, "") for field in LEAD_FIELDS})
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description="Scrape Google Maps leads.")
    parser.add_argument("--service", required=True, help="Service or business type")
    parser.add_argument("--city", required=True, help="Target city")
    parser.add_argument("--count", required=True, type=int, help="Exact number of leads")
    parser.add_argument("--output", help="Optional CSV output path (e.g. .tmp/leads.csv)")
    args = parser.parse_args()

    leads = scrape_google_maps(service=args.service, city=args.city, count=args.count)
    if args.output:
        saved_path = save_leads_to_csv(leads, args.output)
        print(f"Saved {len(leads)} leads to {saved_path}")
    print(json.dumps(leads, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
