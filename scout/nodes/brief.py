"""write_brief: the LLM writes the words; code owns every number, count and confidence tag."""

from __future__ import annotations

import re
from datetime import datetime, timezone

from langchain_core.messages import HumanMessage, SystemMessage

from scout import llm
from scout.analytics import (
    build_facts,
    confidence_for,
    convert,
    FX_AS_OF,
    heuristic_outlook,
    recommended_band,
    title_matches,
)
from scout.config import COUNTRY_CURRENCY, COUNTRY_NAMES
from scout.prompts import BRIEF_SYSTEM, BRIEF_USER
from scout.render import render_markdown
from scout.schemas import (
    BriefDraft,
    EvidencePosting,
    KeyNumber,
    HiringOutlook,
    HiringRequest,
    Insight,
    MarketBrief,
    MarketStats,
    Recommendations,
    RunNotes,
)
from scout.state import ScoutState

_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _numbers(text: str) -> set[str]:
    out = set()
    for raw in _NUM.findall(text or ""):
        n = raw.replace(",", "").rstrip(".")
        out.add(n[:-2] if n.endswith(".0") else n)
    return out


def supported(text: str, allowed: set[str]) -> bool:
    """True if every number in `text` appears in the facts (small counts up to 10 are allowed)."""
    return all(n in allowed or (n.isdigit() and int(n) <= 10) for n in _numbers(text))


def _dimension(key: str) -> str:
    prefix = key.split(".")[0]
    return {"comp": "compensation"}.get(prefix, prefix)


def _fact_insight(key: str, fact: dict) -> Insight:
    return Insight(
        dimension=_dimension(key),
        finding=fact["statement"],
        postings_behind=fact["n"],
        confidence=confidence_for(fact["n"]),
        evidence_ids=fact["evidence_ids"],
    )


def _template_summary(req: HiringRequest, stats: MarketStats, location: str, days: int) -> str:
    # The headline tiles carry the numbers, so the fallback summary does not repeat them.
    level = "" if (req.seniority or "any") == "any" else f"{req.seniority} "
    text = f"This is a snapshot of {level}{req.role} hiring in {location}, built from live job ads."
    s = stats.salary
    if s and s.n_disclosed < 5:
        text += " Few ads list a salary, so treat pay with care."
    if stats.top_skills and stats.top_skills[0].count >= MIN_LEAD_SKILL_POSTINGS:
        text += f" The skill named most often is {stats.top_skills[0].name}."
    return text


_FACT_REFS = re.compile(r"\s*[\[(]\s*(?:demand|comp|skills|competition)\.[^\])]*[\])]")


_SMALL = "two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen " \
         "seventeen eighteen nineteen".split()
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
_ONES = {w: i for i, w in enumerate("one two three four five six seven eight nine".split(), 1)}
_NUMBER_WORD = re.compile(
    rf"\b(?:({'|'.join(_TENS)})(?:[- ]({'|'.join(_ONES)}))?|({'|'.join(_SMALL)}))\b", re.I)


def _digits(text: str) -> str:
    """'Twenty-two employers', 'six of 24 ads, or 25 percent' -> '22 employers', '6 of 24 ads, or 25%'.

    Seen live despite the prompt. Digits matter: the number check can only verify digits.
    """
    def to_digit(m: re.Match) -> str:
        if m.group(3):
            return str(_SMALL.index(m.group(3).lower()) + 2)
        return str(_TENS[m.group(1).lower()] + _ONES.get((m.group(2) or "").lower(), 0))

    text = _NUMBER_WORD.sub(to_digit, text or "")
    return re.sub(r"(\d)\s*per ?cent\b", r"\1%", text, flags=re.I)


def _plain(text: str) -> str:
    """Clean model prose: drop fact keys it sometimes writes ("[demand.volume]"), and use digits for numbers."""
    return _digits(re.sub(r"\s+([.,;])", r"\1", _FACT_REFS.sub("", text or "")).strip())


# Facts already shown in full as headline tiles: a finding that only restates one of these adds nothing.
# (comp.range is not here: the tile shows typical pay, the finding adds the middle-50% range.)
TILE_FACTS = {"demand.volume", "demand.recency"}

# The assessment's three analysis dimensions; every brief covers each one, preferring these facts.
REQUIRED_DIMENSIONS = {"demand": ["demand.employers", "demand.levels"],
                       "compensation": ["comp.range", "comp.disclosure"],
                       "skills": ["skills.top", "skills.coverage"]}


