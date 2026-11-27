# Workflow: `scrape_google_maps`

## Purpose
Scrape Google Maps for business leads matching a given `service` and `city`, returning **exactly** `count` leads with standardized fields.

## Inputs
- `service` (`str`): Business category or service to search for (e.g., `"coffee shop"`, `"plumber"`).
- `city` (`str`): Target city or location (e.g., `"Toronto"`, `"Miami"`).
- `count` (`int`): Exact number of leads to return (must be `>= 1`).
- `output` (`str`, optional): Path to a `.csv` file (e.g., `.tmp/leads.csv`) when saving test output locally.

## Output Schema
Each lead is a dictionary (or CSV row) with these exact fields:
- `name` (`str`): Business name.
- `service` (`str`): The requested service.
- `address` (`str`): Street address (empty string if unavailable).
- `website` (`str`): Business website URL (required; listings without a website are skipped).
- `email` (`str`): Email address extracted from the business website (required; listings without an email are skipped).
- `rating` (`float | None`): Star rating from Google Maps (`None` / empty if unavailable).
- `date_created` (`str`): Date scraped in `YYYY-MM-DD` format.
- `status` (`str`): Default `"lead"`.

## Execution
- Script: `execution/scrape_google_maps.py`
- Programmatic usage:
  ```python
  from execution.scrape_google_maps import scrape_google_maps
  leads = scrape_google_maps(service="plumber", city="Miami", count=5)
  ```
- CLI usage:
  ```bash
  python execution/scrape_google_maps.py --service "coffee shop" --city "Toronto" --count 2 --output .tmp/toronto_coffee_shops.csv
  ```

## Rules & Edge Cases
- Always force English (`hl=en`) on Google Maps URLs for consistent selectors.
- Dismiss Google consent banners if present.
- Deduplicate results by `(name, address)`.
- Raise an error if fewer than `count` leads can be collected.
