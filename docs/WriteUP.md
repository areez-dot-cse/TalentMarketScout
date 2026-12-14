# Talent Market Scout - Project Write-up

**Live demo:** [talentmarketscout-es5w.onrender.com](https://talentmarketscout-es5w.onrender.com/)  |  **Repository:** [areez-dot-cse/TalentMarketScout](https://github.com/areez-dot-cse/TalentMarketScout)

Talent Market Scout is a human-in-the-loop LangGraph agent that turns a hiring request into an evidence-backed market brief covering job demand, disclosed pay, named skills, and hiring outlook. It searches live postings through Jooble's `search_jobs` tool. NVIDIA Nemotron interprets the request, plans searches, analyses postings, and drafts the brief; Python normalises and filters the data, computes the statistics, and checks that numeric claims are supported by those facts and their linked postings.

## Architecture

The implementation follows the **existing nine-node `StateGraph`** in [`docs/diagrams/graph.png`](docs/diagrams/graph.png) (source: [`graph.mmd`](docs/diagrams/graph.mmd)):

`START -> intake -> (clarify <-> intake) -> plan_search -> review_plan -> fetch_postings <-> broaden_search -> analyse_batch (loop) -> aggregate -> write_brief -> END`

Three state-based routers decide whether the request needs clarification, whether a small result set needs one of up to two broader searches, and whether another analysis batch remains. The graph can go straight to `write_brief` when the request cannot be searched or no postings are found. Analysis is sequential and token-budgeted, keeping each model call bounded and avoiding bursts against the rate-limited endpoint.

`ScoutState` is a `TypedDict` shared by the nodes. It carries the request and Q&A log, current search plan, fetched postings, batch cursor/results, computed statistics, and final brief; the structured request, plan, postings, stats, and brief are Pydantic models. The lightweight `TypedDict` supports partial graph updates, while Pydantic validates the structured values. Append reducers (`operator.add`) preserve progress, notes, assumptions, errors, plan history, and batch results; single-owner fields such as the current plan, postings, cursor, stats, and brief are replaced. This prevents later nodes from wiping earlier logs or completed batches. The key boundary is deliberate: **the LLM interprets and writes; Python calculates and validates.**

## Human-in-the-loop

- **Clarification (`clarify`):** `intake` identifies missing or vague role, location, or seniority and prepares up to three questions. `clarify` pauses with `interrupt()`. The client resumes with `Command(resume=answers)` on the same `thread_id` (the API run ID); the `InMemorySaver` restores the state and LangGraph reruns the paused node. Answers are added to `qa_log`, then the graph returns to `intake`, which rechecks all answers and can ask again. `clarify` does no model work before the interrupt, avoiding repeated work on resume.
- **Plan approval (`review_plan`):** after the search plan is drafted but before Jooble is called, the user can approve it or edit its supported fields. Edits are validated, and the same thread resumes into `fetch_postings`.

## Failure modes

- **Sparse evidence:** Jooble snippets are short, and many ads omit salary or skills. Where pay disclosure is rare or absent, the agent cannot produce a reliable salary band.
- **Seniority ambiguity:** many ads do not state a level. Some levels are inferred from titles or experience language, and unspecified-level ads are retained, so a seniority-specific sample can include unknown or mismatched levels.
- **Model and heuristic errors:** relevance and skill tagging can vary. Earlier live runs over-tagged SQL; text-evidence and skill-merge checks now reduce this, but strict matching can also miss skills written in unusual ways.
- **Operational limits:** run records and graph checkpoints are in memory, so a server restart loses paused runs. Jooble coverage depends on configured country keys and API quotas; preferred-currency conversions use fixed rates.

## What's next

Build a labelled evaluation set of roughly 30 real requests with hand-checked clarification decisions and numbers; fetch fuller job descriptions and add a second jobs source; move checkpoints and preferences to Postgres so paused runs survive restarts; then improve pay analysis with level-specific ranges and live exchange rates. Server-sent events and authentication would strengthen the deployed app.
