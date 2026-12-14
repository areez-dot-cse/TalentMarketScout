"""Check the LLM endpoint before relying on it.

Runs a plain reply, a tool call and structured output (both methods) with thinking off,
then structured output with thinking on, as the intake and brief calls use it.
Usage:  python scripts/smoke_llm.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from langchain_core.messages import HumanMessage  # noqa: E402
from langchain_core.tools import tool  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

from scout import llm  # noqa: E402
from scout.config import settings  # noqa: E402


@tool
def search_jobs(what: str, where: str, country: str) -> str:
    """Search job postings by keywords, location and two-letter country code."""
    return "ok"


class City(BaseModel):
    city: str = Field(description="City name")
    country_code: str = Field(description="Two-letter lowercase country code")
    is_capital: bool


def timed(fn) -> str:
    start = time.time()
    try:
        result = fn()
        return f"ok ({time.time() - start:.1f}s): {result}"[:160]
    except Exception as exc:
        return f"FAIL {type(exc).__name__}: {str(exc)[:140]}"


def main() -> int:
    if not settings.nvidia_api_key:
        print("NVIDIA_API_KEY is not set in .env.")
        return 1
    print(f"Model: {settings.nvidia_model} at {settings.nvidia_base_url}\n")
    fast, thinking = llm.chat_model("low"), llm.chat_model("medium")
    paris = [HumanMessage(content="Paris")]
    results = {
        "plain reply": timed(lambda: repr(str(fast.invoke([HumanMessage(content="Reply with one word: ready")]).content))),
        "tool call": timed(lambda: fast.bind_tools([search_jobs]).invoke(
            [HumanMessage(content="Find data analyst jobs in Bangalore, India. Use the search_jobs tool.")]
        ).tool_calls[0]["args"]),
        "json_schema": timed(lambda: fast.with_structured_output(City, method="json_schema").invoke(paris).model_dump()),
        "function_calling": timed(
            lambda: fast.with_structured_output(City, method="function_calling").invoke(paris).model_dump()),
        "json_schema, thinking on": timed(
            lambda: thinking.with_structured_output(City, method="json_schema").invoke(paris).model_dump()),
    }
    for name, outcome in results.items():
        print(f"  {name:26} {outcome}")
    needed = ("plain reply", "tool call")
    method_ok = [m for m in ("json_schema", "function_calling") if results[m].startswith("ok")]
    print(f"\nStructured output methods that work: {method_ok or 'none'}. "
          f"Set STRUCTURED_METHOD in .env to one of them (json_schema preferred).")
    return 0 if all(results[n].startswith("ok") for n in needed) and method_ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
