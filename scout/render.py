"""Deterministic Markdown rendering of a MarketBrief (no LLM involved)."""

from __future__ import annotations

from typing import Optional

from scout.schemas import MarketBrief, MarketStats


def _money(x: Optional[float], currency: str) -> str:
    return f"{currency} {x:,.0f}" if x is not None else "n/a"


def render_markdown(brief: MarketBrief, stats: Optional[MarketStats] = None) -> str:
    rec = brief.recommendations
    band = rec.salary_band
    lines = [
        f"# Talent market brief: {brief.role} ({brief.seniority}), {brief.location}",
        "",
        f"_Made {brief.generated_at} · based on {brief.run_notes.postings_analysed} job ads · "
        f"How hard to hire: **{brief.hiring_outlook.rating}**_",
        "",
    ]
    if brief.degraded:
        lines += ["> The AI model was unavailable, so this brief was built from the counted numbers only.", ""]
    lines += ["## Summary", "", brief.summary, ""]
    if brief.key_numbers:
        lines += ["## At a glance", "", "| | |", "|---|---|"]
        lines += [f"| {k.label} | **{k.value}** {('· ' + k.detail) if k.detail else ''} |" for k in brief.key_numbers]
        lines.append("")
    lines += ["## How hard is this hire?", "", f"**{brief.hiring_outlook.rating}**: {brief.hiring_outlook.reason}", ""]

    lines += ["## What we found", "", "| # | Finding | How sure | Ads | Example ad ids |",
              "|---|---|---|---|---|"]
    for i, ins in enumerate(brief.insights, 1):
        finding = ins.finding.replace("|", "/")
        lines.append(f"| {i} | {finding} | {ins.confidence} | {ins.postings_behind} | {', '.join(ins.evidence_ids[:3])} |")
    lines += ["", "How sure: High = based on 30 or more ads, Medium = 10 to 29, Low = fewer than 10.", ""]

    lines += ["## Recommendations", "", f"- **Job title:** {rec.job_title}"]
    if band.low is not None:
        lines.append(f"- **Salary band:** {_money(band.low, band.currency)} to {_money(band.high, band.currency)} "
                     f"a year ({band.basis})")
    else:
        lines.append(f"- **Salary band:** not recommended. {band.basis}")
    if brief.currency_note:
        lines.append(f"- **In your preferred currency:** {brief.currency_note}")
    lines.append(f"- **Lead the job description with:** "
                 f"{', '.join(rec.lead_skills) or 'no recommendation: too few ads name the same skill'}")
    if rec.rationale:
        lines.append(f"- **Why:** {rec.rationale}")
    lines.append("")

    notes = brief.run_notes
    lines += ["## How this brief was made", ""]
    if notes.questions_and_answers:
        lines.append("**Questions asked**")
        lines += [f"- Q: {qa.question}  \n  A: {qa.answer}" for qa in notes.questions_and_answers]
    else:
        lines.append("**Questions asked:** none, the request was clear.")
    lines += ["", f"**Job ads:** {notes.postings_fetched} found, {notes.postings_analysed} used", ""]
    if notes.search_attempts:
        lines += ["**Search steps**"] + [f"- {s}" for s in notes.search_attempts] + [""]
    if notes.assumptions:
        lines += ["**What we assumed**"] + [f"- {a}" for a in notes.assumptions] + [""]
    if notes.errors:
        lines += ["**Problems handled along the way**"] + [f"- {e}" for e in notes.errors] + [""]

    if brief.evidence:
        lines += ["## The job ads behind these numbers", "", f"All {len(brief.evidence)} ads used:", "",
                  "| Ad id | Title | Company | Location | Salary listed |", "|---|---|---|---|---|"]
        for e in brief.evidence:
            title = f"[{e.title}]({e.url})" if e.url else e.title
            lines.append(f"| {e.id} | {title.replace('|', '/')} | {e.company.replace('|', '/')} | "
                         f"{e.location.replace('|', '/')} | {e.salary or '-'} |")
        lines.append("")
    return "\n".join(lines)
