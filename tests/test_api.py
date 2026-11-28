"""HTTP 层测试：用 MockTransport 模拟上游，不依赖真实网络。"""

from __future__ import annotations

import json
import os
import tempfile

import httpx
import pytest
from fastapi.testclient import TestClient

os.environ["ENV_FILE_PATH"] = os.path.join(tempfile.mkdtemp(prefix="anyrouter-test-"), ".env")
os.environ["ADMIN_LOGIN_MAX_ATTEMPTS"] = "3"

import anyrouter2anthropic as anthropic_proxy
import anyrouter2openai as openai_proxy
import codex_anyrouter_proxy as codex_proxy


def _client(module, handler):
    module.http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return TestClient(module.app)


def _sse(events: list[dict]) -> bytes:
    return b"".join(
        f"event: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n".encode()
        for event in events
    )


def _anthropic_message(text: str = "hi") -> dict:
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "content": [{"type": "text", "text": text}],
        "model": "claude-sonnet-4-6",
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {"input_tokens": 3, "output_tokens": 2},
    }


# ---------------- OpenAI 代理 (9999) ----------------


def test_openai_models_requires_auth():
    client = _client(openai_proxy, lambda request: httpx.Response(500))
    response = client.get("/v1/models")
    assert response.status_code == 401
    body = response.json()
    assert body["error"]["type"] == "authentication_error"
    assert body["error"]["code"] == 401


def test_openai_models_catalog_contains_new_models():
    client = _client(openai_proxy, lambda request: httpx.Response(500))
    response = client.get("/v1/models", headers={"Authorization": "Bearer sk-test"})
    assert response.status_code == 200
    ids = [item["id"] for item in response.json()["data"]]
    assert "claude-sonnet-4-6" in ids
    assert "claude-opus-4-6" in ids
    assert response.json()["object"] == "list"


def test_openai_non_stream_mapping_and_response():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json=_anthropic_message("hello"), headers={"content-type": "application/json"})

    client = _client(openai_proxy, handler)
    response = client.post(
        "/v1/chat/completions",
        headers={"Authorization": "Bearer sk-upstream"},
        json={
            "model": "claude-sonnet-4-6",
            "messages": [{"role": "user", "content": "hi"}],
            "stop": "END",
            "max_completion_tokens": 128,
            "stream": False,
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["choices"][0]["message"]["content"] == "hello"
    assert body["choices"][0]["finish_reason"] == "stop"
    assert body["usage"] == {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5}

    assert captured["path"] == "/v1/messages"
    assert captured["headers"]["x-api-key"] == "sk-upstream"
    assert captured["body"]["stream"] is False
    assert captured["body"]["max_tokens"] == 128
    assert captured["body"]["stop_sequences"] == ["END"]


def test_openai_non_stream_returns_tool_calls():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "content": [
                    {"type": "text", "text": "checking"},
                    {"type": "tool_use", "id": "toolu_1", "name": "get_weather", "input": {"city": "Paris"}},
                ],
                "stop_reason": "tool_use",
                "usage": {"input_tokens": 1, "output_tokens": 1},
            },
            headers={"content-type": "application/json"},
        )

    client = _client(openai_proxy, handler)
    response = client.post(
        "/v1/chat/completions",
        headers={"Authorization": "Bearer sk-upstream"},
        json={"model": "claude-sonnet-4-6", "messages": [{"role": "user", "content": "hi"}]},
    )
    message = response.json()["choices"][0]["message"]
    assert message["tool_calls"][0]["function"]["name"] == "get_weather"
    assert json.loads(message["tool_calls"][0]["function"]["arguments"]) == {"city": "Paris"}
    assert response.json()["choices"][0]["finish_reason"] == "tool_calls"


