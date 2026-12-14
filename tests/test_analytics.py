from datetime import datetime, timedelta, timezone

from scout import analytics as a
from scout.schemas import HiringRequest, MarketStats, Posting, SalaryStats

NOW = datetime(2026, 12, 14, tzinfo=timezone.utc)


def P(pid, title="Senior Data Analyst", company="Acme", location="Bangalore", days=1, lo=None, hi=None,
      period=None, text=None, desc=""):
    return Posting(id=pid, title=title, company=company, location=location,
                   created=(NOW - timedelta(days=days)).isoformat(), salary_min=lo, salary_max=hi,
                   salary_period=period, salary_text=text, description=desc)


def test_dedupe_by_id_and_by_title_company_location():
    ps = [P("1"), P("1"), P("2"), P("3", company="Other")]
    assert [p.id for p in a.dedupe(ps)] == ["1", "3"]


def test_title_matches_ignores_level_words():
    assert a.title_matches("Sr. Data Analyst - Payments", ["Senior Data Analyst"])
    assert a.title_matches("Data Analyst", ["Senior Data Analyst"])
    assert not a.title_matches("Data Entry Operator", ["Senior Data Analyst"])


def test_title_level_and_years():
    assert a.title_level("Senior Data Analyst") == "senior"
    assert a.title_level("Sr. Data Analyst") == "senior"
    assert a.title_level("Data Analyst Intern") == "intern"
    assert a.title_level("Lead Data Analyst") == "lead"
    assert a.title_level("Junior Data Analyst") == "junior"
    assert a.title_level("Data Analyst", "Requires 6+ years of SQL") == "senior"
    assert a.title_level("Data Analyst") == "unspecified"
    assert a.years_to_level(2) == "junior" and a.years_to_level(3) == "mid"
    assert a.years_to_level(5) == "senior" and a.years_to_level(10) == "lead"


def test_allowed_levels():
    assert a.allowed_levels("senior") == {"senior", "unspecified"}
    assert a.allowed_levels("senior", include_adjacent=True) == {"mid", "senior", "lead", "unspecified"}
    assert "intern" in a.allowed_levels("any")


def test_next_batch_respects_token_budget():
    ps = [P(str(i), desc="x" * 400) for i in range(10)]  # ~ 125 tokens each
    batch, cursor = a.next_batch(ps, 0, budget=300)
    assert len(batch) == 2 and cursor == 2
    batch, cursor = a.next_batch(ps, 8, budget=300)
    assert [p.id for p in batch] == ["8", "9"] and cursor == 10
    # one oversized posting still makes progress
    batch, cursor = a.next_batch(ps, 0, budget=10)
    assert len(batch) == 1 and cursor == 1


def test_annualize_uses_stated_period_first():
    assert a.annualize(50, "USD", "hour") == (50 * 2080, "hourly")
    assert a.annualize(45000, "INR", "month") == (540000, "monthly")
    assert a.annualize(2000, "GBP", "week") == (104000, "weekly")
    assert a.annualize(400, "USD", "day") == (104000, "daily")
    assert a.annualize(5000, "USD", "year") == (5000, "annual")  # stated beats the size heuristic


def test_annualize_by_currency_when_no_period_is_stated():
    assert a.annualize(50, "USD") == (50 * 2080, "hourly")
    assert a.annualize(6000, "USD") == (72000, "monthly")
    assert a.annualize(95000, "USD") == (95000, "annual")
    assert a.annualize(80000, "INR") == (960000, "monthly")
    assert a.annualize(1200000, "INR") == (1200000, "annual")


