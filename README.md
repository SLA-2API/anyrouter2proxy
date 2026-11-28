# LLM API Protocol Converter Proxy

> 在 OpenAI 和 Anthropic API 协议之间进行双向转换的代理服务集合，通过 Node.js 中转绕过 WAF 检测与请求特征校验

> 本仓库由 **SLA-2API** 独立维护，基于 [wwwzhouhui/anyrouter2proxy](https://github.com/wwwzhouhui/anyrouter2proxy) 的代码快照重建；初始提交不包含原仓库历史，因此历史中的凭据不会随本仓库分发。

![License](https://img.shields.io/badge/license-MIT-blue.svg)
![Python](https://img.shields.io/badge/python-3.11+-blue.svg)
![Node.js](https://img.shields.io/badge/node.js-20+-green.svg)
![FastAPI](https://img.shields.io/badge/fastapi-0.116+-green.svg)

---

## 什么是 AnyRouter.top

**AnyRouter.top** 是一个提供 API 转发服务的中转站网站。

- **用途**: 帮助国内用户绕过网络限制，直接通过本地终端调用 Claude 的 API
- **现状**: 常被社区用于低成本使用 Claude Code 功能

### 免费体验

- **体验地址**: http://115.190.165.156:3000/
- **体验 Key**: 请到体验地址按页面提示获取（出于安全考虑，仓库不再保存共享 Key）

### 推荐站点

| 站点 | 类型 | 特点 |
|------|------|------|
| [AnyRouter.top](https://anyrouter.top/register?aff=XYGH) | 公益站 | 每天登录送 25 美金 |
| [AgentRouter](https://agentrouter.org/register?aff=u6Z4) | 公益站 | 可抽奖、登录送 25 美金 |
| [CodeMirror](https://api.codemirror.codes/register?aff=q9ke) | 非公益 | 邀请新户送积分 |
| [GemAI](https://api.gemai.cc/register?aff=ND9Y) | 非公益 | 有 gemini-3-pro-image-preview |
| [GeekNow](https://go.geeknow.top/register?aff=EdIn) | 非公益 | 有 gemini-3-pro-image-preview、gpt5.2 |
| [JXinCM](https://api.jxincm.cn/register?aff=SeEB) | 付费 | 支持 Sora2 |
| [CPass](https://api.cpass.cc/register?aff=vkvc) | 非公益 | 邀请新户送积分 |
| [GoGoGo公益站](https://api.chengtx.vip/register?aff=r4UI) | 公益站 | 新户送100，每天可签到，gemini-3-pro/flash-preview |
| [hotaruapi](https://api.hotaruapi.top/register?aff=vOPH) | 非公益 | 新户送20，每天可签到 |

---

## 项目介绍

本项目包含多个代理服务和客户端示例，实现了 OpenAI 和 Anthropic API 协议的互相转换。通过 Node.js 层完成 ACW WAF 挑战求解、Claude Code 请求特征注入和 SSE 流式转发。

### 核心特性

- **Node.js 中转**: 原生 Node.js 请求 + ACW WAF 挑战求解 + Claude Code 请求特征注入
- **Claude Code 请求伪装**: 自动注入 Claude Code CLI 完整请求特征，绕过高级模型负载限制
- **双向协议转换**: OpenAI ↔ Anthropic 协议互相转换
- **Codex Responses API 代理**: 支持 Codex `wire_api = "responses"`，直连 `https://anyrouter.top/v1`
- **客户端头部透传**: 完整透传客户端请求头到上游，支持 Claude Code 等工具直连
- **真流式转发**: Node.js 层边收边发 SSE，不再等待完整响应
- **工具调用**: OpenAI `tools` / `tool_calls` 与 Anthropic `tool_use` / `tool_result` 互转
- **透传代理模式**: 客户端提供 API Key，服务端只做协议转换
- **多 Key 负载均衡**: 支持逗号分隔的多个 Key 自动轮询
- **Docker 一键部署**: Node.js、Anthropic、OpenAI、Codex 代理容器化编排

### 安全提示

- 仓库不保存真实 API Key；`packetcapture/` 中的示例已脱敏，仍建议只提交脱敏后的抓包。
- 如果曾克隆过旧版本，请检查并轮换历史提交中出现过的 Key（Git 历史不会因删除文件而消失）。
- 管理端默认不再使用固定密码；未设置 `ADMIN_PASSWORD` 时请从启动日志获取首次生成的密码。

---

## 调用链路图

```
┌─────────────────────────────────────────────────────────────────────────────────────────────┐
│                              AnyRouter2Proxy 调用链路总览                                    │
├─────────────────────────────────────────────────────────────────────────────────────────────┤
│                                                                                             │
│  Claude / Anthropic 模式（需要 Node.js 层处理 WAF、TLS 和 Claude Code 请求伪装）              │
│                                                                                             │
│   ┌──────────────┐     ┌─────────────────────┐     ┌────────────────┐     ┌──────────────┐ │
│   │ OpenAI 客户端 │ ──► │ anyrouter2openai.py │ ──► │ node-proxy      │ ──► │ AnyRouter.top │ │
│   │ Bearer Key   │     │ Python :9999        │     │ Node.js :4000   │     │ Claude API    │ │
│   │ Chat API     │     │ OpenAI→Anthropic    │     │ WAF / TLS / CC  │     │              │ │
│   └──────────────┘     └─────────────────────┘     └────────────────┘     └──────────────┘ │
│                                                                                             │
│   ┌──────────────┐     ┌─────────────────────┐     ┌────────────────┐     ┌──────────────┐ │
│   │ Anthropic     │ ──► │ anyrouter2anthropic │ ──► │ node-proxy      │ ──► │ AnyRouter.top │ │
│   │ 客户端        │     │ Python :9998        │     │ Node.js :4000   │     │ Claude API    │ │
│   │ x-api-key     │     │ 头部透传            │     │ Codex/Claude    │     │              │ │
│   └──────────────┘     └─────────────────────┘     └────────────────┘     └──────────────┘ │
│                                                                                             │
│  Anthropic AgentRouter 直连模式（不经过 Node.js WAF 层）                                     │
│                                                                                             │
│   ┌──────────────┐     ┌──────────────────────────────┐                    ┌──────────────┐ │
│   │ Anthropic     │ ──► │ anyrouter2anthropic_         │ ─────────────────► │ AnyRouter.top │ │
│   │ 客户端        │     │ agentrouter.py :9997 (本地私有)│     直连           │ Claude API    │ │
│   └──────────────┘     └──────────────────────────────┘                    └──────────────┘ │
│                                                                                             │
│  Codex / OpenAI Responses 模式（直连 AnyRouter OpenAI 兼容 /v1，不经过 Node.js 层）           │
│                                                                                             │
│   ┌──────────────┐     ┌──────────────────────────────┐                    ┌──────────────┐ │
│   │ Codex Desktop │ ──► │ codex_anyrouter_proxy.py     │ ─────────────────► │ AnyRouter.top │ │
│   │ wire_api=     │     │ Python :9996                 │   /v1/responses    │ OpenAI /v1    │ │
│   │ responses     │     │ Codex 请求头/metadata 兼容   │                    │ gpt-5.5      │ │
│   └──────────────┘     └──────────────────────────────┘                    └──────────────┘ │
│                                                                                             │
│   ┌──────────────┐     ┌──────────────────────────────┐                    ┌──────────────┐ │
│   │ CherryStudio  │ ──► │ codex_anyrouter_proxy.py     │ ─────────────────► │ AnyRouter.top │ │
│   │ sub2api 等    │     │ Python :9996                 │   /v1/responses    │ OpenAI /v1    │ │
│   │ OpenAI 兼容   │     │ /chat/completions→responses  │                    │ gpt-5.5      │ │
│   └──────────────┘     └──────────────────────────────┘                    └──────────────┘ │
│                                                                                             │
│  Web 管理端（随 Codex 代理容器一起提供）                                                     │
│                                                                                             │
│   ┌──────────────┐     ┌──────────────────────────────┐     ┌────────────────────────────┐ │
│   │ 浏览器        │ ──► │ http://host:9996/admin       │ ──► │ /app/config/.env            │ │
│   │ 管理员登录    │     │ 管理上游 Key、代理 Key、模型 │     │ 宿主机 .env 文件持久化      │ │
│   └──────────────┘     └──────────────────────────────┘     └────────────────────────────┘ │
│                                                                                             │
└─────────────────────────────────────────────────────────────────────────────────────────────┘
```

---

## 技术架构

| 技术 | 版本 | 用途 |
|------|------|------|
| Python | 3.11+ | 代理服务主语言 |
| Node.js | 20+ | 中转层（WAF 求解 + 特征注入） |
| FastAPI | 0.116+ | Web 框架 |
| httpx | 0.28+ | 异步 HTTP 客户端 |
| Uvicorn | 0.35+ | ASGI 服务器 |

---

## 安装说明

### 环境要求

- Python 3.11+
- Node.js 20+
- pip / npm

### 安装依赖

```bash
# Python 依赖
pip install -r requirements.txt

# Node.js 依赖
cd node-proxy && npm install && cd ..

# 管理端依赖与构建
cd admin-ui && npm install && npm run build && cd ..
```

### 本地测试

```bash
# 单元/接口测试：使用 MockTransport，不依赖网络和真实上游
python -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest tests -q

# Node.js 语法检查
node --check node-proxy/server.mjs
```

---

## 使用说明

### 启动服务

```bash
# 1. 启动 Node.js 代理（端口 4000，必须最先启动）
cd node-proxy && npm start &

# 2. 启动 Anthropic 协议代理（端口 9998）
python anyrouter2anthropic.py

# 3. 启动 OpenAI 协议代理（端口 9999）
python anyrouter2openai.py

# 4. 启动 Codex Responses API 代理（端口 9996，直连 anyrouter.top/v1）
python codex_anyrouter_proxy.py
```

### Codex 代理调用

先在 `.env` 中配置 AnyRouter Key：

```bash
ANYROUTER_API_KEY=sk-your-anyrouter-api-key
PROXY_API_KEY=sk-proxy-your-local-client-key
ANYROUTER_OPENAI_BASE_URL=https://anyrouter.top/v1
CODEX_PROXY_MODEL=gpt-5.5
ADMIN_USERNAME=admin
# 留空则首次启动自动生成强密码并写入 .env
# ADMIN_PASSWORD=
```

然后将 Codex 配置里的 `base_url` 指向本地代理：

```toml
model_provider = "custom"
model = "gpt-5.5"
model_reasoning_effort = "medium"

[model_providers.custom]
name = "custom"
wire_api = "responses"
requires_openai_auth = true
base_url = "http://127.0.0.1:9996/v1"
```

Web 管理端地址：

```text
http://127.0.0.1:9996/admin
```

默认账号是 `admin`。**未设置 `ADMIN_PASSWORD` 时，首次启动会自动生成强密码并写入 `.env`，请查看容器/进程启动日志。** 如果要暴露到公网，请显式设置强密码和 `ADMIN_TOKEN_SECRET`，并只监听 `127.0.0.1` 或置于反向代理之后。

CherryStudio、sub2api 等第三方平台调用时填写：

```text
Base URL: http://你的服务器:9996/v1
API Key:  管理端“第三方平台接入”里生成的代理 API Key
Model:    gpt-5.5
```

如果第三方平台使用 `/v1/chat/completions`，Codex 代理会在模型为 `gpt-5.5` 时自动转成上游 `/v1/responses` 请求，再把响应转换回 Chat Completions 格式。

### OpenAI 协议调用

```python
import openai

client = openai.OpenAI(
    api_key="sk-your-anyrouter-api-key",
    base_url="http://localhost:9999/v1"
)

response = client.chat.completions.create(
    model="claude-haiku-4-5-20251001",
    messages=[{"role": "user", "content": "你好"}],
    stream=True
)

for chunk in response:
    if chunk.choices[0].delta.content:
        print(chunk.choices[0].delta.content, end="")
```

### 多 Key 负载均衡

```python
import openai

# 多个 Key 用逗号分隔，代理会自动轮询
client = openai.OpenAI(
    api_key="sk-key1,sk-key2,sk-key3",
    base_url="http://localhost:9999/v1"
)
```

### Anthropic 协议调用

```python
import anthropic

client = anthropic.Anthropic(
    api_key="sk-your-anyrouter-api-key",
    base_url="http://localhost:9998"
)

response = client.messages.create(
    model="claude-haiku-4-5-20251001",
    max_tokens=1024,
    messages=[{"role": "user", "content": "你好"}]
)

print(response.content[0].text)
```

---

### web管理

访问地址http://127.0.0.1:9996/admin

![image-20260620235830578](https://mypicture-1258720957.cos.ap-nanjing.myqcloud.com/Obsidian/image-20260620235830578.png)

## 配置说明

### 环境变量

复制 `.env.example` 为 `.env` 并按需修改：

| 变量名 | 默认值 | 说明 |
|--------|--------|------|
| `NODE_PROXY_PORT` | `4000` | Node.js 代理端口 |
| `NODE_PROXY_URL` | `http://127.0.0.1:4000` | Python 代理连接 Node.js 的地址 |
| `ANYROUTER_BASE_URL` | `https://anyrouter.top` | 上游服务地址（Node.js 使用） |
| `PORT` | `9998` | Anthropic 代理端口 |
| `OPENAI_PROXY_PORT` | `9999` | OpenAI 代理端口 |
| `CODEX_PROXY_PORT` | `9996` | Codex Responses API 代理端口 |
| `HOST` | `0.0.0.0` | 绑定地址 |
| `HTTP_TIMEOUT` | `120` | HTTP 请求超时时间（秒） |
| `DEFAULT_MAX_TOKENS` | `8192` | 默认最大 tokens |
| `FORCE_NON_STREAM` | `false` | 强制非流式模式（OpenAI 代理） |
| `ANYROUTER_OPENAI_BASE_URL` | `https://anyrouter.top/v1` | Codex 代理转发的 OpenAI 兼容上游 |
| `ANYROUTER_API_KEY` | 空 | Codex 代理服务端使用的 AnyRouter Key，支持逗号分隔多个 key |
| `PROXY_API_KEY` | 空 | 对外提供给第三方平台的本地代理 Key，支持逗号分隔多个 key |
| `CODEX_PROXY_MODEL` | `gpt-5.5` | Codex 请求未传 model 时使用的默认模型 |
| `CODEX_PROXY_FORCE_MODEL` | `false` | 是否强制覆盖请求中的 model |
| `ADMIN_USERNAME` | `admin` | Codex Web 管理端用户名 |
| `ADMIN_PASSWORD` | 自动生成 | Codex Web 管理端密码；留空时首次启动生成并写入 `.env` |
| `ADMIN_TOKEN_SECRET` | 自动生成 | 管理端登录 token 签名密钥；留空时首次启动生成并持久化 |
| `ADMIN_TOKEN_TTL_SECONDS` | `86400` | 管理端登录有效期（秒） |
| `ADMIN_LOGIN_MAX_ATTEMPTS` | `10` | 登录失败限流阈值 |
| `ADMIN_LOGIN_WINDOW_SECONDS` | `300` | 登录失败限流窗口（秒） |
| `MAX_BODY_MB` | `50` | 请求体大小上限 |
| `NODE_PROXY_TIMEOUT_MS` | `300000` | Node.js 上游超时（毫秒） |
| `DEBUG_REQUEST_LOG` | `false` | 是否打印请求头/请求体（默认关闭） |
| `CORS_ORIGINS` | `*` | 浏览器跨域来源，逗号分隔 |

Anthropic/OpenAI 转 Anthropic 的透传模式不需要在服务端配置 API Key，客户端必须在请求头中提供。Codex 代理推荐在服务端配置 `ANYROUTER_API_KEY`。

---

## Docker 部署（单容器）

整个项目打包成**一个镜像**：Node.js WAF 层 + Anthropic/OpenAI/Codex 三个协议代理 + Web 管理端
由容器内的 supervisor（`docker/entrypoint.py`）统一托管。**克隆后 build 一次，`docker run` 即可用。**

| 端口 | 服务 | 是否对外 |
|------|------|----------|
| 9996 | Codex / OpenAI Responses + Web 管理端 `/admin` | 对外 |
| 9998 | Anthropic 协议 `/v1/messages` | 对外 |
| 9999 | OpenAI 协议 `/v1/chat/completions` | 对外 |
| 4000 | Node.js WAF 层 | **仅容器内网**（开发 compose 会额外暴露） |

### 方式一：docker run（最短路径）

```bash
git clone https://github.com/SLA-2API/anyrouter2proxy.git
cd anyrouter2proxy

# 一次构建
docker build -t anyrouter2proxy:allinone .

# 一条命令启动全部服务
docker run -d --name anyrouter \
  -p 9996:9996 -p 9998:9998 -p 9999:9999 \
  -v "$(pwd)/data:/app/config" \
  --restart unless-stopped \
  anyrouter2proxy:allinone
```

`-v $(pwd)/data:/app/config` 用来持久化管理端配置：不挂载也能跑，但容器重建后管理端密码会重新生成。

首次启动会自动生成管理员密码，从日志获取：

```bash
docker logs anyrouter 2>&1 | grep 自动生成管理员密码
# 已自动生成管理员密码：xxxxxxxx
```

然后访问 `http://<服务器IP>:9996/admin`，用 `admin` + 上面的密码登录。

### 方式二：docker compose（推荐生产）

```bash
git clone https://github.com/SLA-2API/anyrouter2proxy.git
cd anyrouter2proxy
cp .env.example .env      # 可选：填入 ANYROUTER_API_KEY / PROXY_API_KEY / ADMIN_PASSWORD

docker compose up -d --build
docker compose logs -f
```

开发环境（额外暴露 4000 便于调试 WAF 层）：

```bash
docker compose -f docker-compose-dev.yml up -d --build
```

### 构建参数

国内服务器默认走镜像源，可直接构建；境外服务器或用代理时覆盖即可：

```bash
docker build -t anyrouter2proxy:allinone \
  --build-arg PIP_INDEX_URL=https://pypi.org/simple \
  --build-arg NPM_REGISTRY=https://registry.npmjs.org \
  .

# 需要代理拉基础镜像时，给 Docker 守护进程配置代理（Docker Desktop:
# Settings → Resources → Proxies；Linux: /etc/systemd/system/docker.service.d/http-proxy.conf）
```

Docker 版本低于 23、或 `docker build` 报 `buildx ... operation not permitted` 时，用经典构建器：

```bash
DOCKER_BUILDKIT=0 docker build -t anyrouter2proxy:allinone .
DOCKER_BUILDKIT=0 COMPOSE_DOCKER_CLI_BUILD=0 docker compose up -d --build
```

### 只跑部分服务

用 `RUN_MODE` 选择要启动的子集，可逗号组合：`all`（默认）、`node`、`anthropic`、`openai`、`codex`。

```bash
# 只跑 Codex 代理 + 管理端
docker run -d --name anyrouter-codex -e RUN_MODE=codex \
  -p 9996:9996 -v "$(pwd)/data:/app/config" anyrouter2proxy:allinone

# 只跑 Anthropic + OpenAI（仍需 node，会自动带上）
docker run -d --name anyrouter-api -e RUN_MODE=anthropic,openai \
  -p 9998:9998 -p 9999:9999 -v "$(pwd)/data:/app/config" anyrouter2proxy:allinone
```

> `RUN_MODE` 里没有 `node` 而只有 Python 服务时，Python 侧会连不上 4000，请显式加上 `node`。

### 验证

```bash
docker ps                                        # 状态应为 (healthy)
curl http://localhost:9996/health                # Codex + 管理端
curl http://localhost:9998/health                # Anthropic
curl http://localhost:9999/health                # OpenAI
docker logs anyrouter 2>&1 | tail -20            # 四个子进程的日志，带 [node]/[anthropic] 前缀
```

### 环境变量

所有变量通过 `-e` 或 compose 的 `environment` 传入，完整列表见 [.env.example](.env.example)。最常用的几个：

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `RUN_MODE` | `all` | 启动哪些服务，逗号分隔 |
| `ANYROUTER_BASE_URL` | `https://anyrouter.top` | Node.js 层上游 |
| `ANYROUTER_OPENAI_BASE_URL` | `https://anyrouter.top/v1` | Codex 代理上游 |
| `ANYROUTER_API_KEY` | 空 | 服务端上游 Key，支持逗号分隔多 Key |
| `PROXY_API_KEY` | 空 | 对外代理 Key；配置上游 Key 时强烈建议同时配置 |
| `ADMIN_PASSWORD` | 自动生成 | 管理端密码，留空则首次启动生成并写入 `/app/config/.env` |
| `ADMIN_TOKEN_SECRET` | 自动生成 | 管理端 token 签名密钥 |
| `PIP_INDEX_URL` / `NPM_REGISTRY` | 清华 / npmmirror | **构建期**参数 |

> 注意：`ADMIN_PASSWORD` 是**运行期**环境变量；通过 `-e` 传入后以环境变量为准，管理端改密会写入挂载卷中的 `.env`。

### 推送镜像

```bash
docker tag anyrouter2proxy:allinone <你的用户名>/anyrouter2proxy:latest
docker push <你的用户名>/anyrouter2proxy:latest

# 服务器上直接拉取运行，无需再 build
docker run -d --name anyrouter -p 9996:9996 -p 9998:9998 -p 9999:9999 \
  -v "$(pwd)/data:/app/config" --restart unless-stopped \
  <你的用户名>/anyrouter2proxy:latest
```

---

## API 端点

### AgentRouter 直连代理 (端口 9997，本地私有文件)

> 该服务对应 `anyrouter2anthropic_agentrouter.py`，已被 `.gitignore` 忽略，**不随仓库分发**；以下端点仅在你本地持有该文件时适用。

| 端点 | 方法 | 说明 |
|------|------|------|
| `/v1/messages` | POST | Anthropic Messages API（直连上游） |
| `/v1/models` | GET | 列出可用模型 |
| `/health` | GET | 健康检查 |
| `/stats` | GET | 负载均衡统计 |
| `/` | GET | 服务信息 |

### Node.js 代理 (端口 4000)

| 端点 | 方法 | 说明 |
|------|------|------|
| `/v1/messages` | POST | Anthropic Messages API（含 WAF 处理与真流式 SSE） |
| `/v1/messages/count_tokens` | POST | Token 计数（透传上游） |
| `/v1/models` | GET | 模型列表（透传上游） |
| `/health` | GET | 健康检查 |
| `/` | GET | 服务信息 |

### Anthropic 代理 (端口 9998)

| 端点 | 方法 | 说明 |
|------|------|------|
| `/v1/messages` | POST | Anthropic Messages API |
| `/v1/messages/count_tokens` | POST | Token 计数 |
| `/v1/models` | GET | 列出可用模型（内置目录） |
| `/health` | GET | 健康检查（含 Node.js 状态） |
| `/` | GET | 服务信息 |

### OpenAI 代理 (端口 9999)

| 端点 | 方法 | 说明 |
|------|------|------|
| `/v1/chat/completions` | POST | OpenAI Chat Completions API |
| `/v1/models` | GET | 列出可用模型 |
| `/health` | GET | 健康检查（含 Node.js 状态） |
| `/` | GET | 服务信息 |

### Codex Responses API 代理 (端口 9996)

| 端点 | 方法 | 说明 |
|------|------|------|
| `/v1/responses` | POST | Codex `wire_api = "responses"` 主接口 |
| `/v1/models` | GET | 透传 AnyRouter 模型列表 |
| `/v1/chat/completions` | POST | OpenAI Chat Completions API；`gpt-5.5` 自动桥接到 `/v1/responses` |
| `/v1/{path}` | 多方法 | 其它 OpenAI 兼容端点透传 |
| `/admin` | GET | Web 管理端 |
| `/admin/api/config` | GET | 读取当前配置（需登录） |
| `/admin/api/keys` | GET/POST/PUT | 管理 AnyRouter API Keys（需登录） |
| `/admin/api/keys/{index}` | DELETE | 删除指定 AnyRouter API Key（需登录） |
| `/admin/api/proxy-keys` | GET/POST/PUT | 管理对外提供的本地代理 Key（需登录） |
| `/admin/api/proxy-keys/generate` | POST | 生成新的本地代理 Key（需登录） |
| `/admin/api/proxy-keys/{index}` | DELETE | 删除指定本地代理 Key（需登录） |
| `/admin/api/settings` | PUT | 修改上游地址、默认模型、强制模型开关（需登录） |
| `/admin/api/password` | PUT | 修改管理端密码（需登录） |
| `/admin/api/reload` | POST | 从 `.env` 重载配置（需登录） |
| `/health` | GET | 健康检查 |
| `/` | GET | 服务信息 |

---

## 认证方式

### OpenAI 代理 (9999)

```http
Authorization: Bearer sk-your-api-key
# 多 Key 负载均衡
Authorization: Bearer sk-key1,sk-key2,sk-key3
```

### Anthropic 代理 (9998)

```http
x-api-key: sk-your-api-key
# 或
Authorization: Bearer sk-your-api-key
# 多 Key 负载均衡
x-api-key: sk-key1,sk-key2,sk-key3
```

### Codex 代理 (9996)

推荐在 `.env` 或 Docker 环境变量中设置：

```bash
ANYROUTER_API_KEY=sk-your-api-key
PROXY_API_KEY=sk-proxy-your-local-client-key
```

`ANYROUTER_API_KEY` 是服务端调用 AnyRouter 的上游 Key，可配置多个做轮询。`PROXY_API_KEY` 是你对外提供给 CherryStudio、sub2api 等第三方平台的本地代理 Key。

第三方平台请求本代理时使用：

```http
Authorization: Bearer sk-proxy-your-local-client-key
```

如果同时配置了 `ANYROUTER_API_KEY` 却没有配置 `PROXY_API_KEY`，代理会拒绝 `/v1/*` 请求（503 configuration_error），避免服务端额度被匿名盗用。两者都未配置时，代理会透传客户端的 `Authorization` 或 `x-api-key` 作为上游 Key。**新部署建议始终配置 `PROXY_API_KEY`。**

---

## 支持的模型

| 模型名称 | 说明 |
|---------|------|
| `gpt-5.5` | Codex Responses API 代理默认模型 |
| `claude-haiku-4-5-20251001` | Claude Haiku 4.5 |
| `claude-3-5-haiku-20241022` | Claude 3.5 Haiku |
| `claude-3-5-sonnet-20241022` | Claude 3.5 Sonnet |
| `claude-3-7-sonnet-20250219` | Claude 3.7 Sonnet |
| `claude-sonnet-4-20250514` | Claude Sonnet 4 |
| `claude-sonnet-4-5-20250929` | Claude Sonnet 4.5 |
| `claude-sonnet-4-6` | Claude Sonnet 4.6 |
| `claude-opus-4-5-20251101` | Claude Opus 4.5 |
| `claude-opus-4-6` | Claude Opus 4.6 |

---

## 项目结构

```
anyrouter2proxy/
├── Dockerfile                          # 单容器多阶段构建（管理端 + Node 依赖 + Python 运行时）
├── docker/entrypoint.py                # 容器内 supervisor（按 RUN_MODE 启动并看护 4 个服务）
├── anyrouter2anthropic.py              # Anthropic 协议代理 - Node.js 中转模式 (端口 9998)
├── anyrouter2openai.py                 # OpenAI 协议代理 - Node.js 中转模式 (端口 9999)
├── anyrouter2anthropic_agentrouter.py  # 本地私有：Anthropic 直连模式 (端口 9997，未随仓库分发)
├── codex_anyrouter_proxy.py            # Codex Responses API 代理 - 直连 anyrouter.top/v1 (端口 9996)
├── node-proxy/                         # Node.js 代理层（WAF 绕过 + Claude Code 伪装）
│   ├── server.mjs                      # Node.js 代理服务 (端口 4000)
│   ├── package.json                    # Node.js 依赖配置
│   └── Dockerfile                      # Node.js 镜像构建文件
├── docker-compose.yml                  # 单容器部署（生产）
├── docker-compose-dev.yml              # 单容器部署（开发，额外暴露 4000）
├── tests/                              # 离线单元/接口测试（pytest）
├── .env.example                        # 环境变量示例
├── .env.agentrouter                    # 本地私有：AgentRouter 直连模式配置（未随仓库分发）
├── requirements.txt                    # Python 依赖
├── test_openai_proxy.py                # OpenAI 代理测试
├── test_agentrouter_proxy.py           # Anthropic 代理测试
│
├── # LiteLLM 方案
├── anthropic2openai_proxy.py           # Anthropic → OpenAI 代理 (端口 8088)
├── conf_anthropic20251212.yaml         # LiteLLM 配置文件
├── openai_client.py                    # OpenAI SDK 客户端示例
├── anthropic_client.py                 # Anthropic SDK 客户端示例
│
└── README.md
```

---

## 客户端配置

### Claude Code

**方式一：通过 Node.js 中转代理（推荐，可使用高级模型）**

```json
{
  "env": {
    "ANTHROPIC_AUTH_TOKEN": "sk-your-anyrouter-api-key",
    "ANTHROPIC_BASE_URL": "http://localhost:9998",
    "ANTHROPIC_MODEL": "claude-sonnet-4-6"
  }
}
```

**方式二：直连 AnyRouter（需配合 Claude Code 环境变量）**

```json
{
  "env": {
    "ANTHROPIC_AUTH_TOKEN": "sk-your-anyrouter-api-key",
    "ANTHROPIC_BASE_URL": "https://anyrouter.top",
    "ANTHROPIC_MODEL": "claude-opus-4-6",
    "CLAUDE_CODE_ATTRIBUTION_HEADER": "0",
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"
  }
}
```

> **注意**：直连方式仅适用于 Claude Code 等 CC 工具，普通 API 客户端无法添加这两个环境变量。推荐使用方式一通过代理调用，代理会自动注入所有必要的 Claude Code 请求特征。

### Cherry Studio

1. 添加新的 API 提供商
2. API 地址：`http://localhost:9999/v1`（OpenAI）或 `http://localhost:9998`（Anthropic）
3. API Key：填入你的 anyrouter.top API Key
4. 选择模型并开始使用

---

## 常见问题

<details>
<summary>Q: 401 Unauthorized 错误？</summary>

A: 确保请求头包含有效的 API Key。OpenAI 协议使用 `Authorization: Bearer sk-xxx`，Anthropic 协议使用 `x-api-key: sk-xxx`。
</details>

<details>
<summary>Q: 服务无法访问？</summary>

A: 检查服务状态：`docker compose ps` 和 `docker compose logs`。确保 Node.js 代理已启动。
</details>

<details>
<summary>Q: health 接口显示 node_status 为 unreachable？</summary>

A: Node.js 代理未启动或网络不通。检查 node-proxy 容器是否运行：`docker compose logs node-proxy`。
</details>

<details>
<summary>Q: 如何使用多个 API Key？</summary>

A: 在客户端将多个 Key 用逗号分隔，如 `sk-key1,sk-key2,sk-key3`，代理会自动轮询。
</details>

<details>
<summary>Q: 遇到 WAF 拦截返回 HTML 内容？</summary>

A: Node.js 代理内置了 WAF 自动解决机制。确保请求经过 Node.js 代理（4000 端口），而不是直连上游。
</details>

<details>
<summary>Q: Docker 容器启动顺序？</summary>

A: Node.js 代理必须最先启动。使用 Docker Compose 时已通过 `depends_on` + `service_healthy` 自动保证启动顺序。
</details>

<details>
<summary>Q: 高级模型（sonnet-4-6、opus-4-6）报"负载已达上限"？</summary>

A: 这是上游服务对非 Claude Code 请求的限制。使用 Node.js 中转模式（端口 9998/9999）可自动注入 Claude Code 请求特征绕过限制。`anyrouter2anthropic_agentrouter.py` 是未随仓库分发的本地私有文件（已被 `.gitignore` 忽略），不属于开箱即用链路。
</details>

<details>
<summary>Q: "invalid claude code request" 错误？</summary>

A: 上游检测到 Claude Code 的 User-Agent 但请求体不符合 Claude Code 特征。请确保使用 Node.js 中转模式，代理会自动注入完整的 Claude Code 系统提示、thinking 字段和 SDK 指纹头。
</details>

---

## 版本记录

### v0.0.5 (2026-11-28)

**单容器一体化部署**

- **一个镜像跑全部服务**：新增 `docker/entrypoint.py` 作为容器内 supervisor，`Dockerfile` 改为
  管理端构建 → Node 依赖 → Python 运行时三阶段，最终镜像同时包含 Node.js WAF 层（4000，仅内网）、
  Anthropic（9998）、OpenAI（9999）、Codex + 管理端（9996）
- **一条命令启动**：`docker build -t anyrouter2proxy:allinone .` +
  `docker run -d -p 9996:9996 -p 9998:9998 -p 9999:9999 -v "$(pwd)/data:/app/config" anyrouter2proxy:allinone`
- **按需启动**：新增 `RUN_MODE`（`all`/`node`/`anthropic`/`openai`/`codex`，可逗号组合），
  子进程崩溃自动重启，Node 层未就绪时其它服务会等待
- **配置持久化**：管理端写入的 `.env` 与备份保存在挂载的 `/app/config`，容器重建后密码不变
- **compose 简化**：`docker-compose.yml` / `docker-compose-dev.yml` 从四服务改为单服务，
  开发版额外暴露 4000 便于调试
- **构建源可配**：`PIP_INDEX_URL` / `NPM_REGISTRY` 构建参数，默认清华 PyPI + npmmirror
- **`/v1/messages/count_tokens` 兜底**：上游（new-api 系）未实现该接口时本地估算，
  响应头 `x-token-count: estimated`，不再让客户端收到 502
- **Node 层可绑定内网**：新增 `NODE_PROXY_HOST`，容器内默认 `127.0.0.1`，避免 WAF 层暴露

### v0.0.4 (2026-11-28)

**安全与正确性修复**

- **移除泄露凭据**：脱敏 `packetcapture` 中的真实 Key，示例客户端与 LiteLLM 配置改为环境变量；README 不再保存共享体验 Key
- **管理端加固**：取消 `changeme` 与 compose 中的硬编码默认密码，首次启动自动生成强密码并持久化；登录失败限流；修改密码后旧 token 立即失效；增加 CSP 等安全响应头
- **开放中继修复**：配置了服务端上游 Key 但未配置 `PROXY_API_KEY` 时，`/v1/*` 直接拒绝匿名访问
- **真流式**：Node.js 代理改为边收边发 SSE，增加上游超时、请求体大小限制、日志脱敏、query string 透传和对 `http://` 上游的支持
- **协议转换修复**：支持工具调用、`content: null`、连续同角色消息合并、字符串 `stop`、正确的 `finish_reason`、流式工具参数与 usage
- **接口补全**：新增 `/v1/messages/count_tokens`、Node 层 `/v1/models`，两个 Python 代理共用 `model_catalog.py` 模型目录
- **工程清理**：移除未使用的 `@anthropic-ai/sdk` / `node-fetch` 依赖、500 行内嵌管理端兜底页面、重复的负载均衡实现；补充 pytest 单元/接口测试

### v0.0.3 (2026-06-20)

**新增功能：Codex Responses API 代理 & Web 管理端**

- **新增 Codex Responses API 代理**：新增 `codex_anyrouter_proxy.py`，默认端口 `9996`，支持 Codex `wire_api = "responses"` 通过 `https://anyrouter.top/v1` 调用 `gpt-5.5`
- **新增 OpenAI Chat Completions 桥接**：第三方平台请求 `/v1/chat/completions` 且模型为 `gpt-5.5` 时，自动转换为上游 `/v1/responses`，再转换回 OpenAI Chat Completions 响应格式，方便 CherryStudio、sub2api 等客户端接入
- **新增 Web 管理端**：新增 React + Vite + TypeScript 管理页面，支持管理上游 AnyRouter API Key、对外代理 API Key、默认模型、强制模型开关、管理员密码
- **新增对外代理 Key 管理**：支持通过管理端生成或添加本地 `PROXY_API_KEY`，第三方平台可使用该 Key 调用本代理；服务端使用 `ANYROUTER_API_KEY` 多账号轮询调用上游
- **新增 Docker 持久化配置**：Codex 代理容器使用 `/app/config/.env` 保存管理端配置，并通过宿主机 `/home/app/anyrouter2proxy/.env` 文件挂载持久化，方便直接备份和编辑
- **新增容器内前端构建**：Dockerfile 改为多阶段构建，镜像构建时自动执行 `admin-ui` 的 `npm ci` 和 `npm run build`，不再需要手动构建管理端静态文件
- **新增调用链路总览图**：README 中更新完整调用链路，覆盖 `9996` Codex/OpenAI Responses、`9997` AgentRouter 直连、`9998/9999` Node.js 中转模式和 Web 管理端配置流

**改进与修复：**

- `/v1/*` 鉴权、配置和上游连接错误统一返回 OpenAI 兼容的顶层 `{"error": {...}}`，避免 CherryStudio/sub2api 等客户端类型校验失败
- `.gitignore` 新增 `.env.backup.*` / `*.env.backup.*`，避免管理端生成的密钥备份文件被误提交
- `docker-compose.yml`、`docker-compose-dev.yml` 新增 `codex-proxy` 服务，统一使用 `wwwzhouhui569/anyrouter2proxy:codex-local` 镜像标签
- README 更新 Docker 打包、Compose 启动、Docker Run、镜像推送、Codex 配置和第三方平台接入说明

### v0.0.2 (2026-02-19)

**新增功能：Claude Code 请求伪装 & 高级模型支持**

- **Claude Code 请求伪装**：Node.js 代理层自动注入完整 Claude Code CLI 请求特征，包括：
  - `User-Agent: claude-cli/2.1.39 (external, cli)`
  - `anthropic-beta: claude-code-20250219,...` 等 beta 特性标识
  - `x-app: cli`、`x-stainless-*` SDK 指纹头、`sec-fetch-mode` 等完整头部
  - Claude Code 系统提示（system prompt）
  - `thinking: {"type": "adaptive"}` 自适应思维
  - `metadata` 用户身份信息
- **客户端头部完整透传**：Python 代理层（9998/9999）不再硬编码请求头，改为完整透传客户端所有特殊头到 Node.js 层，支持 Claude Code 等工具直连时的头部原样传递
- **绕过高级模型负载限制**：通过模拟 Claude Code 请求特征，解决 `claude-sonnet-4-6`、`claude-opus-4-6` 等高级模型 "负载已达到上限" 的问题
- **新增模型支持**：`claude-sonnet-4-6`、`claude-opus-4-6`
- **请求日志增强**：Python 代理层增加完整请求头和请求体日志（脱敏），便于调试和抓包分析

**修复问题：**

- 修复 `anyrouter2openai.py` 硬编码系统提示导致 Node.js 层无法注入 Claude Code 特征的问题
- 修复 Python httpx 的 `User-Agent: python-httpx/0.28.1` 泄露导致上游识别为非 Claude Code 请求的问题
- 修复 Node.js 代理缺少 `anthropic-version` 头导致非流式请求被拒绝的问题
- 修复小写/大写重复头（`content-type`/`Content-Type`、`accept`/`Accept`）导致上游解析异常的问题

### v0.0.1

- 初始版本
- Node.js 中转模式，绕过 WAF 检测并注入 Claude Code 请求特征
- OpenAI ↔ Anthropic 双向协议转换
- 多 Key 负载均衡
- Docker 容器化部署
- AgentRouter 直连代理模式

---

## 整体调用流程

![调用流程图](https://mypicture-1258720957.cos.ap-nanjing.myqcloud.com/Obsidian/%E6%B5%81%E7%A8%8B%E8%B0%83%E7%94%A8%E5%9B%BE_%E7%B2%BE%E7%BE%8E%E7%89%88.png)

---

## License

MIT License

---

## 技术交流群

欢迎加入技术交流群，分享你的使用心得和反馈建议：

![技术交流群](https://mypicture-1258720957.cos.ap-nanjing.myqcloud.com/Obsidian/image-20261122103449168.png)

---

## 作者联系

- **微信**: laohaibao2025
- **邮箱**: 75271002@qq.com

![微信二维码](https://mypicture-1258720957.cos.ap-nanjing.myqcloud.com/Screenshot_20260123_095617_com.tencent.mm.jpg)

---

## 打赏

如果这个项目对你有帮助，欢迎请我喝杯咖啡

**微信支付**

![微信支付](https://mypicture-1258720957.cos.ap-nanjing.myqcloud.com/Obsidian/image-20250914152855543.png)

---

## Star History

如果觉得项目不错，欢迎点个 Star

[![Star History Chart](https://api.star-history.com/svg?repos=SLA-2API/anyrouter2proxy&type=Date)](https://star-history.com/#SLA-2API/anyrouter2proxy&Date)
