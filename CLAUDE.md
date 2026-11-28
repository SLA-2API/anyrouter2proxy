# CLAUDE.md

本文件为在本仓库中工作的 AI 编码助手提供指导。

## 项目概述

LLM API 协议转换代理：把 OpenAI / Anthropic / Codex 客户端桥接到 AnyRouter.top。核心链路是
Python 代理（协议转换与多 Key 轮询）→ Node.js 代理（WAF 挑战求解、Claude Code 特征注入、SSE 真流式）
→ 上游；Codex 链路则直连上游 OpenAI 兼容端点，并自带 Web 管理端。

## 架构

```
OpenAI 客户端 (9999)    → anyrouter2openai.py    → node-proxy/server.mjs (4000) → anyrouter.top
Anthropic 客户端 (9998) → anyrouter2anthropic.py → node-proxy/server.mjs (4000) → anyrouter.top
Codex 客户端 (9996)     → codex_anyrouter_proxy.py → anyrouter.top/v1（直连 + /admin 管理端）
```

- `node-proxy/server.mjs`：原生 Node.js 实现，负责 ACW WAF 挑战求解、Cookie 维护、Claude Code
  请求头/系统提示/thinking 注入，以及上游 SSE 的边收边发。**不依赖 Anthropic SDK。**
- `anyrouter2openai.py`：OpenAI Chat Completions ↔ Anthropic Messages 转换，含工具调用、图片、
  连续同角色消息合并、流式增量与 usage。
- `anyrouter2anthropic.py`：Anthropic 透传，附加 CORS、错误信封、`count_tokens` 和模型目录。
- `model_catalog.py`：两个 Python 代理共享的模型列表，避免漂移。
- `anyrouter2anthropic_agentrouter.py`（端口 9997）是**本地私有文件**，已被 `.gitignore` 忽略，
  不随仓库分发；不要把文档或测试写成依赖它。
- `anthropic2openai_proxy.py` / `conf_anthropic20251212.yaml` / `*_client.py` 是遗留 LiteLLM
  实验链路，凭据全部走环境变量。
- `docker/entrypoint.py`：单容器内的 supervisor。按 `RUN_MODE` 拉起 node/anthropic/openai/codex，
  先等 node `/health` 就绪再启动其它服务，Python 服务崩溃自动重启，收到 SIGTERM 时优雅退出。
- **一个镜像**：`Dockerfile` 三阶段（管理端构建 → Node 依赖 → Python 运行时），Node 二进制和
  `node_modules` 从 node 阶段复制，最终镜像同时包含 4 个服务；4000 只绑容器内网。

## 常用命令

```bash
# 安装依赖
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cd node-proxy && npm install && cd ..
cd admin-ui && npm install && npm run build && cd ..

# 启动（Node.js 必须最先启动）
cd node-proxy && npm start          # 终端 1 - 端口 4000
python anyrouter2anthropic.py       # 终端 2 - 端口 9998
python anyrouter2openai.py          # 终端 3 - 端口 9999
python codex_anyrouter_proxy.py     # 终端 4 - 端口 9996（含 /admin）

# 测试
.venv/bin/python -m pytest tests -q          # 单元/接口测试，不依赖网络
node --check node-proxy/server.mjs
python test_openai_proxy.py                  # 需要 9999 + Node 代理已启动
python test_agentrouter_proxy.py             # 需要 9998 + Node 代理已启动

# Docker（单容器：一个镜像内含 node + 3 个 Python 代理 + 管理端）
docker build -t anyrouter2proxy:allinone .
docker run -d --name anyrouter -p 9996:9996 -p 9998:9998 -p 9999:9999 \
  -v "$(pwd)/data:/app/config" anyrouter2proxy:allinone
docker compose up -d --build                             # 等价，推荐
docker compose -f docker-compose-dev.yml up -d --build   # 额外暴露 4000 便于调试

# 本机 buildx 被沙箱限制时
DOCKER_BUILDKIT=0 docker build -t anyrouter2proxy:allinone .

# 健康检查
curl http://localhost:4000/health
curl http://localhost:9998/health
curl http://localhost:9999/health
curl http://localhost:9996/health
```

## 关键设计决策

- **请求头透传**：Python 代理把客户端请求头（去掉逐跳头、Host、认证头和 Cookie）转发给 Node.js；
  由 Node.js 决定覆盖哪些默认值。
