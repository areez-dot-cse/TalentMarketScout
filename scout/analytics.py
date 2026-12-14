"""Pure-Python analysis. Every number in the brief is computed here, never by the LLM.

All functions are deterministic and side-effect free, so they are unit-tested directly.
"""

from __future__ import annotations

import re
import statistics
from collections import Counter
from datetime import datetime, timezone
from typing import Iterable, Optional

from scout.schemas import (
    CountItem,
    HiringRequest,
    MarketStats,
    Posting,
    SalaryBand,
    SalaryStats,
)

LEVELS = ["intern", "junior", "mid", "senior", "lead"]

# ------------------------------------------------------------------ dedupe and relevance


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def dedupe(postings: Iterable[Posting]) -> list[Posting]:
    """Drop repeats: same posting id, or the same title + company + location (reposts)."""
    seen_ids: set[str] = set()
    seen_keys: set[tuple[str, str, str]] = set()
    out: list[Posting] = []
    for p in postings:
        key = (_norm(p.title), _norm(p.company), _norm(p.location))
        if p.id in seen_ids or key in seen_keys:
            continue
        seen_ids.add(p.id)
        seen_keys.add(key)
        out.append(p)
    return out


_STOP = {
    "a", "an", "and", "the", "of", "for", "in", "to", "with", "or", "at", "on", "&",
    # level words are not part of the role itself
    "senior", "sr", "snr", "junior", "jr", "lead", "principal", "staff", "head", "mid",
    "level", "entry", "graduate", "intern", "internship", "trainee", "associate", "ii", "iii",
}


def core_tokens(text: str) -> set[str]:
    return {t for t in _norm(text).split() if t not in _STOP}


def title_matches(title: str, variants: Iterable[str]) -> bool:
    """True if the title contains every core word of at least one title variant."""
    words = set(_norm(title).split())
    for v in variants:
        core = core_tokens(v)
        if core and core <= words:
            return True
    return False


# ------------------------------------------------------------------ seniority

_LEVEL_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("intern", re.compile(r"\b(intern|internship|trainee|apprentice)\b")),
    ("lead", re.compile(r"\b(lead|principal|staff|head of|director)\b")),
    ("senior", re.compile(r"\b(senior|sr|snr)\b")),
    ("junior", re.compile(r"\b(junior|jr|graduate|entry level|fresher)\b")),
    ("mid", re.compile(r"\b(mid level|midlevel|intermediate|ii)\b")),
]
_YEARS = re.compile(r"(\d{1,2})\s*\+?\s*(?:-|to)?\s*(?:\d{1,2})?\s*(?:years|yrs)")


def years_to_level(years: int) -> str:
    """Minimum years of experience -> level band (0-2 junior, 3-4 mid, 5-8 senior, 9+ lead)."""
    if years <= 2:
        return "junior"
    if years <= 4:
        return "mid"
    if years <= 8:
        return "senior"
    return "lead"


def title_level(title: str, description: str = "") -> str:
    """Level from the title; falls back to 'N+ years' in the description; else unspecified."""
    text = _norm(title)
    for level, pattern in _LEVEL_PATTERNS:
        if pattern.search(text):
            return level
    match = _YEARS.search((description or "").lower())
    if match:
        return years_to_level(int(match.group(1)))
    return "unspecified"


def allowed_levels(requested: Optional[str], include_adjacent: bool = False) -> set[str]:
    """Levels whose postings count towards the brief. 'unspecified' postings are kept."""
    if not requested or requested == "any":
        return set(LEVELS) | {"unspecified"}
    allowed = {requested, "unspecified"}
    if include_adjacent and requested in LEVELS:
        i = LEVELS.index(requested)
        allowed |= {LEVELS[j] for j in (i - 1, i + 1) if 0 <= j < len(LEVELS)}
    return allowed


# ------------------------------------------------------------------ batching


