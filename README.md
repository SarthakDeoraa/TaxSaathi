# TaxSaathi

WhatsApp-first **ITR-4 (Sugam)** filing assistant for Indian gig workers (Swiggy, Zomato, Uber, Ola, Blinkit, Urban Company partners) to recover TDS deducted from their platform payouts under **Section 44AD presumptive taxation** for **AY 2026–27 (FY 2025–26)**.

## Why This Exists

Delivery partners and cab drivers are treated as independent contractors, not salaried employees. Platforms deduct **1% TDS under Section 194C** (or **20% under Section 206AA** when PAN is missing/unlinked), yet most gig workers fall well below the ₹12 lakh tax-free threshold under the AY 2026–27 New Tax Regime—meaning **100% of their deducted TDS is refundable** if they file ITR-4.

Because direct programmatic submission to the Income Tax Department requires a licensed Type-2 e-Return Intermediary (ERI), TaxSaathi operates in **zero-OTP JSON export mode** by default:
- Never asks for Aadhaar OTPs or `incometax.gov.in` passwords.
- Collects earnings/TDS via WhatsApp chat, voice notes, payout screenshots, or encrypted Form 26AS / AIS PDFs.
- Computes tax deterministically in pure Python (zero LLM math) and outputs an **ITR-4 `.json` file validated against CBDT's official `ITR-4_2026_Main_V1.1.json` schema (0 errors)** along with a **5-step mobile upload guide PDF** so the user uploads and e-verifies directly on `incometax.gov.in`.

---

## Architecture

TaxSaathi separates conversational NLU from statutory tax computation using a **LangGraph (`StateGraph` + `SqliteSaver`)** tool-calling architecture:

```mermaid
flowchart TD
    WA["WhatsApp Cloud API (/webhook)"] --> PREP["entry_preprocess\nAudio STT • Encrypted PDF Unlock • DELETE MY DATA"]
    SIM["Browser Simulator (/simulator)"] --> PREP

    PREP -- "DELETE_DATA" --> DEL["delete_data_node\nPurges SqliteSaver thread, DB rows & export files"]
    PREP -- "Active Session" --> BRAIN["gemini_brain_node\nGemini + 16-turn persisted conversation history"]

    BRAIN -- "tool calls" --> TOOLS["deterministic_tools_node (Pure Python)\n• update_filing_profile (PAN / IFSC / PIN / DOB / TAN validation)\n• compute_tax_and_guardrails (AY 2026-27 Sec 44AD & 87A)\n• reconcile_payouts_vs_ais (30-day lag vs CA escalation)\n• search_tax_knowledge_base (sqlite-vec + FTS5 RAG)\n• generate_itr4_json_and_handoff (Official CBDT V1.1 JSON + PDF)\n• escalate_to_ca_dashboard & activate_post_filing_reminders"]
    TOOLS --> BRAIN

    BRAIN -- "reply" --> PRIV["privacy_and_sync_node\nLock-screen Line-1 PII guard • WhatsApp formatting • /dashboard sync"]
```

### Stack

| Component | Choice | Notes |
| :--- | :--- | :--- |
| API & Web UI | FastAPI + Uvicorn + Jinja2 | Webhook server, signed export endpoints, `/simulator`, `/dashboard` |
| Orchestration | LangGraph + `SqliteSaver` | Thread-persisted state by phone number (WAL SQLite) |
| LLM & Multimodal | Google Gemini (`google-genai`) | Chat, tool calling, PDF/screenshot extraction, voice-note STT, embeddings |
| Knowledge Base (RAG) | `sqlite-vec` + SQLite FTS5 | Hybrid semantic + BM25 search over curated AY 2026–27 tax guides |
| Tax Engine & Schema | Pure Python + Pydantic v2 + `jsonschema` | Validates directly against official CBDT `schemas/ITR-4_2026_Main_V1.1.json` |
| App Database | SQLite (WAL mode) | PostgreSQL 16 ready via `psycopg` (`--profile postgres`) |
| PDF Generation | ReportLab + `pypdf` | 5-step portal handoff PDF, mock ITR-V PDF, encrypted PDF unlocking |

---

## Quickstart (Docker — No Local Python Setup Needed)

```bash
git clone <your-repo-url>
cd NewTaxSaathi
cp .env.example .env
# Add your GEMINI_API_KEY in .env (optional if you only want to test offline in /simulator)

docker compose up --build
```

Once running:
- **Browser WhatsApp Simulator:** `http://localhost:8000/simulator`
- **CA / Admin Review Dashboard:** `http://localhost:8000/dashboard`
- **Health Check:** `http://localhost:8000/health`
- **LangGraph Mermaid Export:** `http://localhost:8000/api/v1/graph/mermaid`

On container startup, the entrypoint automatically initializes SQLite, creates the LangGraph checkpoint DB, and indexes `knowledge_base/ay_2026_27/*.md` into `sqlite-vec` inside the `taxsaathi_data` Docker volume.

### Running With a Live Cloudflare Tunnel (For Meta WhatsApp Webhooks)

```bash
docker compose --profile tunnel up --build
```
Grab the generated tunnel URL:
```bash
docker logs taxsaathi-tunnel 2>&1 | grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' | head -n 1
```
Leave `PUBLIC_BASE_URL` blank in `.env`—TaxSaathi automatically detects the live HTTPS host from reverse-proxy headers so download links always point to your active tunnel.

