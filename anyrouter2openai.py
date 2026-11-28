"""
AnyRouter2OpenAI - OpenAI 协议代理服务（Node.js 中转模式）

将 OpenAI Chat Completions 协议转换为 Anthropic Messages 协议，通过 Node.js 代理层转发。
支持：多 Key 轮询、工具调用（function calling）、图片、流式增量、错误格式转换。

架构:
  客户端 → Python 代理 (9999) → Node.js 代理 (4000) → anyrouter.top

使用方式：
1. 启动 Node.js 代理: cd node-proxy && npm install && npm start
2. 启动 Python 代理: python anyrouter2openai.py
3. 配置客户端 base_url 为: http://localhost:9999/v1
4. 多 key 轮询: Authorization: Bearer sk-key1,sk-key2
"""

from __future__ import annotations

import itertools
import json
import logging
import os
import time
import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from model_catalog import openai_models

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

NODE_PROXY_URL = os.getenv("NODE_PROXY_URL", "http://127.0.0.1:4000").rstrip("/")
HTTP_TIMEOUT = float(os.getenv("HTTP_TIMEOUT", "120"))
DEFAULT_MAX_TOKENS = int(os.getenv("DEFAULT_MAX_TOKENS", "8192"))
FORCE_NON_STREAM = os.getenv("FORCE_NON_STREAM", "false").lower() in ("true", "1", "yes", "on")
MAX_BODY_BYTES = int(os.getenv("MAX_BODY_MB", "50")) * 1024 * 1024
DEBUG_REQUEST_LOG = os.getenv("DEBUG_REQUEST_LOG", "false").lower() in ("true", "1", "yes", "on")
CORS_ORIGINS = [origin.strip() for origin in os.getenv("CORS_ORIGINS", "*").split(",") if origin.strip()]

# 全局轮询计数器：必须跨请求共享，否则永远只命中第一个 Key
_rr_counter = itertools.count()


@dataclass
class Account:
    """API 账号"""

    api_key: str
    name: str = ""


def select_account(api_keys: list[str]) -> Account | None:
    keys = [key.strip() for key in api_keys if key and key.strip()]
    if not keys:
        return None
    index = next(_rr_counter) % len(keys)
    return Account(api_key=keys[index], name=f"key_{index + 1}")


http_client: httpx.AsyncClient | None = None


def get_client() -> httpx.AsyncClient:
    if http_client is None:
        raise RuntimeError("HTTP client not initialized")
    return http_client


def extract_api_keys(request: Request) -> list[str]:
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        auth_header = auth_header[7:]
    if not auth_header:
        auth_header = request.headers.get("x-api-key", "")
    return [key.strip() for key in auth_header.split(",") if key.strip()]


def generate_request_id() -> str:
    return f"chatcmpl-{uuid.uuid4().hex[:12]}"


async def read_json_body(request: Request) -> dict[str, Any]:
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > MAX_BODY_BYTES:
                raise HTTPException(status_code=413, detail="请求体超过大小上限")
        except ValueError:
            raise HTTPException(status_code=400, detail="Content-Length 不合法")

    raw = await request.body()
    if len(raw) > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="请求体超过大小上限")

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="请求体不是合法 JSON")
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")
    return data


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    global http_client
    http_client = httpx.AsyncClient(timeout=HTTP_TIMEOUT)
    logger.info("Started: OpenAI -> Anthropic proxy (via Node.js)")
    logger.info("Node.js proxy URL: %s", NODE_PROXY_URL)
    if FORCE_NON_STREAM:
        logger.info("FORCE_NON_STREAM enabled")
    yield
    await http_client.aclose()


