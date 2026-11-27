"""Telegram chatbot powered by Gemini that routes messages to lead workflows."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import requests
from dotenv import load_dotenv
from google import genai
from google.genai import types

# Ensure project root is importable when running as `python execution/telegram_bot.py`.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from execution.airtable_save_leads import save_leads_to_airtable
from execution.airtable_search_leads import search_leads_in_airtable
from execution.scrape_google_maps import scrape_google_maps

GEMINI_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.7-flash",
    "gemini-3.8-flash",
)

START_MESSAGE = (
    "Hello! Magic Mike with you — search for any business leads you want "
    "and I will help you find them.\n\n"
    "Example: 'find 2 restaurants in cairo'"
)

ROUTING_SYSTEM_PROMPT = """
You are Lead Generation Mike ("Magic Mike"), a helpful, professional AI lead-generation assistant connected to Telegram.
Analyze the user's message and route it to one of the following intents:

1. "scrape_and_save": The user wants to find/scrape new business leads on Google Maps and save them to Airtable.
   Extract:
   - service (string, e.g. "plumber", "cafe", "dentist")
   - city (string, e.g. "Miami", "Cairo")
   - count (integer, default 5 if not specified)

2. "search_leads": The user wants to search, filter, or retrieve existing leads already stored in Airtable.
   Extract:
   - city (string or null)
   - service (string or null; normalize typos and plurals to singular lowercase, e.g. "caffee" -> "cafe", "plumbers" -> "plumber")
   - min_rating (number or null)
   - status (string or null, e.g. "lead")
   - count (integer, default 5 if not specified)

3. "chat": Greetings, general questions, or requests that don't match the two workflows above, OR when required info (like city or service for scraping) is missing.
   Provide a natural, professional reply in `reply_text` explaining how you can help or asking for the missing details.