def estimate_tokens(p: Posting) -> int:
    """Rough token count of one posting as sent to the model (about 4 characters per token)."""
    return (len(p.title) + len(p.company) + len(p.description)) // 4 + 20


_VENDORS = {"microsoft", "ms", "google", "amazon", "apache", "adobe", "oracle", "ibm", "sap", "salesforce"}


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9+#]+", (text or "").lower())


def skill_in_text(skill: str, text: str) -> bool:
    """Does the ad's own text actually mention this skill?

    Seen live: the batch model gave most Bangalore ads SQL, Tableau and Power BI when only a
    handful mentioned them. Matching is deliberately simple and errs towards dropping a skill.
    """
    words = _words(text)
    joined, vocab = " ".join(words), set(words)
    tokens = _words(skill)
    if not tokens:
        return False

    def has(phrase_tokens: list[str]) -> bool:
        phrase = " ".join(phrase_tokens)
        return bool(phrase) and re.search(rf"(?<![a-z0-9+#]){re.escape(phrase)}(?![a-z0-9+#])", joined) is not None

    if has(tokens) or "".join(tokens) in vocab:  # "Power BI", "PowerBI", "Node.js" / "NodeJS"
        return True
    core = [t for t in tokens if t not in _VENDORS]
    if core and core != tokens and has(core):  # "Microsoft Excel" when the ad says "Excel"
        return True
    if len(tokens) >= 2 and "".join(t[0] for t in tokens) in vocab:  # "Amazon Web Services" when the ad says "AWS"
        return True
    if len(tokens) == 1 and len(tokens[0]) >= 6:  # "Postgres" / "PostgreSQL", either way round
        t = tokens[0]
        return any(w.startswith(t) or (len(w) >= 6 and t.startswith(w)) for w in vocab)
    return False


def next_batch(postings: list[Posting], cursor: int, budget: int) -> tuple[list[Posting], int]:
    """Take postings from `cursor` until the token budget is full (at least one posting)."""
    batch: list[Posting] = []
    used = 0
    i = cursor
    while i < len(postings):
        cost = estimate_tokens(postings[i])
        if batch and used + cost > budget:
            break
        batch.append(postings[i])
        used += cost
        i += 1
    return batch, i


# ------------------------------------------------------------------ salary

# (hourly ceiling, monthly ceiling): with no stated period, a value below the first is
# taken as hourly and below the second as monthly.
_PERIOD_CEILINGS: dict[str, tuple[float, float]] = {
    "USD": (150, 8_000), "GBP": (150, 8_000), "EUR": (150, 8_000), "CAD": (150, 8_000),
    "AUD": (150, 8_000), "NZD": (150, 8_000), "SGD": (150, 8_000), "CHF": (150, 8_000),
    "INR": (1_500, 100_000), "MXN": (500, 100_000), "BRL": (300, 30_000),
    "PLN": (300, 40_000), "ZAR": (1_000, 150_000),
}
HOURS_PER_YEAR = 2080
_PER_YEAR = {"hour": HOURS_PER_YEAR, "day": 260, "week": 52, "month": 12, "year": 1}
_KIND = {"hour": "hourly", "day": "daily", "week": "weekly", "month": "monthly", "year": "annual"}


def annualize(value: float, currency: str, period: Optional[str] = None) -> tuple[float, str]:
    """Return (annual value, kind). Use the stated period if there is one, else per-currency thresholds."""
    if period in _PER_YEAR:
        return value * _PER_YEAR[period], _KIND[period]
    hourly_max, monthly_max = _PERIOD_CEILINGS.get(currency, (150, 8_000))
    if value < hourly_max:
        return value * HOURS_PER_YEAR, "hourly"
    if value < monthly_max:
        return value * 12, "monthly"
    return value, "annual"


def posting_salary(p: Posting) -> Optional[float]:
    """Stated pay as a single number (midpoint of the range), or None."""
    lo, hi = p.salary_min, p.salary_max
    if lo and hi:
        return (lo + hi) / 2
    return lo or hi or None