app = FastAPI(title="AnyRouter OpenAI Proxy (Node.js Mode)", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


def _error_type_for_status(status_code: int) -> str:
    if status_code in (400, 422):
        return "invalid_request_error"
    if status_code == 401:
        return "authentication_error"
    if status_code == 403:
        return "permission_error"
    if status_code == 404:
        return "not_found_error"
    if status_code == 429:
        return "rate_limit_error"
    if status_code == 413:
        return "invalid_request_error"
    if status_code >= 500:
        return "api_error"
    return "invalid_request_error"


def openai_error_body(detail: Any, status_code: int = 500) -> dict[str, Any]:
    """把各种错误统一成 OpenAI 错误信封。"""
    message = ""
    error_type = _error_type_for_status(status_code)

    if isinstance(detail, dict):
        if isinstance(detail.get("error"), dict):
            nested = detail["error"]
            message = str(nested.get("message") or "")
            error_type = str(nested.get("type") or error_type)
        else:
            message = str(detail.get("message") or detail.get("detail") or detail)
    elif isinstance(detail, str):
        message = detail
        try:
            parsed = json.loads(detail)
            if isinstance(parsed, dict) and isinstance(parsed.get("error"), dict):
                message = str(parsed["error"].get("message") or detail)
                error_type = str(parsed["error"].get("type") or error_type)
        except json.JSONDecodeError:
            pass
    else:
        message = str(detail)

    return {"error": {"message": message or "上游请求失败", "type": error_type, "code": status_code}}


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content=openai_error_body(exc.detail, exc.status_code))


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(status_code=400, content=openai_error_body(exc.errors(), 400))


def build_forwarding_headers(api_key: str, original_headers: dict[str, str] | None = None) -> dict[str, str]:
    """构建转发到 Node.js 代理的请求头，透传客户端的特殊头。"""
    skip_headers = {
        "host", "content-length", "transfer-encoding", "connection",
        "keep-alive", "upgrade", "proxy-authorization", "proxy-connection",
        "accept-encoding", "authorization", "x-api-key", "cookie",
    }
    headers: dict[str, str] = {}
    if original_headers:
        for key, value in original_headers.items():
            if key.lower() not in skip_headers:
                headers[key] = value
    headers["Content-Type"] = "application/json"
    headers["x-api-key"] = api_key
    return headers


def _text_block(text: str) -> dict[str, Any] | None:
    if not isinstance(text, str) or not text:
        return None
    return {"type": "text", "text": text}


