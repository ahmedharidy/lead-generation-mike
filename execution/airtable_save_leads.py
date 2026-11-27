"""Save scraped leads to Airtable via the Airtable MCP server."""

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


def _build_airtable_fields(lead: dict) -> dict:
    """Format a lead dict into Airtable fields matching exact column names."""
    fields: dict = {
        "name": str(lead.get("name", "")).strip(),
        "service": str(lead.get("service", "")).strip(),
        "address": str(lead.get("address", "")).strip(),
        "date_created": str(lead.get("date_created", "")).strip(),
        "status": str(lead.get("status") or "lead").strip(),
    }

    website = str(lead.get("website") or "").strip()
    if website:
        fields["website"] = website

    email = str(lead.get("email") or "").strip()
    if email:
        fields["email"] = email

    raw_rating = lead.get("rating")
    if raw_rating not in (None, ""):
        fields["rating"] = float(raw_rating)

    return fields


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


async def _save_leads_async(
    leads: list[dict],
    api_key: str,
    base_id: str,
    table_id: str,
) -> list[dict]:
    """Connect to airtable-mcp-server over stdio and create records."""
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

    created_records: list[dict] = []
    async with stdio_client(server_params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()

            for lead in leads:
                fields = _build_airtable_fields(lead)
                result = await session.call_tool(
                    "create_record",
                    arguments={
                        "baseId": base_id,
                        "tableId": table_id,
                        "fields": fields,
                    },
                )
                if result.is_error:
                    error_text = " ".join(
                        getattr(block, "text", str(block)) for block in result.content
                    )
                    raise RuntimeError(f"Airtable MCP create_record failed: {error_text}")

                text_blocks = [
                    getattr(block, "text", "")
                    for block in result.content
                    if getattr(block, "text", None)
                ]
                raw_text = "\n".join(text_blocks).strip()
                try:
                    created_records.append(json.loads(raw_text))
                except json.JSONDecodeError:
                    created_records.append({"raw": raw_text, "fields": fields})

    return created_records


def save_leads_to_airtable(
    leads: list[dict],
    base_id: str | None = None,
    table_id: str | None = None,
) -> list[dict]:
    """Upload a list of lead dicts to Airtable via MCP."""
    if not leads:
        return []

    api_key, resolved_base_id, resolved_table_id = _get_airtable_config(base_id, table_id)
    return asyncio.run(
        _save_leads_async(
            leads=leads,
            api_key=api_key,
            base_id=resolved_base_id,
            table_id=resolved_table_id,
        )
    )


def load_leads_from_csv(csv_path: str) -> list[dict]:
    """Read leads from a CSV file into a list of dicts."""
    path = Path(csv_path)
    if not path.exists():
        raise FileNotFoundError(f"CSV file not found: {csv_path}")

    with path.open("r", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


async def _describe_table_async(api_key: str, base_id: str, table_id: str) -> str:
    """Inspect Airtable table schema via MCP describe_table."""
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
            result = await session.call_tool(
                "describe_table",
                arguments={"baseId": base_id, "tableId": table_id},
            )
            return "\n".join(
                getattr(block, "text", str(block)) for block in result.content
            )


def describe_airtable_table(
    base_id: str | None = None,
    table_id: str | None = None,
) -> str:
    """Return the Airtable table schema from MCP."""
    api_key, resolved_base_id, resolved_table_id = _get_airtable_config(base_id, table_id)
    return asyncio.run(_describe_table_async(api_key, resolved_base_id, resolved_table_id))


def main() -> None:
    parser = argparse.ArgumentParser(description="Save leads to Airtable via MCP.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--input", help="Path to CSV file of leads (e.g. .tmp/leads.csv)")
    group.add_argument("--json", help="JSON array string of leads")
    group.add_argument("--describe", action="store_true", help="Print Airtable table schema")
    parser.add_argument("--base-id", help="Optional override for AIRTABLE_BASE_ID")
    parser.add_argument("--table-id", help="Optional override for AIRTABLE_TABLE_ID")
    args = parser.parse_args()

    if args.describe:
        print(describe_airtable_table(base_id=args.base_id, table_id=args.table_id))
        return

    leads = load_leads_from_csv(args.input) if args.input else json.loads(args.json)
    created = save_leads_to_airtable(
        leads=leads,
        base_id=args.base_id,
        table_id=args.table_id,
    )
    print(f"Uploaded {len(created)} leads to Airtable.")
    print(json.dumps(created, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