def _key_numbers(stats: MarketStats, days: int) -> list[KeyNumber]:
    """The 'at a glance' row: a few headline numbers straight from the computed stats."""
    n = stats.postings_analysed
    if not n:
        return [KeyNumber(label="Job ads found", value="0", detail=f"from the last {days} days")]
    items = [KeyNumber(label="Job ads found", value=str(n), detail=f"from the last {days} days"),
             KeyNumber(label="Employers hiring", value=str(stats.distinct_employers))]
    if stats.median_age_days is not None:
        items.append(KeyNumber(label="Posted this week", value=f"{stats.share_last_7_days:.0%}",
                               detail=f"typical ad is {stats.median_age_days:.0f} days old"))
    s = stats.salary
    if s and s.n_disclosed >= 3:
        items.append(KeyNumber(label="Typical pay", value=f"{s.currency} {s.median:,.0f}",
                               detail=f"a year, from {s.n_disclosed} ads that list pay"))
    elif s:
        items.append(KeyNumber(label="Ads listing pay", value=f"{s.n_disclosed} of {n}",
                               detail="too few to show typical pay"))
    top = next((k for k in stats.top_skills if k.count >= MIN_LEAD_SKILL_POSTINGS), None)
    if top:
        items.append(KeyNumber(label="Most named skill", value=top.name, detail=f"in {top.count} of {n} ads"))
    else:
        items.append(KeyNumber(label="Ads naming skills", value=f"{stats.postings_naming_skills} of {n}",
                               detail="most ads name no tools"))
    return items


MIN_LEAD_SKILL_POSTINGS = 3


def _job_title(proposed: str, req, plan) -> str:
    """Use the model's title only if it reads like a job title for this role; else the plan's main title."""
    fallback = plan.title_variants[0] if plan else (req.role or "n/a")
    title = re.sub(r"\s+", " ", (proposed or "").strip())
    looks_like_title = (
        0 < len(title.split()) <= 6
        and not re.search(r"brief|market|—|–|:|\(|\s-\s", title, re.I)
        and not (req.location_area and req.location_area.split(",")[0].strip().lower() in title.lower())
        and (not req.role or title_matches(title, [req.role]))
    )
    return title if looks_like_title else fallback


