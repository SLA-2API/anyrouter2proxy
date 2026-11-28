"""
AnyRouter2Anthropic - Anthropic 协议代理服务（Node.js 中转模式）

客户端 → Python 代理 (9998) → Node.js 代理 (4000) → anyrouter.top
Node.js 层负责 WAF 绕过、Claude Code 请求特征注入和真流式转发。

使用方式：
1. 启动 Node.js 代理: cd node-proxy && npm install && npm start
2. 启动 Python 代理: python anyrouter2anthropic.py
3. 配置客户端 base_url 为: http://localhost:9998
"""

from __future__ import annotations

import itertools
import json
import logging
import os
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

from model_catalog import anthropic_models

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

NODE_PROXY_URL = os.getenv("NODE_PROXY_URL", "http://127.0.0.1:4000").rstrip("/")
HTTP_TIMEOUT = float(os.getenv("HTTP_TIMEOUT", "120"))
MAX_BODY_BYTES = int(os.getenv("MAX_BODY_MB", "50")) * 1024 * 1024
DEBUG_REQUEST_LOG = os.getenv("DEBUG_REQUEST_LOG", "false").lower() in ("true", "1", "yes", "on")
CORS_ORIGINS = [origin.strip() for origin in os.getenv("CORS_ORIGINS", "*").split(",") if origin.strip()]

_rr_counter = itertools.count()


@dataclass
class Account:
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
    api_key = request.headers.get("x-api-key", "")
    if not api_key:
        auth_header = request.headers.get("authorization", "")
        if auth_header.lower().startswith("bearer "):
            api_key = auth_header[7:]
    return [key.strip() for key in api_key.split(",") if key.strip()]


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
    logger.info("Started: Anthropic proxy (via Node.js)")
    logger.info("Node.js proxy URL: %s", NODE_PROXY_URL)
    yield
    await http_client.aclose()


app = FastAPI(title="AnyRouter Anthropic Proxy (Node.js Mode)", lifespan=lifespan)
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
    if status_code == 413:
        return "request_too_large"
    if status_code == 429:
        return "rate_limit_error"
    if status_code == 504:
        return "timeout_error"
    if status_code >= 500:
        return "api_error"
    return "invalid_request_error"


def anthropic_error_body(detail: Any, status_code: int = 500) -> dict[str, Any]:
    message = ""
    error_type = _error_type_for_status(status_code)

    if isinstance(detail, dict):
        nested = detail.get("error")
        if isinstance(nested, dict):
            message = str(nested.get("message") or "")
            error_type = str(nested.get("type") or error_type)
        else:
            message = str(detail.get("message") or detail.get("detail") or detail)
    elif isinstance(detail, str):
        message = detail
        try:
            parsed = json.loads(detail)
            if isinstance(parsed, dict):
                nested = parsed.get("error")
                if isinstance(nested, dict):
                    message = str(nested.get("message") or detail)
                    error_type = str(nested.get("type") or error_type)
        except json.JSONDecodeError:
            pass
    else:
        message = str(detail)

    return {"type": "error", "error": {"type": error_type, "message": message or "上游请求失败"}}


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content=anthropic_error_body(exc.detail, exc.status_code))


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(status_code=400, content=anthropic_error_body(exc.errors(), 400))


def build_forwarding_headers(api_key: str, original_headers: dict[str, str] | None = None) -> dict[str, str]:
    """透传客户端请求头，由 Node.js 决定最终注入哪些默认值。"""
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


def _extract_error_message(raw: bytes, status_code: int) -> str:
    text = raw.decode("utf-8", errors="replace")
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            error = parsed.get("error")
            if isinstance(error, dict) and error.get("message"):
                return str(error["message"])
            if parsed.get("message"):
                return str(parsed["message"])
    except json.JSONDecodeError:
        pass
    return text[:500] or f"上游返回 HTTP {status_code}"


