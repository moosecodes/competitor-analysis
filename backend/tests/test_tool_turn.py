"""OpenAILLM.tool_turn asks again when the model answers in prose instead of calling a tool,
as models on servers that don't enforce tool_choice (Ollama) sometimes do."""

import asyncio

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from pydantic import BaseModel

from app.pipeline.errors import ServiceFailure
from app.pipeline.services import TOOL_RETRIES, OpenAILLM


class Finish(BaseModel):
    """Stop researching."""


class FakeChat:
    def __init__(self, replies: list[AIMessage]) -> None:
        self.replies = replies
        self.asked: list[list] = []

    def bind_tools(self, tools, tool_choice=None):
        return self

    async def ainvoke(self, messages):
        self.asked.append(list(messages))
        return self.replies.pop(0)


def llm_with(replies: list[AIMessage]) -> tuple[OpenAILLM, FakeChat]:
    llm = OpenAILLM.__new__(OpenAILLM)
    llm.model_name = "local"
    llm._chat = FakeChat(replies)  # type: ignore[assignment]
    return llm, llm._chat  # type: ignore[return-value]


def prose(n: int = 5) -> AIMessage:
    return AIMessage(
        "I couldn't find enough.", usage_metadata={"input_tokens": n, "output_tokens": 1, "total_tokens": n + 1}
    )


def call() -> AIMessage:
    return AIMessage(
        "",
        tool_calls=[{"name": "Finish", "args": {}, "id": "c1"}],
        usage_metadata={"input_tokens": 7, "output_tokens": 2, "total_tokens": 9},
    )


def test_prose_then_a_tool_call_is_asked_again_with_a_reminder() -> None:
    llm, chat = llm_with([prose(), call()])
    message, usage = asyncio.run(llm.tool_turn([HumanMessage("go")], [Finish], only=Finish))
    assert message.tool_calls[0]["name"] == "Finish"
    assert len(chat.asked) == 2
    retry = chat.asked[1]
    assert retry[1].content == "I couldn't find enough."
    assert retry[2].content == "Reply only by calling the Finish tool."
    assert (usage.input_tokens, usage.output_tokens) == (12, 3)  # both calls counted


def test_a_tool_call_first_time_is_one_call() -> None:
    llm, chat = llm_with([call()])
    asyncio.run(llm.tool_turn([HumanMessage("go")], [Finish]))
    assert len(chat.asked) == 1


def test_prose_every_time_fails_after_the_retries() -> None:
    llm, chat = llm_with([prose() for _ in range(TOOL_RETRIES + 1)])
    with pytest.raises(ServiceFailure, match="didn't call a tool"):
        asyncio.run(llm.tool_turn([HumanMessage("go")], [Finish]))
    assert len(chat.asked) == TOOL_RETRIES + 1
    assert chat.asked[-1][-1].content == "Reply only by calling one of the tools."
