"""Pydantic models.

Two kinds live here:
- LLM-facing schemas (suffix-free, documented with Field descriptions) that the model
  must fill through structured output.
- Internal / output models that code builds. The final MarketBrief is assembled by code
  so that every number and confidence tag comes from computed stats, not from the LLM.
"""

from __future__ import annotations

import re
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator

Seniority = Literal["intern", "junior", "mid", "senior", "lead", "any"]
PostingLevel = Literal["intern", "junior", "mid", "senior", "lead", "unspecified"]
FieldState = Literal["clear", "vague", "missing"]
Confidence = Literal["High", "Medium", "Low"]
OutlookRating = Literal["Favourable", "Competitive", "Hard to fill"]
EmploymentType = Literal["any", "permanent", "contract", "full_time", "part_time"]
WorkMode = Literal["any", "remote", "hybrid", "onsite"]

# ---------------------------------------------------------------- LLM-facing: intake


class FieldCheck(BaseModel):
    status: FieldState = Field(description="clear, vague (answered but not specific enough) or missing")
    reason: str = Field(description="One short sentence: why it is clear, or what is still unclear")


class IntakeAssessment(BaseModel):
    """The model's reading of the hiring request plus all clarifying answers so far."""

    # Verdicts first, then the values: Nemotron otherwise tends to write "clear — ..." into the role.
    role_check: FieldCheck
    location_check: FieldCheck
    seniority_check: FieldCheck
    role: Optional[str] = Field(
        None, description="Specific job title only, without level words, e.g. 'Data Analyst', 'Civil Engineer'. "
                          "Never put the clear/vague/missing status here."
    )
    location_area: Optional[str] = Field(
        None, description="City, region or state to search, e.g. 'Bangalore', 'Texas'. Empty for whole country."
    )
    country_code: Optional[str] = Field(
        None, description="Two-letter lowercase country code, e.g. 'in', 'us', 'gb'"
    )
    seniority: Optional[Seniority] = Field(
        None, description="Requested experience level. 'any' only if the user explicitly said any level is fine."
    )
    work_mode: WorkMode = "any"
    employment_type: EmploymentType = "any"
    budget_amount: Optional[float] = Field(None, description="Salary budget ONLY if the user wrote one; else null")
    budget_period: Optional[Literal["annual", "monthly", "hourly"]] = None
    openings: Optional[int] = Field(None, description="Number of people to hire ONLY if the user wrote it; else null")
    must_have_skills: list[str] = Field(
        default_factory=list, description="Skills the user explicitly required. Empty if none were written."
    )
    industry: Optional[str] = None
    currency: Optional[str] = Field(None, description="ISO currency code if the user asked for one, else empty")
    questions: list[str] = Field(
        default_factory=list,
        description="1-3 short questions, only for fields that are not clear. Offer concrete options.",
    )

    @field_validator("role", "location_area")
    @classmethod
    def _not_a_status_word(cls, value: Optional[str]) -> Optional[str]:
        # Seen from Nemotron: role "clear — Data Analyst", location "clear". Rejecting it here sends
        # the error back to the model through structured_call's retry.
        if value and re.match(r"^\s*(clear|vague|missing)\s*([—–:\-]|$)", value, re.I):
            raise ValueError("must be the actual job title or place, not the clear/vague/missing status")
        return value

    @field_validator("industry", "currency", mode="before")
    @classmethod
    def _placeholder_is_empty(cls, value: Any) -> Any:
        if isinstance(value, str) and value.strip().lower() in {"", "any", "none", "n/a", "na", "null", "unknown"}:
            return None
        return value


# ---------------------------------------------------------------- LLM-facing: planning


class SearchPlanDraft(BaseModel):
    title_variants: list[str] = Field(
        description="2-4 job titles employers actually use for this role at this level, most common first"
    )
    exclude_terms: list[str] = Field(
        default_factory=list,
        description="Words that mark a conflicting seniority level or a different profession",
    )
    rationale: str = Field(description="One sentence on why these titles")


# ---------------------------------------------------------------- LLM-facing: analysis


class PostingAnalysis(BaseModel):
    id: str
    relevant: bool = Field(description="True if the posting is really for the requested role")
    seniority: PostingLevel = Field(description="Level from the title and text (e.g. '5+ years' = senior)")
    skills: list[str] = Field(
        default_factory=list,
        description="Up to 10 concrete skills/tools/qualifications required, canonical names (PostgreSQL, not Postgres)",
    )


class BatchAnalysis(BaseModel):
    postings: list[PostingAnalysis]


class SkillGroup(BaseModel):
    canonical: str = Field(description="The standard name for this skill")
    variants: list[str] = Field(description="Every input name that means the same skill, including the canonical one")


class SkillGroups(BaseModel):
    groups: list[SkillGroup]


# ---------------------------------------------------------------- LLM-facing: brief


class InsightDraft(BaseModel):
    dimension: Literal["demand", "compensation", "skills", "competition"]
    finding: str = Field(description="ONE short sentence (at most 15 words) saying what the fact means for the "
                                     "hirer, with its key number as digits. No lists of names.")
    fact_keys: list[str] = Field(description="Keys of the facts this finding is based on")


