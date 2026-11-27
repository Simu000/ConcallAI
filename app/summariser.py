import json
import logging
import os
import re
from typing import Optional

from pydantic import BaseModel, Field

from app.config import (
    GEMINI_API_KEY,
    LLM_PROVIDER,
    OPENAI_API_KEY,
    SUMMARIES_DIR,
)
from app.extractor import chunk_text

logger = logging.getLogger(__name__)


class SegmentPerformance(BaseModel):
    segment: str
    notes: str


class KeyMetric(BaseModel):
    metric: str
    value: str
    context: str = ""


class NotableQA(BaseModel):
    question: str
    answer: str
    asked_by: str = ""


class ConcallSummary(BaseModel):
    company: str
    scrip_code: str = ""
    nse_symbol: str = ""
    quarter: str = ""
    call_date: str = ""
    source: str = ""
    source_url: str = ""
    tldr: list[str] = Field(default_factory=list)
    management_commentary: list[str] = Field(default_factory=list)
    guidance: list[str] = Field(default_factory=list)
    segment_performance: list[SegmentPerformance] = Field(default_factory=list)
    key_metrics: list[KeyMetric] = Field(default_factory=list)
    notable_qa: list[NotableQA] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)


def _call_gemini(prompt: str) -> str:
    from google import genai

    if not GEMINI_API_KEY:
        raise ValueError("GEMINI_API_KEY is not set in .env.")

    client = genai.Client(api_key=GEMINI_API_KEY)
    models_to_try = ["gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.8-flash"]
    last_err = None

    for model_name in models_to_try:
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=prompt
            )
            if response and response.text:
                return response.text
        except Exception as e:
            logger.warning("Gemini model %s failed: %s", model_name, e)
            last_err = e
            continue

    raise RuntimeError(f"All Gemini models failed. Last error: {last_err}")


def _call_openai(prompt: str) -> str:
    from openai import OpenAI
    client = OpenAI(api_key=OPENAI_API_KEY)
    response = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": prompt}],
        temperature=0.1,
    )
    return response.choices[0].message.content or ""


def _llm(prompt: str) -> str:
    provider = LLM_PROVIDER.lower()
    if provider == "gemini":
        return _call_gemini(prompt)
    elif provider == "openai":
        return _call_openai(prompt)
    else:
        raise ValueError(f"Unknown LLM_PROVIDER: {provider!r}")


_CHUNK_PROMPT = """\
You are an expert financial analyst assistant. Below is a PORTION of an Indian company's earnings conference call transcript.

Your task: Extract ONLY information that is EXPLICITLY stated in this portion.
Do NOT infer, speculate, or add anything not found in the text.

Extract the following in JSON format:
{{
  "tldr_points": ["..."],
  "management_commentary": ["..."],
  "guidance": ["..."],
  "segment_performance": [
    {{"segment": "...", "notes": "..."}}
  ],
  "key_metrics": [
    {{"metric": "...", "value": "...", "context": "..."}}
  ],
  "notable_qa": [
    {{"question": "...", "answer": "...", "asked_by": "..."}}
  ],
  "risks": ["..."]
}}

TRANSCRIPT PORTION:
{chunk}

Respond with ONLY valid JSON. No markdown fences.
"""

_REDUCE_PROMPT = """\
You are an expert financial analyst. Below are partial summaries extracted from different portions of an Indian earnings conference call transcript for {company}.

Your task: Merge these into ONE coherent, complete, deduplicated summary.
ONLY use information from these partial summaries — do NOT add or invent anything.

Partial summaries:
{partials}

Produce a final JSON summary with this EXACT schema:
{{
  "tldr": ["3-5 key highlights an analyst needs in 20 seconds"],
  "management_commentary": ["list of key management statements"],
  "guidance": ["list of forward-looking statements and targets"],
  "segment_performance": [
    {{"segment": "segment name", "notes": "performance details"}}
  ],
  "key_metrics": [
    {{"metric": "metric name", "value": "value", "context": "context"}}
  ],
  "notable_qa": [
    {{"question": "analyst question", "answer": "management answer", "asked_by": "analyst name or firm"}}
  ],
  "risks": ["list of risks and concerns raised"]
}}

Respond with ONLY valid JSON. No markdown fences.
"""

_MARKDOWN_PROMPT = """\
You are an expert financial writer. Convert the JSON summary below into a clean, readable Markdown report for {company} ({quarter}).

JSON summary:
{json_summary}

Format it as:
# {company} — Earnings Call Summary ({quarter})

## TL;DR
(bullet points)

## Management Commentary
(bullet points)

## Guidance & Outlook
(bullet points)

## Segment Performance
(table or bullet points)

## Key Metrics
(table: | Metric | Value | Context |)

## Notable Q&A
(Q: ... / A: ... format)

## Risks & Concerns
(bullet points)

Use only information from the JSON. Do NOT add extra analysis or opinions.
"""


