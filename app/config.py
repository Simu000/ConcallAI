import os
from dotenv import load_dotenv

load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "gemini")
POLL_INTERVAL_SECONDS = int(os.getenv("POLL_INTERVAL_SECONDS", "120"))

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")
TRANSCRIPTS_DIR = os.path.join(DATA_DIR, "transcripts")
SUMMARIES_DIR = os.path.join(DATA_DIR, "summaries")
CACHE_DIR = os.path.join(DATA_DIR, "cache")

NSE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate, br",
    "Referer": "https://www.nseindia.com/",
    "Connection": "keep-alive",
}

BSE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.bseindia.com/",
    "Origin": "https://www.bseindia.com",
}

CONCALL_KEYWORDS = [
    "transcript",
    "conference call",
    "concall",
    "earnings call",
    "analyst meet",
    "institutional investor meet",
    "investor meet",
    "earnings conference",
    "call transcript",
]

TARGET_COMPANIES = [
    ("HDFCBANK", "500180", "HDFC Bank Ltd"),
    ("MARUTI", "532500", "Maruti Suzuki India Ltd"),
    ("SUNPHARMA", "524715", "Sun Pharmaceutical Industries Ltd"),
    ("INFY", "500209", "Infosys Ltd"),
    ("RELIANCE", "500325", "Reliance Industries Ltd"),
    ("TATASTEEL", "500470", "Tata Steel Ltd"),
    ("ASIANPAINT", "500820", "Asian Paints Ltd"),
]

REQUEST_DELAY_SECONDS = 2.0
MAX_RETRIES = 3
RETRY_BACKOFF_SECONDS = 5