class BriefDraft(BaseModel):
    summary: str = Field(description="2-3 short sentences: the big picture and what the hirer should do. Avoid "
                                     "numbers: the headline tiles already show them.")
    insights: list[InsightDraft] = Field(description="3-5 insights, each about a different fact; never repeat "
                                                     "a point made by another insight or the summary")
    recommended_title: str = Field(description="The job title to advertise under")
    lead_skills: list[str] = Field(description="3-6 skills to lead the job description with, taken from the facts")
    recommendation_rationale: str
    outlook_rating: OutlookRating
    outlook_reason: str = Field(description="One line, citing the signals")


# ---------------------------------------------------------------- internal models


class QA(BaseModel):
    question: str
    answer: str


class HiringRequest(BaseModel):
    raw: str
    role: Optional[str] = None
    location_area: Optional[str] = None
    country_code: Optional[str] = None
    seniority: Optional[Seniority] = None
    work_mode: WorkMode = "any"
    employment_type: EmploymentType = "any"
    currency: Optional[str] = None
    budget_amount: Optional[float] = None
    budget_period: Optional[Literal["annual", "monthly", "hourly"]] = None
    openings: Optional[int] = None
    must_have_skills: list[str] = Field(default_factory=list)
    industry: Optional[str] = None


class SearchPlan(BaseModel):
    title_variants: list[str]
    country: str
    where: str = ""
    max_days_old: int = 30
    target_postings: int = 150
    exclude_terms: list[str] = Field(default_factory=list)
    employment_type: EmploymentType = "any"
    allowed_levels: list[str] = Field(default_factory=list)
    rationale: str = ""


SalaryPeriod = Literal["hour", "day", "week", "month", "year"]


class Posting(BaseModel):
    id: str
    title: str
    company: str = "Unknown"
    location: str = ""
    created: Optional[str] = None  # when the ad was posted or last updated
    salary_text: Optional[str] = None  # pay exactly as the ad states it
    salary_min: Optional[float] = None  # parsed from salary_text, in the local currency
    salary_max: Optional[float] = None
    salary_period: Optional[SalaryPeriod] = None  # None: the ad does not say
    job_type: Optional[str] = None  # e.g. "Full-time", "Contract"
    source: Optional[str] = None  # the job board the ad came from
    description: str = ""
    url: Optional[str] = None


class SalaryStats(BaseModel):
    currency: str
    period: Literal["annual"] = "annual"
    n_disclosed: int = 0  # pay stated and usable
    n_unusable: int = 0  # pay stated but unreadable or in another currency
    n_missing: int = 0  # no pay stated
    disclosure_share: float = 0.0
    median: Optional[float] = None
    p25: Optional[float] = None
    p75: Optional[float] = None
    conversions: dict[str, int] = Field(default_factory=dict)  # e.g. {"hourly": 3, "monthly": 5}
    period_inferred: int = 0  # figures with no stated period, read from their size
    evidence_ids: list[str] = Field(default_factory=list)


class CountItem(BaseModel):
    name: str
    count: int
    share: float
    evidence_ids: list[str] = Field(default_factory=list)


class MarketStats(BaseModel):
    source_total_matches: Optional[int] = None  # the jobs API's own count for the main query
    postings_fetched: int = 0
    postings_analysed: int = 0
    excluded_other_level: int = 0
    excluded_irrelevant: int = 0
    explicit_level_matches: int = 0
    unspecified_level: int = 0
    level_mix: dict[str, int] = Field(default_factory=dict)  # every fetched posting
    analysed_levels: dict[str, int] = Field(default_factory=dict)  # only the postings analysed
    share_last_7_days: float = 0.0
    share_last_30_days: float = 0.0
    median_age_days: Optional[float] = None
    distinct_employers: int = 0
    top_employers: list[CountItem] = Field(default_factory=list)
    salary: Optional[SalaryStats] = None
    top_skills: list[CountItem] = Field(default_factory=list)
    postings_naming_skills: int = 0  # analysed ads whose text names at least one concrete skill
    must_have_coverage: list[CountItem] = Field(default_factory=list)
    budget_percentile: Optional[float] = None
    analysed_ids: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------- final output


class Insight(BaseModel):
    dimension: str
    finding: str
    postings_behind: int
    confidence: Confidence
    evidence_ids: list[str] = Field(default_factory=list)


class SalaryBand(BaseModel):
    low: Optional[float] = None
    high: Optional[float] = None
    currency: str
    period: Literal["annual"] = "annual"
    basis: str = ""


class Recommendations(BaseModel):
    job_title: str
    salary_band: SalaryBand
    lead_skills: list[str]
    rationale: str = ""


class HiringOutlook(BaseModel):
    rating: OutlookRating
    reason: str


class RunNotes(BaseModel):
    questions_and_answers: list[QA] = Field(default_factory=list)
    postings_fetched: int = 0
    postings_analysed: int = 0
    search_attempts: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


class EvidencePosting(BaseModel):
    id: str
    title: str
    company: str
    location: str = ""
    created: Optional[str] = None
    salary: Optional[str] = None
    url: Optional[str] = None


class KeyNumber(BaseModel):
    """One headline number for the 'at a glance' row, computed by code."""

    label: str
    value: str
    detail: str = ""


class MarketBrief(BaseModel):
    role: str
    location: str
    seniority: str
    generated_at: str
    summary: str
    key_numbers: list[KeyNumber] = Field(default_factory=list)
    insights: list[Insight]
    recommendations: Recommendations
    hiring_outlook: HiringOutlook
    run_notes: RunNotes
    currency_note: Optional[str] = None
    evidence: list[EvidencePosting] = Field(default_factory=list, description="Every posting behind the numbers")
    degraded: bool = Field(False, description="True if the LLM failed and this brief was built from stats alone")