def test_parse_salary_handles_messy_pay_text():
    def parse(text, currency):
        r = a.parse_salary(text, currency)
        return r and (r["salary_min"], r["salary_max"], r["salary_period"])

    assert parse("₹6,00,000 - ₹9,00,000 a year", "INR") == (600000, 900000, "year")  # Indian digit grouping
    assert parse("8-12 Lakhs P.A.", "INR") == (800000, 1200000, "year")  # unit applies to both ends
    assert parse("12 LPA", "INR") == (1200000, 1200000, "year")
    assert parse("₹45,000 per month", "INR") == (45000, 45000, "month")
    assert parse("$25 - $30 an hour", "USD") == (25, 30, "hour")
    assert parse("$90k - $120k", "USD") == (90000, 120000, None)  # period left to the size heuristic
    assert parse("Up to $95,000 a year", "USD") == (None, 95000, "year")
    assert parse("$100,000+", "USD") == (100000, None, None)
    assert parse("50.000 € per year", "EUR") == (50000, 50000, "year")
    assert parse("12,50 € per hour", "EUR") == (12.5, 12.5, "hour")
    assert parse("Competitive", "USD") is None
    assert parse("$4,500 a month", "INR") is None  # another currency is not comparable


def test_salary_stats_counts_missing_unusable_and_conversions():
    ps = [
        P("1", lo=100000, hi=120000, period="year"), P("2", lo=80000),  # no period: size says annual
        P("3", text="Competitive"),  # pay stated but unusable
        P("4"),  # no pay at all
        P("5", lo=40, hi=60, period="hour"),
    ]
    s = a.salary_stats(ps, "USD")
    assert s.n_disclosed == 3 and s.n_unusable == 1 and s.n_missing == 1
    assert s.conversions == {"hourly": 1} and s.period_inferred == 1
    assert s.disclosure_share == 0.6
    assert s.median == 104000.0  # values: 80000, 104000 (50/hour * 2080), 110000


def test_percentile():
    assert a.percentile([1, 2, 3, 4], 50) == 2.5
    assert a.percentile([], 50) is None


def test_compute_stats_filters_levels_and_counts_skills_once_per_posting():
    ps = [
        P("1", lo=1500000), P("2", company="Beta", lo=1700000), P("3", title="Junior Data Analyst"),
        P("4", title="Data Analyst", days=20), P("5", title="Data Analyst", company="Gamma"),
    ]
    analyses = {
        "1": {"relevant": True, "seniority": "senior", "skills": ["SQL", "Postgres", "postgresql"]},
        "2": {"relevant": True, "seniority": "senior", "skills": ["SQL", "Python"]},
        "3": {"relevant": True, "seniority": "junior", "skills": ["Excel"]},
        "4": {"relevant": True, "seniority": "unspecified", "skills": ["sql"]},
        "5": {"relevant": False, "seniority": "unspecified", "skills": ["Typing"]},
    }
    skill_map = {"postgres": "PostgreSQL", "postgresql": "PostgreSQL", "sql": "SQL"}
    req = HiringRequest(raw="x", role="Data Analyst", seniority="senior", must_have_skills=["Python"],
                        budget_amount=1400000, budget_period="annual")
    stats = a.compute_stats(ps, analyses, req, "INR", a.allowed_levels("senior"), skill_map, source_total=900, now=NOW)
    assert stats.postings_analysed == 3
    assert stats.excluded_other_level == 1 and stats.excluded_irrelevant == 1
    assert stats.explicit_level_matches == 2 and stats.unspecified_level == 1
    skills = {k.name: k.count for k in stats.top_skills}
    assert skills["SQL"] == 3  # 'SQL' and 'sql' merged, counted once per posting
    assert skills["PostgreSQL"] == 1  # two spellings in one posting count once
    assert stats.must_have_coverage[0].count == 1
    assert stats.salary.n_disclosed == 2
    assert stats.budget_percentile == 0.0
    assert stats.distinct_employers == 2
    assert stats.share_last_7_days == round(2 / 3, 3)


def test_confidence_thresholds():
    assert a.confidence_for(30) == "High"
    assert a.confidence_for(29) == "Medium"
    assert a.confidence_for(10) == "Medium"
    assert a.confidence_for(9) == "Low"