- **特征注入只在 Node.js 层**：User-Agent 固定为 `claude-cli/2.1.39 (external, cli)`，
  `anthropic-beta`、`x-stainless-*`、系统提示、`thinking`、`metadata` 均在此注入。
- **User-Agent 强制覆盖**：不论客户端传什么，都要覆盖，防止泄露 `python-httpx` 身份。
- **系统提示按条件注入**：Node.js 仅在 `body.system` 为空时注入 Claude Code 系统提示。
  `anyrouter2openai.py` 不得设置默认系统提示，否则会阻止注入并触发上游限制。
- **流式必须真流式**：Node.js 上游响应为 SSE 时直接 `pipe` 给客户端，禁止 `Buffer.concat`
  整个响应再转发；非流式请求才缓冲。
- **多 Key 轮询**：使用模块级 `itertools.count()`，禁止每个请求新建计数器（否则永远命中第一个 Key）。
- **错误信封**：OpenAI 代理返回 `{"error": {...}}`，Anthropic 代理返回
  `{"type": "error", "error": {...}}`，不要直接抛裸 `{"detail": ...}`。
- **模型目录**：统一从 `model_catalog.py` 取，新增模型只改一处。

## 环境变量

关键配置在 `.env`（参考 `.env.example`）：

- `NODE_PROXY_URL`（默认 `http://127.0.0.1:4000`）、`NODE_PROXY_PORT`（4000）
- `ANYROUTER_BASE_URL`（默认 `https://anyrouter.top`）、`NODE_PROXY_TIMEOUT_MS`（300000）
- `PORT`（9998）、`OPENAI_PROXY_PORT`（9999）、`CODEX_PROXY_PORT`（9996）
- `HTTP_TIMEOUT`（120 秒）、`DEFAULT_MAX_TOKENS`（8192）、`MAX_BODY_MB`（50）
- `FORCE_NON_STREAM`（OpenAI 代理）、`DEBUG_REQUEST_LOG`（默认 false）
- `ANYROUTER_API_KEY`、`PROXY_API_KEY`、`ANYROUTER_OPENAI_BASE_URL`（Codex 代理）
- `ADMIN_PASSWORD` / `ADMIN_TOKEN_SECRET`：留空时首次启动自动生成并持久化到 `.env`
- `ADMIN_LOGIN_MAX_ATTEMPTS` / `ADMIN_LOGIN_WINDOW_SECONDS`：管理端登录限流

## 安全约定

- **禁止提交任何真实 Key、Cookie、抓包原文**。`packetcapture/` 中的示例必须脱敏。
- 如果配置了 `ANYROUTER_API_KEY`，必须同时配置 `PROXY_API_KEY`；否则 `/v1/*` 会返回
  503 `configuration_error`，防止服务端额度被匿名使用。
- 管理端不得恢复固定默认密码；`ADMIN_PASSWORD` 留空时自动生成。
- 修改密码后旧管理 token 必须失效（token 内含密码指纹）。
- 日志默认不打印完整请求头和请求体；开启 `DEBUG_REQUEST_LOG` 前确认日志不会外泄。
- 不要降低 Docker 管理端到 `0.0.0.0` 的暴露面；生产环境请配合反向代理与访问控制。

## 协议转换要点（OpenAI → Anthropic）

- `system` / `developer` → `system[]`；仅当客户端提供时才设置。
- `user`/`assistant` 内容 → 内容块数组；连续的相同角色消息要合并。
- `assistant.tool_calls` → `tool_use` 块；`role=tool` → `tool_result` 块。
- `tools` / `tool_choice` → Anthropic `tools` / `tool_choice`；`tool_choice=none` 时丢弃 tools。
- `stop` 字符串要转成数组；`max_completion_tokens` 优先于 `max_tokens`。
- 流式事件：`text_delta` → `delta.content`，`input_json_delta` → `delta.tool_calls[].function.arguments`，
  `message_delta.stop_reason` → `finish_reason`，最后输出 `data: [DONE]`。
- Anthropic 响应里的 `tool_use` 要转成 OpenAI `tool_calls`，`stop_reason=tool_use` → `finish_reason=tool_calls`。

## WAF 挑战（Node.js）

`server.mjs` 检测 HTML 中的 `acw_sc__v2` + `arg1`，通过位置映射数组重排 + 固定密钥 XOR 生成
Cookie 值，写入 `CookieJar` 后重试（最多 3 次）。流式请求只有在响应是 HTML 时才缓冲，其余情况
保持流式。
