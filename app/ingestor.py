import hashlib
import json
import logging
import os
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

import httpx

from app.config import (
    BSE_HEADERS,
    CACHE_DIR,
    CONCALL_KEYWORDS,
    MAX_RETRIES,
    NSE_HEADERS,
    REQUEST_DELAY_SECONDS,
    RETRY_BACKOFF_SECONDS,
    TARGET_COMPANIES,
    TRANSCRIPTS_DIR,
)

logger = logging.getLogger(__name__)


def _ensure_dirs():
    Path(TRANSCRIPTS_DIR).mkdir(parents=True, exist_ok=True)
    Path(CACHE_DIR).mkdir(parents=True, exist_ok=True)


def _filing_id(source: str, url: str) -> str:
    return hashlib.sha256(f"{source}::{url}".encode()).hexdigest()[:16]


def _already_seen(filing_id: str) -> bool:
    seen_path = Path(CACHE_DIR) / "seen_filings.json"
    if not seen_path.exists():
        return False
    with open(seen_path) as f:
        seen = json.load(f)
    return filing_id in seen


def _mark_seen(filing_id: str, metadata: dict):
    seen_path = Path(CACHE_DIR) / "seen_filings.json"
    seen = {}
    if seen_path.exists():
        with open(seen_path) as f:
            seen = json.load(f)
    seen[filing_id] = metadata
    with open(seen_path, "w") as f:
        json.dump(seen, f, indent=2)


def _is_concall(text: str) -> bool:
    lower = text.lower()
    return any(kw in lower for kw in CONCALL_KEYWORDS)


def _request_with_retry(client: httpx.Client, url: str, **kwargs) -> Optional[httpx.Response]:
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            resp = client.get(url, timeout=20, **kwargs)
            resp.raise_for_status()
            return resp
        except (httpx.HTTPStatusError, httpx.RequestError) as e:
            logger.warning("Request failed for %s: %s (attempt %d)", url, e, attempt)
        if attempt < MAX_RETRIES:
            time.sleep(RETRY_BACKOFF_SECONDS * attempt)
    return None


class NSEIngestor:
    BASE = "https://www.nseindia.com"
    ANN_API = "/api/corporate-announcements"

    def __init__(self):
        self._client = httpx.Client(headers=NSE_HEADERS, follow_redirects=True)
        self._last_request = 0.0
        self._init_session()

    def _init_session(self):
        try:
            self._client.get(f"{self.BASE}/", timeout=15)
        except Exception as e:
            logger.warning("NSE session init failed: %s", e)

    def _throttle(self):
        elapsed = time.time() - self._last_request
        if elapsed < REQUEST_DELAY_SECONDS:
            time.sleep(REQUEST_DELAY_SECONDS - elapsed)
        self._last_request = time.time()

    def fetch_announcements(self, nse_symbol: str) -> list[dict]:
        self._throttle()
        params = {
            "index": "equities",
            "symbol": nse_symbol,
        }
        resp = _request_with_retry(self._client, f"{self.BASE}{self.ANN_API}", params=params)
        if resp is None:
            return []
        try:
            data = resp.json()
        except Exception:
            return []

        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            return data.get("data", []) or data.get("announcements", [])
        return []

    def find_concall_filings(self, nse_symbol: str, bse_code: str, company_name: str) -> list[dict]:
        announcements = self.fetch_announcements(nse_symbol)
        filings = []
        cutoff = datetime.now() - timedelta(days=180)

        for ann in announcements:
            subject = str(ann.get("subject", "") or ann.get("desc", "") or ann.get("Subject", ""))
            attch_url = str(ann.get("attchmntFile", "") or ann.get("attachment", "") or "")
            an_date_str = str(ann.get("an_dt", "") or ann.get("exchdisstime", "") or "")

            if not _is_concall(subject):
                continue

            an_date = None
            for fmt in ("%d-%b-%Y %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%d/%m/%Y"):
                try:
                    an_date = datetime.strptime(an_date_str[:19], fmt)
                    break
                except ValueError:
                    continue

            if an_date and an_date < cutoff:
                continue

            if attch_url and not attch_url.startswith("http"):
                attch_url = f"{self.BASE}{attch_url}"

            filings.append({
                "source": "NSE",
                "company": company_name,
                "nse_symbol": nse_symbol,
                "bse_code": bse_code,
                "subject": subject,
                "filing_date": an_date_str,
                "pdf_url": attch_url,
                "raw": ann,
            })

        return filings

    def close(self):
        self._client.close()