def _extract_json(text: str) -> dict:
    if not text:
        return {}

    cleaned = re.sub(r"^```(?:json)?\s*", "", text.strip(), flags=re.MULTILINE)
    cleaned = re.sub(r"```\s*$", "", cleaned.strip(), flags=re.MULTILINE).strip()

    try:
        return json.loads(cleaned)
    except Exception:
        pass

    match = re.search(r"(\{.*\})", text, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(1))
        except Exception as e:
            logger.error("Regex JSON parse error: %s", e)

    logger.error("Failed to parse JSON from text: %s", text[:500])
    return {}


def _summarise_chunk(chunk: str) -> dict:
    prompt = _CHUNK_PROMPT.format(chunk=chunk)
    raw = _llm(prompt)
    return _extract_json(raw)


def _reduce_summaries(company: str, partials: list[dict]) -> dict:
    partials_text = json.dumps(partials, indent=2)
    prompt = _REDUCE_PROMPT.format(company=company, partials=partials_text)
    raw = _llm(prompt)
    return _extract_json(raw)


def _to_markdown(company: str, quarter: str, json_summary: dict) -> str:
    prompt = _MARKDOWN_PROMPT.format(
        company=company,
        quarter=quarter or "Latest Quarter",
        json_summary=json.dumps(json_summary, indent=2),
    )
    return _llm(prompt)


def summarise_transcript(text: str, filing: dict) -> Optional[ConcallSummary]:
    company = filing.get("company", "Unknown")

    chunks = chunk_text(text, max_chars=12_000, overlap_chars=500)
    partial_summaries: list[dict] = []

    for chunk in chunks:
        try:
            partial = _summarise_chunk(chunk)
            if partial:
                partial_summaries.append(partial)
        except Exception as e:
            logger.error("Chunk failed: %s", e)

    if not partial_summaries:
        return None

    if len(partial_summaries) == 1:
        final_json = partial_summaries[0]
        if "tldr_points" in final_json and "tldr" not in final_json:
            final_json["tldr"] = final_json.pop("tldr_points")
    else:
        final_json = _reduce_summaries(company, partial_summaries)

    if not final_json:
        return None

    def _str_list(val) -> list[str]:
        if isinstance(val, list):
            return [str(v) for v in val]
        if val:
            return [str(val)]
        return []

    def _obj_list(val, model):
        if not isinstance(val, list):
            return []
        result = []
        for item in val:
            if isinstance(item, dict):
                try:
                    result.append(model(**item))
                except Exception:
                    pass
        return result

    return ConcallSummary(
        company=company,
        scrip_code=filing.get("bse_code", ""),
        nse_symbol=filing.get("nse_symbol", ""),
        quarter=filing.get("quarter", ""),
        call_date=filing.get("filing_date", ""),
        source=filing.get("source", ""),
        source_url=filing.get("pdf_url", ""),
        tldr=_str_list(final_json.get("tldr") or final_json.get("tldr_points")),
        management_commentary=_str_list(final_json.get("management_commentary")),
        guidance=_str_list(final_json.get("guidance")),
        segment_performance=_obj_list(final_json.get("segment_performance"), SegmentPerformance),
        key_metrics=_obj_list(final_json.get("key_metrics"), KeyMetric),
        notable_qa=_obj_list(final_json.get("notable_qa"), NotableQA),
        risks=_str_list(final_json.get("risks")),
    )


def save_outputs(summary: ConcallSummary, markdown: str, filing_id: str):
    Path(SUMMARIES_DIR).mkdir(parents=True, exist_ok=True)

    json_path = os.path.join(SUMMARIES_DIR, f"{filing_id}.json")
    md_path = os.path.join(SUMMARIES_DIR, f"{filing_id}.md")

    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(summary.model_dump(), f, indent=2, ensure_ascii=False)

    with open(md_path, "w", encoding="utf-8") as f:
        f.write(markdown)

    return json_path, md_path


def process_filing(filing: dict) -> Optional[tuple[ConcallSummary, str]]:
    from app.extractor import extract_text_from_pdf

    pdf_path = filing.get("pdf_local_path", "")
    if not pdf_path:
        return None

    text = extract_text_from_pdf(pdf_path)
    if not text:
        return None

    summary = summarise_transcript(text, filing)
    if not summary:
        return None

    quarter = summary.quarter or "Latest Quarter"
    md = _to_markdown(summary.company, quarter, summary.model_dump())

    if filing.get("filing_id"):
        save_outputs(summary, md, filing["filing_id"])

    return summary, md
