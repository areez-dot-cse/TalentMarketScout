"""intake: read the request (and every clarifying answer so far) and decide what is still unclear.

This node runs on the first pass AND again after each clarify pause. The LLM re-validates
every answer; nothing here hard-codes what a "good" answer looks like. Code then checks two
facts: can this deployment search that country, and did the user actually give each
optional detail the model filled in? Optional details the user never wrote are dropped.
"""

from __future__ import annotations

import re
from typing import Optional

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.runtime import Runtime

from scout import llm
from scout.analytics import numbers_in
from scout.config import COUNTRY_NAMES, job_countries
from scout.prompts import INTAKE_SYSTEM, INTAKE_USER
from scout.schemas import HiringRequest, IntakeAssessment
from scout.state import ScoutState
from scout.store import load_prefs, save_prefs

REQUIRED = ("role", "location", "seniority")

_STATUS_PREFIX = re.compile(r"^\s*(clear|vague|missing)\s*[—–:\-]+\s*", re.I)
_NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
                 "nine": 9, "ten": 10, "a couple of": 2, "a few": 3}
_CURRENCY_WORDS = {
    "USD": ("usd", "$", "dollar"), "EUR": ("eur", "€", "euro"), "GBP": ("gbp", "£", "pound"),
    "INR": ("inr", "₹", "rupee", "rs", "lakh", "lpa", "crore"), "CAD": ("cad",), "AUD": ("aud",),
    "SGD": ("sgd",), "CHF": ("chf",), "NZD": ("nzd",), "MXN": ("mxn", "peso"), "BRL": ("brl", "real"),
    "PLN": ("pln", "zł", "zloty"), "ZAR": ("zar", "rand"),
}


def _clean_field(value: Optional[str]) -> Optional[str]:
    """Strip a status word the model sometimes leaks into a field ("clear — Data Analyst")."""
    value = _STATUS_PREFIX.sub("", (value or "").strip()).strip()
    return value or None


_COUNTRY_ALIASES = {
    "us": ("usa", "us", "u.s.", "u.s.a.", "united states of america", "america"),
    "gb": ("uk", "u.k.", "great britain", "britain", "england"),
    "in": ("bharat",),
}


def _strip_country(location: Optional[str], country: Optional[str]) -> Optional[str]:
    """'Austin, Texas, USA' -> 'Austin, Texas': the country is stored separately. A bare country -> None."""
    if not location or not country:
        return location
    names = {COUNTRY_NAMES.get(country, "").lower(), *_COUNTRY_ALIASES.get(country, ())} - {""}
    parts = [p.strip() for p in location.split(",") if p.strip()]
    while parts and parts[-1].lower() in names:
        parts.pop()
    return ", ".join(parts) or None


def _mentions(text: str, phrase: str) -> bool:
    words = re.sub(r"[^a-z0-9+#.]+", " ", phrase.lower()).strip()
    return bool(words) and re.search(rf"(?<![a-z0-9]){re.escape(words)}(?![a-z0-9])", text) is not None


def ground(assessment: IntakeAssessment, user_text: str) -> tuple[dict, list[str]]:
    """Keep each optional detail only if the user's own words contain it. Returns (fields, dropped)."""
    text = re.sub(r"[^a-z0-9+#.$€£₹ ]+", " ", user_text.lower())
    numbers = numbers_in(user_text)
    dropped: list[str] = []
    out: dict = {}

    budget = assessment.budget_amount
    if budget and not any(abs(n - budget) <= 0.02 * budget for n in numbers):
        dropped.append(f"budget {budget:,.0f}")
        budget = None
    out["budget_amount"] = budget
    out["budget_period"] = assessment.budget_period if budget else None

    openings = assessment.openings
    words = [n for w, n in _NUMBER_WORDS.items() if re.search(rf"\b{w}\b", text)]
    if openings and openings not in [int(n) for n in numbers if n == int(n)] + words:
        dropped.append(f"{openings} openings")
        openings = None
    out["openings"] = openings

    skills = [s for s in assessment.must_have_skills if s.strip() and _mentions(text, s)]
    dropped += [f"must-have skill {s}" for s in assessment.must_have_skills if s.strip() and s not in skills]
    out["must_have_skills"] = skills

    industry = assessment.industry
    if industry and not any(_mentions(text, w) for w in industry.split() if len(w) >= 4):
        dropped.append(f"industry {industry}")
        industry = None
    out["industry"] = industry

    currency = (assessment.currency or "").strip().upper() or None
    if currency and not any(cue in text for cue in _CURRENCY_WORDS.get(currency, (currency.lower(),))):
        dropped.append(f"currency {currency}")
        currency = None
    out["currency"] = currency

    out["work_mode"] = assessment.work_mode
    cues = {"remote": ("remote", "work from home", "wfh"), "hybrid": ("hybrid",),
            "onsite": ("onsite", "on site", "office", "in person")}
    if assessment.work_mode != "any" and not any(c in text for c in cues[assessment.work_mode]):
        dropped.append(f"work mode {assessment.work_mode}")
        out["work_mode"] = "any"

    out["employment_type"] = assessment.employment_type
    cues = {"permanent": ("permanent",), "contract": ("contract", "freelance", "temporary"),
            "full_time": ("full time", "fulltime"), "part_time": ("part time", "parttime")}
    if assessment.employment_type != "any" and not any(c in text for c in cues[assessment.employment_type]):
        dropped.append(f"job type {assessment.employment_type}")
        out["employment_type"] = "any"
    return out, dropped


