"""Terminal runner: `scout "Engineer, Texas"` (or `python -m scout.cli ...`).

Answers both pauses from the keyboard, prints the step log, and can save the brief,
Markdown and a transcript to a folder (used to produce samples/).
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path

from langgraph.types import Command

from scout.config import settings
from scout.graph import build_graph, initial_state, run_config
from scout.llm import LLMUnavailable, StructuredOutputError
from scout.store import open_store


def _ask_clarify(payload: dict, transcript: list[str]) -> dict:
    print(f"\n--- The agent needs more detail (round {payload.get('round')}) ---")
    if payload.get("why"):
        print(f"Why: {payload['why']}")
    answers = {}
    for q in payload.get("questions", []):
        a = input(f"? {q}\n> ").strip()
        answers[q] = a
        transcript += [f"**Q:** {q}", f"**A:** {a}", ""]
    return {"answers": answers}


def _ask_plan(payload: dict, transcript: list[str]) -> dict:
    plan = payload["plan"]
    print("\n--- Search plan: approve or edit ---")
    for k, v in plan.items():
        print(f"  {k}: {v}")
    choice = input("Approve? [Enter = yes, e = edit] ").strip().lower()
    if choice != "e":
        transcript += ["**Plan review:** approved", ""]
        return {"approved": True}
    edits = {}
    titles = input(f"Title variants, comma-separated [{', '.join(plan['title_variants'])}]: ").strip()
    if titles:
        edits["title_variants"] = titles
    where = input(f"Location [{plan['where'] or 'whole country'}]: ").strip()
    if where:
        edits["where"] = where
    days = input(f"Max days old [{plan['max_days_old']}]: ").strip()
    if days.isdigit():
        edits["max_days_old"] = int(days)
    transcript += [f"**Plan review:** edited {edits}", ""]
    return {"plan": edits}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Talent Market Scout: hiring request -> market brief")
    parser.add_argument("request", help='e.g. "Senior Data Analyst, Bangalore"')
    parser.add_argument("--auto", action="store_true", help="skip the plan-approval pause")
    parser.add_argument("--user", default="cli", help="user id for remembered preferences")
    parser.add_argument("--out", help="folder to save brief.json, brief.md and transcript.md")
    args = parser.parse_args(argv)

    graph = build_graph(store=open_store(settings.store_path))
    config = run_config(str(uuid.uuid4()))
    transcript = ["# Run transcript", "", f"**Request:** {args.request}", ""]
    seen_notes = 0
    payload: object = initial_state(args.request, args.user, review=not args.auto)

    try:
        while True:
            graph.invoke(payload, config)
            snapshot = graph.get_state(config)
            notes = snapshot.values.get("notes", [])
            for n in notes[seen_notes:]:
                print(f"  · {n}")
            seen_notes = len(notes)
            interrupts = [i for t in snapshot.tasks for i in t.interrupts]
            if not interrupts:
                break
            value = interrupts[0].value
            if value.get("type") == "clarify":
                payload = Command(resume=_ask_clarify(value, transcript))
            else:
                payload = Command(resume=_ask_plan(value, transcript))
    except (LLMUnavailable, StructuredOutputError) as exc:
        print(f"\nThe language model is unavailable right now: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130

    values = graph.get_state(config).values
    brief, markdown = values.get("brief"), values.get("brief_markdown", "")
    print("\n" + markdown)
    transcript += ["## Step log", ""] + [f"- {n}" for n in values.get("notes", [])]
    if args.out and brief:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        (out / "brief.json").write_text(json.dumps(brief.model_dump(), indent=2, ensure_ascii=False))
        (out / "brief.md").write_text(markdown)
        (out / "transcript.md").write_text("\n".join(transcript) + "\n")
        print(f"\nSaved to {out}/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