# Pay text such as "₹6,00,000 - ₹9,00,000 a year", "$25 - $30 an hour", "12 LPA" or "40k".
_CODES = {"USD", "EUR", "GBP", "INR", "CAD", "AUD", "NZD", "SGD", "CHF", "MXN", "BRL", "PLN", "ZAR"}
_SYMBOLS = {"₹": "INR", "rs": "INR", "£": "GBP", "€": "EUR", "zł": "PLN", "r$": "BRL", "chf": "CHF"}
_DOLLAR_CURRENCIES = {"USD", "CAD", "AUD", "NZD", "SGD", "MXN"}
_NUMBER = re.compile(
    r"(\d+(?:[.,\s\u00a0]\d+)*)\s*(k\b|lakhs?\b|lacs?\b|lpa\b|l\b|cr\b|crores?\b|m\b)?", re.I
)
_MULTIPLIER = {"k": 1e3, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5, "lpa": 1e5, "l": 1e5,
               "cr": 1e7, "crore": 1e7, "crores": 1e7, "m": 1e6}
_PERIODS = [
    ("hour", r"\bhour|\bhr\b|/h\b|hourly"),
    ("day", r"\bper day|\ba day|/day|\bdaily"),
    ("week", r"\bweek|/wk\b|weekly"),
    ("month", r"\bmonth|/mo\b|monthly|\bp\.?m\.?(?![a-z])"),
    ("year", r"\byear|annum|annual|\bp\.?a\.?(?![a-z])|\blpa\b|/yr\b|\byr\b"),
]


def _to_number(token: str) -> Optional[float]:
    t = token.replace("\u00a0", " ").strip()
    if re.fullmatch(r"\d+,\d{2}", t):  # decimal comma: "12,50"
        t = t.replace(",", ".")
    t = re.sub(r"(?<=\d)[ ,](?=\d)", "", t)  # 6,00,000 / 40 000 -> 600000 / 40000
    if re.fullmatch(r"\d{1,3}(\.\d{3})+", t):  # 40.000 -> 40000
        t = t.replace(".", "")
    try:
        return float(t)
    except ValueError:
        return None


def numbers_in(text: str) -> list[float]:
    """Every number in free text, with k/lakh/crore/m units applied: "12 LPA, 3 roles" -> [1200000, 3]."""
    out = []
    for number, unit in _NUMBER.findall(text or ""):
        value = _to_number(number)
        if value is not None:
            out.append(value * _MULTIPLIER.get((unit or "").lower(), 1))
    return out


def parse_salary(text: Optional[str], local_currency: str) -> Optional[dict]:
    """Read pay text into {salary_min, salary_max, salary_period, currency}.

    Returns None when there is no usable number, or when the pay is stated in a different
    currency from the market's own (it would not be comparable).
    """
    if not text or not re.search(r"\d", text):
        return None
    low = text.lower()

    currency = None
    for code in _CODES:
        if re.search(rf"\b{code.lower()}\b", low):
            currency = code
            break
    if currency is None:
        for sym, code in _SYMBOLS.items():
            if sym in low:
                currency = code
                break
    if currency is None and "$" in low:
        currency = local_currency if local_currency in _DOLLAR_CURRENCIES else "USD"
    if currency and currency != local_currency:
        return None

    pairs = [(v, (unit or "").lower()) for number, unit in _NUMBER.findall(text)
             if (v := _to_number(number)) is not None and v > 0]
    # Range shorthand: in "8-12 lakhs" or "90-120k" the unit belongs to both ends.
    if len(pairs) >= 2 and pairs[1][1] and not pairs[0][1] and pairs[0][0] <= pairs[1][0]:
        pairs[0] = (pairs[0][0], pairs[1][1])
    values = [v * _MULTIPLIER.get(unit, 1) for v, unit in pairs]
    if not values:
        return None

    period = next((name for name, pattern in _PERIODS if re.search(pattern, low)), None)
    lo, hi = min(values[:2]), max(values[:2])
    if re.search(r"\bup to\b|\bmax", low) and len(values) == 1:
        lo = None
    if re.search(r"\bfrom\b|\bmin|\+", low) and len(values) == 1:
        hi = None
    return {"salary_min": lo, "salary_max": hi, "salary_period": period, "currency": currency or local_currency}


