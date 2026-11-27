"""Modal cloud deployment for the Gemini + Telegram Lead Gen Chatbot."""

from __future__ import annotations

import sys

import modal

APP_NAME = "telegram-lead-gen-bot"
SECRET_NAME = "lead-gen-secrets"

app = modal.App(APP_NAME)

image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install("nodejs", "npm")
    .run_commands("npm install -g airtable-mcp-server")
    .pip_install(
        "playwright>=1.50.0",
        "mcp>=2.0.0",
        "python-dotenv>=1.0.0",
        "google-genai>=1.0.0",
        "requests>=2.31.0",
        "beautifulsoup4>=4.12.0",
        "fastapi[standard]>=0.115.0",
    )
    .run_commands("playwright install chromium --with-deps")
    .add_local_dir("execution", remote_path="/root/execution")
)

secrets = [modal.Secret.from_name(SECRET_NAME)]


@app.function(image=image, secrets=secrets, timeout=300)
def process_telegram_update(chat_id: int, text: str) -> None:
    """Process a Telegram message in the background and send the reply."""
    if "/root" not in sys.path:
        sys.path.insert(0, "/root")

    from execution.telegram_bot import handle_user_message, send_telegram_message

    try:
        print(f"[modal] Processing chat_id={chat_id} text={text!r}", flush=True)
        reply = handle_user_message(text)
        print(f"[modal] Sending reply to chat_id={chat_id} ({len(reply)} chars)", flush=True)
    except Exception as exc:  # noqa: BLE001
        print(f"[modal] Error processing chat_id={chat_id}: {exc}", flush=True)
        reply = f"Sorry, something went wrong while processing your request: {exc}"

    send_telegram_message(chat_id=chat_id, text=reply)
    print(f"[modal] Reply sent to chat_id={chat_id}", flush=True)


@app.function(image=image, secrets=secrets, timeout=60)
@modal.fastapi_endpoint(method="POST")
def telegram_webhook(update: dict) -> dict:
    """Receive Telegram webhook updates and dispatch processing asynchronously."""
    message = update.get("message") or update.get("edited_message") or {}
    chat_id = (message.get("chat") or {}).get("id")
    text = (message.get("text") or "").strip()

    if chat_id and text:
        process_telegram_update.spawn(chat_id=chat_id, text=text)

    return {"ok": True}


@app.function(image=image, secrets=secrets, timeout=180)
@modal.fastapi_endpoint(method="POST")
def query_leads(payload: dict) -> dict:
    """Synchronous test endpoint to verify Gemini routing + Airtable MCP in Modal."""
    if "/root" not in sys.path:
        sys.path.insert(0, "/root")

    from execution.telegram_bot import handle_user_message

    message = (payload.get("message") or "").strip()
    if not message:
        return {"ok": False, "error": "Missing 'message' in request body."}

    reply = handle_user_message(message)
    return {"ok": True, "reply": reply}
