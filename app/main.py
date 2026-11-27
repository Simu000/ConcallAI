import asyncio
import json
import logging
from datetime import datetime
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from app.config import POLL_INTERVAL_SECONDS, SUMMARIES_DIR
from app.summariser import ConcallSummary

logger = logging.getLogger(__name__)

app = FastAPI(
    title="Finosauras Concall Intelligence",
    description="Real-time Indian earnings call intelligence pipeline",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class ConnectionManager:
    def __init__(self):
        self._connections: list[WebSocket] = []

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self._connections.append(ws)

    def disconnect(self, ws: WebSocket):
        self._connections = [c for c in self._connections if c is not ws]

    async def broadcast(self, payload: dict):
        dead = []
        for ws in self._connections:
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)


manager = ConnectionManager()
_summaries_cache: dict[str, dict] = {}
_jobs: dict[str, dict] = {}


def _load_existing_summaries():
    summaries_path = Path(SUMMARIES_DIR)
    summaries_path.mkdir(parents=True, exist_ok=True)

    for json_file in summaries_path.glob("*.json"):
        filing_id = json_file.stem
        try:
            with open(json_file, encoding="utf-8") as f:
                _summaries_cache[filing_id] = json.load(f)
        except Exception as e:
            logger.warning("Could not load %s: %s", json_file, e)

    if not _summaries_cache:
        sample_dir = Path(__file__).resolve().parent.parent / "sample_outputs"
        if sample_dir.exists():
            for company_dir in sample_dir.iterdir():
                if company_dir.is_dir():
                    s_json = company_dir / "summary.json"
                    s_md = company_dir / "summary.md"
                    if s_json.exists():
                        filing_id = f"sample_{company_dir.name}"
                        try:
                            with open(s_json, encoding="utf-8") as f:
                                data = json.load(f)
                                _summaries_cache[filing_id] = data
                            with open(summaries_path / f"{filing_id}.json", "w", encoding="utf-8") as f:
                                json.dump(data, f, indent=2)
                            if s_md.exists():
                                with open(s_md, encoding="utf-8") as f_in, open(summaries_path / f"{filing_id}.md", "w", encoding="utf-8") as f_out:
                                    f_out.write(f_in.read())
                        except Exception as e:
                            logger.warning("Could not seed sample %s: %s", company_dir.name, e)


async def _run_pipeline_async(filing: dict):
    from app.summariser import process_filing

    filing_id = filing.get("filing_id", datetime.now().isoformat())
    _jobs[filing_id] = {
        "filing_id": filing_id,
        "company": filing.get("company", "Unknown"),
        "status": "processing",
        "message": "Extracting text and generating AI summary...",
        "timestamp": datetime.now().isoformat(),
    }

    loop = asyncio.get_event_loop()
    try:
        result = await loop.run_in_executor(None, process_filing, filing)
        if result is None:
            _jobs[filing_id] = {
                "filing_id": filing_id,
                "company": filing.get("company", "Unknown"),
                "status": "failed",
                "error": "Failed to extract text or generate summary.",
                "timestamp": datetime.now().isoformat(),
            }
            return

        summary, md = result
        summary_dict = summary.model_dump()
        _summaries_cache[filing_id] = summary_dict

        _jobs[filing_id] = {
            "filing_id": filing_id,
            "company": summary.company,
            "status": "completed",
            "message": "Summary ready",
            "timestamp": datetime.now().isoformat(),
        }

        payload = {
            "event": "new_summary",
            "filing_id": filing_id,
            "timestamp": datetime.now().isoformat(),
            "summary": summary_dict,
        }
        await manager.broadcast(payload)
    except Exception as e:
        logger.error("Pipeline error for %s: %s", filing_id, e)
        _jobs[filing_id] = {
            "filing_id": filing_id,
            "company": filing.get("company", "Unknown"),
            "status": "failed",
            "error": str(e),
            "timestamp": datetime.now().isoformat(),
        }


async def _watch_loop():
    from app.ingestor import scan_all_companies

    while True:
        try:
            loop = asyncio.get_event_loop()
            new_filings = await loop.run_in_executor(None, scan_all_companies)
            for filing in new_filings:
                await _run_pipeline_async(filing)
        except Exception as e:
            logger.error("Watcher loop error: %s", e)
        await asyncio.sleep(POLL_INTERVAL_SECONDS)


@app.on_event("startup")
async def startup():
    _load_existing_summaries()
    asyncio.create_task(_watch_loop())


@app.get("/")
def home():
    return {
        "message": "Finosauras Concall Pipeline is running!",
        "status": "success",
        "summaries_loaded": len(_summaries_cache),
    }


@app.get("/health")
def health_check():
    return {"status": "healthy", "timestamp": datetime.now().isoformat()}


@app.get("/jobs")
def list_jobs():
    return list(_jobs.values())


@app.get("/summaries")
def list_summaries():
    items = []
    for filing_id, s in _summaries_cache.items():
        items.append({
            "filing_id": filing_id,
            "company": s.get("company", ""),
            "nse_symbol": s.get("nse_symbol", ""),
            "quarter": s.get("quarter", ""),
            "call_date": s.get("call_date", ""),
            "source": s.get("source", ""),
        })
    return {"total": len(items), "summaries": items}


@app.get("/summaries/{filing_id}")
def get_summary(filing_id: str):
    if filing_id not in _summaries_cache:
        raise HTTPException(status_code=404, detail="Summary not found")
    return _summaries_cache[filing_id]


@app.get("/summaries/{filing_id}/markdown")
def get_summary_markdown(filing_id: str):
    md_path = Path(SUMMARIES_DIR) / f"{filing_id}.md"
    if not md_path.exists():
        raise HTTPException(status_code=404, detail="Markdown summary not found")
    with open(md_path, encoding="utf-8") as f:
        content = f.read()
    return {"filing_id": filing_id, "markdown": content}


@app.post("/process")
async def trigger_process(background_tasks: BackgroundTasks, nse_symbol: str, bse_code: str, pdf_url: str):
    from app.config import TARGET_COMPANIES
    from app.ingestor import download_pdf, _filing_id

    company_name = next(
        (name for sym, code, name in TARGET_COMPANIES if sym == nse_symbol or code == bse_code),
        nse_symbol or bse_code,
    )
    filing = {
        "source": "manual",
        "company": company_name,
        "nse_symbol": nse_symbol,
        "bse_code": bse_code,
        "pdf_url": pdf_url,
        "subject": "Manual trigger",
        "filing_date": datetime.now().isoformat(),
    }

    pdf_path = download_pdf(filing)
    if not pdf_path:
        raise HTTPException(status_code=422, detail="Could not download PDF from provided URL")

    filing["pdf_local_path"] = pdf_path
    fid = _filing_id("manual", pdf_url)
    filing["filing_id"] = fid

    _jobs[fid] = {
        "filing_id": fid,
        "company": company_name,
        "status": "processing",
        "message": "Filing queued for extraction and summarisation",
        "timestamp": datetime.now().isoformat(),
    }

    background_tasks.add_task(_run_pipeline_async, filing)
    return {"message": "Processing started", "filing_id": fid}


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await manager.connect(ws)
    try:
        for filing_id, s in _summaries_cache.items():
            await ws.send_json({
                "event": "existing_summary",
                "filing_id": filing_id,
                "timestamp": datetime.now().isoformat(),
                "summary": s,
            })

        while True:
            data = await ws.receive_text()
            if data == "ping":
                await ws.send_json({"event": "pong"})
    except WebSocketDisconnect:
        manager.disconnect(ws)