def percentile(values: list[float], pct: float) -> Optional[float]:
    """Linear-interpolated percentile (0-100) of a list."""
    if not values:
        return None
    data = sorted(values)
    k = (len(data) - 1) * pct / 100
    f, c = int(k), min(int(k) + 1, len(data) - 1)
    return data[f] + (data[c] - data[f]) * (k - f)


def salary_stats(postings: list[Posting], currency: str) -> SalaryStats:
    annual: list[float] = []
    evidence: list[str] = []
    s = SalaryStats(currency=currency)
    for p in postings:
        value = posting_salary(p)
        if value is None:
            if p.salary_text:
                s.n_unusable += 1
            else:
                s.n_missing += 1
            continue
        yearly, kind = annualize(value, currency, p.salary_period)
        if kind != "annual":
            s.conversions[kind] = s.conversions.get(kind, 0) + 1
        if p.salary_period is None:
            s.period_inferred += 1
        annual.append(yearly)
        evidence.append(p.id)
    s.n_disclosed = len(annual)
    s.disclosure_share = round(len(annual) / len(postings), 3) if postings else 0.0
    if annual:
        s.median = round(statistics.median(annual), -2)
        s.p25 = round(percentile(annual, 25) or 0, -2)
        s.p75 = round(percentile(annual, 75) or 0, -2)
    s.evidence_ids = evidence[:5]
    return s


def percentile_rank(values: list[float], x: float) -> float:
    if not values:
        return 0.0
    return round(100 * sum(v <= x for v in values) / len(values), 1)


# Approximate static rates per 1 USD, used ONLY to show an extra converted figure when the
# user prefers a different currency. All stats stay in the posting's own currency.
FX_AS_OF = "2026-12"
USD_RATES: dict[str, float] = {
    "USD": 1.0, "EUR": 0.87, "GBP": 0.75, "INR": 86.0, "CAD": 1.38, "AUD": 1.52, "NZD": 1.68,
    "SGD": 1.30, "CHF": 0.80, "MXN": 18.5, "BRL": 5.5, "PLN": 3.7, "ZAR": 18.0,
}


def convert(amount: Optional[float], frm: str, to: str) -> Optional[float]:
    if amount is None or frm not in USD_RATES or to not in USD_RATES:
        return None
    return amount / USD_RATES[frm] * USD_RATES[to]


# ------------------------------------------------------------------ recency