async def stream_response(
    req: dict[str, Any],
    account: Account,
    forwarding_headers: dict[str, str],
) -> AsyncGenerator[str, None]:
    """转发 Node.js 的 SSE 流。"""
    client = get_client()

    try:
        async with client.stream(
            "POST", f"{NODE_PROXY_URL}/v1/messages", headers=forwarding_headers, json=req
        ) as resp:
            if resp.status_code != 200:
                error_text = await resp.aread()
                message = _extract_error_message(error_text, resp.status_code)
                logger.error("[%s] Error %d: %s", account.name, resp.status_code, message)
                yield f"event: error\ndata: {json.dumps(anthropic_error_body({'error': {'type': _error_type_for_status(resp.status_code), 'message': message}}), ensure_ascii=False)}\n\n"
                return

            async for line in resp.aiter_lines():
                yield f"{line}\n"

    except httpx.TimeoutException:
        logger.error("[%s] Timeout", account.name)
        yield f"event: error\ndata: {json.dumps(anthropic_error_body('请求超时', 504), ensure_ascii=False)}\n\n"
    except httpx.HTTPError as exc:
        logger.error("[%s] HTTP error: %s", account.name, exc)
        yield f"event: error\ndata: {json.dumps(anthropic_error_body(str(exc), 502), ensure_ascii=False)}\n\n"


@app.post("/v1/messages")
async def messages(request: Request):
    api_keys = extract_api_keys(request)
    if not api_keys:
        raise HTTPException(status_code=401, detail="缺少 API Key，请使用 x-api-key 或 Authorization: Bearer")

    account = select_account(api_keys)
    if account is None:
        raise HTTPException(status_code=401, detail="API Key 无效")

    req = await read_json_body(request)
    if not req.get("model"):
        raise HTTPException(status_code=400, detail="model 不能为空")

    original_headers = dict(request.headers)
    if DEBUG_REQUEST_LOG:
        logger.info(
            "[请求头] %s",
            json.dumps(
                {k: v for k, v in original_headers.items() if k.lower() not in ("x-api-key", "authorization")},
                ensure_ascii=False,
            ),
        )
        logger.info(
            "[请求体摘要] %s",
            json.dumps({k: v for k, v in req.items() if k != "messages"}, ensure_ascii=False),
        )

    forwarding_headers = build_forwarding_headers(account.api_key, original_headers)
    model = req.get("model", "unknown")
    is_stream = bool(req.get("stream", False))
    logger.info("[%s] %s stream=%s", account.name, model, is_stream)

    if is_stream:
        return StreamingResponse(
            stream_response(req, account, forwarding_headers),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
        )

    client = get_client()
    try:
        resp = await client.post(f"{NODE_PROXY_URL}/v1/messages", headers=forwarding_headers, json=req)
    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail="请求超时")
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    if resp.status_code != 200:
        message = _extract_error_message(resp.content, resp.status_code)
        logger.error("[%s] Error %d: %s", account.name, resp.status_code, message)
        return JSONResponse(
            status_code=resp.status_code,
            content=anthropic_error_body({"error": {"type": _error_type_for_status(resp.status_code), "message": message}}),
        )

    try:
        return JSONResponse(content=resp.json())
    except ValueError:
        raise HTTPException(status_code=502, detail="上游返回了非 JSON 响应")


@app.post("/v1/messages/count_tokens")
async def count_tokens(request: Request):
    api_keys = extract_api_keys(request)
    if not api_keys:
        raise HTTPException(status_code=401, detail="缺少 API Key")
    account = select_account(api_keys)
    if account is None:
        raise HTTPException(status_code=401, detail="API Key 无效")

    body = await request.body()
    if len(body) > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="请求体超过大小上限")

    forwarding_headers = build_forwarding_headers(account.api_key, dict(request.headers))
    client = get_client()
    try:
        resp = await client.post(
            f"{NODE_PROXY_URL}/v1/messages/count_tokens", headers=forwarding_headers, content=body
        )
    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail="请求超时")
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    try:
        payload = resp.json()
    except ValueError:
        raise HTTPException(status_code=502, detail="上游返回了非 JSON 响应")
    return JSONResponse(status_code=resp.status_code, content=payload)


@app.get("/v1/models")
async def list_models():
    return anthropic_models()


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
        "service": "AnyRouter Anthropic Proxy",
        "mode": "node-proxy",
        "node_proxy_url": NODE_PROXY_URL,
        "description": "Anthropic Messages API via Node.js WAF proxy",
    }


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("PORT", "9998"))
    host = os.getenv("HOST", "0.0.0.0")

    print(f"""
+----------------------------------------------------------+
|     AnyRouter Anthropic Proxy (Node.js Mode)             |
+----------------------------------------------------------+
|  Python 代理: http://{host}:{port}
|  Node.js 代理: {NODE_PROXY_URL}
|  Anthropic 端点: POST /v1/messages
|                    POST /v1/messages/count_tokens
|  健康检查:      GET  /health
+----------------------------------------------------------+
""")

    uvicorn.run(app, host=host, port=port)
