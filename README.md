# Finosauras Concall Intelligence

**AI-powered real-time pipeline for Indian earnings conference call transcripts**

---

## What This Is

Listed Indian companies file their quarterly earnings call transcripts as PDFs on the NSE and BSE disclosure portals. This pipeline:

1. **Watches** NSE and BSE continuously for new concall transcript filings
2. **Downloads & extracts** the PDF text (with OCR fallback for scanned documents)
3. **Summarises** each transcript using an LLM — with a map-reduce strategy for long documents
4. **Serves** the summaries over a REST API, a live WebSocket feed, and a Streamlit UI

---

## Quick Start (One Command)

```bash
# 1. Clone and enter the repo
cd finosauras-concall

# 2. Copy and fill in your API key
cp .env.example .env
# Edit .env — add your GEMINI_API_KEY (or OPENAI_API_KEY)

# 3. Install dependencies (inside the existing venv or a new one)
pip install -r requirements.txt

# 4. Launch everything
python run.py
```

This starts:
- **FastAPI backend** → `http://localhost:8000` (REST + WebSocket)
- **Streamlit UI** → `http://localhost:8501`
- **Background watcher** (runs inside FastAPI, polls every 2 minutes by default)

---

## Project Structure

```
finosauras-concall/
├── app/
│   ├── config.py        # All config: API keys, paths, target companies, headers
│   ├── ingestor.py      # Stage 1 — Watch & Ingest (NSE + BSE scraper + PDF downloader)
│   ├── extractor.py     # Stage 2 — PDF text extraction + OCR fallback + chunking
│   ├── summariser.py    # Stage 3 — LLM summarisation (map-reduce) + JSON/MD output
│   ├── main.py          # Stage 4 — FastAPI app: REST endpoints + WebSocket feed
│   └── ui.py            # Streamlit frontend
├── data/
│   ├── transcripts/     # Downloaded PDFs (cached by content hash)
│   ├── summaries/       # JSON + Markdown summaries per filing
│   └── cache/           # seen_filings.json — deduplication ledger
├── sample_outputs/
│   ├── infy/            # Infosys Q2 FY26 — raw transcript, JSON, Markdown
│   ├── hdfcbank/        # HDFC Bank Q2 FY26 — raw transcript, JSON, Markdown
│   └── sunpharma/       # Sun Pharma Q2 FY26 — raw transcript, JSON, Markdown
├── run.py               # Launcher: starts FastAPI + Streamlit together
├── requirements.txt
└── .env.example
```

---

## API Reference

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/` | GET | Health check |
| `/health` | GET | Health check with timestamp |
| `/summaries` | GET | List all processed filings |
| `/summaries/{id}` | GET | Full JSON summary for a filing |
| `/summaries/{id}/markdown` | GET | Markdown summary for a filing |
| `/process` | POST | Manually trigger processing for a PDF URL |
| `/ws` | WebSocket | Real-time summary stream |

### WebSocket Events

Connect to `ws://localhost:8000/ws`. On connect, you receive all existing summaries as `existing_summary` events. As new transcripts are processed, you receive `new_summary` events:

```json
{
  "event": "new_summary",
  "filing_id": "abc123def456",
  "timestamp": "2025-10-16T18:30:00",
  "summary": { ... }
}
```

Send `"ping"` to receive a `{"event": "pong"}` keepalive.

---

## Output Schema

```json
{
  "company": "Infosys Ltd",
  "scrip_code": "500209",
  "nse_symbol": "INFY",
  "quarter": "Q2 FY26",
  "call_date": "2025-10-16",
  "source": "BSE",
  "source_url": "https://...",
  "tldr": ["3-5 key highlights"],
  "management_commentary": ["..."],
  "guidance": ["..."],
  "segment_performance": [{"segment": "...", "notes": "..."}],
  "key_metrics": [{"metric": "...", "value": "...", "context": "..."}],
  "notable_qa": [{"question": "...", "answer": "...", "asked_by": "..."}],
  "risks": ["..."],
  "management_tone": "cautiously optimistic",
  "sentiment_score": 0.6
}
```

**Why I extended the schema:** Added `management_tone` (a one-phrase tone descriptor) and `sentiment_score` (float, −1 to +1) because an analyst's first question after reading a TL;DR is often *"how did management sound?"* — this makes that answer machine-readable and queryable. These are derived strictly from transcript content; no external data.

---

## Design Decisions & Trade-offs

### Stage 1 — Ingest

**NSE session handling:** NSE's API requires a live browser session (cookies set by the homepage). The `NSEIngestor` hits `/` first to establish cookies, then queries the announcements API. This mimics real browser behavior and avoids 403s.

**BSE API:** BSE exposes a cleaner REST endpoint (`/BseIndiaAPI/api/AnnSubCategoryGetData/w`) that accepts scrip code and date range directly — more reliable than NSE.

**Deduplication:** The same transcript may appear on both exchanges. We deduplicate by hashing `source::pdf_url`. A `seen_filings.json` ledger persists across restarts.

**Rate limiting:** A configurable `REQUEST_DELAY_SECONDS` (default 2s) is enforced between requests to the same exchange. We also back off exponentially on failures.

