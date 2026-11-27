"""Search leads in Airtable via the Airtable MCP server."""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import shutil
from pathlib import Path

from dotenv import load_dotenv
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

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


def _escape_formula_str(value: str) -> str:
    """Escape single quotes for Airtable formula string literals."""
    return value.replace("\\", "\\\\").replace("'", "\\'")


def _build_filter_formula(
    city: str | None = None,
    service: str | None = None,
    min_rating: float | None = None,
    status: str | None = None,
) -> str | None:
    """Build an Airtable filterByFormula string from optional filters."""
    clauses: list[str] = []

    if city and city.strip():
        escaped = _escape_formula_str(city.strip().lower())
        clauses.append(f"FIND('{escaped}', LOWER({{address}})) > 0")

    if service and service.strip():
        escaped = _escape_formula_str(service.strip().lower())
        clauses.append(f"FIND('{escaped}', LOWER({{service}})) > 0")

    if min_rating is not None:
        clauses.append(f"{{rating}} >= {float(min_rating)}")

    if status and status.strip():
        escaped = _escape_formula_str(status.strip().lower())
        clauses.append(f"LOWER({{status}}) = '{escaped}'")

    if not clauses:
        return None
    if len(clauses) == 1:
        return clauses[0]
    return f"AND({', '.join(clauses)})"


def _get_airtable_config(
    base_id: str | None = None,
    table_id: str | None = None,
) -> tuple[str, str, str]:
    """Load Airtable credentials from environment variables."""
    load_dotenv()
    api_key = os.getenv("AIRTABLE_API_KEY", "").strip()
    resolved_base_id = (base_id or os.getenv("AIRTABLE_BASE_ID", "")).strip()
    resolved_table_id = (table_id or os.getenv("AIRTABLE_TABLE_ID", "")).strip()

    missing = [
        name
        for name, val in (
            ("AIRTABLE_API_KEY", api_key),
            ("AIRTABLE_BASE_ID", resolved_base_id),
            ("AIRTABLE_TABLE_ID", resolved_table_id),
        )
        if not val
    ]
    if missing:
        raise RuntimeError(
            f"Missing required environment variable(s): {', '.join(missing)}. "
            "Add them to .env (locally) or Modal Secrets (in production)."
        )

    return api_key, resolved_base_id, resolved_table_id


def _normalize_record(record: dict) -> dict:
    """Extract standardized lead fields from an Airtable record."""
    fields = record.get("fields", record)
    raw_rating = fields.get("rating")
    rating: float | None = None
    if raw_rating not in (None, ""):
        try:
            rating = float(raw_rating)
        except (TypeError, ValueError):
            rating = None

    return {
        "name": str(fields.get("name", "")).strip(),
        "service": str(fields.get("service", "")).strip(),
        "address": str(fields.get("address", "")).strip(),
        "website": str(fields.get("website", "")).strip(),
        "email": str(fields.get("email", "")).strip(),
        "rating": rating,
        "date_created": str(fields.get("date_created", "")).strip(),
        "status": str(fields.get("status", "")).strip(),
    }


async def _search_leads_async(
    api_key: str,
    base_id: str,
    table_id: str,
    filter_formula: str | None,
) -> list[dict]:
    """Connect to airtable-mcp-server over stdio and list matching records."""
    mcp_bin = shutil.which("airtable-mcp-server")
    if mcp_bin:
        command, args = mcp_bin, []
    else:
        npx_cmd = shutil.which("npx")
        if not npx_cmd:
            raise RuntimeError("npx was not found on PATH. Node.js is required for Airtable MCP.")
        command, args = npx_cmd, ["-y", "airtable-mcp-server"]

    server_params = StdioServerParameters(
        command=command,
        args=args,
        env={**os.environ, "AIRTABLE_API_KEY": api_key},
    )

    async with stdio_client(server_params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()

            arguments: dict = {
                "baseId": base_id,
                "tableId": table_id,
                "maxRecords": 100,
            }
            if filter_formula:
                arguments["filterByFormula"] = filter_formula

            result = await session.call_tool("list_records", arguments=arguments)
            if result.is_error:
                error_text = " ".join(
                    getattr(block, "text", str(block)) for block in result.content
                )
                raise RuntimeError(f"Airtable MCP list_records failed: {error_text}")

            text_blocks = [
                getattr(block, "text", "")
                for block in result.content
                if getattr(block, "text", None)
            ]
            raw_text = "\n".join(text_blocks).strip()
            payload = json.loads(raw_text) if raw_text else []

    records = payload.get("records", payload) if isinstance(payload, dict) else payload
    return [_normalize_record(rec) for rec in records]


def search_leads_in_airtable(
    city: str | None = None,
    service: str | None = None,
    min_rating: float | None = None,
    status: str | None = None,
    count: int = 5,
    base_id: str | None = None,
    table_id: str | None = None,
) -> list[dict]:
    """Search Airtable leads by filters, sort by rating descending, and return up to `count`."""
    if count < 1:
        raise ValueError("count must be at least 1")

    api_key, resolved_base_id, resolved_table_id = _get_airtable_config(base_id, table_id)
    formula = _build_filter_formula(
        city=city,
        service=service,
        min_rating=min_rating,
        status=status,
    )
    leads = asyncio.run(
        _search_leads_async(
            api_key=api_key,
            base_id=resolved_base_id,
            table_id=resolved_table_id,
            filter_formula=formula,
        )
    )

    leads.sort(key=lambda lead: lead["rating"] if lead["rating"] is not None else -1.0, reverse=True)
    return leads[:count]


def save_results_to_csv(leads: list[dict], output_path: str) -> Path:
    """Save search results to a CSV file."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=LEAD_FIELDS)
        writer.writeheader()
        for lead in leads:
            writer.writerow({field: lead.get(field, "") for field in LEAD_FIELDS})
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description="Search leads in Airtable via MCP.")
    parser.add_argument("--city", help="Filter by city (matched in address)")
    parser.add_argument("--service", help="Filter by service")
    parser.add_argument("--min-rating", type=float, help="Minimum rating (e.g. 4.0)")
    parser.add_argument("--status", help="Filter by status (e.g. lead)")
    parser.add_argument("--count", type=int, default=5, help="Max number of results (default: 5)")
    parser.add_argument("--output", help="Optional CSV output path (e.g. .tmp/search.csv)")
    parser.add_argument("--base-id", help="Optional override for AIRTABLE_BASE_ID")
    parser.add_argument("--table-id", help="Optional override for AIRTABLE_TABLE_ID")
    args = parser.parse_args()

    leads = search_leads_in_airtable(
        city=args.city,
        service=args.service,
        min_rating=args.min_rating,
        status=args.status,
        count=args.count,
        base_id=args.base_id,
        table_id=args.table_id,
    )
    if args.output:
        saved_path = save_results_to_csv(leads, args.output)
        print(f"Saved {len(leads)} search results to {saved_path}")
    print(json.dumps(leads, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
