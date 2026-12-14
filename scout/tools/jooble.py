"""Jooble job search API, exposed to the model as a LangChain tool.

Jooble issues one free key per country (100 requests a day each), and each key works only
on its own country's domain: jooble.org for the US, in.jooble.org for India, uk.jooble.org
for the UK. The countries this deployment can search are the ones with a JOOBLE_KEY_<CC>.

The tool returns full posting data to the *node* that executes it. The node stores the
postings in graph state; the raw postings are never sent back to the model.

Jooble has no filters for posting age, job type or excluded words, so search_jooble()
applies the plan's filters to the results itself and reports how many it dropped.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import httpx
from langchain_core.tools import tool
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from scout.analytics import days_old, parse_salary
from scout.config import COUNTRY_NAMES, job_countries, settings
from scout.schemas import Posting

BASE_URL = "https://{host}/api/{key}"
CACHE_DIR = Path(".cache/jooble")
DESCRIPTION_CHARS = 500
RESULTS_PER_PAGE = 50


def api_host(country: str) -> str:
    """Jooble's domain for a country: the key only works there."""
    if country == "us":
        return "jooble.org"
    return f"{'uk' if country == 'gb' else country}.jooble.org"


class JobsAPIError(RuntimeError):
    """A non-retryable jobs-API failure. `fatal` means later calls in this run would fail too."""

    def __init__(self, message: str, fatal: bool = False):
        super().__init__(message)
        self.fatal = fatal


class _Retryable(RuntimeError):
    pass


_TAG = re.compile(r"<[^>]+>")


def _clean(text: Any) -> str:
    text = html.unescape(_TAG.sub(" ", str(text or "")))
    return re.sub(r"\s+", " ", text).strip()


def normalize(raw: dict[str, Any], currency: str) -> Posting:
    salary_text = _clean(raw.get("salary")) or None
    pay = parse_salary(salary_text, currency) or {}
    return Posting(
        id=str(raw.get("id", "")),
        title=_clean(raw.get("title")),
        company=_clean(raw.get("company")) or "Unknown",
        location=_clean(raw.get("location")),
        created=raw.get("updated") or None,
        salary_text=salary_text,
        salary_min=pay.get("salary_min"),
        salary_max=pay.get("salary_max"),
        salary_period=pay.get("salary_period"),
        job_type=_clean(raw.get("type")) or None,
        source=_clean(raw.get("source")) or None,
        description=_clean(raw.get("snippet"))[:DESCRIPTION_CHARS],
        url=raw.get("link") or None,
    )


_TYPE_WORDS = {
    "full_time": ("full",),
    "part_time": ("part",),
    "contract": ("contract", "temporary", "temp", "freelance"),
    "permanent": ("permanent", "full"),
}


def keep_reason(p: Posting, max_days_old: int, exclude: list[str], employment_type: str,
                now: datetime) -> Optional[str]:
    """Why a posting fails the plan's filters, or None if it passes. Unknown values pass."""
    title = p.title.lower()
    if any(re.search(rf"\b{re.escape(w)}\b", title) for w in exclude):
        return "excluded word in title"
    age = days_old(p.created, now)
    if age is not None and age > max_days_old:
        return "older than the date window"
    words = _TYPE_WORDS.get(employment_type)
    if words and p.job_type and not any(w in p.job_type.lower() for w in words):
        return "different job type"
    return None


@retry(
    retry=retry_if_exception_type((_Retryable, httpx.TransportError)),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=1, max=8),
    reraise=True,
)
def _post(url: str, body: dict[str, Any]) -> dict[str, Any]:
    resp = httpx.post(url, json=body, timeout=25.0)
    if resp.status_code >= 500:
        raise _Retryable(f"Jooble HTTP {resp.status_code}")
    if resp.status_code == 403:
        raise JobsAPIError("Jooble rejected the API key (HTTP 403)", fatal=True)
    if resp.status_code == 429:
        raise JobsAPIError("Jooble's free daily limit for this country is used up (HTTP 429); "
                           "it resets at midnight UTC", fatal=True)
    if resp.status_code >= 400:
        raise JobsAPIError(f"Jooble HTTP {resp.status_code}: {resp.text[:200]}")
    return resp.json()


def search_jooble(
    what: str,
    where: str = "",
    country: str = "us",
    page: int = 1,
    max_days_old: int = 30,
    what_exclude: str = "",
    employment_type: str = "any",
) -> dict[str, Any]:
    """Call Jooble and return {"count", "postings", "filtered_out"} after applying the plan's filters."""
    country = (country or "").lower()
    currency = job_countries().get(country)
    if currency is None:
        raise JobsAPIError(f"No Jooble key is configured for country '{country}'", fatal=True)

    body = {
        "keywords": what,
        # Jooble needs a location; the key already fixes the country, so name it for whole-country searches.
        "location": where or COUNTRY_NAMES.get(country, ""),
        "page": max(1, int(page)),
        "ResultOnPage": RESULTS_PER_PAGE,
    }
    cache_file = None
    if settings.jobs_cache:
        digest = hashlib.sha1(json.dumps([country, body], sort_keys=True).encode()).hexdigest()
        cache_file = CACHE_DIR / f"{digest}.json"
    if cache_file is not None and cache_file.exists():
        data = json.loads(cache_file.read_text())
    else:
        data = _post(BASE_URL.format(host=api_host(country), key=settings.jooble_keys[country]), body)
        if cache_file is not None:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(json.dumps(data))

    now = datetime.now(timezone.utc)
    exclude = [w.lower() for w in what_exclude.split() if w.strip()]
    postings, dropped = [], 0
    for raw in data.get("jobs") or []:
        if not raw.get("id"):
            continue
        posting = normalize(raw, currency)
        if keep_reason(posting, max_days_old, exclude, employment_type, now):
            dropped += 1
            continue
        postings.append(posting.model_dump())
    return {"count": data.get("totalCount"), "postings": postings, "filtered_out": dropped}


@tool
def search_jobs(
    what: str,
    where: str = "",
    country: str = "us",
    page: int = 1,
    max_days_old: int = 30,
    what_exclude: str = "",
    employment_type: str = "any",
) -> dict[str, Any]:
    """Search live job ads on Jooble.

    Args:
        what: Job title or keywords, e.g. "senior data analyst".
        where: City, state or region, e.g. "Bangalore" or "Texas". Empty searches the whole country.
        country: Two-letter lowercase country code, e.g. "in", "us".
        page: Result page (up to 50 ads per page). Use page 2+ only to reach the target count.
        max_days_old: Only keep ads posted or updated within this many days.
        what_exclude: Space-separated words; ads with any of them in the title are dropped, e.g. "intern junior".
        employment_type: "any", "permanent", "contract", "full_time" or "part_time".
    """
    return search_jooble(what, where, country, page, max_days_old, what_exclude, employment_type)