def test_recommended_band_needs_enough_disclosed_pay():
    stats = MarketStats(salary=SalaryStats(currency="USD", n_disclosed=3, median=100, p25=90, p75=120))
    assert a.recommended_band(stats, "Competitive").low is None
    stats.salary.n_disclosed = 12
    assert a.recommended_band(stats, "Favourable").low == 90
    assert a.recommended_band(stats, "Competitive").low == 100


def test_build_facts_and_currency_conversion():
    stats = MarketStats(postings_analysed=40, analysed_ids=["1", "2"],
                        salary=SalaryStats(currency="INR", n_disclosed=12, median=1500000, p25=1200000,
                                           p75=1800000, disclosure_share=0.3))
    facts = a.build_facts(stats, HiringRequest(raw="x", role="Data Analyst", seniority="senior"), 30)
    assert facts["demand.volume"]["n"] == 40
    assert facts["comp.range"]["n"] == 12
    assert "INR 1,500,000" in facts["comp.range"]["statement"]
    assert a.convert(86.0, "INR", "USD") == 1.0
    assert a.convert(100, "XYZ", "USD") is None


def test_pay_from_one_or_two_postings_is_not_shown_as_a_range():
    stats = MarketStats(postings_analysed=32, salary=SalaryStats(currency="INR", n_disclosed=1, median=2000000,
                                                                  p25=2000000, p75=2000000))
    facts = a.build_facts(stats, HiringRequest(raw="x", role="Data Analyst", seniority="senior"), 30)
    statement = facts["comp.range"]["statement"]
    assert "Only 1 ad gives a usable salary" in statement and "Half of the listed" not in statement
    assert facts["comp.range"]["n"] == 1


def test_a_share_is_backed_by_every_posting_analysed():
    from scout.schemas import CountItem
    stats = MarketStats(postings_analysed=51, top_skills=[CountItem(name="Reporting", count=5, share=0.098)])
    facts = a.build_facts(stats, HiringRequest(raw="x", role="Data Analyst", seniority="senior"), 30)
    assert facts["skills.Reporting"]["n"] == 51  # "5 of 51" is a share computed over 51 postings


def test_an_employer_name_is_not_counted_as_a_skill():
    ps = [P("1", company="Cloudflare, Inc"), P("2", company="Acme")]
    analyses = {"1": {"relevant": True, "seniority": "senior", "skills": ["Cloudflare", "Go"]},
                "2": {"relevant": True, "seniority": "senior", "skills": ["Go", "Acme"]}}
    req = HiringRequest(raw="x", role="Data Analyst", seniority="senior")
    stats = a.compute_stats(ps, analyses, req, "USD", a.allowed_levels("senior"), now=NOW)
    assert [k.name for k in stats.top_skills] == ["Go"]


def test_a_skill_counts_only_if_the_ad_mentions_it():
    ad = "Senior Data Analyst. Strong SQL, PowerBI and MS Excel. Postgres and AWS. Excellent communication."
    for named in ["SQL", "Power BI", "Microsoft Excel", "PostgreSQL", "Amazon Web Services", "Excel"]:
        assert a.skill_in_text(named, ad), named
    # Seen live: typical skills for the role, added although the ad never names them.
    for invented in ["Tableau", "Python", "Java", "R"]:
        assert not a.skill_in_text(invented, ad), invented


def test_the_job_title_itself_is_not_a_skill():
    ps = [P("1", title="Senior Software Engineer"), P("2", title="Software Engineer")]
    analyses = {"1": {"relevant": True, "seniority": "senior",
                      "skills": ["Senior Software Engineer", "Go", "Full Stack Software Engineer",
                                 "Full-Stack Engineer", "Data Engineering"]},
                "2": {"relevant": True, "seniority": "unspecified", "skills": ["software engineer"]}}
    req = HiringRequest(raw="x", role="Software Engineer", seniority="senior")
    stats = a.compute_stats(ps, analyses, req, "USD", a.allowed_levels("senior"), now=NOW)
    assert sorted(k.name for k in stats.top_skills) == ["Data Engineering", "Go"]  # a skill, not a role
    assert stats.postings_naming_skills == 1
