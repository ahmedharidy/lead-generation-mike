# Project Specifications: Telegram Lead Generation & Airtable Chatbot

> **Status:** Approved — building in small steps per `instructions.md`.

## 1. User Input
- Users send natural-language text messages to a **Telegram** bot (e.g., `"Find 5 plumbers in Miami"` or `"Show top 3 electricians in Austin with rating above 4.5"`).
- **Gemini** interprets the message, decides which workflow(s) to execute, and extracts the required parameters.

## 2. Workflows (Exactly 3)

### 2.1 `scrape_google_maps`
- **Instructions:** `instructions/scrape_google_maps.md`
- **Script:** `execution/scrape_google_maps.py`
- **Input:** `service`, `city`, `count`
- **Output:** Exactly `count` leads.
- **Lead Schema:**
  - `name` (string)
  - `service` (string)
  - `address` (string)
  - `website` (string, if available)
  - `rating` (number, if available)
  - `date_created` (date scraped)
  - `status` (string, default: `"lead"`)

### 2.2 `airtable_save_leads`
- **Instructions:** `instructions/airtable_save_leads.md`
- **Script:** `execution/airtable_save_leads.py`
- **Input:** Leads produced by `scrape_google_maps`
- **Behavior:** Uploads the leads to **Airtable using MCP**.
- **Schema Requirement:** Airtable columns must match the lead fields exactly (`name`, `service`, `address`, `website`, `rating`, `date_created`, `status`).

### 2.3 `airtable_search_leads`
- **Instructions:** `instructions/airtable_search_leads.md`
- **Script:** `execution/airtable_search_leads.py`
- **Input Filters:** `city`, `service`, `minimum rating`, `status`, `count`
- **Behavior:**
  - Queries Airtable for matching leads.
  - Sorts results by `rating` (highest first).
  - Returns exactly `count` results (or fewer if not enough matching records exist).

## 3. Tools & Integrations
- **Language:** Python only (all scripts in `execution/`)
- **Messaging:** Telegram Bot API (webhook/updates + sending replies)
- **LLM / Intent Routing:** Google Gemini API
- **Lead Scraping:** Google Maps data source/scraper (configured via Python script)
- **Database / CRM:** Airtable via MCP
- **Cloud Hosting & Secrets:** Modal & Modal Secrets (no hardcoded API keys)

## 4. Expected Outputs
- Structured lead records saved to Airtable (or `.tmp/*.csv` during local testing).
- A Telegram message sent back to the user confirming completion and previewing the top results.

## 5. Data Storage
- **Test Data:** `.tmp/` directory as CSV files.
- **Live Data:** Airtable table with columns matching the exact lead fields (`name`, `service`, `address`, `website`, `rating`, `date_created`, `status`).
- **Secrets:** Stored in `.env` for local development and in **Modal Secrets** for cloud deployment.

## 6. Deployment
- Deployed to the cloud on **Modal**.
- Deployment follows Rule 5 in `instructions.md`:
  1. Test locally
  2. Verify all secrets are in `.env` and Modal Secrets
  3. Show deployment command and wait for approval
  4. Deploy and test end-to-end

## 7. Definition of "Done"
When the user sends `"Find 5 plumbers in Miami"` in Telegram, the system:
1. Scrapes 5 plumber leads in Miami.
2. Saves all 5 leads to Airtable.
3. Replies in Telegram confirming completion and previewing the top results.