def _convert_image(item: dict[str, Any]) -> dict[str, Any] | None:
    image = item.get("image_url")
    if isinstance(image, dict):
        url = image.get("url", "")
    elif isinstance(image, str):
        url = image
    else:
        url = ""
    if not url:
        return None
    if url.startswith("data:"):
        header, _, data = url.partition(",")
        if ";base64" in header and data:
            media_type = header[5:].split(";")[0] or "image/png"
            return {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": data}}
        return None
    return {"type": "image", "source": {"type": "url", "url": url}}


def convert_message_content(content: Any) -> list[dict[str, Any]]:
    """把 OpenAI 的 message.content 转成 Anthropic 内容块数组。"""
    if content is None:
        return []
    if isinstance(content, str):
        block = _text_block(content)
        return [block] if block else []
    if not isinstance(content, list):
        block = _text_block(str(content))
        return [block] if block else []

    blocks: list[dict[str, Any]] = []
    for item in content:
        if isinstance(item, str):
            block = _text_block(item)
            if block:
                blocks.append(block)
            continue
        if not isinstance(item, dict):
            continue
        item_type = item.get("type")
        if item_type in ("text", "input_text", "output_text"):
            block = _text_block(str(item.get("text", "")))
            if block:
                blocks.append(block)
        elif item_type in ("image_url", "input_image"):
            image = _convert_image(item)
            if image:
                blocks.append(image)
    return blocks


def convert_tool_calls(tool_calls: Any) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for tool_call in tool_calls or []:
        if not isinstance(tool_call, dict):
            continue
        function = tool_call.get("function") or {}
        name = function.get("name")
        if not name:
            continue
        raw_arguments = function.get("arguments")
        if isinstance(raw_arguments, str) and raw_arguments.strip():
            try:
                arguments = json.loads(raw_arguments)
            except json.JSONDecodeError:
                arguments = {"_raw": raw_arguments}
        elif isinstance(raw_arguments, dict):
            arguments = raw_arguments
        else:
            arguments = {}
        if not isinstance(arguments, dict):
            arguments = {"_raw": arguments}
        blocks.append(
            {
                "type": "tool_use",
                "id": tool_call.get("id") or f"toolu_{uuid.uuid4().hex[:24]}",
                "name": name,
                "input": arguments,
            }
        )
    return blocks


def convert_tools(tools: Any) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for tool in tools or []:
        if not isinstance(tool, dict):
            continue
        if tool.get("type", "function") != "function":
            continue
        function = tool.get("function") or {}
        name = function.get("name")
        if not name:
            continue
        schema = function.get("parameters")
        if not isinstance(schema, dict):
            schema = {"type": "object", "properties": {}}
        result.append(
            {
                "name": name,
                "description": function.get("description") or "",
                "input_schema": schema,
            }
        )
    return result


def convert_tool_choice(choice: Any, has_tools: bool) -> tuple[dict[str, Any] | None, bool]:
    """返回 (Anthropic tool_choice, 是否保留 tools)。"""
    if not has_tools:
        return None, False
    if choice is None or choice == "auto":
        return {"type": "auto"}, True
    if choice == "required":
        return {"type": "any"}, True
    if choice == "none":
        return None, False
    if isinstance(choice, dict):
        function = choice.get("function") or {}
        name = function.get("name") or choice.get("name")
        if name:
            return {"type": "tool", "name": name}, True
    return {"type": "auto"}, True


def _append_message(messages: list[dict[str, Any]], role: str, blocks: list[dict[str, Any]]) -> None:
    if not blocks:
        return
    if messages and messages[-1]["role"] == role:
        messages[-1]["content"].extend(blocks)
    else:
        messages.append({"role": role, "content": blocks})


def convert_openai_to_anthropic(openai_request: dict[str, Any]) -> dict[str, Any]:
    """将 OpenAI 请求格式转换为 Anthropic 格式。"""
    openai_messages = openai_request.get("messages")
    if not isinstance(openai_messages, list) or not openai_messages:
        raise ValueError("messages 不能为空")

    model = openai_request.get("model")
    if not model:
        raise ValueError("model 不能为空")

    n = openai_request.get("n")
    if n is not None and int(n) != 1:
        raise ValueError("本代理只支持 n=1")

    system_blocks: list[dict[str, Any]] = []
    chat_messages: list[dict[str, Any]] = []

    for message in openai_messages:
        if not isinstance(message, dict):
            continue
        role = message.get("role") or "user"
        content = message.get("content")

        if role in ("system", "developer"):
            system_blocks.extend(convert_message_content(content))
            continue

        if role == "assistant":
            blocks = convert_message_content(content)
            blocks.extend(convert_tool_calls(message.get("tool_calls")))
            legacy_call = message.get("function_call")
            if isinstance(legacy_call, dict):
                blocks.extend(
                    convert_tool_calls(
                        [{"id": "call_legacy", "type": "function", "function": legacy_call}]
                    )
                )
            _append_message(chat_messages, "assistant", blocks)
            continue

        if role in ("tool", "function"):
            tool_call_id = message.get("tool_call_id") or message.get("name") or "unknown"
            if isinstance(content, str):
                tool_content: Any = content
            elif isinstance(content, list):
                tool_content = convert_message_content(content)
            else:
                tool_content = str(content or "")
            block = {
                "type": "tool_result",
                "tool_use_id": tool_call_id,
                "content": tool_content,
            }
            _append_message(chat_messages, "user", [block])
            continue

        blocks = convert_message_content(content)
        _append_message(chat_messages, "user", blocks)

    if not chat_messages:
        raise ValueError("messages 中没有可转换的对话内容")

    # Anthropic 要求首条消息必须是 user 角色
    if chat_messages[0]["role"] != "user":
        chat_messages.insert(0, {"role": "user", "content": [{"type": "text", "text": "请继续。"}]})

    anthropic_request: dict[str, Any] = {
        "model": model,
        "messages": chat_messages,
        "max_tokens": openai_request.get("max_completion_tokens")
        or openai_request.get("max_tokens")
        or DEFAULT_MAX_TOKENS,
        "stream": bool(openai_request.get("stream", False)),
    }

    if system_blocks:
        anthropic_request["system"] = system_blocks

    for openai_key, anthropic_key in (("temperature", "temperature"), ("top_p", "top_p")):
        value = openai_request.get(openai_key)
        if value is not None:
            anthropic_request[anthropic_key] = value

    stop = openai_request.get("stop")
    if isinstance(stop, str):
        anthropic_request["stop_sequences"] = [stop]
    elif isinstance(stop, list):
        sequences = [item for item in stop if isinstance(item, str) and item]
        if sequences:
            anthropic_request["stop_sequences"] = sequences

    tools = convert_tools(openai_request.get("tools"))
    tool_choice, keep_tools = convert_tool_choice(openai_request.get("tool_choice"), bool(tools))
    if keep_tools:
        anthropic_request["tools"] = tools
        choice = tool_choice or {"type": "auto"}
        if openai_request.get("parallel_tool_calls") is False:
            choice = {**choice, "disable_parallel_tool_use": True}
        anthropic_request["tool_choice"] = choice

    return anthropic_request


_FINISH_REASON_MAP = {
    "end_turn": "stop",
    "max_tokens": "length",
    "tool_use": "tool_calls",
    "stop_sequence": "stop",
    "refusal": "content_filter",
}


def map_finish_reason(stop_reason: str | None, has_tool_calls: bool = False) -> str:
    if has_tool_calls and not stop_reason:
        return "tool_calls"
    return _FINISH_REASON_MAP.get(stop_reason or "", "stop")


def convert_anthropic_response_to_openai(
    anthropic_response: dict[str, Any], model: str, request_id: str
) -> dict[str, Any]:
    """将 Anthropic 响应转换为 OpenAI 格式（含工具调用）。"""
    texts: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    for block in anthropic_response.get("content", []) or []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text":
            texts.append(str(block.get("text", "")))
        elif block.get("type") == "tool_use":
            tool_calls.append(
                {
                    "id": block.get("id") or f"call_{uuid.uuid4().hex[:24]}",
                    "type": "function",
                    "function": {
                        "name": block.get("name", ""),
                        "arguments": json.dumps(block.get("input") or {}, ensure_ascii=False),
                    },
                }
            )

    usage = anthropic_response.get("usage") or {}
    input_tokens = int(usage.get("input_tokens") or 0)
    output_tokens = int(usage.get("output_tokens") or 0)
    message: dict[str, Any] = {
        "role": "assistant",
        "content": "".join(texts) if texts else (None if tool_calls else ""),
    }
    if tool_calls:
        message["tool_calls"] = tool_calls

    return {
        "id": request_id,
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": message,
                "finish_reason": map_finish_reason(anthropic_response.get("stop_reason"), bool(tool_calls)),
            }
        ],
        "usage": {
            "prompt_tokens": input_tokens,
            "completion_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
        },
    }