def test_openai_stream_text_and_usage():
    events = [
        {"type": "message_start", "message": {"usage": {"input_tokens": 7, "output_tokens": 0}}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hello"}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": " world"}},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 2}},
        {"type": "message_stop"},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_sse(events), headers={"content-type": "text/event-stream"})

    client = _client(openai_proxy, handler)
    with client.stream(
        "POST",
        "/v1/chat/completions",
        headers={"Authorization": "Bearer sk-upstream"},
        json={
            "model": "claude-sonnet-4-6",
            "messages": [{"role": "user", "content": "hi"}],
            "stream": True,
            "stream_options": {"include_usage": True},
        },
    ) as response:
        lines = [line for line in response.iter_lines() if line.startswith("data: ")]

    payloads = [json.loads(line[6:]) for line in lines if line[6:] != "[DONE]"]
    content = "".join(
        payload["choices"][0]["delta"].get("content", "")
        for payload in payloads
        if payload.get("choices")
    )
    assert content == "Hello world"
    finish = [payload for payload in payloads if payload.get("choices") and payload["choices"][0].get("finish_reason")]
    assert finish[-1]["choices"][0]["finish_reason"] == "stop"
    usage = [payload for payload in payloads if not payload.get("choices") and payload.get("usage")]
    assert usage[-1]["usage"] == {"prompt_tokens": 7, "completion_tokens": 2, "total_tokens": 9}
    assert lines[-1] == "data: [DONE]"


def test_openai_stream_tool_arguments():
    events = [
        {"type": "message_start", "message": {"usage": {"input_tokens": 1, "output_tokens": 0}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "tool_use", "id": "toolu_1", "name": "get_weather"}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": '{"city":'}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "input_json_delta", "partial_json": ' "Paris"}'}},
        {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 1}},
        {"type": "message_stop"},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_sse(events), headers={"content-type": "text/event-stream"})

    client = _client(openai_proxy, handler)
    with client.stream(
        "POST",
        "/v1/chat/completions",
        headers={"Authorization": "Bearer sk-upstream"},
        json={"model": "claude-sonnet-4-6", "messages": [{"role": "user", "content": "hi"}], "stream": True},
    ) as response:
        lines = [line for line in response.iter_lines() if line.startswith("data: ")]

    payloads = [json.loads(line[6:]) for line in lines if line[6:] != "[DONE]"]
    tool_deltas = [
        payload["choices"][0]["delta"]["tool_calls"][0]
        for payload in payloads
        if payload.get("choices") and payload["choices"][0]["delta"].get("tool_calls")
    ]
    assert tool_deltas[0]["function"]["name"] == "get_weather"
    arguments = "".join(delta.get("function", {}).get("arguments", "") for delta in tool_deltas)
    assert json.loads(arguments) == {"city": "Paris"}
    finish = [payload for payload in payloads if payload.get("choices") and payload["choices"][0].get("finish_reason")]
    assert finish[-1]["choices"][0]["finish_reason"] == "tool_calls"