Return ONLY valid JSON with this exact structure:
{
  "intent": "scrape_and_save" | "search_leads" | "chat",
  "params": {
    "service": string | null,
    "city": string | null,
    "count": integer,
    "min_rating": number | null,
    "status": string | null
  },
  "reply_text": string
}
""".strip()


def _get_gemini_client() -> genai.Client:
    load_dotenv()
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError(
            "Missing GEMINI_API_KEY. Add it to .env (locally) or Modal Secrets (in production)."
        )
    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=25_000),
    )


def _get_telegram_token() -> str:
    load_dotenv()
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError(
            "Missing TELEGRAM_BOT_TOKEN. Add it to .env (locally) or Modal Secrets (in production)."
        )
    return token


def _generate_content_resilient(
    client: genai.Client,
    contents: str,
    config: types.GenerateContentConfig,
) -> str:
    """Call Gemini with fallback across models on 503/429/404 errors."""
    last_error: Exception | None = None
    for model_name in GEMINI_MODELS:
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=contents,
                config=config,
            )
            return (response.text or "").strip()
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            msg = str(exc).upper()
            if any(
                code in msg
                for code in (
                    "503",
                    "504",
                    "500",
                    "429",
                    "404",
                    "UNAVAILABLE",
                    "DEADLINE_EXCEEDED",
                    "TIMEOUT",
                    "INTERNAL",
                    "NOT_FOUND",
                )
            ):
                print(f"[bot] Model {model_name} failed ({exc}); trying next...", flush=True)
                continue
            raise
    raise RuntimeError(f"All Gemini models failed: {last_error}")


def route_message_with_gemini(user_message: str) -> dict:
    """Use Gemini to classify intent and extract workflow parameters."""
    client = _get_gemini_client()
    raw_text = _generate_content_resilient(
        client=client,
        contents=user_message,
        config=types.GenerateContentConfig(
            system_instruction=ROUTING_SYSTEM_PROMPT,
            response_mime_type="application/json",
            temperature=0.1,
        ),
    )
    return json.loads(raw_text)


def _format_leads_fallback(action: str, leads: list[dict]) -> str:
    """Format leads cleanly if Gemini formatting is temporarily unavailable."""
    if not leads:
        return "No matching leads were found in Airtable."

    header = (
        f"Done! Saved {len(leads)} leads to Airtable. Here are the top results:"
        if action == "scrape_and_save"
        else f"Here are the top {len(leads)} matching leads from Airtable:"
    )
    lines = [header, ""]
    for idx, lead in enumerate(leads, start=1):
        rating = lead.get("rating")
        rating_str = f" ({rating}★)" if rating is not None else ""
        lines.append(f"{idx}. {lead.get('name', 'Unknown')}{rating_str}")
        if lead.get("address"):
            lines.append(f"   Address: {lead['address']}")
        if lead.get("website"):
            lines.append(f"   Website: {lead['website']}")
    return "\n".join(lines)


def _format_results_with_gemini(
    user_message: str,
    summary_context: str,
    action: str,
    leads: list[dict],
) -> str:
    """Ask Gemini to craft a natural, professional Telegram reply, with a clean fallback."""
    client = _get_gemini_client()
    prompt = (
        f"User message: {user_message}\n\n"
        f"Workflow result data:\n{summary_context}\n\n"
        "Write a concise, natural, professional Telegram reply confirming what was done "
        "and previewing the top results clearly (name, rating, address, website if available). "
        "Use plain text with clean line breaks (avoid complex markdown that breaks in Telegram)."
    )
    try:
        return _generate_content_resilient(
            client=client,
            contents=prompt,
            config=types.GenerateContentConfig(temperature=0.4),
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[bot] Falling back to deterministic formatter: {exc}", flush=True)
        return _format_leads_fallback(action=action, leads=leads)


def handle_user_message(user_message: str) -> str:
    """Route a user message with Gemini, run the matching workflow, and return the reply."""
    if user_message.strip().lower() == "/start":
        return START_MESSAGE

    print(f"[bot] Routing message: {user_message!r}", flush=True)
    routing = route_message_with_gemini(user_message)
    intent = routing.get("intent", "chat")
    params = routing.get("params") or {}
    print(f"[bot] Routed intent={intent} params={params}", flush=True)

    if intent == "scrape_and_save":
        service = (params.get("service") or "").strip()
        city = (params.get("city") or "").strip()
        count = int(params.get("count") or 5)
        if not service or not city:
            return routing.get(
                "reply_text",
                "Could you please share both the service type and the city you'd like me to search?",
            )

        print(f"[bot] Scraping Google Maps: service={service!r}, city={city!r}, count={count}", flush=True)
        leads = scrape_google_maps(service=service, city=city, count=count)
        print(f"[bot] Scraped {len(leads)} leads; saving to Airtable...", flush=True)
        saved = save_leads_to_airtable(leads)
        print(f"[bot] Saved {len(saved)} leads to Airtable.", flush=True)
        top_preview = sorted(
            leads,
            key=lambda item: item["rating"] if item.get("rating") is not None else -1.0,
            reverse=True,
        )
        context = json.dumps(
            {
                "action": "scrape_and_save",
                "scraped_count": len(leads),
                "saved_to_airtable_count": len(saved),
                "top_results": top_preview[:5],
            },
            indent=2,
            ensure_ascii=False,
        )
        return _format_results_with_gemini(
            user_message=user_message,
            summary_context=context,
            action="scrape_and_save",
            leads=top_preview[:5],
        )

    if intent == "search_leads":
        count = int(params.get("count") or 5)
        results = search_leads_in_airtable(
            city=params.get("city"),
            service=params.get("service"),
            min_rating=params.get("min_rating"),
            status=params.get("status"),
            count=count,
        )
        context = json.dumps(
            {
                "action": "search_leads",
                "matched_count": len(results),
                "results": results,
            },
            indent=2,
            ensure_ascii=False,
        )
        return _format_results_with_gemini(
            user_message=user_message,
            summary_context=context,
            action="search_leads",
            leads=results,
        )

    return routing.get(
        "reply_text",
        "Hello! I can help you find new business leads on Google Maps and save them to Airtable, "
        "or search your existing Airtable leads. Just tell me what you need!",
    )


def send_telegram_message(chat_id: int | str, text: str, token: str | None = None) -> None:
    """Send a text message to a Telegram chat."""
    bot_token = token or _get_telegram_token()
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    for start in range(0, len(text), 4000):
        chunk = text[start : start + 4000]
        resp = requests.post(url, json={"chat_id": chat_id, "text": chunk}, timeout=15)
        resp.raise_for_status()


def run_polling() -> None:
    """Run local long-polling loop for the Telegram bot."""
    token = _get_telegram_token()
    _get_gemini_client()
    base_url = f"https://api.telegram.org/bot{token}"
    offset = 0
    print("Telegram bot is listening (Ctrl+C to stop)...")

    while True:
        try:
            resp = requests.get(
                f"{base_url}/getUpdates",
                params={"offset": offset, "timeout": 30},
                timeout=35,
            )
            resp.raise_for_status()
            updates = resp.json().get("result", [])

            for update in updates:
                offset = update["update_id"] + 1
                message = update.get("message") or {}
                chat_id = (message.get("chat") or {}).get("id")
                text = (message.get("text") or "").strip()
                if not chat_id or not text:
                    continue

                print(f"[Telegram {chat_id}] {text}")
                try:
                    reply = handle_user_message(text)
                except Exception as exc:  # noqa: BLE001
                    reply = f"Sorry, something went wrong while processing your request: {exc}"
                send_telegram_message(chat_id, reply, token=token)

        except KeyboardInterrupt:
            print("Stopping Telegram bot.")
            break
        except Exception as exc:  # noqa: BLE001
            print(f"Polling error: {exc}")
            time.sleep(3)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run or test the Gemini Telegram chatbot.")
    parser.add_argument(
        "--test-message",
        help="Process a single message locally and print the reply without Telegram polling.",
    )
    parser.add_argument(
        "--list-models",
        action="store_true",
        help="List available Gemini models for your API key.",
    )
    args = parser.parse_args()

    if args.list_models:
        client = _get_gemini_client()
        for model in client.models.list():
            print(model.name)
    elif args.test_message:
        print(handle_user_message(args.test_message))
    else:
        run_polling()


if __name__ == "__main__":
    main()