**Keyword filtering:** Rather than relying on exchange-side category codes (which are inconsistent), we filter by `CONCALL_KEYWORDS` on announcement text. This catches more true positives at the cost of a few false positives, which are dropped when the PDF doesn't yield readable text.

### Stage 2 — Extract

**PyMuPDF:** Faster and more reliable than `pdfplumber` or `pdfminer` for Indian disclosure PDFs, which are often image-heavy or weirdly formatted. It also exposes Tesseract OCR through its API for image-only pages.

**OCR fallback:** If a page yields < 50 characters of selectable text, we attempt OCR. This handles scanned transcripts (older filings especially).

**Boilerplate removal:** Company names, page numbers, and "Confidential" footers that repeat on every page are stripped by pattern matching before chunking. Otherwise they pollute every LLM chunk.

### Stage 3 — Summarise

**Map-reduce strategy:** A typical concall transcript is 15-40 pages (~15,000-50,000 chars). No single LLM context window handles this cleanly. We chunk at ~12,000 chars with 500-char paragraph-aware overlap, summarise each chunk independently (MAP), then merge with a reduce prompt (REDUCE). This avoids information loss from truncation and keeps each LLM call focused.

**No hallucination policy:** Prompts explicitly instruct the model to only use information present in the text. The reduce prompt operates on structured JSON (not raw text) — this constrains the model to aggregate what was found, not speculate about what might be true.

**Dual output:** JSON for machine consumers (downstream services, databases, APIs); Markdown for human readers (the UI, email digests, reports).

### Stage 4 — Serve

**FastAPI + asyncio:** The background watcher runs as an `asyncio.create_task`, so it doesn't block request handling. PDF download and LLM calls are offloaded to a thread pool via `loop.run_in_executor` to keep the event loop clean.

**WebSocket broadcast:** All connected clients receive each new summary immediately after it is processed. Existing summaries are replayed on connect so a subscriber never misses filings from the current run.

**Streamlit UI:** Chosen for speed — a full-featured financial data browser in ~150 lines. For a production product, this would be replaced by a React/Next.js frontend.

---

## What I'd Do with More Time

1. **Proper persistence:** Replace the in-memory dict with a PostgreSQL/SQLite store so summaries survive restarts.
2. **Backfill mode:** Accept a company name and date range → crawl historical concall archives and process them in batch.
3. **Audio handling:** When only an audio recording is filed (no PDF yet), queue the filing and poll until the transcript appears. Optionally, submit the audio to Whisper for transcription.
4. **Management tone NLP:** Train or fine-tune a classifier on labeled concall transcripts for more reliable sentiment than a zero-shot LLM guess.
5. **Webhook/alerting:** Let downstream consumers register webhooks rather than needing a persistent WebSocket connection.
6. **XBRL metadata:** Parse the XBRL filing that accompanies each PDF to extract structured metadata (quarter, event type, exchange deadline) rather than inferring from announcement text.
7. **Alerting on USFDA / rating actions:** Flag if the transcript mentions any regulatory notices, credit rating changes, or litigation — these are often buried deep in Q&A.

---

## Limitations / Known Issues

- **Exchange anti-scraping:** NSE and BSE periodically change their API endpoints and add bot-detection layers. If the ingestor returns empty results, the exchange may have changed their API — check `config.py` and update the endpoint paths.
- **PDF variety:** Some filings are password-protected PDFs (rare, but it happens). These will fail silently — the extractor logs a warning and skips.
- **LLM faithfulness:** The no-hallucination prompts work well for structured data (numbers, guidance) but are harder to enforce for qualitative tone. Always verify critical numbers against the original PDF.
- **OCR quality:** For older scanned transcripts, OCR may introduce errors in company names and numbers. The original PDF should be treated as ground truth.
- **Rate limits:** If `POLL_INTERVAL_SECONDS` is set too low, NSE/BSE may temporarily block requests. 120 seconds (the default) is safe.
- **Streamlit WebSocket:** The Streamlit UI uses REST polling (manual refresh) for simplicity. The WebSocket is exposed for downstream service integration, not consumed by the UI directly.

---

## Target Companies

| Company | NSE Symbol | BSE Code | Sector |
|---------|------------|----------|--------|
| HDFC Bank | HDFCBANK | 500180 | Banking |
| Maruti Suzuki | MARUTI | 532500 | Auto |
| Sun Pharma | SUNPHARMA | 524715 | Pharma |
| Infosys | INFY | 500209 | IT |
| Reliance Industries | RELIANCE | 500325 | Conglomerate |
| Tata Steel | TATASTEEL | 500470 | Metals |
| Asian Paints | ASIANPAINT | 500820 | Consumer |

To add more companies, edit `TARGET_COMPANIES` in `app/config.py`.

---

## LLM Configuration

The pipeline supports **Gemini** (default) and **OpenAI**:

```env
# Gemini (default, free tier available)
LLM_PROVIDER=gemini
GEMINI_API_KEY=your_key_here

# OR OpenAI
LLM_PROVIDER=openai
OPENAI_API_KEY=your_key_here
```

Gemini 3.5 Flash is used by default with automatic fallback to Gemini 3.5 Flash Lite and Gemini 3.8 Flash.