### Other Compose Profiles
- **Instant Dev Hot-Reload (no rebuilds on code edits):**
  ```bash
  docker compose -f docker-compose.yml -f docker-compose.dev.yml --profile tunnel up -d taxsaathi
  ```
- **With Dedicated PostgreSQL 16:**
  Set `DATABASE_URL=postgresql+psycopg://taxsaathi:taxsaathi@postgres:5432/taxsaathi` in `.env` and run:
  ```bash
  docker compose --profile postgres up --build
  ```

---

## Connecting Meta WhatsApp Cloud API

1. Create a Business App on [Meta for Developers](https://developers.facebook.com/apps/) and add the **WhatsApp** product.
2. Copy into `.env`:
   - `WHATSAPP_PHONE_NUMBER_ID` and `WHATSAPP_TOKEN` from **WhatsApp → API Setup**.
   - `WHATSAPP_APP_SECRET` from **App Settings → Basic**.
   - `WHATSAPP_VERIFY_TOKEN` (any random string you pick).
3. Under **WhatsApp → API Setup → To → Manage phone number list**, add and OTP-verify your test phone number(s).
4. Under **WhatsApp → Configuration → Webhook → Edit**, set:
   - **Callback URL:** `https://<your-tunnel-or-domain>/webhook`
   - **Verify token:** same `WHATSAPP_VERIFY_TOKEN` as `.env`
5. Click **Webhook fields → Manage** and subscribe to **`messages`**.

---

## Testing With Sample Form 26AS PDFs

You can generate synthetic Form 26AS PDFs—including a **20% Section 206AA** case and a **password-protected PDF** (`password: 14051996`)—and upload them directly in `/simulator` or WhatsApp:

```bash
uv run python scripts/generate_sample_26as.py
```

Files are written to `data/samples/`:
- `sample_26as_194c_4lakh.pdf`
- `sample_26as_206aa_20pct.pdf`
- `sample_26as_encrypted_pw_14051996.pdf`

---

## Environment Variables

| Variable | Required | Description |
| :--- | :--- | :--- |
| `GEMINI_API_KEY` | Recommended | Google AI Studio key for Gemini chat, Vision/PDF extraction, audio transcription, and embeddings |
| `GEMINI_MODEL` | No | Default `gemini-2.5-flash` (also tested with `gemini-3.5-flash-lite`) |
| `GEMINI_EMBEDDING_MODEL` | No | Default `gemini-embedding-001` |
| `WHATSAPP_TOKEN` | Live WhatsApp | Meta Cloud API access token |
| `WHATSAPP_PHONE_NUMBER_ID` | Live WhatsApp | Meta WhatsApp Business phone number ID |
| `WHATSAPP_APP_SECRET` | Live WhatsApp | Used to verify `X-Hub-Signature-256` HMAC on `POST /webhook` |
| `WHATSAPP_VERIFY_TOKEN` | Live WhatsApp | Token for `GET /webhook` handshake |
| `ERI_MODE` | No | `json_export` (default, zero-OTP) or `mock` (6 simulated Type-2 ERI endpoints + mock ITR-V PDF) |
| `PUBLIC_BASE_URL` | No | Leave blank to auto-detect from proxy headers, or pin your production HTTPS domain |
| `EXPORT_SIGNING_SECRET` | Recommended | Random hex secret used to sign 24-hour `.json`/`.pdf` download links |
| `DASHBOARD_PASSWORD` | Recommended publicly | Enables HTTP Basic Auth on `/dashboard` (`DASHBOARD_USERNAME` defaults to `admin`) |

---

## Project Layout

```text
├── knowledge_base/ay_2026_27/   # Curated AY 2026-27 gig-worker tax guides (RAG corpus)
├── schemas/                     # Official CBDT ITR-4_2026_Main_V1.1.json schema
├── scripts/                     # VectorDB indexer & synthetic Form 26AS generator
├── src/taxsaathi/
│   ├── ai/                      # Gemini client, audio transcriber, encrypted PDF/Vision extractor
│   ├── core/                    # Pure deterministic Section 44AD engine, guardrails & ITR-4 builder
│   ├── db/                      # SQLAlchemy models & WAL SQLite / Postgres engine
│   ├── eri/                     # JSONExportAdapter, ReportLab PDFs & MockERIAdapter
│   ├── fsm/                     # Orchestrator facade & state definitions
│   ├── graph/                   # LangGraph StateGraph, SqliteSaver, prompts & 7 deterministic tools
│   ├── rag/                     # sqlite-vec + FTS5 hybrid indexer & confidence-gated retriever
│   ├── transport/               # Meta WhatsApp Cloud API client, webhook router & privacy guard
│   └── web/                     # Local WhatsApp Simulator, CA Dashboard & signed export routes
└── tests/                       # Unit & integration tests (offline-safe, validates against CBDT schema)
```

---

## Local Development & Tests

```bash
uv sync
uv run ruff check src tests scripts
uv run pytest -v
```

---

## Disclaimer

TaxSaathi is a prototype built for **AY 2026–27 (FY 2025–26)** Indian gig-worker ITR-4 preparation. Always review all figures against your official Form 26AS / AIS on `incometax.gov.in` before submitting and e-verifying your return.