def test_openai_upstream_error_shape():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            json={"error": {"type": "rate_limit_error", "message": "quota exceeded"}},
            headers={"content-type": "application/json"},
        )

    client = _client(openai_proxy, handler)
    response = client.post(
        "/v1/chat/completions",
        headers={"Authorization": "Bearer sk-upstream"},
        json={"model": "claude-sonnet-4-6", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert response.status_code == 429
    assert response.json()["error"]["message"] == "quota exceeded"
    assert response.json()["error"]["type"] == "rate_limit_error"


# ---------------- Anthropic 代理 (9998) ----------------


def test_anthropic_models_catalog():
    client = _client(anthropic_proxy, lambda request: httpx.Response(500))
    response = client.get("/v1/models")
    assert response.status_code == 200
    ids = [item["id"] for item in response.json()["data"]]
    assert "claude-sonnet-4-6" in ids
    assert response.json()["has_more"] is False


def test_anthropic_count_tokens_forwarding():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["body"] = json.loads(request.content)
        captured["key"] = request.headers.get("x-api-key")
        return httpx.Response(200, json={"input_tokens": 42}, headers={"content-type": "application/json"})

    client = _client(anthropic_proxy, handler)
    response = client.post(
        "/v1/messages/count_tokens",
        headers={"x-api-key": "sk-upstream", "anthropic-version": "2023-06-01"},
        json={"model": "claude-sonnet-4-6", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert response.status_code == 200
    assert response.json() == {"input_tokens": 42}
    assert captured["path"] == "/v1/messages/count_tokens"
    assert captured["key"] == "sk-upstream"
    assert captured["body"]["model"] == "claude-sonnet-4-6"


def test_anthropic_stream_passthrough():
    events = [
        {"type": "message_start", "message": {"id": "msg_1"}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "hi"}},
        {"type": "message_stop"},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_sse(events), headers={"content-type": "text/event-stream"})

    client = _client(anthropic_proxy, handler)
    with client.stream(
        "POST",
        "/v1/messages",
        headers={"x-api-key": "sk-upstream"},
        json={"model": "claude-sonnet-4-6", "max_tokens": 10, "stream": True, "messages": [{"role": "user", "content": "hi"}]},
    ) as response:
        text = "".join(response.iter_text())
    assert "event: message_start" in text
    assert "event: message_stop" in text


def test_anthropic_missing_key_error_shape():
    client = _client(anthropic_proxy, lambda request: httpx.Response(500))
    response = client.post("/v1/messages", json={"model": "claude-sonnet-4-6", "messages": []})
    assert response.status_code == 401
    assert response.json()["type"] == "error"
    assert response.json()["error"]["type"] == "authentication_error"


# ---------------- Codex 代理 (9996) ----------------


def test_codex_open_relay_is_rejected():
    codex_proxy.runtime_config.api_keys = ["sk-server-upstream"]
    codex_proxy.runtime_config.proxy_api_keys = []
    client = _client(codex_proxy, lambda request: httpx.Response(200, json={"data": []}))
    response = client.get("/v1/models", headers={"Authorization": "Bearer sk-anyone"})
    assert response.status_code == 503
    assert response.json()["error"]["type"] == "configuration_error"


def test_codex_admin_login_and_config():
    codex_proxy._login_failures.clear()
    codex_proxy.runtime_config.api_keys = []
    codex_proxy.runtime_config.proxy_api_keys = ["sk-proxy"]
    client = _client(codex_proxy, lambda request: httpx.Response(200, json={"data": []}))

    bad = client.post("/admin/api/login", json={"username": "admin", "password": "wrong-password"})
    assert bad.status_code == 401

    good = client.post(
        "/admin/api/login",
        json={"username": codex_proxy.runtime_config.admin_username, "password": codex_proxy.runtime_config.admin_password},
    )
    assert good.status_code == 200
    token = good.json()["token"]

    unauthorized = client.get("/admin/api/config")
    assert unauthorized.status_code == 401

    config = client.get("/admin/api/config", headers={"Authorization": f"Bearer {token}"})
    assert config.status_code == 200
    assert config.json()["proxy_api_keys"]["enabled"] is True
    assert config.json()["admin"]["username"] == "admin"


def test_codex_admin_login_rate_limited():
    codex_proxy._login_failures.clear()
    client = _client(codex_proxy, lambda request: httpx.Response(200, json={"data": []}))
    for _ in range(3):
        response = client.post("/admin/api/login", json={"username": "admin", "password": "wrong-password"})
        assert response.status_code == 401
    blocked = client.post("/admin/api/login", json={"username": "admin", "password": "wrong-password"})
    assert blocked.status_code == 429
    assert "Retry-After" in blocked.headers
    codex_proxy._login_failures.clear()


def test_codex_admin_page_served():
    client = _client(codex_proxy, lambda request: httpx.Response(200, json={"data": []}))
    response = client.get("/admin")
    assert response.status_code == 200
    assert "id=\"root\"" in response.text


def test_codex_password_change_invalidates_old_token():
    codex_proxy._login_failures.clear()
    client = _client(codex_proxy, lambda request: httpx.Response(200, json={"data": []}))
    old_password = codex_proxy.runtime_config.admin_password
    login = client.post(
        "/admin/api/login",
        json={"username": codex_proxy.runtime_config.admin_username, "password": old_password},
    )
    token = login.json()["token"]

    changed = client.put(
        "/admin/api/password",
        headers={"Authorization": f"Bearer {token}"},
        json={"old_password": old_password, "new_password": "new-strong-password-123"},
    )
    assert changed.status_code == 200

    expired = client.get("/admin/api/config", headers={"Authorization": f"Bearer {token}"})
    assert expired.status_code == 401

    # 还原，避免影响其他测试/本地环境
    codex_proxy.runtime_config.update_admin_password("new-strong-password-123", old_password)


# ---------------- Codex Chat Completions → Responses 桥接 ----------------


def test_codex_chat_bridge_converts_tools_and_tool_results():
    codex_proxy.runtime_config.api_keys = ["sk-server"]
    codex_proxy.runtime_config.proxy_api_keys = ["sk-proxy"]
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"output": [], "status": "completed", "usage": {"input_tokens": 1, "output_tokens": 1}},
            headers={"content-type": "application/json"},
        )

    client = _client(codex_proxy, handler)
    response = client.post(
        "/v1/chat/completions",
        headers={"Authorization": "Bearer sk-proxy"},
        json={
            "model": "gpt-5.5",
            "messages": [
                {"role": "user", "content": "weather?"},
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {"id": "call_1", "type": "function", "function": {"name": "get_weather", "arguments": '{"city":"Paris"}'}}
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
            "tool_choice": {"type": "function", "function": {"name": "get_weather"}},
        },
    )
    assert response.status_code == 200
    body = captured["body"]
    assert captured["path"].endswith("/responses")
    assert [item["type"] for item in body["input"]] == ["message", "function_call", "function_call_output"]
    assert body["input"][1]["name"] == "get_weather"
    assert body["input"][1]["arguments"] == '{"city":"Paris"}'
    assert body["input"][2]["call_id"] == "call_1"
    assert body["tools"][0]["name"] == "get_weather"
    assert body["tool_choice"] == {"type": "function", "name": "get_weather"}


def test_codex_chat_bridge_non_stream_returns_tool_calls():
    codex_proxy.runtime_config.api_keys = ["sk-server"]
    codex_proxy.runtime_config.proxy_api_keys = ["sk-proxy"]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text=(
                'data: {"type":"response.output_item.added","item":{"id":"fc_1","type":"function_call","call_id":"call_1","name":"get_weather","arguments":""}}\n\n'
                'data: {"type":"response.function_call_arguments.delta","item_id":"fc_1","delta":"{\\"city\\":\\"Paris\\"}"}\n\n'
                'data: {"type":"response.completed","response":{"status":"completed","output":[{"id":"fc_1","type":"function_call","call_id":"call_1","name":"get_weather","arguments":"{\\"city\\":\\"Paris\\"}"}],"usage":{"input_tokens":1,"output_tokens":2}}}\n\n'
                "data: [DONE]\n\n"
            ),
            headers={"content-type": "text/event-stream"},
        )

    client = _client(codex_proxy, handler)
    response = client.post(
        "/v1/chat/completions",
        headers={"Authorization": "Bearer sk-proxy"},
        json={"model": "gpt-5.5", "messages": [{"role": "user", "content": "weather?"}]},
    )
    assert response.status_code == 200
    choice = response.json()["choices"][0]
    assert choice["finish_reason"] == "tool_calls"
    assert choice["message"]["tool_calls"][0]["function"]["name"] == "get_weather"
    assert json.loads(choice["message"]["tool_calls"][0]["function"]["arguments"]) == {"city": "Paris"}


def test_codex_chat_bridge_stream_tool_deltas():
    codex_proxy.runtime_config.api_keys = ["sk-server"]
    codex_proxy.runtime_config.proxy_api_keys = ["sk-proxy"]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text=(
                'data: {"type":"response.output_item.added","item":{"id":"fc_1","type":"function_call","call_id":"call_1","name":"get_weather","arguments":""}}\n\n'
                'data: {"type":"response.function_call_arguments.delta","item_id":"fc_1","delta":"{\\"city\\":"}\n\n'
                'data: {"type":"response.function_call_arguments.delta","item_id":"fc_1","delta":"\\"Paris\\"}"}\n\n'
                'data: {"type":"response.completed","response":{"status":"completed","output":[]}}\n\n'
                "data: [DONE]\n\n"
            ),
            headers={"content-type": "text/event-stream"},
        )

    client = _client(codex_proxy, handler)
    with client.stream(
        "POST",
        "/v1/chat/completions",
        headers={"Authorization": "Bearer sk-proxy"},
        json={"model": "gpt-5.5", "messages": [{"role": "user", "content": "weather?"}], "stream": True},
    ) as response:
        lines = [line for line in response.iter_lines() if line.startswith("data: ")]

    payloads = [json.loads(line[6:]) for line in lines if line[6:] != "[DONE]"]
    tool_deltas = [
        payload["choices"][0]["delta"]["tool_calls"][0]
        for payload in payloads
        if payload.get("choices") and payload["choices"][0]["delta"].get("tool_calls")
    ]
    assert tool_deltas[0]["function"]["name"] == "get_weather"
    arguments = "".join(delta.get("function", {}).get("arguments", "") for delta in tool_deltas)
    assert json.loads(arguments) == {"city": "Paris"}
    finish = [payload for payload in payloads if payload.get("choices") and payload["choices"][0].get("finish_reason")]
    assert finish[-1]["choices"][0]["finish_reason"] == "tool_calls"
