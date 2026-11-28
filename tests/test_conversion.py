"""OpenAI ↔ Anthropic 协议转换单元测试（不依赖网络）。"""

from __future__ import annotations

import json

import pytest

import anyrouter2openai as proxy


def test_system_and_messages_conversion():
    request = {
        "model": "claude-sonnet-4-6",
        "messages": [
            {"role": "system", "content": "be nice"},
            {"role": "user", "content": "hello"},
        ],
    }
    result = proxy.convert_openai_to_anthropic(request)
    assert result["model"] == "claude-sonnet-4-6"
    assert result["system"] == [{"type": "text", "text": "be nice"}]
    assert result["messages"] == [{"role": "user", "content": [{"type": "text", "text": "hello"}]}]
    assert result["stream"] is False


def test_consecutive_same_role_messages_are_merged():
    request = {
        "model": "claude-sonnet-4-6",
        "messages": [
            {"role": "user", "content": "one"},
            {"role": "user", "content": "two"},
            {"role": "assistant", "content": "answer"},
            {"role": "user", "content": "three"},
        ],
    }
    result = proxy.convert_openai_to_anthropic(request)
    assert [message["role"] for message in result["messages"]] == ["user", "assistant", "user"]
    assert [block["text"] for block in result["messages"][0]["content"]] == ["one", "two"]


def test_assistant_tool_calls_and_tool_results():
    request = {
        "model": "claude-sonnet-4-6",
        "messages": [
            {"role": "user", "content": "weather?"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "get_weather", "arguments": '{"city":"Paris"}'},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_1", "content": "sunny"},
        ],
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "get_weather",
                    "description": "get weather",
                    "parameters": {"type": "object", "properties": {"city": {"type": "string"}}},
                },
            }
        ],
    }
    result = proxy.convert_openai_to_anthropic(request)
    assistant = result["messages"][1]
    assert assistant["role"] == "assistant"
    assert assistant["content"] == [
        {"type": "tool_use", "id": "call_1", "name": "get_weather", "input": {"city": "Paris"}}
    ]
    tool_result = result["messages"][2]
    assert tool_result["role"] == "user"
    assert tool_result["content"][0] == {
        "type": "tool_result",
        "tool_use_id": "call_1",
        "content": "sunny",
    }
    assert result["tools"][0]["name"] == "get_weather"
    assert result["tool_choice"] == {"type": "auto"}


def test_stop_string_and_choices():
    request = {
        "model": "claude-sonnet-4-6",
        "messages": [{"role": "user", "content": "hi"}],
        "stop": "END",
        "max_completion_tokens": 123,
        "tool_choice": "none",
    }
    result = proxy.convert_openai_to_anthropic(request)
    assert result["stop_sequences"] == ["END"]
    assert result["max_tokens"] == 123


def test_tool_choice_required_and_specific():
    tools = [{"type": "function", "function": {"name": "foo", "parameters": {"type": "object"}}}]
    request = {
        "model": "claude-sonnet-4-6",
        "messages": [{"role": "user", "content": "hi"}],
        "tools": tools,
        "tool_choice": "required",
    }
    assert proxy.convert_openai_to_anthropic(request)["tool_choice"] == {"type": "any"}

    request["tool_choice"] = {"type": "function", "function": {"name": "foo"}}
    assert proxy.convert_openai_to_anthropic(request)["tool_choice"] == {"type": "tool", "name": "foo"}

    request["tool_choice"] = "none"
    result = proxy.convert_openai_to_anthropic(request)
    assert "tools" not in result
    assert "tool_choice" not in result


def test_n_greater_than_one_rejected():
    request = {
        "model": "claude-sonnet-4-6",
        "messages": [{"role": "user", "content": "hi"}],
        "n": 2,
    }
    with pytest.raises(ValueError):
        proxy.convert_openai_to_anthropic(request)


def test_empty_messages_rejected():
    with pytest.raises(ValueError):
        proxy.convert_openai_to_anthropic({"model": "claude-sonnet-4-6", "messages": []})


def test_leading_assistant_gets_user_prefix():
    request = {
        "model": "claude-sonnet-4-6",
        "messages": [{"role": "assistant", "content": "prefill"}],
    }
    result = proxy.convert_openai_to_anthropic(request)
    assert result["messages"][0]["role"] == "user"


def test_finish_reason_mapping():
    assert proxy.map_finish_reason("end_turn") == "stop"
    assert proxy.map_finish_reason("max_tokens") == "length"
    assert proxy.map_finish_reason("tool_use") == "tool_calls"
    assert proxy.map_finish_reason("stop_sequence") == "stop"
    assert proxy.map_finish_reason(None, has_tool_calls=True) == "tool_calls"


def test_response_with_text_and_tool_use():
    anthropic_response = {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "content": [
            {"type": "text", "text": "Let me check."},
            {"type": "tool_use", "id": "toolu_1", "name": "get_weather", "input": {"city": "Paris"}},
        ],
        "stop_reason": "tool_use",
        "usage": {"input_tokens": 10, "output_tokens": 5},
    }
    result = proxy.convert_anthropic_response_to_openai(anthropic_response, "claude-sonnet-4-6", "chatcmpl-1")
    choice = result["choices"][0]
    assert choice["message"]["content"] == "Let me check."
    assert choice["message"]["tool_calls"][0]["function"] == {
        "name": "get_weather",
        "arguments": json.dumps({"city": "Paris"}, ensure_ascii=False),
    }
    assert choice["finish_reason"] == "tool_calls"
    assert result["usage"] == {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}


def test_image_conversion():
    request = {
        "model": "claude-sonnet-4-6",
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "what is this?"},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
                ],
            }
        ],
    }
    result = proxy.convert_openai_to_anthropic(request)
    blocks = result["messages"][0]["content"]
    assert blocks[0] == {"type": "text", "text": "what is this?"}
    assert blocks[1]["source"] == {"type": "base64", "media_type": "image/png", "data": "AAAA"}
