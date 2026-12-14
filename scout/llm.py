"""LLM wiring: one open-weight model, NVIDIA Nemotron 3.5 Super, on NVIDIA's free endpoint.

- Retries stay on the same model. The client retries rate limits, 5xx and timeouts with
  back-off, and `structured_call` retries malformed output with the validation error fed
  back into the prompt. There is no second model to fall back to.
- A client-side rate limiter paces requests under the free per-minute limit.
- `effort` maps to Nemotron's thinking switch: "low" turns thinking off for quick
  extraction calls; anything else leaves it on.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Sequence, TypeVar

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.rate_limiters import InMemoryRateLimiter
from pydantic import BaseModel, ValidationError

from scout.config import settings

T = TypeVar("T", bound=BaseModel)


class LLMUnavailable(RuntimeError):
    """No API key configured, or the endpoint kept failing (quota, network, auth)."""


class StructuredOutputError(RuntimeError):
    """The model kept returning output that does not match the schema."""


@lru_cache(maxsize=1)
def _limiter() -> InMemoryRateLimiter:
    return InMemoryRateLimiter(requests_per_second=settings.llm_rps, max_bucket_size=2)


def chat_model(effort: str = "medium") -> BaseChatModel:
    if not settings.nvidia_api_key:
        raise LLMUnavailable("No LLM API key configured. Set NVIDIA_API_KEY in .env.")
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        model=settings.nvidia_model,
        base_url=settings.nvidia_base_url,
        api_key=settings.nvidia_api_key,
        use_responses_api=False,  # NVIDIA serves the Chat Completions API
        temperature=settings.llm_temperature,
        extra_body={"chat_template_kwargs": {"enable_thinking": effort != "low"}},
        rate_limiter=_limiter(),
        max_retries=3,  # rate limits, 5xx and timeouts, with back-off
        timeout=120,
    )


def structured_call(
    schema: type[T],
    messages: Sequence[BaseMessage],
    *,
    effort: str = "medium",
    retries: int = 2,
) -> T:
    """Return a validated `schema` instance, retrying on the same model with error feedback."""
    chain = chat_model(effort).with_structured_output(schema, method=settings.structured_method, include_raw=True)

    convo: list[BaseMessage] = list(messages)
    last_error = "unknown error"
    for _ in range(retries + 1):
        try:
            out = chain.invoke(convo)
        except ValidationError as exc:  # some paths validate inside the call: treat it as bad output, not an outage
            out = {"parsed": None, "parsing_error": exc, "raw": None}
        except Exception as exc:  # still failing after the client's retries: quota, network, auth
            raise LLMUnavailable(f"LLM request failed: {type(exc).__name__}: {str(exc)[:200]}") from exc
        parsed, error, raw = out.get("parsed"), out.get("parsing_error"), out.get("raw")
        if parsed is not None and error is None:
            return parsed
        last_error = str(error or "empty response")[:500]
        raw_text = (getattr(raw, "content", "") or "")
        raw_text = raw_text if isinstance(raw_text, str) else str(raw_text)
        convo = list(messages) + [
            AIMessage(content=raw_text[:3000] or "(empty reply)"),
            HumanMessage(
                content=(
                    "Your previous reply did not match the required JSON schema. "
                    f"Validation error: {last_error}\n"
                    "Reply again with only valid output that matches the schema exactly."
                )
            ),
        ]
    raise StructuredOutputError(f"Structured output still invalid after {retries + 1} attempts: {last_error}")


def tool_call(tools: list, messages: Sequence[BaseMessage], *, effort: str = "low") -> AIMessage:
    """One tool-calling turn. The model decides which tools to call and with what arguments."""
    chain = chat_model(effort).bind_tools(tools)
    try:
        return chain.invoke(list(messages))
    except Exception as exc:
        raise LLMUnavailable(f"LLM request failed: {type(exc).__name__}: {str(exc)[:200]}") from exc