def intake(state: ScoutState, runtime: Runtime) -> dict:
    raw = state["raw_input"]
    qa_log = state.get("qa_log", [])
    user_id = state.get("user_id", "anonymous")
    prefs = load_prefs(runtime.store, user_id)

    qa_text = "\n".join(f"Q: {x.question}\nA: {x.answer}" for x in qa_log) or "(none yet)"
    assessment = llm.structured_call(
        IntakeAssessment,
        [SystemMessage(content=INTAKE_SYSTEM), HumanMessage(content=INTAKE_USER.format(raw=raw, qa=qa_text))],
        effort="medium",
    )

    country = (assessment.country_code or "").strip().lower() or None
    user_text = " ".join([raw] + [x.answer for x in qa_log])
    grounded, dropped = ground(assessment, user_text)
    explicit_currency = grounded.pop("currency")
    request = HiringRequest(
        raw=raw,
        role=_clean_field(assessment.role),
        location_area=_strip_country(_clean_field(assessment.location_area), country),
        country_code=country,
        seniority=assessment.seniority,
        currency=explicit_currency or prefs.get("currency"),
        **grounded,
    )
    if explicit_currency:
        save_prefs(runtime.store, user_id, {"currency": explicit_currency})

    checks = {
        "role": assessment.role_check,
        "location": assessment.location_check,
        "seniority": assessment.seniority_check,
    }
    unclear = [f for f in REQUIRED if checks[f].status != "clear"]
    # A field the model calls "clear" but did not fill in is still unclear.
    if not request.role and "role" not in unclear:
        unclear.append("role")
    if not request.country_code and "location" not in unclear:
        unclear.append("location")
    if not request.seniority and "seniority" not in unclear:
        unclear.append("seniority")

    # Strip stray leading punctuation the model sometimes emits (seen live: ": You said ...").
    questions = [q.strip().lstrip(":;,.-–— ").strip() for q in assessment.questions]
    questions = [q for q in questions if q][:3]

    # Fact lookup: Jooble issues one key per country, so only configured countries can be searched.
    available = job_countries()
    if request.country_code and request.country_code not in available:
        if "location" not in unclear:
            unclear.append("location")
        asked = COUNTRY_NAMES.get(request.country_code, request.country_code.upper())
        options = ", ".join(sorted(COUNTRY_NAMES.get(c, c.upper()) for c in available)) or "none configured"
        questions = [
            f"Job data for {asked} is not set up on this server. Which of these countries should we search "
            f"instead? ({options})"
        ] + [q for q in questions if "location" not in q.lower()][:2]

    # Make sure every unclear field has a question, even if the model forgot one.
    if unclear and not questions:
        questions = [f"Please clarify the {f}: {checks[f].reason}" for f in unclear][:3]

    why = " ".join(checks[f].reason.strip().rstrip(".;") + "." for f in unclear if f in checks)
    status = " · ".join(
        f"{f} {'clear' if f not in unclear else checks[f].status}" for f in REQUIRED
    )
    note = f"intake: {status}"
    if unclear:
        note += f" → {len(questions)} question(s) for the user"
    else:
        level = request.seniority or "any"
        where = request.location_area or COUNTRY_NAMES.get(request.country_code or "", "")
        note += f" → searching '{request.role}' ({level}) in {where}, {request.country_code}"
    if prefs.get("currency") and not explicit_currency:
        note += f" · using saved currency preference {prefs['currency']}"
    if dropped:
        note += f" · ignored details the user never gave: {', '.join(dropped)}"

    if unclear:
        progress = "I need a little more detail before I can search."
    else:
        level = "any level" if (request.seniority or "any") == "any" else request.seniority
        country_name = COUNTRY_NAMES.get(request.country_code or "", "")
        place = ", ".join(x for x in (request.location_area, country_name) if x)
        progress = f"Got it: looking for {level} {request.role} jobs in {place}."
    return {
        "request": request,
        "unclear_fields": unclear,
        "questions": questions if unclear else [],
        "clarify_why": why,
        "notes": [note],
        "progress": [progress],
    }