def _chunk_payload(
    request_id: str,
    model: str,
    delta: dict[str, Any] | None = None,
    finish_reason: str | None = None,
    usage: dict[str, int] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": request_id,
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": model,
        "choices": [{"index": 0, "delta": delta or {}, "finish_reason": finish_reason}],
    }
    if usage is not None:
        payload["usage"] = usage
        payload["choices"] = []
    return payload


def sse(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


async def stream_response(
    anthropic_request: dict[str, Any],
    account: Account,
    headers: dict[str, str],
    request_id: str,
    model: str,
    include_usage: bool,
) -> AsyncGenerator[str, None]:
    """转发 Anthropic SSE 并实时转换为 OpenAI chunk。"""
    client = get_client()
    sent_role = False
    finish_reason: str | None = None
    usage: dict[str, int] = {}
    tool_indexes: dict[int, int] = {}
    next_tool_index = 0

    def role_chunk() -> str:
        return sse(_chunk_payload(request_id, model, delta={"role": "assistant"}))

    try:
        async with client.stream(
            "POST", f"{NODE_PROXY_URL}/v1/messages", headers=headers, json=anthropic_request
        ) as resp:
            if resp.status_code != 200:
                error_text = (await resp.aread()).decode("utf-8", errors="replace")
                logger.error("[%s] Upstream error %d: %s", account.name, resp.status_code, error_text[:300])
                yield sse(openai_error_body(error_text, resp.status_code))
                yield "data: [DONE]\n\n"
                return

            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                payload_text = line[5:].strip()
                if not payload_text:
                    continue
                try:
                    event = json.loads(payload_text)
                except json.JSONDecodeError:
                    continue

                event_type = event.get("type")

                if event_type == "message_start":
                    message = event.get("message") or {}
                    message_usage = message.get("usage") or {}
                    usage["prompt_tokens"] = int(message_usage.get("input_tokens") or 0)
                    usage["completion_tokens"] = int(message_usage.get("output_tokens") or 0)
                    if not sent_role:
                        yield role_chunk()
                        sent_role = True

                elif event_type == "content_block_start":
                    block = event.get("content_block") or {}
                    if block.get("type") == "tool_use":
                        if not sent_role:
                            yield role_chunk()
                            sent_role = True
                        block_index = int(event.get("index", 0))
                        tool_index = next_tool_index
                        next_tool_index += 1
                        tool_indexes[block_index] = tool_index
                        yield sse(
                            _chunk_payload(
                                request_id,
                                model,
                                delta={
                                    "tool_calls": [
                                        {
                                            "index": tool_index,
                                            "id": block.get("id") or f"call_{uuid.uuid4().hex[:24]}",
                                            "type": "function",
                                            "function": {"name": block.get("name", ""), "arguments": ""},
                                        }
                                    ]
                                },
                            )
                        )

                elif event_type == "content_block_delta":
                    delta = event.get("delta") or {}
                    delta_type = delta.get("type")
                    if delta_type == "text_delta" and delta.get("text"):
                        if not sent_role:
                            yield role_chunk()
                            sent_role = True
                        yield sse(_chunk_payload(request_id, model, delta={"content": delta["text"]}))
                    elif delta_type == "input_json_delta":
                        block_index = int(event.get("index", 0))
                        tool_index = tool_indexes.get(block_index)
                        if tool_index is not None and delta.get("partial_json"):
                            yield sse(
                                _chunk_payload(
                                    request_id,
                                    model,
                                    delta={
                                        "tool_calls": [
                                            {
                                                "index": tool_index,
                                                "function": {"arguments": delta["partial_json"]},
                                            }
                                        ]
                                    },
                                )
                            )

                elif event_type == "message_delta":
                    delta = event.get("delta") or {}
                    if delta.get("stop_reason"):
                        finish_reason = map_finish_reason(delta["stop_reason"], bool(tool_indexes))
                    delta_usage = event.get("usage") or {}
                    if delta_usage.get("output_tokens") is not None:
                        usage["completion_tokens"] = int(delta_usage["output_tokens"])

                elif event_type == "error":
                    error = event.get("error") or {}
                    yield sse(
                        {
                            "error": {
                                "message": error.get("message") or "上游流式错误",
                                "type": error.get("type") or "api_error",
                            }
                        }
                    )
                    yield "data: [DONE]\n\n"
                    return

                elif event_type == "message_stop":
                    break

            if not sent_role:
                yield role_chunk()
            if finish_reason is None:
                finish_reason = map_finish_reason(None, bool(tool_indexes))
            yield sse(_chunk_payload(request_id, model, finish_reason=finish_reason))

            if include_usage:
                prompt_tokens = usage.get("prompt_tokens", 0)
                completion_tokens = usage.get("completion_tokens", 0)
                yield sse(
                    _chunk_payload(
                        request_id,
                        model,
                        usage={
                            "prompt_tokens": prompt_tokens,
                            "completion_tokens": completion_tokens,
                            "total_tokens": prompt_tokens + completion_tokens,
                        },
                    )
                )
            yield "data: [DONE]\n\n"

    except httpx.TimeoutException:
        logger.error("[%s] Timeout", account.name)
        yield sse(openai_error_body("请求超时", 504))
        yield "data: [DONE]\n\n"
    except httpx.HTTPError as exc:
        logger.error("[%s] HTTP error: %s", account.name, exc)
        yield sse(openai_error_body(str(exc), 502))
        yield "data: [DONE]\n\n"


async def stream_from_non_stream(
    anthropic_request: dict[str, Any],
    account: Account,
    headers: dict[str, str],
    request_id: str,
    model: str,
    include_usage: bool,
) -> AsyncGenerator[str, None]:
    """非流式后端 + 流式前端：一次性收到完整响应后再切片。"""
    client = get_client()
    payload = {**anthropic_request, "stream": False}

    try:
        resp = await client.post(f"{NODE_PROXY_URL}/v1/messages", headers=headers, json=payload)
        if resp.status_code != 200:
            logger.error("[%s] Upstream error %d: %s", account.name, resp.status_code, resp.text[:300])
            yield sse(openai_error_body(resp.text, resp.status_code))
            yield "data: [DONE]\n\n"
            return

        anthropic_response = resp.json()
        converted = convert_anthropic_response_to_openai(anthropic_response, model, request_id)
        message = converted["choices"][0]["message"]

        yield sse(_chunk_payload(request_id, model, delta={"role": "assistant"}))
        if message.get("content"):
            yield sse(_chunk_payload(request_id, model, delta={"content": message["content"]}))
        if message.get("tool_calls"):
            tool_calls = [{"index": index, **tool_call} for index, tool_call in enumerate(message["tool_calls"])]
            yield sse(_chunk_payload(request_id, model, delta={"tool_calls": tool_calls}))
        yield sse(
            _chunk_payload(
                request_id,
                model,
                finish_reason=converted["choices"][0]["finish_reason"],
            )
        )
        if include_usage:
            yield sse(_chunk_payload(request_id, model, usage=converted["usage"]))
        yield "data: [DONE]\n\n"

    except httpx.TimeoutException:
        logger.error("[%s] Timeout", account.name)
        yield sse(openai_error_body("请求超时", 504))
        yield "data: [DONE]\n\n"
    except httpx.HTTPError as exc:
        logger.error("[%s] HTTP error: %s", account.name, exc)
        yield sse(openai_error_body(str(exc), 502))
        yield "data: [DONE]\n\n"


@app.post("/v1/chat/completions", response_model=None)
async def chat_completions(request: Request):
    api_keys = extract_api_keys(request)
    if not api_keys:
        raise HTTPException(status_code=401, detail="缺少 API Key，请使用 Authorization: Bearer <key>")

    account = select_account(api_keys)
    if account is None:
        raise HTTPException(status_code=401, detail="API Key 无效")

    openai_request = await read_json_body(request)
    try:
        anthropic_request = convert_openai_to_anthropic(openai_request)
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    original_headers = dict(request.headers)
    if DEBUG_REQUEST_LOG:
        logger.info(
            "[请求头] %s",
            json.dumps(
                {k: v for k, v in original_headers.items() if k.lower() not in ("authorization", "x-api-key")},
                ensure_ascii=False,
            ),
        )
        logger.info(
            "[OpenAI请求] model=%s tools=%s stream=%s",
            openai_request.get("model"),
            len(anthropic_request.get("tools", [])),
            openai_request.get("stream", False),
        )

    forwarding_headers = build_forwarding_headers(account.api_key, original_headers)
    request_id = generate_request_id()
    model = openai_request.get("model", "unknown")
    is_stream = bool(openai_request.get("stream", False))
    include_usage = bool((openai_request.get("stream_options") or {}).get("include_usage"))

    use_non_stream_backend = FORCE_NON_STREAM or not is_stream
    if use_non_stream_backend:
        anthropic_request["stream"] = False

    logger.info("[%s] %s stream=%s backend_stream=%s", account.name, model, is_stream, not use_non_stream_backend)

    if is_stream:
        handler = stream_from_non_stream if use_non_stream_backend else stream_response
        return StreamingResponse(
            handler(anthropic_request, account, forwarding_headers, request_id, model, include_usage),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
        )

    client = get_client()
    try:
        resp = await client.post(f"{NODE_PROXY_URL}/v1/messages", headers=forwarding_headers, json=anthropic_request)
    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail="请求超时")
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    if resp.status_code != 200:
        logger.error("[%s] Upstream error %d: %s", account.name, resp.status_code, resp.text[:300])
        return JSONResponse(status_code=resp.status_code, content=openai_error_body(resp.text, resp.status_code))

    try:
        anthropic_response = resp.json()
    except ValueError:
        return JSONResponse(status_code=502, content=openai_error_body("上游返回了非 JSON 响应", 502))

    return convert_anthropic_response_to_openai(anthropic_response, model, request_id)


