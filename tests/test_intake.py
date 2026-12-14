"""Code-side checks on the intake model's output: invented details are dropped, leaked status words stripped."""

import pytest
from pydantic import ValidationError

from scout.nodes.brief import _digits, _job_title, _plain
from scout.nodes.intake import _clean_field, _strip_country, ground
from scout.schemas import FieldCheck, HiringRequest, IntakeAssessment, SearchPlan

CLEAR = FieldCheck(status="clear", reason="ok")


def assessment(**kw):
    return IntakeAssessment(role_check=CLEAR, location_check=CLEAR, seniority_check=CLEAR, **kw)


def test_details_the_user_never_gave_are_dropped():
    # A real Nemotron reply to "Senior Data Analyst, Bangalore" invented all of these.
    a = assessment(budget_amount=1400000, openings=3, must_have_skills=["SQL", "Tableau"], currency="INR",
                   industry="Fintech", work_mode="remote", employment_type="contract")
    fields, dropped = ground(a, "Senior Data Analyst, Bangalore")
    assert fields == {"budget_amount": None, "budget_period": None, "openings": None, "must_have_skills": [],
                      "industry": None, "currency": None, "work_mode": "any", "employment_type": "any"}
    assert len(dropped) == 8  # budget, openings, 2 skills, industry, currency, work mode, job type


def test_details_the_user_did_give_are_kept():
    a = assessment(budget_amount=1400000, budget_period="annual", openings=3, must_have_skills=["SQL", "Tableau"],
                   currency="INR", industry="Fintech", work_mode="remote")
    fields, dropped = ground(a, "Senior Data Analyst, Bangalore, 14 LPA budget, three openings, must know SQL, "
                                "fintech, remote")
    assert fields["budget_amount"] == 1400000 and fields["openings"] == 3 and fields["currency"] == "INR"
    assert fields["must_have_skills"] == ["SQL"] and fields["industry"] == "Fintech" and fields["work_mode"] == "remote"
    assert dropped == ["must-have skill Tableau"]


def test_answers_to_clarifying_questions_count_as_the_users_words():
    fields, _ = ground(assessment(openings=2), "Engineer, Texas Software, Senior, we need 2 people")
    assert fields["openings"] == 2


def test_leaked_status_words_are_stripped():
    assert _clean_field("clear — Data Analyst") == "Data Analyst"
    assert _clean_field("vague: Engineer") == "Engineer"
    assert _clean_field("Clear Channel Analyst") == "Clear Channel Analyst"  # only a status prefix is removed
    assert _clean_field("  ") is None


def test_recommended_title_must_read_like_a_job_title():
    req = HiringRequest(raw="x", role="Data Analyst")
    plan = SearchPlan(title_variants=["Senior Data Analyst"], country="in")
    assert _job_title("Sr. Data Analyst", req, plan) == "Sr. Data Analyst"
    assert _job_title("Senior Data Analyst talent-market brief — India", req, plan) == "Senior Data Analyst"
    assert _job_title("Business Intelligence Developer", req, plan) == "Senior Data Analyst"  # different role
    req.location_area = "Bangalore"
    assert _job_title("Senior Data Analyst - Bangalore", req, plan) == "Senior Data Analyst"  # no place in a title


def test_schema_rejects_status_words_so_the_model_retries():
    with pytest.raises(ValidationError, match="not the clear/vague/missing status"):
        assessment(role="clear")
    with pytest.raises(ValidationError):
        assessment(location_area="clear — Bangalore")
    assert assessment(role="Clearance Officer").role == "Clearance Officer"
    assert assessment(industry="any", currency="none").industry is None


def test_country_is_not_repeated_in_the_location():
    assert _strip_country("Austin, Texas, USA", "us") == "Austin, Texas"
    assert _strip_country("Bangalore, India", "in") == "Bangalore"
    assert _strip_country("United States", "us") is None  # a bare country means the whole country
    assert _strip_country("Austin, Texas", "us") == "Austin, Texas"
    assert _strip_country("Georgia", "us") == "Georgia"


def test_fact_keys_are_removed_from_prose():
    text = ("Demand is active, with 77 postings [demand.volume, demand.employers]. Pay is thin "
            "(comp.disclosure).")
    assert _plain(text) == "Demand is active, with 77 postings. Pay is thin."
    assert _plain("Python appears in 64% of postings.") == "Python appears in 64% of postings."


def test_spelled_out_numbers_become_digits_so_they_can_be_checked():
    # Seen live: "Twenty-two employers", "six of 24 ads, or 25 percent".
    assert _digits("Twenty-two employers are hiring.") == "22 employers are hiring."
    assert _digits("Python appears in six of 24 ads, or 25 percent.") == "Python appears in 6 of 24 ads, or 25%."
    assert _digits("Someone posted one ad.") == "Someone posted one ad."