def days_old(created: Optional[str], now: datetime) -> Optional[float]:
    if not created:
        return None
    try:
        dt = datetime.fromisoformat(created.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return max(0.0, (now - dt).total_seconds() / 86400)


# ------------------------------------------------------------------ stats


def _top(counter: Counter, total: int, evidence: dict[str, list[str]], n: int) -> list[CountItem]:
    return [
        CountItem(name=name, count=count, share=round(count / total, 3) if total else 0.0,
                  evidence_ids=evidence.get(name, [])[:3])
        for name, count in counter.most_common(n)
    ]


_JOB_NOUNS = {"engineer", "engineers", "developer", "developers", "analyst", "analysts", "manager", "scientist",
              "designer", "architect", "consultant", "specialist", "administrator", "intern", "executive",
              "associate", "officer", "lead", "programmer", "technician"}


def _is_job_title(name: str) -> bool:
    """'Full-Stack Engineer' or 'Data Analyst' is a role, not a skill (seen live as a 'most named skill')."""
    words = _norm(name).split()
    return len(words) >= 2 and words[-1] in _JOB_NOUNS


def compute_stats(
    postings: list[Posting],
    analyses: dict[str, dict],
    request: HiringRequest,
    currency: str,
    levels_allowed: set[str],
    skill_map: Optional[dict[str, str]] = None,
    source_total: Optional[int] = None,
    now: Optional[datetime] = None,
) -> MarketStats:
    """Filter to relevant, level-matching postings and compute every number in the brief.

    `analyses` maps posting id -> {"relevant": bool, "seniority": str, "skills": [str]} from the
    batch LLM calls. Postings without an analysis fall back to the title-based level.
    """
    now = now or datetime.now(timezone.utc)
    skill_map = skill_map or {}
    stats = MarketStats(postings_fetched=len(postings), source_total_matches=source_total)

    kept: list[Posting] = []
    level_mix: Counter = Counter()
    for p in postings:
        a = analyses.get(p.id, {})
        level = a.get("seniority") or title_level(p.title, p.description)
        level_mix[level] += 1
        if a and not a.get("relevant", True):
            stats.excluded_irrelevant += 1
            continue
        if level not in levels_allowed:
            stats.excluded_other_level += 1
            continue
        if level == "unspecified":
            stats.unspecified_level += 1
        else:
            stats.explicit_level_matches += 1
        kept.append(p)
        stats.analysed_levels[level] = stats.analysed_levels.get(level, 0) + 1

    stats.level_mix = dict(level_mix)
    stats.postings_analysed = len(kept)
    stats.analysed_ids = [p.id for p in kept]
    total = len(kept)
    if not total:
        stats.salary = SalaryStats(currency=currency)
        return stats

    # Demand and recency
    ages = [d for d in (days_old(p.created, now) for p in kept) if d is not None]
    if ages:
        stats.share_last_7_days = round(sum(a <= 7 for a in ages) / len(ages), 3)
        stats.share_last_30_days = round(sum(a <= 30 for a in ages) / len(ages), 3)
        stats.median_age_days = round(statistics.median(ages), 1)

    employers: Counter = Counter()
    employer_ids: dict[str, list[str]] = {}
    for p in kept:
        if p.company and p.company != "Unknown":
            employers[p.company] += 1
            employer_ids.setdefault(p.company, []).append(p.id)
    stats.distinct_employers = len(employers)
    stats.top_employers = _top(employers, total, employer_ids, 5)

    # Compensation
    stats.salary = salary_stats(kept, currency)

    # Skills: counted once per posting, variants merged through skill_map. An employer's name is not a
    # skill (seen live: "Cloudflare" extracted from Cloudflare's own ads).
    employer_names = {_norm(p.company) for p in postings if p.company and p.company != "Unknown"}
    employer_names |= {_norm(re.sub(r",?\s*(inc|llc|ltd|limited|corp|corporation|co)\.?$", "", p.company, flags=re.I))
                       for p in postings if p.company}
    role_tokens = core_tokens(request.role or "")
    skills: Counter = Counter()
    skill_ids: dict[str, list[str]] = {}
    for p in kept:
        names = {canonical_skill(s, skill_map) for s in analyses.get(p.id, {}).get("skills", [])}
        # Neither an employer's name nor the job title itself is a skill
        # (seen live: "Cloudflare", "Senior Software Engineer" and "Full Stack Software Engineer" for a
        # software engineer search). A name containing the whole role is a job title, not a skill.
        names = {n for n in names if n and _norm(n) not in employer_names
                 and not (role_tokens and role_tokens <= core_tokens(n)) and not _is_job_title(n)}
        for name in names:
            skills[name] += 1
            skill_ids.setdefault(name, []).append(p.id)
    stats.top_skills = _top(skills, total, skill_ids, 15)
    stats.postings_naming_skills = len({i for ids in skill_ids.values() for i in ids})

    # Must-have skills: how common are they in this market?
    coverage = []
    for must in request.must_have_skills:
        target = canonical_skill(must, skill_map).lower()
        ids = [
            p.id for p in kept
            if target in {canonical_skill(s, skill_map).lower() for s in analyses.get(p.id, {}).get("skills", [])}
            or target in p.description.lower()
        ]
        coverage.append(CountItem(name=must, count=len(ids), share=round(len(ids) / total, 3), evidence_ids=ids[:3]))
    stats.must_have_coverage = coverage

    # Budget vs market
    if request.budget_amount and stats.salary.n_disclosed:
        budget = request.budget_amount
        if request.budget_period == "hourly":
            budget *= HOURS_PER_YEAR
        elif request.budget_period == "monthly":
            budget *= 12
        values = [annualize(posting_salary(p), currency, p.salary_period)[0] for p in kept
                  if posting_salary(p) is not None]
        stats.budget_percentile = percentile_rank(values, budget)

    return stats


def canonical_skill(name: str, skill_map: dict[str, str]) -> str:
    cleaned = re.sub(r"\s+", " ", (name or "").strip())
    return skill_map.get(cleaned.lower(), cleaned)


# ------------------------------------------------------------------ confidence and facts


def confidence_for(n: int) -> str:
    """High: n >= 30, Medium: 10-29, Low: < 10. See README for the reasoning."""
    if n >= 30:
        return "High"
    if n >= 10:
        return "Medium"
    return "Low"


def _money(x: Optional[float], currency: str) -> str:
    return f"{currency} {x:,.0f}" if x is not None else "n/a"


def build_facts(stats: MarketStats, request: HiringRequest, max_days: int) -> dict[str, dict]:
    """Facts the brief writer may cite: key -> {statement, n, evidence_ids}."""
    facts: dict[str, dict] = {}
    n = stats.postings_analysed
    level = request.seniority or "any"

    def add(key: str, statement: str, count: int, ids: list[str]) -> None:
        facts[key] = {"statement": statement, "n": count, "evidence_ids": ids[:5]}

    level_text = "any level" if level == "any" else f"{level} level"
    total_note = (f". The job site lists about {stats.source_total_matches:,} ads for the main search"
                  if stats.source_total_matches else "")
    add("demand.volume", f"{n} job ads fit the request ({level_text}), all posted in the last {max_days} days"
        f"{total_note}", n, stats.analysed_ids)
    stated = {k: v for k, v in stats.analysed_levels.items() if k != "unspecified"}
    adjacent = sorted(k for k in stated if level != "any" and k != level)
    by_level = ", ".join(f"{v} {k}" for k, v in sorted(stated.items(), key=lambda kv: -kv[1])) or "none"
    add("demand.levels",
        f"Of these {n} ads, {by_level} say the level and {stats.unspecified_level} do not"
        + (f" (the {', '.join(adjacent)} ads are one level away, included because there were too few ads)"
           if adjacent else "")
        + f". Left out: {stats.excluded_other_level} ads for other levels and {stats.excluded_irrelevant} ads "
          f"for different jobs", n, stats.analysed_ids)
    if stats.median_age_days is not None:
        add("demand.recency",
            f"{stats.share_last_7_days:.0%} of the ads were posted in the last 7 days and "
            f"{stats.share_last_30_days:.0%} in the last 30. The typical ad is {stats.median_age_days:.0f} days old",
            n, stats.analysed_ids)
    if stats.top_employers:
        tops = ", ".join(f"{e.name} ({e.count})" for e in stats.top_employers)
        add("demand.employers", f"{stats.distinct_employers} different employers are hiring. The busiest: {tops}",
            n, [i for e in stats.top_employers for i in e.evidence_ids])

    s = stats.salary
    if s and 0 < s.n_disclosed < 3:
        add("comp.range",
            f"Only {s.n_disclosed} {'ad gives' if s.n_disclosed == 1 else 'ads give'} a usable salary "
            f"({_money(s.median, s.currency)} a year), "
            f"too few to show a range", s.n_disclosed, s.evidence_ids)
    elif s and s.n_disclosed:
        add("comp.range",
            f"Typical pay is {_money(s.median, s.currency)} a year. Half of the listed salaries fall between "
            f"{_money(s.p25, s.currency)} and {_money(s.p75, s.currency)}. Based on {s.n_disclosed} ads that "
            f"list a salary", s.n_disclosed, s.evidence_ids)
    if s:
        unusable = (f"; {s.n_unusable} give a salary that could not be used (unclear, or in another currency)"
                    if s.n_unusable else "")
        add("comp.disclosure", f"{s.disclosure_share:.0%} of the ads list a usable salary{unusable}; "
            f"{s.n_missing} list no salary", n, stats.analysed_ids)
    if stats.budget_percentile is not None:
        add("comp.budget", f"Your budget is at or above {stats.budget_percentile:.0f}% of the listed salaries",
            s.n_disclosed if s else 0, s.evidence_ids if s else [])

    if n:
        few = "Only " if stats.postings_naming_skills < n / 2 else ""
        add("skills.coverage", f"{few}{stats.postings_naming_skills} of {n} ads name a specific skill or tool; "
            f"the rest describe the job in general terms", n, stats.analysed_ids)
    if stats.top_skills:
        tops = ", ".join(f"{k.name} ({k.share:.0%})" for k in stats.top_skills[:8])
        add("skills.top", f"Skills named most often (share of ads): {tops}", n,
            [i for k in stats.top_skills[:3] for i in k.evidence_ids])
        for k in stats.top_skills[:5]:
            # A share's sample is every posting analysed (the denominator), not the ones that matched.
            add(f"skills.{k.name}", f"{k.name} is named in {k.count} of {n} ads ({k.share:.0%})", n,
                k.evidence_ids)
    for c in stats.must_have_coverage:
        add(f"competition.must_have.{c.name}",
            f"Your must-have '{c.name}' is named in {c.count} of {n} ads ({c.share:.0%})", n, c.evidence_ids)
    if request.openings:
        add("competition.openings", f"You want to fill {request.openings} openings", n, [])
    return facts


def recommended_band(stats: MarketStats, outlook: str) -> SalaryBand:
    """Favourable: middle 50%. Competitive / Hard to fill: median to 75th percentile."""
    s = stats.salary
    currency = s.currency if s else "USD"
    if not s or s.n_disclosed < 5:
        n = s.n_disclosed if s else 0
        return SalaryBand(currency=currency, basis=f"Too few ads list a salary to suggest a range "
                                                   f"({n} {'ad' if n == 1 else 'ads'})")
    if outlook == "Favourable":
        return SalaryBand(low=s.p25, high=s.p75, currency=currency,
                          basis=f"the middle half of listed salaries, from {s.n_disclosed} ads")
    return SalaryBand(low=s.median, high=s.p75, currency=currency,
                      basis=f"from typical pay to the upper-middle of listed salaries, so the offer stands out; "
                            f"from {s.n_disclosed} ads")


def heuristic_outlook(stats: MarketStats) -> tuple[str, str]:
    """Rule-based outlook, used only when the LLM brief call fails."""
    n = stats.postings_analysed
    if stats.budget_percentile is not None and stats.budget_percentile < 25:
        return "Hard to fill", f"Your budget is lower than most salaries listed in these {n} ads."
    rare = [c.name for c in stats.must_have_coverage if c.share < 0.1]
    if rare:
        return "Hard to fill", f"Few ads ask for your must-have skills: {', '.join(rare)}."
    if n >= 40 and stats.share_last_7_days >= 0.3:
        return "Competitive", (f"{stats.distinct_employers} employers posted {n} similar ads, many of them this week, "
                               f"so you will be competing for the same people.")
    if n >= 40:
        return "Competitive", f"{stats.distinct_employers} employers are hiring for the same kind of person ({n} ads)."
    return "Favourable", f"Only {n} similar ads, so fewer employers are competing for these people."