@app.get("/v1/models")
async def list_models(request: Request):
    if not extract_api_keys(request):
        raise HTTPException(status_code=401, detail="缺少 API Key")
    return openai_models()


@app.get("/health")
async def health():
    try:
        client = get_client()
        resp = await client.get(f"{NODE_PROXY_URL}/health", timeout=5)
        node_status = resp.json() if resp.status_code == 200 else {"status": "error"}
    except Exception:
        node_status = {"status": "unreachable"}

    return {
        "status": "ok",
        "mode": "node-proxy",
        "node_proxy": NODE_PROXY_URL,
        "node_status": node_status,
    }


@app.get("/")
async def root():
    return {
        "service": "AnyRouter OpenAI Proxy",
        "mode": "node-proxy",
        "node_proxy_url": NODE_PROXY_URL,
        "description": "OpenAI Chat Completions -> Anthropic Messages, via Node.js WAF proxy",
    }


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("OPENAI_PROXY_PORT", "9999"))
    host = os.getenv("HOST", "0.0.0.0")

    print(f"""
+----------------------------------------------------------+
|       AnyRouter OpenAI Proxy (Node.js Mode)              |
+----------------------------------------------------------+
|  Python 代理: http://{host}:{port}
|  Node.js 代理: {NODE_PROXY_URL}
|  OpenAI 端点: POST /v1/chat/completions
|  健康检查:    GET  /health
+----------------------------------------------------------+
""")

    uvicorn.run(app, host=host, port=port)