def write_brief(state: ScoutState) -> dict:
    req: HiringRequest = state.get("request") or HiringRequest(raw=state.get("raw_input", ""))
    plan = state.get("plan")
    stats: MarketStats = state.get("stats") or MarketStats(postings_fetched=len(state.get("postings", [])))
    country = (plan.country if plan else req.country_code) or ""
    location = ", ".join(x for x in [plan.where if plan else req.location_area,
                                      COUNTRY_NAMES.get(country, country)] if x) or "unknown location"
    days = plan.max_days_old if plan else 30
    local_currency = COUNTRY_CURRENCY.get(country, req.currency or "USD")
    errors = list(state.get("errors", []))
    notes: list[str] = []

    facts = build_facts(stats, req, days) if stats.postings_analysed else {}
    allowed = set().union(*(_numbers(f["statement"]) for f in facts.values())) if facts else set()
    degraded = False

    if not stats.postings_analysed:
        reason = ("No current ads matched after broadening; the role may be very niche or rarely advertised "
                  "here. Directional only.") if plan else "The request could not be clarified enough to search."
        summary = (f"No matching job ads were found for {req.role or 'this role'} in {location}. "
                   "There is not enough evidence for a market view; see how this brief was made.")
        insights = [Insight(dimension="demand", finding=f"0 matching job ads in {location}", postings_behind=0,
                            confidence="Low")]
        rating, title, lead, rationale = "Hard to fill", req.role or "n/a", [], reason
    else:
        # A skill can lead the job description only if enough ads actually name it.
        known_skills = {k.name.lower(): k.name for k in stats.top_skills if k.count >= MIN_LEAD_SKILL_POSTINGS}
        caveats = "\n".join(f"- {x}" for x in (state.get("assumptions", []) + errors)[:12]) or "- none"
        facts_text = "\n".join(f"{k}: {f['statement']} [n = {f['n']}]" for k, f in facts.items())
        try:
            draft = llm.structured_call(
                BriefDraft,
                [
                    SystemMessage(content=BRIEF_SYSTEM),
                    HumanMessage(content=BRIEF_USER.format(role=req.role, level=req.seniority or "any",
                                                           location=location, caveats=caveats, facts=facts_text)),
                ],
                effort="medium",
            )
            insights, dropped, used = [], 0, set()
            for d in draft.insights:
                keys = [k for k in d.fact_keys if k in facts]
                d.finding = _plain(d.finding)
                if not keys or not supported(d.finding, allowed):
                    dropped += 1
                    continue
                if set(keys) <= used | TILE_FACTS or len(insights) >= 5:  # nothing repeats; keep it short
                    continue
                used |= set(keys)
                if not re.search(r"\d", d.finding):  # a finding with no number: state the fact itself
                    d.finding = facts[keys[0]]["statement"]
                n = min(facts[k]["n"] for k in keys)  # an insight is only as strong as its weakest fact
                ids = list(dict.fromkeys(i for k in keys for i in facts[k]["evidence_ids"]))[:5]
                insights.append(Insight(dimension=d.dimension, finding=d.finding, postings_behind=n,
                                        confidence=confidence_for(n), evidence_ids=ids))
            if dropped:
                notes.append(f"dropped {dropped} insight(s) citing numbers or facts not in the data")
            covered = {i.dimension for i in insights}
            for dim, preferred in REQUIRED_DIMENSIONS.items():  # top up any dimension the model left out
                key = next((k for k in preferred if k in facts and k not in used), None)
                if dim not in covered and key:
                    insights.append(_fact_insight(key, facts[key]))
                    used.add(key)
                    covered.add(dim)

            draft_summary, draft_reason = _plain(draft.summary), _plain(draft.outlook_reason)
            if supported(draft_summary, allowed):
                summary = draft_summary
            else:
                summary = _template_summary(req, stats, location, days)
                notes.append("summary replaced: it quoted a number not in the facts")
            if supported(draft_reason, allowed):
                rating, reason = draft.outlook_rating, draft_reason
            else:
                rating, reason = heuristic_outlook(stats)
            title = _job_title(draft.recommended_title, req, plan)
            lead = [known_skills[s.lower()] for s in draft.lead_skills if s.lower() in known_skills][:6]
            lead = lead or [k.name for k in stats.top_skills if k.count >= MIN_LEAD_SKILL_POSTINGS][:5]
            rationale = _plain(draft.recommendation_rationale)
        except (llm.LLMUnavailable, llm.StructuredOutputError) as exc:
            degraded = True
            errors.append(f"write_brief: {str(exc)[:160]}; brief built from the computed stats only")
            insights = [_fact_insight(k, f) for k, f in facts.items() if not k.startswith("skills.")][:5]
            rating, reason = heuristic_outlook(stats)
            summary = _template_summary(req, stats, location, days)
            title = plan.title_variants[0] if plan else (req.role or "n/a")
            lead = [k.name for k in stats.top_skills if k.count >= MIN_LEAD_SKILL_POSTINGS][:5]
            rationale = "Lead with the most frequently requested skills; pay band from disclosed salaries."

    band = recommended_band(stats, rating)
    currency_note = None
    if req.currency and req.currency != local_currency and band.low is not None:
        lo, hi = convert(band.low, local_currency, req.currency), convert(band.high, local_currency, req.currency)
        if lo is not None and hi is not None:
            currency_note = (f"Approximately {req.currency} {lo:,.0f} to {hi:,.0f} a year at fixed {FX_AS_OF} "
                             f"rates; check live rates before quoting.")

    analysed = set(stats.analysed_ids)
    evidence = []
    for p in state.get("postings", []):
        if p.id in analysed:
            evidence.append(EvidencePosting(
                id=p.id, title=p.title, company=p.company, location=p.location, created=p.created,
                salary=p.salary_text, url=p.url,
            ))

    brief = MarketBrief(
        role=req.role or req.raw,
        location=location,
        seniority=req.seniority or "any",
        generated_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        summary=summary,
        key_numbers=_key_numbers(stats, days),
        insights=insights,
        recommendations=Recommendations(job_title=title, salary_band=band, lead_skills=lead, rationale=rationale),
        hiring_outlook=HiringOutlook(rating=rating, reason=reason),
        run_notes=RunNotes(
            questions_and_answers=state.get("qa_log", []),
            postings_fetched=stats.postings_fetched,
            postings_analysed=stats.postings_analysed,
            search_attempts=state.get("plan_history", []),
            assumptions=state.get("assumptions", []),
            errors=errors,
        ),
        currency_note=currency_note,
        evidence=evidence,
        degraded=degraded,
    )
    note = f"write_brief: outlook {rating}; {len(insights)} insights from {stats.postings_analysed} postings"
    if notes:
        note += f"; {'; '.join(notes)}"
    done = ("Your market brief is ready." if stats.postings_analysed
            else "I could not find enough ads for a full brief; here is what I found.")
    return {"brief": brief, "brief_markdown": render_markdown(brief, stats), "notes": [note], "progress": [done]}
