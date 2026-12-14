"""LLM wiring without network: key check, thinking switch, and same-model retry with error feedback."""

import dataclasses

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from pydantic import BaseModel

from scout import llm


class City(BaseModel):
    city: str


@pytest.fixture
def keyed(monkeypatch):
    monkeypatch.setattr(llm, "settings", dataclasses.replace(llm.settings, nvidia_api_key="test-key"))


def test_missing_key_is_a_friendly_error(monkeypatch):
    monkeypatch.setattr(llm, "settings", dataclasses.replace(llm.settings, nvidia_api_key=""))
    with pytest.raises(llm.LLMUnavailable, match="NVIDIA_API_KEY"):
        llm.chat_model()


def test_effort_switches_nemotron_thinking(keyed):
    assert llm.chat_model("low").extra_body == {"chat_template_kwargs": {"enable_thinking": False}}
    assert llm.chat_model("medium").extra_body == {"chat_template_kwargs": {"enable_thinking": True}}
    assert llm.chat_model().model_name == llm.settings.nvidia_model


class FakeStructured:
    """Returns a parsing error first, then a valid object, and records what it was sent."""

    def __init__(self, outputs):
        self.outputs, self.seen = list(outputs), []

    def invoke(self, messages):
        self.seen.append(list(messages))
        return self.outputs.pop(0)


class FakeModel:
    def __init__(self, runnable):
        self.runnable = runnable

    def with_structured_output(self, schema, **kwargs):
        return self.runnable


def test_structured_call_retries_on_the_same_model_with_the_error(monkeypatch):
    fake = FakeStructured([
        {"parsed": None, "parsing_error": "city: field required", "raw": AIMessage(content='{"town": "Paris"}')},
        {"parsed": City(city="Paris"), "parsing_error": None, "raw": AIMessage(content='{"city": "Paris"}')},
    ])
    monkeypatch.setattr(llm, "chat_model", lambda effort="medium": FakeModel(fake))
    out = llm.structured_call(City, [HumanMessage(content="Paris")])
    assert out.city == "Paris" and len(fake.seen) == 2
    feedback = fake.seen[1][-1].content
    assert "city: field required" in feedback  # the validation error goes back to the model


def test_structured_call_gives_up_after_retries(monkeypatch):
    bad = {"parsed": None, "parsing_error": "still wrong", "raw": AIMessage(content="nope")}
    monkeypatch.setattr(llm, "chat_model", lambda effort="medium": FakeModel(FakeStructured([bad] * 3)))
    with pytest.raises(llm.StructuredOutputError):
        llm.structured_call(City, [HumanMessage(content="Paris")], retries=2)


def test_validation_raised_inside_the_call_is_retried_not_an_outage(monkeypatch):
    class RaisesThenParses:
        def __init__(self):
            self.calls = 0

        def invoke(self, messages):
            self.calls += 1
            if self.calls == 1:
                City.model_validate({})  # raises pydantic.ValidationError, as the OpenAI parse path does
            return {"parsed": City(city="Paris"), "parsing_error": None, "raw": AIMessage(content="")}

    runnable = RaisesThenParses()
    monkeypatch.setattr(llm, "chat_model", lambda effort="medium": FakeModel(runnable))
    assert llm.structured_call(City, [HumanMessage(content="Paris")]).city == "Paris"
    assert runnable.calls == 2