class BSEIngestor:
    BASE = "https://api.bseindia.com"
    ANN_API = "/BseIndiaAPI/api/AnnSubCategoryGetData/w"

    def __init__(self):
        self._client = httpx.Client(headers=BSE_HEADERS, follow_redirects=True)
        self._last_request = 0.0

    def _throttle(self):
        elapsed = time.time() - self._last_request
        if elapsed < REQUEST_DELAY_SECONDS:
            time.sleep(REQUEST_DELAY_SECONDS - elapsed)
        self._last_request = time.time()

    def fetch_announcements(self, bse_code: str, days_back: int = 30) -> list[dict]:
        self._throttle()
        to_date = datetime.now().strftime("%Y%m%d")
        from_date = (datetime.now() - timedelta(days=days_back)).strftime("%Y%m%d")

        params = {
            "pageno": "1",
            "strCat": "-1",
            "strPrevDate": from_date,
            "strScrip": bse_code,
            "strSearch": "P",
            "strToDate": to_date,
            "strType": "C",
            "subcategory": "-1",
        }
        resp = _request_with_retry(self._client, f"{self.BASE}{self.ANN_API}", params=params)
        if resp is None:
            return []
        try:
            data = resp.json()
        except Exception:
            return []

        if isinstance(data, dict):
            return data.get("Table", []) or data.get("data", [])
        if isinstance(data, list):
            return data
        return []

    def find_concall_filings(self, nse_symbol: str, bse_code: str, company_name: str) -> list[dict]:
        announcements = self.fetch_announcements(bse_code)
        filings = []

        for ann in announcements:
            subject = str(ann.get("NEWSSUB", "") or ann.get("Subject", "") or ann.get("subject", ""))
            attch_name = str(ann.get("ATTACHMENTNAME", "") or ann.get("FILENAME", "") or "")
            an_date_str = str(ann.get("NEWS_DT", "") or ann.get("DisseminationDate", "") or "")

            if not _is_concall(subject):
                continue

            pdf_url = ""
            if attch_name:
                pdf_url = f"https://www.bseindia.com/xml-data/corpfiling/AttachHis/{attch_name}"

            filings.append({
                "source": "BSE",
                "company": company_name,
                "nse_symbol": nse_symbol,
                "bse_code": bse_code,
                "subject": subject,
                "filing_date": an_date_str,
                "pdf_url": pdf_url,
                "raw": ann,
            })

        return filings

    def close(self):
        self._client.close()


def download_pdf(filing: dict) -> Optional[str]:
    _ensure_dirs()
    pdf_url = filing.get("pdf_url", "")
    if not pdf_url:
        return None

    filing_id = _filing_id(filing["source"], pdf_url)
    local_path = os.path.join(TRANSCRIPTS_DIR, f"{filing_id}.pdf")

    if os.path.exists(local_path):
        return local_path

    headers = NSE_HEADERS if filing["source"] == "NSE" else BSE_HEADERS
    client = httpx.Client(headers=headers, follow_redirects=True)
    try:
        resp = _request_with_retry(client, pdf_url)
        if resp is None:
            return None
        content_type = resp.headers.get("content-type", "")
        if "pdf" not in content_type and len(resp.content) < 1000:
            return None
        with open(local_path, "wb") as f:
            f.write(resp.content)
        return local_path
    except Exception as e:
        logger.error("Failed to download PDF %s: %s", pdf_url, e)
        return None
    finally:
        client.close()


def scan_all_companies() -> list[dict]:
    _ensure_dirs()
    nse = NSEIngestor()
    bse = BSEIngestor()
    new_filings = []

    for nse_symbol, bse_code, company_name in TARGET_COMPANIES:
        all_filings = []
        try:
            all_filings += nse.find_concall_filings(nse_symbol, bse_code, company_name)
        except Exception as e:
            logger.error("NSE scan error for %s: %s", nse_symbol, e)
        try:
            all_filings += bse.find_concall_filings(nse_symbol, bse_code, company_name)
        except Exception as e:
            logger.error("BSE scan error for %s: %s", bse_code, e)

        seen_urls: set[str] = set()
        for filing in all_filings:
            fid = _filing_id(filing["source"], filing.get("pdf_url", filing["subject"]))
            if fid in seen_urls or _already_seen(fid):
                continue
            seen_urls.add(fid)

            pdf_path = download_pdf(filing)
            if pdf_path:
                filing["pdf_local_path"] = pdf_path
                filing["filing_id"] = fid
                _mark_seen(fid, {
                    "source": filing["source"],
                    "company": company_name,
                    "subject": filing["subject"],
                    "pdf_url": filing.get("pdf_url", ""),
                    "processed_at": datetime.now().isoformat(),
                })
                new_filings.append(filing)

    nse.close()
    bse.close()
    return new_filings
