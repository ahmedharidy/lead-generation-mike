# Workflow: `airtable_search_leads`

## Purpose
Query existing leads from Airtable via the Airtable MCP server (`airtable-mcp-server`) using optional filters, sorted by `rating` (highest first), returning up to `count` matching leads.

## Inputs
- `city` (`str | None`, optional): City name to match against the `address` field (case-insensitive).
- `service` (`str | None`, optional): Service/category to match against the `service` field (case-insensitive).
- `min_rating` (`float | None`, optional): Minimum star rating (e.g., `4.0`).
- `status` (`str | None`, optional): Lead status to match (e.g., `"lead"`).
- `count` (`int`, default `5`): Maximum number of results to return.
- `output` (`str`, optional): Optional CSV path (e.g., `.tmp/search_results.csv`).

## Output
A list of up to `count` lead dictionaries sorted by `rating` descending (highest first), each containing:
- `name`
- `service`
- `address`
- `website`
- `rating`
- `date_created`
- `status`

If fewer than `count` matching records exist in Airtable, all matching records are returned.

## Execution
- Script: `execution/airtable_search_leads.py`
- Programmatic usage:
  ```python
  from execution.airtable_search_leads import search_leads_in_airtable
  leads = search_leads_in_airtable(city="Cairo", service="cafe", min_rating=4.5, count=2)
  ```
- CLI usage:
  ```bash
  python execution/airtable_search_leads.py --city "Cairo" --service "cafe" --min-rating 4.5 --status "lead" --count 2
  ```

## Rules & Edge Cases
- Never hardcode `AIRTABLE_API_KEY`, `AIRTABLE_BASE_ID`, or `AIRTABLE_TABLE_ID`.
- Always sort by `rating` descending **before** slicing to `count` so the highest-rated leads are returned first.
- Records without a `rating` are sorted after rated records (and excluded if `min_rating` is specified).
