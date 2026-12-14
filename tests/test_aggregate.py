"""Skill merging: real synonyms merge, category groupings are rejected."""

from scout import llm
from scout.nodes.aggregate import build_skill_map, same_skill
from scout.schemas import SkillGroup, SkillGroups


def test_same_skill_accepts_spellings_abbreviations_and_qualified_names():
    assert same_skill("nodejs", "Node.js")
    assert same_skill("Postgres", "PostgreSQL")
    assert same_skill("Excel", "Microsoft Excel")
    assert same_skill("GCP", "Google Cloud Platform")
    assert same_skill("LLMs", "Large Language Models")


def test_same_skill_rejects_different_skills_in_one_category():
    assert not same_skill("Python", "Software Development")
    assert not same_skill("Java", "JavaScript")
    assert not same_skill("Data Visualization", "Data Analysis")
    assert not same_skill("AWS", "Cloud")


def test_category_merge_from_the_model_is_rejected(monkeypatch):
    def lumping(schema, messages, **_):  # what Nemotron did in a live run
        return SkillGroups(groups=[
            SkillGroup(canonical="Software Development", variants=["Python", "AWS", "React", "software development"]),
            SkillGroup(canonical="PostgreSQL", variants=["Postgres", "postgresql"]),
        ])

    monkeypatch.setattr(llm, "structured_call", lumping)
    skill_map, note = build_skill_map(["Python", "AWS", "React", "software development", "Postgres", "postgresql"])
    assert skill_map["python"] == "Python" and skill_map["aws"] == "AWS"  # kept apart
    assert skill_map["postgres"] == "PostgreSQL"  # a real synonym still merges
    assert "rejected 3 skill merge" in note
